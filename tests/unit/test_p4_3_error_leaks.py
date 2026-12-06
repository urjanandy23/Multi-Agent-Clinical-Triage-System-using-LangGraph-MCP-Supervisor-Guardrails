"""P4-3 (pulled forward): no exception class names or messages in responses.

Each test forces an exception whose class name and message are distinctive,
then asserts neither appears anywhere in the response body, while the
details (and a request id) are in the server log.
"""

import json
import logging

import backend

# Captured at import, before the autouse fixture replaces it with a fake.
REAL_CALL_MCP_TOOL = backend.call_mcp_tool

SECRET = "SECRET-dsn-postgres://admin:hunter2@db"


class LeakyError(RuntimeError):
    pass


def assert_no_leak(payload):
    body = json.dumps(payload, default=str)
    assert "LeakyError" not in body
    assert "hunter2" not in body
    assert "SECRET" not in body


async def test_call_mcp_tool_returns_structured_error(monkeypatch, caplog):
    class BrokenTool:
        async def ainvoke(self, arguments):
            raise LeakyError(SECRET)

    async def get_tool(server_name, tool_name):
        return BrokenTool()

    monkeypatch.setattr(backend, "get_clinical_tool", get_tool)

    with caplog.at_level(logging.ERROR, logger="clinical.backend"):
        result = await REAL_CALL_MCP_TOOL(
            "hospital_db", "search_hospitals", {}
        )

    assert json.loads(result) == {
        "error": True,
        "service": "hospital_db",
        "kind": "unavailable",
    }
    assert backend.is_service_error(result)
    assert_no_leak(result)
    assert SECRET in caplog.text


async def test_call_mcp_tool_timeout_kind(monkeypatch):
    class SlowTool:
        async def ainvoke(self, arguments):
            raise TimeoutError()

    async def get_tool(server_name, tool_name):
        return SlowTool()

    monkeypatch.setattr(backend, "get_clinical_tool", get_tool)

    result = await REAL_CALL_MCP_TOOL("rxnorm", "get_rxnorm_drug_details", {})

    assert json.loads(result)["kind"] == "timeout"


def test_is_service_error_no_text_matching():
    # An ordinary answer that mentions "technical detail:" is not an error.
    assert not backend.is_service_error(
        "Technical detail: aspirin is an NSAID."
    )
    assert backend.is_service_error(json.dumps({"error": "Not found."}))


async def test_specialist_exception_not_in_response(monkeypatch, fake_mcp,
                                                    caplog):
    async def broken_hospital_agent(state):
        raise LeakyError(SECRET)

    monkeypatch.setitem(
        backend.SPECIALIST_FUNCTIONS, "hospital_agent", broken_hospital_agent
    )

    with caplog.at_level(logging.ERROR, logger="clinical.backend"):
        result = await backend.run_clinical_agent(
            "Find hospitals in Bhopal", "thread_p43_spec_1"
        )

    assert result["specialist_errors"] == ["hospital_agent failed"]
    assert_no_leak(result)
    assert SECRET in caplog.text
    assert result["request_id"] in caplog.text


async def test_inline_specialist_handler_not_in_response(fake_mcp, caplog):
    def broken(arguments):
        raise LeakyError(SECRET)

    fake_mcp.responses["search_health_topics"] = broken

    with caplog.at_level(logging.ERROR, logger="clinical.backend"):
        result = await backend.run_clinical_agent(
            "What are the symptoms of diabetes?", "thread_p43_inline1"
        )

    assert result["specialist_errors"]
    assert_no_leak(result)
    assert SECRET in caplog.text


async def test_outer_handler_not_in_response(monkeypatch, caplog):
    class BrokenGraph:
        async def aget_state(self, config):
            raise LeakyError(SECRET)

    monkeypatch.setattr(backend, "_active_graph", BrokenGraph())

    with caplog.at_level(logging.ERROR, logger="clinical.backend"):
        result = await backend.run_clinical_agent("hello", "thread_p43_outer1")

    assert result["workflow_status"] == "error"
    assert result["request_id"] in result["answer"]
    assert_no_leak(result)
    assert SECRET in caplog.text
    assert result["request_id"] in caplog.text


def test_api_500_not_in_response(monkeypatch, caplog):
    from fastapi.testclient import TestClient

    import app as app_module

    monkeypatch.setenv("CHECKPOINTER", "memory")

    async def broken_run(**kwargs):
        raise LeakyError(SECRET)

    monkeypatch.setattr(app_module.backend, "run_clinical_agent", broken_run)

    with caplog.at_level(logging.ERROR, logger="clinical.api"):
        with TestClient(app_module.app) as client:
            response = client.post("/api/clinical", json={"message": "hello"})

    assert response.status_code == 500
    body = response.json()
    assert body["success"] is False
    assert body["request_id"] in body["error"]
    assert_no_leak(body)
    assert SECRET in caplog.text
    assert body["request_id"] in caplog.text

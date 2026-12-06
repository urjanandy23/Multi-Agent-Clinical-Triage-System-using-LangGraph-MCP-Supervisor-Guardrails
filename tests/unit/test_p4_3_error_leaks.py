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


# ---------------------------------------------------------
# P4-3 (rest): no exception text anywhere in client-facing code
# ---------------------------------------------------------

def test_no_exception_text_in_tracked_code():
    import re
    import subprocess
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    files = subprocess.run(
        ["git", "ls-files", "*.py"], cwd=root, capture_output=True,
        text=True, check=True,
    ).stdout.split()
    pattern = re.compile(r"str\(exc\)|\{exc\}|repr\(exc\)|technical detail",
                         re.IGNORECASE)

    offenders = [
        name for name in files
        if not name.startswith("tests/")
        and pattern.search((root / name).read_text(encoding="utf-8"))
    ]
    assert offenders == []


# ---------------------------------------------------------
# P4-1: XSS defences
# ---------------------------------------------------------

def _client(monkeypatch):
    from fastapi.testclient import TestClient

    import app as app_module

    monkeypatch.setenv("CHECKPOINTER", "memory")
    return TestClient(app_module.app), app_module


def test_csp_header_on_page_and_api(monkeypatch):
    client, app_module = _client(monkeypatch)

    async def fake_run(**kwargs):
        return {"answer": "ok"}

    monkeypatch.setattr(app_module.backend, "run_clinical_agent", fake_run)

    with client:
        responses = [
            client.get("/"),
            client.post("/api/clinical", json={"message": "hello"}),
        ]

    for response in responses:
        csp = response.headers["content-security-policy"]
        directives = dict(
            (part.split()[0], part.split()[1:])
            for part in csp.split(";") if part.strip()
        )
        assert directives["default-src"] == ["'self'"]
        assert "'unsafe-inline'" not in directives["script-src"]
        assert "'unsafe-eval'" not in directives["script-src"]
        assert directives["object-src"] == ["'none'"]
        assert directives["frame-ancestors"] == ["'none'"]
        assert response.headers["x-content-type-options"] == "nosniff"


def _page():
    from pathlib import Path

    return (Path(__file__).resolve().parents[2] / "templates" / "index.html"
            ).read_text(encoding="utf-8")


def test_cdn_scripts_pinned_with_sri():
    import re

    tags = re.findall(r"<script[^>]*src=\"https://[^>]*>", _page())

    assert len(tags) == 3
    for tag in tags:
        assert re.search(r"/\d+\.\d+\.\d+/", tag), tag  # exact version
        assert 'integrity="sha512-' in tag, tag
        assert 'crossorigin="anonymous"' in tag, tag
    assert any("dompurify/3.5.1/purify.min.js" in tag for tag in tags)


def test_no_inline_event_handlers_or_scripts():
    import re

    page = _page()
    assert not re.search(r"\son[a-z]+\s*=", page)
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", page)


def test_markdown_is_sanitised_before_innerhtml():
    import re
    from pathlib import Path

    script = (Path(__file__).resolve().parents[2] / "static" / "script.js"
              ).read_text(encoding="utf-8")

    assignments = re.findall(r"\.innerHTML\s*=\s*([^;]+);", script)
    for value in assignments:
        assert value.strip() in ('""', "sanitizeHtml(marked.parse(markdown || \"\"))"), value
    assert "DOMPurify.sanitize(" in script

"""P1-1 / P1-8: checkpointer selection and a truthful /health endpoint."""

import pytest
from fastapi.testclient import TestClient

import app as app_module

# Server-issued thread ids are uuid4 hex.
THREAD_ID = "0123456789abcdef0123456789abcdef"


@pytest.fixture
def client_factory(monkeypatch):
    def make(checkpointer="memory", database=None, mcp_ok=True):
        monkeypatch.setenv("CHECKPOINTER", checkpointer)

        async def fake_database():
            return database

        async def fake_mcp():
            return {"hospital_db": mcp_ok, "drug_safety": True}

        monkeypatch.setattr(app_module, "check_database", fake_database)
        monkeypatch.setattr(app_module, "check_mcp_servers", fake_mcp)

        return TestClient(app_module.app)

    return make


def test_health_reports_memory_checkpointer(client_factory):
    with client_factory(checkpointer="memory") as client:
        response = client.get("/health")

    body = response.json()

    assert response.status_code == 200
    assert body["checkpointer"] == "memory"
    assert body["database"]["required"] is False
    assert "postgresql_checkpointing" not in str(body)
    assert isinstance(body["llm_api_key_configured"], bool)


def test_health_never_returns_the_key(client_factory, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "secret-value-123")

    with client_factory() as client:
        body = client.get("/health").json()

    assert body["llm_api_key_configured"] is True
    assert "secret-value-123" not in str(body)


def test_health_reports_unreachable_mcp_server(client_factory):
    with client_factory(mcp_ok=False) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "degraded"
    assert response.json()["mcp_servers"]["hospital_db"] is False


def test_health_503_when_required_database_unreachable(client_factory):
    client = client_factory(checkpointer="memory", database=False)

    with client:
        # Simulate an app running with the postgres checkpointer.
        client.app.state.checkpointer_type = "postgres"
        response = client.get("/health")

    assert response.status_code == 503
    assert response.json()["status"] == "unavailable"


@pytest.mark.parametrize("env, expected", [
    ({"CHECKPOINTER": "memory", "DATABASE_URL": "postgresql://x/y"}, "memory"),
    ({"CHECKPOINTER": "", "DATABASE_URL": "postgresql://x/y"}, "postgres"),
    ({"CHECKPOINTER": "", "DATABASE_URL": ""}, "memory"),
])
def test_checkpointer_mode_resolution(monkeypatch, env, expected):
    for key, value in env.items():
        monkeypatch.setenv(key, value)

    assert app_module.resolve_checkpointer_mode() == expected


def test_postgres_checkpointer_requires_database_url(monkeypatch):
    monkeypatch.setenv("CHECKPOINTER", "postgres")
    monkeypatch.setenv("DATABASE_URL", "")

    with pytest.raises(ValueError):
        app_module.resolve_checkpointer_mode()


def test_api_passes_thread_and_confirm(client_factory, monkeypatch):
    seen = {}

    async def fake_run(user_input, thread_id, confirm, action_id):
        seen.update(user_input=user_input, thread_id=thread_id, confirm=confirm,
                    action_id=action_id)
        return {"thread_id": thread_id, "answer": "ok"}

    monkeypatch.setattr(app_module.backend, "run_clinical_agent", fake_run)

    with client_factory() as client:
        response = client.post(
            "/api/clinical",
            json={"message": "I confirm", "thread_id": THREAD_ID,
                  "confirm": True, "action_id": "a1b2c3"},
        )

    assert response.status_code == 200
    assert seen == {
        "user_input": "I confirm",
        "thread_id": THREAD_ID,
        "confirm": True,
        "action_id": "a1b2c3",
    }


# ---------------------------------------------------------
# Item 5: per-IP rate limit and failed-cancel throttle
# ---------------------------------------------------------

@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("CHECKPOINTER", "memory")
    monkeypatch.delenv("RATE_LIMIT_PER_MINUTE", raising=False)
    app_module.reset_rate_limits()
    clock = {"now": 1000.0}
    monkeypatch.setattr(app_module, "_now", lambda: clock["now"])
    calls = []

    async def fake_run(user_input, thread_id, confirm, action_id):
        calls.append(user_input)
        failed_cancel = user_input.lower().startswith("cancel booking")
        return {
            "thread_id": thread_id,
            "answer": "ok",
            "workflow_status": (
                "awaiting_details" if failed_cancel else "completed"
            ),
        }

    monkeypatch.setattr(app_module.backend, "run_clinical_agent", fake_run)

    with TestClient(app_module.app) as client:
        yield client, clock, calls

    app_module.reset_rate_limits()


def post(client, message):
    return client.post("/api/clinical", json={"message": message})


def test_rate_limit_returns_429_after_limit(api, monkeypatch):
    client, clock, calls = api
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "3")

    statuses = [post(client, "hello").status_code for _ in range(4)]

    assert statuses == [200, 200, 200, 429]
    assert len(calls) == 3

    refused = post(client, "hello")
    assert refused.status_code == 429
    assert refused.json()["success"] is False
    assert "Too many requests" in refused.json()["error"]
    assert int(refused.headers["Retry-After"]) > 0

    # The window slides: a minute later requests are accepted again.
    clock["now"] += 61
    assert post(client, "hello").status_code == 200


def test_rate_limit_default_is_20_per_minute(api):
    client, clock, calls = api

    statuses = [post(client, "hello").status_code for _ in range(21)]

    assert statuses.count(200) == 20
    assert statuses[-1] == 429


def test_failed_cancels_are_throttled(api):
    client, clock, calls = api

    for _ in range(5):
        assert post(client, "Cancel booking K7MZQ2PX4D, contact 1111111111"
                    ).status_code == 200

    refused = post(client, "Cancel booking K7MZQ2PX4D, contact 2222222222")

    assert refused.status_code == 429
    assert "cancellation attempts" in refused.json()["error"]
    assert len(calls) == 5  # the sixth attempt never reached the agent

    # Other requests from the same client are not throttled.
    assert post(client, "What are the symptoms of diabetes?").status_code == 200

    # After 10 minutes cancels are accepted again.
    clock["now"] += 601
    assert post(client, "Cancel booking K7MZQ2PX4D, contact 1111111111"
                ).status_code == 200


def test_successful_cancel_requests_are_not_counted(api, monkeypatch):
    client, clock, calls = api

    async def staged(user_input, thread_id, confirm, action_id):
        return {"thread_id": thread_id, "answer": "ok",
                "workflow_status": "awaiting_confirmation"}

    monkeypatch.setattr(app_module.backend, "run_clinical_agent", staged)

    for _ in range(7):
        assert post(client, "Cancel booking K7MZQ2PX4D, contact 9876543210"
                    ).status_code == 200


# ---------------------------------------------------------
# Security audit fixes
# ---------------------------------------------------------

def test_rate_limit_429_is_audited_without_message_text(api, monkeypatch,
                                                        caplog):
    client, clock, calls = api
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "1")
    caplog.set_level("INFO", logger="clinical.audit")

    post(client, "hello secret words")
    assert post(client, "hello secret words").status_code == 429

    lines = [r.getMessage() for r in caplog.records
             if r.name == "clinical.audit"]
    assert lines == ["event=rate_limit outcome=refused ref=none"]
    assert "secret words" not in caplog.text


def test_body_over_16_kb_is_rejected_before_parsing(api):
    client, clock, calls = api

    response = client.post(
        "/api/clinical",
        content=b'{"message": "' + b"a" * (1024 * 1024) + b'"}',
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 413
    assert calls == []


def test_nul_byte_is_rejected_before_the_graph(api):
    client, clock, calls = api

    response = post(client, "Find hospitals\x00 in Bhopal")

    assert response.status_code == 400
    assert response.json()["success"] is False
    assert calls == []


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_api_docs_are_not_served(api, path):
    client, clock, calls = api

    assert client.get(path).status_code == 404

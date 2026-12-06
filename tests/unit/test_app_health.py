"""P1-1 / P1-8: checkpointer selection and a truthful /health endpoint."""

import pytest
from fastapi.testclient import TestClient

import app as app_module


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
            json={"message": "I confirm", "thread_id": "abc_12345", "confirm": True,
                  "action_id": "a1b2c3"},
        )

    assert response.status_code == 200
    assert seen == {
        "user_input": "I confirm",
        "thread_id": "abc_12345",
        "confirm": True,
        "action_id": "a1b2c3",
    }

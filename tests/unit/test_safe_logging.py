"""Logging configuration: no patient names, contacts or health text."""

import io
import logging

import pytest

from clinical import graph
from clinical import safe_logging

PATIENT = "Test Patient"
CONTACT = "98765 43210"
HEALTH = "a mild headache since Tuesday"  # not an emergency phrase


@pytest.fixture
def captured(monkeypatch):
    """Root logger with only a SafeFormatter handler writing to a buffer."""

    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [])
    monkeypatch.setattr(root, "level", logging.INFO)
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(safe_logging.SafeFormatter(safe_logging.LOG_FORMAT))
    root.addHandler(handler)
    return stream


def test_formatter_withholds_exception_messages(captured):
    try:
        try:
            raise ValueError(f"name={PATIENT}")
        except ValueError as inner:
            raise RuntimeError(HEALTH) from inner
    except RuntimeError:
        logging.getLogger("t").exception("lookup failed (request_id=%s)", "r1")

    out = captured.getvalue()
    assert "lookup failed (request_id=r1)" in out
    assert "RuntimeError (message withheld)" in out
    assert "ValueError (message withheld)" in out
    assert "test_safe_logging.py" in out  # frames are kept
    assert PATIENT not in out and HEALTH not in out


async def test_request_logs_have_no_patient_data(captured, fake_mcp):
    def broken(arguments):
        raise RuntimeError(f"{PATIENT} {CONTACT} {HEALTH}")

    fake_mcp.responses["search_health_topics"] = broken

    await graph.run_clinical_agent(
        f"My name is {PATIENT}, phone {CONTACT}. I have {HEALTH}. "
        "What are the symptoms of angina?",
        "thread_log_check_1",
    )

    out = captured.getvalue()
    assert "failed" in out  # the failure itself was logged
    for value in (PATIENT, CONTACT, HEALTH):
        assert value not in out


def test_configure_logging_is_idempotent(monkeypatch):
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [])

    safe_logging.configure_logging()
    safe_logging.configure_logging()

    safe = [h for h in root.handlers if getattr(h, "_clinical_safe", False)]
    assert len(safe) == 1
    assert isinstance(safe[0].formatter, safe_logging.SafeFormatter)


def test_app_startup_configures_logging(monkeypatch):
    from fastapi.testclient import TestClient

    import app as app_module

    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [])
    monkeypatch.setenv("CHECKPOINTER", "memory")

    with TestClient(app_module.app):
        assert any(getattr(h, "_clinical_safe", False) for h in root.handlers)


def test_openfda_api_key_is_not_logged_at_debug(monkeypatch, capsys):
    root = logging.getLogger()
    urllib3_logger = logging.getLogger("urllib3")
    monkeypatch.setattr(root, "handlers", [])
    monkeypatch.setattr(root, "level", root.level)
    monkeypatch.setattr(urllib3_logger, "level", urllib3_logger.level)
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")

    safe_logging.configure_logging()
    # What urllib3 logs for every request: the full URL with its query.
    logging.getLogger("urllib3.connectionpool").debug(
        '%s "GET /drug/label.json?search=x&api_key=%s HTTP/1.1" 200',
        "https://api.fda.gov:443", "FAKEKEY12345",
    )

    assert "FAKEKEY12345" not in capsys.readouterr().err

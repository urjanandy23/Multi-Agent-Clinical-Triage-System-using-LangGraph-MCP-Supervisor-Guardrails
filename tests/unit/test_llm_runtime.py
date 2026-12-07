"""P2-5: timeouts, retries, deadline and the degraded final answer."""

import asyncio
import json
import time

import groq
import httpx
import pytest

import backend

REQUEST = httpx.Request("POST", "https://api.groq.com/openai/v1/chat")


def status_error(cls, status):
    return cls(
        f"Error code: {status} - SECRET provider text",
        response=httpx.Response(status, request=REQUEST),
        body=None,
    )


class ScriptedLLM:
    """ainvoke raises/returns the scripted outcomes in order."""

    def __init__(self, *outcomes, delay=0.0):
        self.outcomes = list(outcomes)
        self.calls = 0
        self.delay = delay

    async def ainvoke(self, prompt):
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        outcome = self.outcomes[min(self.calls, len(self.outcomes)) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


@pytest.fixture
def sleeps(monkeypatch):
    recorded = []

    async def fake_sleep(seconds):
        recorded.append(seconds)

    monkeypatch.setattr(backend, "_backoff_sleep", fake_sleep)
    return recorded


@pytest.mark.parametrize("error", [
    status_error(groq.RateLimitError, 429),
    status_error(groq.InternalServerError, 503),
    groq.APIConnectionError(request=REQUEST),
])
async def test_transient_errors_are_retried(sleeps, error):
    llm = ScriptedLLM(error, "ok")

    assert await backend.invoke_llm(llm, "p", timeout=1, purpose="t") == "ok"
    assert llm.calls == 2
    assert len(sleeps) == 1


@pytest.mark.parametrize("error", [
    status_error(groq.BadRequestError, 400),
    status_error(groq.AuthenticationError, 401),
    ValueError("bad output"),
])
async def test_non_transient_errors_are_not_retried(sleeps, error):
    llm = ScriptedLLM(error)

    with pytest.raises(backend.LLMUnavailable):
        await backend.invoke_llm(llm, "p", timeout=1, purpose="t")

    assert llm.calls == 1
    assert sleeps == []


async def test_timeout_retried_twice_then_unavailable(sleeps):
    llm = ScriptedLLM("late", delay=1)

    with pytest.raises(backend.LLMUnavailable) as info:
        await backend.invoke_llm(llm, "p", timeout=0.01, purpose="t")

    assert llm.calls == 3  # 1 + 2 retries
    assert info.value.kind == "timeout"
    assert len(sleeps) == 2


async def test_backoff_is_jittered(monkeypatch, sleeps):
    bounds = []

    def fake_uniform(low, high):
        bounds.append((low, high))
        return high / 2

    monkeypatch.setattr(backend.random, "uniform", fake_uniform)
    llm = ScriptedLLM(status_error(groq.RateLimitError, 429))

    with pytest.raises(backend.LLMUnavailable):
        await backend.invoke_llm(llm, "p", timeout=1, purpose="t")

    base = backend.LLM_BACKOFF_BASE_SECONDS
    assert bounds == [(0, base), (0, base * 2)]
    assert sleeps == [base / 2, base]


async def test_deadline_caps_timeout(sleeps):
    llm = ScriptedLLM("late", delay=5)
    token = backend._deadline_var.set(time.monotonic() + 0.05)

    try:
        started = time.monotonic()
        with pytest.raises(backend.LLMUnavailable):
            await backend.invoke_llm(llm, "p", timeout=8, purpose="t")
        assert time.monotonic() - started < 1
    finally:
        backend._deadline_var.reset(token)


async def test_expired_deadline_makes_no_call(sleeps):
    llm = ScriptedLLM("ok")
    token = backend._deadline_var.set(time.monotonic() - 1)

    try:
        with pytest.raises(backend.LLMUnavailable) as info:
            await backend.invoke_llm(llm, "p", timeout=8, purpose="t")
    finally:
        backend._deadline_var.reset(token)

    assert llm.calls == 0
    assert info.value.kind == "deadline"


def test_timeouts_from_config(monkeypatch):
    assert backend.llm_timeout("triage") == 8
    assert backend.llm_timeout("router") == 8
    assert backend.llm_timeout("final") == 20
    monkeypatch.setenv("TRIAGE_LLM_TIMEOUT_SECONDS", "3")
    assert backend.llm_timeout("triage") == 3


# ---------------------------------------------------------
# Degraded final answer
# ---------------------------------------------------------

@pytest.fixture
def failing_final_llm(monkeypatch, fake_llm):
    async def failing(prompt):
        raise status_error(groq.AuthenticationError, 401)

    monkeypatch.setattr(fake_llm, "ainvoke", failing)
    return fake_llm


def assert_no_leak(result):
    text = json.dumps(result)
    for leaked in ("SECRET", "AuthenticationError", "Error code", "401"):
        assert leaked not in text, leaked


async def test_degraded_answer_shows_truncated_sources(fake_mcp,
                                                      failing_final_llm):
    long_summary = "Diabetes overview. " + "x" * 10_000
    fake_mcp.responses["search_health_topics"] = json.dumps({"results": [{
        "title": "Diabetes",
        "url": "https://medlineplus.gov/diabetes.html",
        "summary": long_summary,
    }]})

    result = await backend.run_clinical_agent(
        "What are the symptoms of diabetes?", "thread_degraded_01"
    )

    answer = result["answer"]
    assert answer.startswith(backend.DEGRADED_MESSAGE)
    assert "Diabetes overview." in answer
    assert "[truncated]" in answer
    assert len(answer) < backend.DEGRADED_TOTAL_CHARS + 1000
    assert result["workflow_status"] == "response_degraded"
    assert_no_leak(result)


async def test_degraded_keeps_verbatim_pending_summary(booking_fixtures,
                                                      failing_final_llm):
    result = await backend.run_clinical_agent(
        booking_fixtures["request"] + " Also, what are the symptoms of diabetes?",
        "thread_degraded_02",
    )

    summary = result["pending_confirmation"]["summary"]
    assert result["awaiting_confirmation"] is True
    answer = result["answer"]
    assert answer.startswith(backend.DEGRADED_MESSAGE)
    # The confirmation block is appended whole, after the sources.
    confirmation = answer.split("\n\n---\n\n")[-1]
    for line in summary.splitlines():
        assert line in confirmation
    assert confirmation.endswith("Any other reply cancels this request.")
    assert_no_leak(result)


async def test_booking_only_reply_never_degraded(booking_fixtures,
                                                failing_final_llm):
    result = await backend.run_clinical_agent(
        booking_fixtures["request"], "thread_degraded_03"
    )

    for line in result["pending_confirmation"]["summary"].splitlines():
        assert line in result["answer"]
    assert backend.DEGRADED_MESSAGE not in result["answer"]
    assert result["answer"].startswith("Please confirm the following request")


@pytest.fixture
def booking_fixtures(fake_mcp):
    from datetime import date, timedelta

    today = date.today()
    day = today + timedelta(days=(0 - today.weekday()) % 7 or 7)
    fake_mcp.responses["find_available_slots"] = json.dumps({
        "doctor_id": 1,
        "doctor_name": "Dr. Aarav Sharma",
        "hospital": "City Care Hospital",
        "available_slots": [f"{day}T09:00:00+05:30"],
    })
    fake_mcp.responses["search_health_topics"] = json.dumps({"results": []})
    return {
        "request": (
            f"Book an appointment with doctor ID 1 on {day} at 09:00. "
            "Patient name: Test Patient, contact: 9876543210."
        )
    }


# ---------------------------------------------------------
# Per-request deadline
# ---------------------------------------------------------

async def test_request_deadline(monkeypatch, fake_mcp):
    monkeypatch.setenv("REQUEST_DEADLINE_SECONDS", "0.2")

    async def slow_health_agent(state):
        await asyncio.sleep(5)
        return {}

    monkeypatch.setitem(backend.SPECIALIST_FUNCTIONS,
                        "health_information_agent", slow_health_agent)

    started = time.monotonic()
    result = await backend.run_clinical_agent(
        "What are the symptoms of diabetes?", "thread_deadline_01"
    )

    assert time.monotonic() - started < 2
    assert result["workflow_status"] == "timeout"
    assert result["request_id"] in result["answer"]
    assert "TimeoutError" not in json.dumps(result)


# ---------------------------------------------------------
# E: safety disclaimers survive truncation
# ---------------------------------------------------------

def test_degraded_disclaimers_outside_truncation():
    state = {"request_id": "r1"}
    specialist_data = {
        # A huge source first would exhaust the total budget.
        "health_information_result": "h" * 50_000,
        "medication_info_result": "m" * 50_000,
        "drug_safety_result": "d" * 50_000,
    }

    answer = backend.degraded_final_answer(state, specialist_data, "")[
        "final_answer"
    ]

    notes = answer.split(backend.DEGRADED_SAFETY_HEADING, 1)[1]
    for key in specialist_data:
        assert backend.SOURCE_DISCLAIMERS[key] in notes
    assert "[truncated]" not in notes
    assert "NOT mean" in backend.SOURCE_DISCLAIMERS["drug_safety_result"]


def test_degraded_drug_check_comes_first():
    answer = backend.degraded_final_answer(
        {"request_id": "r1"},
        {"health_information_result": "h" * 50_000,
         "drug_safety_result": "DRUG INTERACTION ASSESSMENT"},
        "",
    )["final_answer"]

    assert "DRUG INTERACTION ASSESSMENT" in answer
    assert answer.index("DRUG INTERACTION") < answer.index("hhhh")


def test_degraded_no_disclaimer_for_absent_sources():
    answer = backend.degraded_final_answer(
        {"request_id": "r1"}, {"hospital_results": "City Care"}, ""
    )["final_answer"]

    assert backend.SOURCE_DISCLAIMERS["drug_safety_result"] not in answer


# ---------------------------------------------------------
# P6-1: the LLM client is created lazily
# ---------------------------------------------------------

import os  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

import mcp_client  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def test_import_backend_needs_no_key_and_no_env_file():
    env = {k: v for k, v in os.environ.items() if k != "GROQ_API_KEY"}
    code = (
        # Act as if there were no .env file.
        "import dotenv; dotenv.load_dotenv = lambda *a, **k: False\n"
        "import os, backend, mcp_client\n"
        "assert 'GROQ_API_KEY' not in os.environ\n"
        "assert mcp_client._llm is None\n"
        "print('ok')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=PROJECT_ROOT, env=env,
        capture_output=True, text=True, timeout=120,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.strip().endswith("ok")


def test_get_llm_requires_key_only_when_called(monkeypatch):
    monkeypatch.setattr(mcp_client, "_llm", None)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    with pytest.raises(EnvironmentError, match="GROQ_API_KEY"):
        mcp_client.get_llm()


def test_get_llm_is_created_once(monkeypatch):
    monkeypatch.setattr(mcp_client, "_llm", None)
    monkeypatch.setenv("GROQ_API_KEY", "test-key-not-used")

    assert mcp_client.get_llm() is mcp_client.get_llm()


async def test_missing_key_degrades_instead_of_failing(monkeypatch, fake_mcp):
    def no_key():
        raise EnvironmentError("Missing required environment variable: "
                               "GROQ_API_KEY.")

    monkeypatch.setattr(backend, "get_llm", no_key)
    fake_mcp.responses["search_health_topics"] = json.dumps({"results": [{
        "title": "Diabetes", "url": "https://medlineplus.gov/diabetes.html",
        "summary": "Diabetes overview.",
    }]})

    result = await backend.run_clinical_agent(
        "What are the symptoms of diabetes?", "thread_nokey_01"
    )

    assert result["workflow_status"] == "response_degraded"
    assert result["answer"].startswith(backend.DEGRADED_MESSAGE)
    assert "GROQ_API_KEY" not in json.dumps(result)

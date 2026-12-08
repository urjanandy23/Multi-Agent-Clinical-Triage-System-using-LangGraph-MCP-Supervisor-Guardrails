"""Manual smoke test against the real Groq model.

One triage call and one router call, printing the parsed results.

Not part of pytest or CI (it spends tokens and needs GROQ_API_KEY).
Run from the project root:

    .venv/Scripts/python.exe scripts/smoke_llm.py
"""

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import backend  # noqa: E402
from safe_logging import configure_logging  # noqa: E402

TRIAGE_MESSAGE = "I have had a mild headache and a runny nose for two days."
ROUTER_MESSAGE = (
    "Find a cardiologist in Bhopal and tell me about high blood pressure."
)


async def smoke_triage() -> bool:
    print(f"--- triage: {TRIAGE_MESSAGE!r}")
    print("gate:", backend.triage_gate(TRIAGE_MESSAGE))

    try:
        output = await backend.invoke_llm(
            backend.get_llm().with_structured_output(backend.TriageAssessment),
            backend.build_triage_prompt(TRIAGE_MESSAGE),
            timeout=backend.llm_timeout("triage"),
            purpose="smoke_triage",
        )
        parsed = backend.parse_triage_output(output)
    except backend.LLMUnavailable as exc:
        print("triage call failed:", exc.kind, type(exc.__cause__).__name__)
        return False

    print("parsed:", parsed.model_dump_json(indent=2))
    merged = backend.merge_triage(
        backend.rule_based_triage(TRIAGE_MESSAGE), parsed
    )
    print("final triage_result:", json.dumps(merged, indent=2))
    return True


async def smoke_router() -> bool:
    print(f"--- router: {ROUTER_MESSAGE!r}")

    try:
        output = await backend.invoke_llm(
            backend.get_llm().with_structured_output(backend.RouterDecision),
            backend.build_router_prompt(ROUTER_MESSAGE),
            timeout=backend.llm_timeout("router"),
            purpose="smoke_router",
        )
    except backend.LLMUnavailable as exc:
        print("router call failed:", exc.kind, type(exc.__cause__).__name__)
        return False

    decision = (
        output if isinstance(output, backend.RouterDecision)
        else backend.RouterDecision.model_validate(output)
    )
    print("parsed:", decision.model_dump_json(indent=2))
    print("keyword fallback would pick:",
          backend.keyword_fallback_router(ROUTER_MESSAGE))
    return True


async def main() -> int:
    configure_logging()
    # Model output contains non-cp1252 characters on Windows consoles.
    sys.stdout.reconfigure(encoding="utf-8")

    ok = await smoke_triage()
    ok = await smoke_router() and ok
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

# Hardening changelog

Branch: `hardening`. One commit per phase. Statuses: fixed / not reproducible / deferred / reproduced (open).

## Issue table

| ID | Status | Files changed | Proving test |
|---|---|---|---|
| P0-1 | fixed (phase 1, via P1-4) | `backend.py` | `tests/regression/test_review_findings.py::test_p0_1_please_cancel_requires_confirmation` |
| P0-2 | fixed (phase 1, via P1-4) | `backend.py` | `tests/regression/test_review_findings.py::test_p0_2_please_book_requires_separate_confirmation` |
| P0-3 | fixed (phase 1, via P1-7) | `backend.py` | `tests/regression/test_review_findings.py::test_p0_3_orchestrator_keeps_awaiting_confirmation` |
| P0-4 | reproduced (open) | tests only | `tests/regression/test_review_findings.py::test_p0_4_non_drug_word_is_not_a_drug` |
| P0-5 | reproduced (open) | tests only | `tests/regression/test_review_findings.py::test_p0_5_multi_word_drug_name` |
| P0-6 | reproduced (open), 9 of 10 phrases; "my dad is unresponsive" already detected (not reproduced) | tests only | `tests/regression/test_review_findings.py::test_p0_6_*` |
| P0-7 | reproduced (open) | tests only | `tests/integration/test_seed_slots.py::test_p0_7_no_duplicate_or_break_slots` |
| P0-8 | phase 0: documented (no booking); phase 1: acceptance test, now passes | `backend.py`, `app.py` | `tests/regression/test_review_findings.py::test_p0_8_confirmation_in_second_request` |
| P1-1 | fixed | `backend.py` (`build_graph`), `app.py` (lifespan, `CHECKPOINTER`), `.env.example` | `tests/integration/test_postgres_checkpointer.py::test_state_survives_between_requests`, `tests/unit/test_app_health.py::test_checkpointer_mode_resolution` |
| P1-2 | fixed | `backend.py` (`run_clinical_agent`) | `tests/unit/test_confirmation_flow.py``::test_threads_have_separate_state`, `::test_new_turn_does_not_reuse_previous_results` |
| P1-3 | fixed (verified manually in the browser, see decision log) | `static/script.js`, `templates/index.html`, `static/style.css` | manual browser check (phase 1 notes) |
| P1-4 | fixed | `backend.py` (`appointment_action`, `is_affirmative_reply`, `_resume_pending_action`), `app.py` (`confirm` field) | `tests/unit/test_confirmation_flow.py` (confirmation, other thread, no/wait/unrelated, buttons, TTL, emergency reply) |
| P1-5 | fixed | `backend.py` (`prepare_booking`) | `tests/unit/test_confirmation_flow.py``::test_unavailable_slot_never_reaches_confirmation` |
| P1-6 | fixed | `backend.py` (`resolve_doctor`), `hospital_db_mcp.py` (`search_doctors(doctor_name=...)`) | `tests/unit/test_confirmation_flow.py``::test_book_doctor_by_name`, `::test_several_matching_doctors_asks_which`, `::test_unknown_doctor_name` |
| P1-7 | fixed | `backend.py` (`specialist_orchestrator`) | `tests/regression/test_review_findings.py::test_p0_3_*`, `tests/unit/test_confirmation_flow.py``::test_status_not_derived_from_text` |
| P1-8 | fixed | `app.py` (`/health`) | `tests/unit/test_app_health.py` |

## Decision log

### Phase 0
- **Test isolation.** `tests/conftest.py` has an autouse fixture that replaces `backend.llm` and `backend.call_mcp_tool` with fakes. An MCP call that a test did not set up raises, so unit tests cannot reach Groq or MCP by accident. It also sets a dummy `GROQ_API_KEY` if none exists, because `mcp_client` builds the Groq client at import (lazy creation is P6-1).
- **Integration database.** Integration tests use `TEST_DATABASE_URL`, not `DATABASE_URL`, and refuse any database whose name does not end in `_test`. Reason: `mcp_client`/`seed_db` load `.env`, so `DATABASE_URL` is normally the developer's real database, and P0-7 drops and recreates tables. A local `hospital_db_test` database was created for this.
- **P0-6 per-phrase markers.** A strict xfail on a phrase that already works would XPASS and fail, so only the 9 phrases that currently fail are marked. "my dad is unresponsive" is already flagged by the `unresponsive` pattern.
- **P0-8.** In Phase 0 it asserts the current behaviour (no booking). Phase 1 turns it into the acceptance test (booking happens after confirmation on the same thread).
- **Ruff config.** Ruff 0.17.6 enables a much larger default rule set (import sorting, blind-except, etc.: 60 findings on the untouched code). `ruff.toml` pins the classic baseline `E4,E7,E9,F` (real defects). The broader style rules are out of scope.

### Phase 1
- **Write path split in two (deviation from the P1-4 wording).** P1-4 asks one `appointment_action` node to extract, validate, interrupt and write. LangGraph re-runs an interrupted node from its first line on resume. A single node would therefore repeat the availability lookups and reset the TTL clock on every resume. So `hospital_agent` (read-only) extracts, resolves the doctor, checks availability and stores `pending_action` (with `created_at` and `thread_id`) in checkpointed state. `appointment_action` only calls `interrupt()`, then checks the decision, thread and TTL, then calls the write tool.
- **Graph:** `input_guardrail → supervisor → specialist_orchestrator → final_response → (pending_action ? appointment_action) → END`. `final_response` runs before the interrupt, so other specialists' answers in a multi-intent message are not lost.
- **Resume rules.** A message on a thread with a pending interrupt always resumes it. The reply first goes through the input guardrail: an emergency or blocked reply cancels the action and gets the normal guardrail answer. Otherwise the UI's `confirm` boolean decides. With no button value, `is_affirmative_reply` decides; it is a strict full-match list (`yes`, `I confirm`, `yes, book it`, ...). Anything else cancels and says so. The unrelated message itself is not answered; the user re-sends it. A bare "yes"/"I confirm" with nothing pending returns `no_pending_action` and runs nothing.
- **Per-turn state reset.** With a checkpointer, every state key survives into the next turn. `PER_TURN_DEFAULTS` resets all result fields at the start of each new request, so an earlier answer's data cannot leak into a new prompt.
- **Verbatim deterministic text.** The confirmation summary, and "unavailable slot / missing details" replies for hospital-only requests, are returned without the LLM. This was found in the browser check: the LLM was paraphrasing database results it could have altered. Write results are formatted deterministically.
- **Supervisor keyword `dr.`.** Added to the hospital keywords so "Book Dr. Meera Patel ..." routes to the hospital agent (P1-6 acceptance). The real router change is P2-3.
- **Timezone.** The booking path still uses the fixed `+05:30` offset (now one constant, `APPOINTMENT_TIMEZONE_OFFSET`). Configurable timezone is P5-4.
- **Windows + Postgres checkpointer.** psycopg async refuses the Proactor loop (reproduced `InterfaceError`). Run uvicorn with `--loop asyncio:SelectorEventLoop` or `--reload`. MCP stdio still works on the selector loop through its Popen fallback (verified: `/health` reported all 6 servers up). If the loop is wrong, startup fails with a clear message instead of silently using memory. Integration tests use a selector loop through the `pytest_asyncio_loop_factories` hook.
- **`/health`.** Reports `checkpointer`, database configured/reachable/required (sync psycopg in a worker thread, 3 s timeout), each MCP server (tool listing, 5 s timeout, cached 60 s because each probe starts a subprocess), and `llm_api_key_configured` (boolean only). Returns 503 when the Postgres checkpointer's database is unreachable, `degraded` when an optional dependency is down.
- **Manual browser check (P1-3).** uvicorn on port 8011 with `CHECKPOINTER=postgres` against `hospital_db_test`, real MCP servers. Book by name → confirmation panel → **Confirm** button → booked (appointment 1). Request bodies: first `thread_id: null`, then the same `clinical_c53d49f62da1` on every later send. Typed "no" cancelled a second pending booking. **New conversation** cleared sessionStorage, the footer id and the result area. The legacy `localStorage` copy was gone. A curl run also confirmed: an already-booked slot is answered with the remaining times and no confirmation; "I confirm" on a fresh thread → `no_pending_action`; cancel then "yes, cancel it" → cancelled.
- **Found, not fixed here:** the `GROQ_API_KEY` in the local `.env` returned `401 Invalid API Key` during the browser check. The resulting error text, including exception details, reached the UI; that is P4-3. Cancellation still uses guessable integer IDs and echoes the patient name; that is P4-4.

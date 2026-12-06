# Hardening changelog

Branch: `hardening`. One commit per phase. Statuses: fixed / not reproducible / deferred / reproduced (open).

## Issue table

| ID | Status | Files changed | Proving test |
|---|---|---|---|
| P0-1 | reproduced (open) | tests only | `tests/regression/test_review_findings.py::test_p0_1_please_cancel_requires_confirmation` |
| P0-2 | reproduced (open) | tests only | `tests/regression/test_review_findings.py::test_p0_2_please_book_requires_separate_confirmation` |
| P0-3 | reproduced (open) | tests only | `tests/regression/test_review_findings.py::test_p0_3_orchestrator_keeps_awaiting_confirmation` |
| P0-4 | reproduced (open) | tests only | `tests/regression/test_review_findings.py::test_p0_4_non_drug_word_is_not_a_drug` |
| P0-5 | reproduced (open) | tests only | `tests/regression/test_review_findings.py::test_p0_5_multi_word_drug_name` |
| P0-6 | reproduced (open), 9 of 10 phrases; "my dad is unresponsive" already detected (not reproduced) | tests only | `tests/regression/test_review_findings.py::test_p0_6_*` |
| P0-7 | reproduced (open) | tests only | `tests/integration/test_seed_slots.py::test_p0_7_no_duplicate_or_break_slots` |
| P0-8 | documented (current behaviour: no booking on confirmation in a second request) | tests only | `tests/regression/test_review_findings.py::test_p0_8_confirmation_in_second_request` |

## Decision log

### Phase 0
- **Test isolation.** `tests/conftest.py` has an autouse fixture that replaces `backend.llm` and `backend.call_mcp_tool` with fakes. An MCP call that a test did not set up raises, so unit tests cannot reach Groq or MCP by accident. It also sets a dummy `GROQ_API_KEY` if none exists, because `mcp_client` builds the Groq client at import (lazy creation is P6-1).
- **Integration database.** Integration tests use `TEST_DATABASE_URL`, not `DATABASE_URL`, and refuse any database whose name does not end in `_test`. Reason: `mcp_client`/`seed_db` load `.env`, so `DATABASE_URL` is normally the developer's real database, and P0-7 drops and recreates tables. A local `hospital_db_test` database was created for this.
- **P0-6 per-phrase markers.** A strict xfail on a phrase that already works would XPASS and fail, so only the 9 phrases that currently fail are marked. "my dad is unresponsive" is already flagged by the `unresponsive` pattern.
- **P0-8.** In Phase 0 it asserts the current behaviour (no booking). Phase 1 turns it into the acceptance test (booking happens after confirmation on the same thread).
- **Ruff config.** Ruff 0.17.6 enables a much larger default rule set (import sorting, blind-except, etc.: 60 findings on the untouched code). `ruff.toml` pins the classic baseline `E4,E7,E9,F` (real defects). The broader style rules are out of scope.

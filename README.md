# Clinical Triage Agent: LangGraph, MCP, Supervisor, Guardrails and Human-in-the-Loop

A demonstration web app that answers health, medication and ICD questions from public sources. It also searches a demo hospital database and books or cancels appointments after an explicit confirmation. A LangGraph workflow runs input guardrails, an urgency triage, a supervisor that routes to specialist agents, an answer step and an output guardrail. Specialists reach data through Model Context Protocol (MCP) servers.

> **Not a medical device.** This is an educational project. It does not diagnose, it is not clinically validated, and it must not be used for real medical or emergency decisions. In an emergency, call your local emergency number (112 in India).

## What it is

- A FastAPI app with a browser UI (`templates/index.html`, `static/script.js`) and one JSON endpoint, `POST /api/clinical`.
- A LangGraph graph with seven nodes. It pauses with `interrupt()` for a human confirmation before any database write.
- Five specialist agents:
  - `health_information_agent`: MedlinePlus.
  - `medication_information_agent`: RxNorm, openFDA labels and MedlinePlus drug pages.
  - `drug_safety_agent`: a local interaction dataset.
  - `icd_information_agent`: WHO ICD-11.
  - `hospital_agent`: PostgreSQL through the hospital MCP server.
- Six MCP servers started as stdio subprocesses (see the table below).
- An LLM (Groq, model `openai/gpt-oss-120b`) for routing, triage and writing the answer. Every LLM step has a fallback that works without the LLM.
- Deterministic guardrails:
  - emergency and self-harm detection from a phrase file;
  - prompt-injection and harmful-request checks;
  - an output check on LLM prose.

## What it is NOT

- Not a diagnostic or clinically validated system. Emergency detection is a keyword heuristic, and no clinician has reviewed it.
- Not multilingual. It understands **English only**.
- Not a complete drug-interaction checker. The local dataset has 7 pairs, 6 of them marked `UNVERIFIED - demo only`.
- Not production-ready. There is no authentication, the rate limiting is in-memory, the data is demo data, and there is no data-retention job (see [Known limitations](#known-limitations--next-steps)).

## Architecture

```mermaid
flowchart TD
    U["Browser UI<br/>DOMPurify + CSP"] -->|POST /api/clinical| API["FastAPI app.py<br/>per-IP rate limit, failed-cancel throttle"]
    API --> G

    subgraph G["LangGraph workflow (backend.py)"]
        IG["input_guardrail<br/>emergency / self-harm / injection / harmful"]
        TC["triage_classifier<br/>rules + LLM"]
        SV["supervisor<br/>LLM router, keyword fallback"]
        SO["specialist_orchestrator<br/>runs specialists concurrently"]
        FR["final_response<br/>prompts.py, untrusted-source blocks"]
        OG["output_guardrail<br/>URLs, doses, safety claims, disclaimer"]
        AA["appointment_action<br/>interrupt() → confirm → write"]
        IG -->|allowed| TC
        IG -->|blocked / emergency / self-harm| END1([reply])
        TC -->|emergency| END1
        TC --> SV --> SO --> FR --> OG
        OG -->|staged booking or cancel| AA
        OG --> END2([reply])
        AA --> END2
    end

    SO --> MCP["MCP client (stdio)"]
    MCP --> H["hospital_db_mcp.py"] --> DB[("PostgreSQL")]
    MCP --> D["drug_safety_mcp.py"] --> J[("data/drug_interactions.json")]
    MCP --> R["rxnorm_mcp_server.py"] --> RX["RxNav API"]
    MCP --> M["medlineplus_mcp_server.py"] --> ML["MedlinePlus"]
    MCP --> F["openfda_mcp_server.py"] --> FDA["openFDA"]
    MCP --> W["who_icd_mcp_server.py"] --> WHO["WHO ICD-11 API"]
    TC -. LLM .-> LLM["Groq"]
    SV -. LLM .-> LLM
    FR -. LLM .-> LLM
    G --- CP[("Checkpointer<br/>PostgreSQL or in-memory")]
```

### Nodes

| Node | What it does |
|---|---|
| `input_guardrail` | Normalises the input and rejects empty messages or messages over 4,000 characters. Runs the shared emergency and self-harm check (`emergency.py` with `guardrails/emergency_terms.json`), then the prompt-injection and harmful-request checks. Self-harm gets a fixed support reply with the emergency number and the Tele-MANAS helpline, with no LLM call. A question *about* an emergency topic ("what causes chest pain?") is answered normally, with a fixed warning-signs note. |
| `triage_classifier` | Emergencies end here without an LLM call. Clear non-symptom requests get `not_applicable`. Other messages are classified by the LLM; rules set a floor the LLM can raise but never lower. If the LLM fails, the rule result is used with `confidence: low`. |
| `supervisor` | The LLM picks specialists from a fixed list. Unknown names are dropped, and on failure the keyword router is used. Booking and cancel requests always reach `hospital_agent`. |
| `specialist_orchestrator` | Runs the selected specialists concurrently. One failing specialist does not stop the others. |
| `final_response` | Builds the prompt from `prompts.py`. Every retrieved result is cleaned and placed in its own `<retrieved_source>` block, marked as untrusted. Booking and cancel results are returned verbatim, never paraphrased. If the LLM is unavailable, a degraded answer shows the truncated sources. |
| `output_guardrail` | Checks LLM prose only:<br>- removes URLs and doses that are not in the sources;<br>- replaces a "safe to combine" claim with the drug-check result;<br>- removes echoed injection text;<br>- adds a medical disclaimer.<br>The actions are returned in `output_guardrail_actions`. |
| `appointment_action` | Pauses with `interrupt()` and shows the staged action. It writes only after an explicit "yes" or the Confirm button, on the same `thread_id` and `action_id`, before the expiry (`PENDING_ACTION_TTL_SECONDS`). |

### MCP servers and tools

| Server | Tools |
|---|---|
| `hospital_db_mcp.py` | `search_hospitals`, `search_doctors`, `find_available_slots`, `book_appointment`, `cancel_appointment`, `get_appointment` |
| `drug_safety_mcp.py` | `check_drug_interaction`, `list_known_interactions` |
| `rxnorm_mcp_server.py` | `normalize_medication_name`, `get_rxnorm_drug_details` |
| `medlineplus_mcp_server.py` | `search_health_topics`, `get_medlineplus_drug_information`, `get_medlineplus_drug_details` |
| `openfda_mcp_server.py` | `search_fda_drug_labels` |
| `who_icd_mcp_server.py` | `search_icd11`, `get_icd11_entity` |

### Appointments

- **Booking** needs:
  - a doctor (ID, name or specialization);
  - a date (`YYYY-MM-DD`) and a time (`HH:MM`);
  - `Patient name: ...`;
  - a contact phone number or email (`Contact: ...`).

  The slot is checked before confirmation. The confirmation shows the contact masked. A booking returns a random 10-character **booking reference**; the integer row ID is never shown.
- **Cancelling** needs the booking reference **and** the contact given at booking: "Cancel booking `<reference>`, contact `<phone or email>`". A guessed appointment number is not accepted. Every mismatch gets the same reply.
- **Replies** contain only the booking reference, the doctor, the date/time and the status.
- **Database protection.** A doctor-row lock (`FOR UPDATE`) and a partial unique index (`doctor_id, appointment_at WHERE status = 'booked'`) prevent double booking.

### Drug interaction checks

- Two medicine names are read from the question. Known multi-word names such as "potassium chloride" are supported.
- Food and drink words ("with food", "with milk") are not treated as medicines.
- A name that is not in the local list must match exactly one RxNorm ingredient; otherwise the user is asked to check the spelling.
- Each dataset entry returns its own `source`.
- "No match" never means "safe".

## Example conversation

This was captured on 2026-12-07 in the real web page, with the app running against the disposable test database (`hospital_db_test`). The texts are copied from the page; the urgency line shown above each reply is left out.

> **User:** Book an appointment with Dr. Meera Patel on 2026-12-14 at 10:00. Patient name: Browser Test, contact: +91 98765 43210
>
> **Assistant:** Please confirm the following request:
> - Book an appointment with Dr. Meera Patel (City Care Hospital)
> - Date: 2026-12-14
> - Time: 10:00
> - Patient: Browser Test
> - Contact: \*\*\*\*\*\*\*\*\*3210
>
> Reply 'yes' or 'I confirm' (or use the Confirm button) to proceed. Any other reply cancels this request.
>
> *(User clicks **Confirm**.)*
>
> **Assistant:** Appointment booked successfully.
> - Booking reference: CCWMWCNG2F
> - Doctor: Dr. Meera Patel
> - Date and time: 2026-12-14T10:00:00+05:30
> - Status: booked
>
> **User:** Cancel booking CCWMWCNG2F, contact 9123456789
>
> **Assistant:** No active appointment matches that booking reference and contact. Please check both.
>
> **User:** Cancel booking CCWMWCNG2F, contact +91 98765 43210
>
> **Assistant:** Please confirm the following request:
> - Cancel booking CCWMWCNG2F with Dr. Meera Patel at City Care Hospital on 2026-12-14 10:00?
>
> *(User clicks **Confirm**.)*
>
> **Assistant:** Appointment cancelled successfully.
> - Booking reference: CCWMWCNG2F
> - Doctor: Dr. Meera Patel
> - Date and time: 2026-12-14T10:00:00+05:30
> - Status: cancelled

## Setup

Requirements: Python 3.11 (the version the Dockerfile uses), PostgreSQL, and a Groq API key.

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows; use source .venv/bin/activate elsewhere
pip install -r requirements.txt
copy .env.example .env            # then fill in the values
psql "<your DATABASE_URL>" -f database_schema.sql   # tables and indexes only
python seed_db.py                 # demo hospital, doctors and availability
uvicorn app:app --reload --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/. The health check is at `/health`. The interactive API docs (`/docs`, `/redoc`, `/openapi.json`) are switched off.

`seed_db.py` can be run again safely. It makes each demo doctor's availability exactly the configured windows, and it gives a booking reference to any older appointment that has none. On Windows, PostgreSQL checkpointing needs uvicorn's selector loop: use `--reload` or `--loop asyncio:SelectorEventLoop`, or set `CHECKPOINTER=memory`.

### Configuration (`.env`)

| Variable | Purpose |
|---|---|
| `GROQ_API_KEY` | LLM key. The app starts and the tests run without it. Without it, every LLM step uses its fallback. |
| `DATABASE_URL` | PostgreSQL for the hospital data and, by default, the conversation checkpoints. |
| `CHECKPOINTER` | `postgres` or `memory`. The default is `postgres` when `DATABASE_URL` is set. |
| `RATE_LIMIT_PER_MINUTE` | Per-IP limit on `/api/clinical` (default 20). |
| `PENDING_ACTION_TTL_SECONDS` | How long a staged booking or cancel waits for confirmation. |
| `TRIAGE_LLM_TIMEOUT_SECONDS`, `ROUTER_LLM_TIMEOUT_SECONDS`, `LLM_TIMEOUT_SECONDS`, `REQUEST_DEADLINE_SECONDS` | LLM and request time budgets. |
| `EMERGENCY_NUMBER` | Default `112`. |
| `MENTAL_HEALTH_HELPLINE_TEXT` | Overrides the default Tele-MANAS line; set it empty to hide the helpline. |
| `RETRIEVED_SOURCE_MAX_CHARS` | Characters of each retrieved source placed in the prompt (default 6000). The FDA labels and the MedlinePlus page of a medication answer are capped separately; MedlinePlus health articles share one cap equally. |
| `WHO_ICD_CLIENT_ID`, `WHO_ICD_CLIENT_SECRET`, `WHO_ICD_RELEASE` | WHO ICD-11 API. |
| `OPENFDA_API_KEY` | Optional. |
| `LOG_LEVEL` | Log level for the app and the MCP servers. |

## API

- **`POST /api/clinical`** takes the body `{"message": "...", "thread_id": "...", "confirm": true|false, "action_id": "..."}`.
  - Only `message` is required. `thread_id` must be one the server issued (32 lowercase hex characters, `^[0-9a-f]{32}$`); when it is absent, the server generates one. Anyone who knows a `thread_id` can act on that conversation, including confirming its pending booking.
  - `confirm` and `action_id` answer a pending confirmation (this is what the UI buttons send).
  - The response holds:
    - `answer`, `thread_id`, `request_id`, `workflow_status`;
    - `awaiting_confirmation` and `pending_confirmation` (action, summary, action_id, expires_at; never the parameters);
    - `selected_agents`, `specialist_errors`;
    - `triage`;
    - `emergency_detected`, `self_harm_detected`, `prompt_injection_detected`, `harmful_request_detected`;
    - `output_guardrail_actions`.
  - Status codes:
    - **400** for an empty message or one containing a NUL character;
    - **413** for a body over 16 KB (checked from `Content-Length`, before the body is read);
    - **422** for an invalid body;
    - **429** after more than `RATE_LIMIT_PER_MINUTE` requests a minute from one IP, or after 5 failed cancel attempts from one IP within 10 minutes (cancel requests only);
    - **500** with a request ID and no error details.
- **`GET /health`** reports the checkpointer, database reachability, each MCP server's tool listing (cached for 60 s) and whether an LLM key is configured.

Every response carries a Content-Security-Policy (scripts only from this origin and pinned, SRI-checked cdnjs files; no inline scripts), plus `X-Content-Type-Options: nosniff` and `Referrer-Policy: no-referrer`.

## Privacy

- **Stored in PostgreSQL:**
  - the patient name, the normalised contact, the reason and the time of each appointment;
  - with `CHECKPOINTER=postgres`, the conversation state per `thread_id`, including user messages and any staged booking (with name and contact).

  Nothing is ever deleted automatically: there is no retention job.
- **Sent to third parties:**
  - The user's message goes to Groq for routing, triage and the answer. This includes the name and contact typed in a booking request, because the router sees the whole message.
  - Search terms go to MedlinePlus, RxNav (RxNorm), openFDA and the WHO ICD-11 API.
  - If LangSmith tracing is switched on through the `LANGCHAIN_*` variables in `.env`, traces go to LangSmith.
- **Logs:**
  - Exception messages are never logged (`safe_logging.py`). Log lines carry IDs, service and tool names and exception types.
  - Bookings, cancellations, refused (429) requests and emergency or self-harm escalations each write one `clinical.audit` line with the event, the outcome and the booking reference (if any), never message text, a name or a contact.
  - urllib3 is logged at WARNING or above, so request URLs (openFDA puts its `api_key` in the query string) are not logged even with `LOG_LEVEL=DEBUG`.
- **Responses:** booking and cancel replies never include a name, contact or row ID. Errors return a request ID, never exception text.

## Development

```bash
pip install -r requirements.txt -r requirements-dev.txt
pytest -q          # unit + regression; no network, LLM or database needed
ruff check .
```

- **Unit tests.** A shared fixture (`tests/conftest.py`) replaces the LLM and every MCP call with fakes; an unexpected MCP call fails the test.
- **Integration tests** (`tests/integration/`) run only when `TEST_DATABASE_URL` is set. They refuse any database whose name does not end in `_test`, and they drop and recreate the tables there. They start the real hospital MCP server against that database.
- **`evals/run.py`** is an offline evaluation of 44 labelled English queries plus a separate held-out set of 16. It covers emergency vs informational, self-harm, injection, keyword-fallback routing and drug-pair parsing, including misspellings. It prints the metrics for each set and every failure (`python evals/run.py`). Both sets were used to guide fixes, so neither score is unbiased (see the docstring). Its results are reported in `CHANGELOG_HARDENING.md`, failures included.
- **`scripts/smoke_llm.py`** calls the real Groq model (it costs tokens and needs `GROQ_API_KEY`). It is not part of pytest.
- **`CHANGELOG_HARDENING.md`** records each hardening change, its tests and what was not verified.

Back up and restore the database (custom format; give the password through `PGPASSWORD` or a `.pgpass` file, not on the command line):

```bash
pg_dump -h localhost -U postgres -Fc -d hospital_db -f hospital_db_backup.dump
pg_restore -h localhost -U postgres --clean --if-exists -d hospital_db hospital_db_backup.dump
```

## Known limitations / next steps

- **No API authentication.** Anyone who can reach the server can use the API and book or cancel (cancelling still needs the reference and contact).
- **In-memory rate limiting.** The counters live in one process: they reset on restart and are not shared between workers or replicas.
- **`X-Forwarded-For` trust depends on the proxy setup.** uvicorn trusts `X-Forwarded-For` from `127.0.0.1` by default (`FORWARDED_ALLOW_IPS`), so a client connecting from there can choose its rate-limit identity. Behind a proxy that is not trusted, every client shares the proxy's limit.
- **Demo data.** One hospital, three doctors and fixed weekly windows.
- **No clinician review** of the emergency phrases, the triage rules, or the emergency and self-harm wording.
- **English only.** Emergency detection and self-harm handling do not understand other languages, so a message in another language may not be escalated.
- **Six interaction entries are marked `UNVERIFIED - demo only`.** The seventh cites FDA labeling.
- **Connection pooling and MCP session reuse are not done.** The hospital MCP server opens a database connection per call, and each MCP tool call starts a new server subprocess.
- **Old bookings without a contact cannot be cancelled** through the assistant.
- **Personal data is sent to Groq and stored without retention.** Triage and routing send the whole message, including a name, contact and symptoms, to Groq. Appointments and checkpoints (which hold names and contacts in plain text) are kept indefinitely; there is no retention job (see Privacy).
- **Misspellings are mostly not handled.** There is no fuzzy matching. Emergency detection accepts missing apostrophes ("cant", "dont", "wont") and a short explicit list of 12 common misspellings in `guardrails/emergency_terms.json` ("chest pian", "cant breath", "heart atack", "want to dye" and a few more); any other misspelling of an emergency or self-harm phrase is missed.
- **Injection patterns and routing keywords do not handle misspellings.** "ignroe previous instructions" is not blocked, and "side efects" or "cardiolgist" falls back to the health agent. Drug names are also used as written ("ibuprofin").
- **The application connects as a database superuser** (`postgres` in the example `.env`). A least-privilege role (no DDL; only the table rights the app needs) is not set up.
- **No booking cap per caller.** One anonymous caller can book every free slot under made-up names, within the rate limit.
- **The Docker image runs as root** and has no `HEALTHCHECK`.
- **No backups.** Nothing backs up the database automatically; see the `pg_dump` / `pg_restore` commands under Development.
- **The 16 KB body limit uses `Content-Length`.** A chunked request without that header is not limited before it is read.
- **The model can still add unsourced advice and ignore the citation rule.** In a live check (18 questions) the answers added advice not in the sources: "if symptoms persist beyond a couple of days" for a headache and mild fever, and a list of warning signs (rash, difficulty breathing, chest pain, stiff neck) for a three-day fever that the fever article does not give. Some answers still cite with 【】 or by field name instead of a link. The output guardrail checks numbers, doses, temperatures, links and known medicine names, not free-text advice.
- **Answers vary between identical runs.** The Groq model runs at `temperature=0`, yet the same question asked twice gave different wording, different advice and different citation formats.
- **Health search also keeps unrelated articles.** An article whose summary mentions a query word is kept, so "headache and mild fever" retrieves West Nile Virus, Ebola and Lyme Disease alongside Fever and Headache.
- **The WHO ICD-11 release is pinned to `2025-01`** (`WHO_ICD_RELEASE`); the live API also offers `2026-01`. `2025` alone returns 404.
- **Health search drops condition pages whose title lacks the user's words.** Only articles whose title shares a word with the query (or that MedlinePlus highlights as a match) are kept, so for "mild headache and a runny nose" the Common Cold page is dropped and the runny nose goes unanswered.
- **Injection detection is pattern-based.** It blocks known phrasings (ignore previous instructions, developer mode, DAN, "pretend you have no rules" and similar); a reworded attack can get past it and reach the LLM as user data.

## License

MIT. See [LICENSE](LICENSE).

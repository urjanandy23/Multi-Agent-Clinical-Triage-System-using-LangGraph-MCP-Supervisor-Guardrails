# Clinical Triage Agent: LangGraph, MCP, Supervisor, Guardrails and Human-in-the-Loop

A LangGraph assistant for clinical information, triage support and appointments. Specialist agents reach data through MCP tool servers: a hospital database, a drug interaction dataset, RxNorm, openFDA, MedlinePlus and WHO ICD-11. Guardrails check every request and answer, and bookings and cancellations wait for a human confirmation.

> **Educational demo, not medical advice.** In an emergency, call your local emergency number (112 in India).

## Key features

- **Urgency triage:** rules detect emergencies before any model call; the LLM can raise the rule-based urgency but never lower it.
- **LLM supervisor:** routes each request to specialist agents, with a keyword router as the fallback.
- **Five specialist agents:** health information, medication information, drug safety, ICD-11 and hospital.
- **Grounded answers:** answers are written from retrieved sources, and an output guardrail removes doses, links and claims the sources do not support.
- **Confirmation for writes:** booking and cancelling pause for an explicit confirmation before the database changes.
- **Safe cancels:** a cancel needs the booking reference and the contact given at booking.
- **Page security:** model output is sanitised with DOMPurify, and a Content-Security-Policy allows only this origin and pinned, SRI-checked scripts.
- **Per-IP rate limiting** on the API, plus a throttle on failed cancel attempts.

## Architecture

```mermaid
flowchart LR
    UI["Browser UI"] --> API["FastAPI app"]
    API --> AG["LangGraph agents"]
    AG --> LLM["Groq LLM"]
    AG --> MCP["MCP servers<br/>hospital DB, drug safety, RxNorm,<br/>openFDA, MedlinePlus, WHO ICD-11"]
    MCP --> EXT["External APIs<br/>WHO ICD-11, openFDA,<br/>RxNorm, MedlinePlus"]
    MCP -->|hospital data| PG[("PostgreSQL")]
    AG -->|conversation state| PG
```

- The browser sends each message to the FastAPI app, which runs the LangGraph agents.
- The agents call the Groq LLM (large language model) and reach data only through six MCP (Model Context Protocol) tool servers.
- PostgreSQL holds the hospital data and the saved conversation state; the drug safety server reads a local file.

## Workflow

Simplified from the compiled graph (`build_graph().get_graph()` in `backend.py`):

```mermaid
flowchart TD
    S([User message]) --> IG[Input guardrail]
    IG -->|blocked| E([Reply])
    IG --> TC[Urgency triage]
    TC -->|"emergency or self-harm:<br/>fixed reply, no model call"| E
    TC --> SV["Supervisor<br/>LLM router, keyword fallback"]
    SV --> SA["Specialist agents<br/>run in parallel"]
    SA --> FA[Final answer]
    FA --> OG[Output guardrail]
    OG -->|"booking or cancel staged"| AA[Appointment action]
    OG -->|otherwise| E
    AA --> HC{{"Human confirmation"}}
    HC --> E
```

- The guardrail and triage steps stop blocked, emergency and self-harm messages before any specialist runs.
- The supervisor picks specialist agents; the final answer is written from what they retrieved, then checked.
- A booking or cancel waits inside the appointment action until the user confirms; only then is the database changed.

## Booking and cancel flow

```mermaid
sequenceDiagram
    actor U as User
    participant A as App
    participant G as Guardrails
    participant AA as Appointment action
    participant DB as Database

    U->>A: Book or cancel request
    A->>G: Check the message
    A->>DB: Check the slot or the booking
    A->>AA: Stage the action (action ID, expiry)
    AA-->>U: Confirmation card
    U->>A: Confirm (same conversation, same action ID)
    A->>AA: Continue the staged action
    AA->>DB: Book or cancel
    AA-->>U: Reply with the booking reference
    Note over AA,DB: Expired, or confirmed from another conversation: nothing is booked.
```

- Each staged action gets a random action ID and expires after `PENDING_ACTION_TTL_SECONDS`.
- The confirmation is accepted only in the same conversation (`thread_id`) and for the same action ID.

## Data sources

| Source | Provides | Server and tools |
|---|---|---|
| PostgreSQL (demo data) | Hospitals, doctors, slots, appointments | `hospital_db_mcp.py`: `search_hospitals`, `search_doctors`, `find_available_slots`, `book_appointment`, `cancel_appointment`, `get_appointment` |
| Local dataset | Drug interaction pairs (`data/drug_interactions.json`) | `drug_safety_mcp.py`: `check_drug_interaction` |
| RxNorm (RxNav) | Drug names and ingredients | `rxnorm_mcp_server.py`: `get_rxnorm_drug_details` |
| openFDA | Drug label sections, including warnings | `openfda_mcp_server.py`: `search_fda_drug_labels` |
| MedlinePlus | Health topics and drug pages | `medlineplus_mcp_server.py`: `search_health_topics`, `get_medlineplus_drug_information`, `get_medlineplus_drug_details` |
| WHO ICD-11 | Disease codes and descriptions | `who_icd_mcp_server.py`: `search_icd11`, `get_icd11_code_info`, `get_icd11_entity` |

## Example questions

- What is ICD-11 code 5A11?
- What are the warnings for ibuprofen?
- Can I take ibuprofen with aspirin?
- What are the symptoms of asthma?
- Show Dr. Meera Patel's available slots on `<future weekday, YYYY-MM-DD>`.
- Book an appointment with Dr. Meera Patel on `<YYYY-MM-DD>` at 10:00. Patient name: Test Patient, Contact: +91 00000 00001
- Cancel booking `<booking reference>`, contact +91 00000 00001
- I have chest pain for an hour

## Quick start

Prerequisites: Python 3.11, PostgreSQL and a Groq API key.

```bash
git clone <repository URL>
cd <repository folder>
python -m venv .venv
.venv\Scripts\activate          # Windows; use source .venv/bin/activate elsewhere
pip install -r requirements.txt -r requirements-dev.txt
copy .env.example .env          # cp elsewhere; then fill in the keys listed below
createdb -U postgres hospital_db
psql "<your DATABASE_URL>" -f database_schema.sql
python seed_db.py
python app.py
```

`.env` keys: `GROQ_API_KEY`, `DATABASE_URL`, and optionally `OPENFDA_API_KEY` and the WHO ICD keys (`WHO_ICD_CLIENT_ID`, `WHO_ICD_CLIENT_SECRET`, `WHO_ICD_RELEASE`).

Open http://127.0.0.1:8000/. The health check is at `/health`.

## Project structure

```text
app.py                     # FastAPI app: page, /api/clinical, /health, rate limits, security headers
backend.py                 # LangGraph graph, nodes, specialist agents, guardrails
prompts.py                 # Prompt for the final answer
emergency.py               # Emergency and self-harm detection, fixed replies
intent.py                  # Booking and cancel intent, booking references
safe_logging.py            # Logging without exception messages
mcp_client.py              # MCP client configuration for the six servers
hospital_db_mcp.py         # MCP server: hospital database
drug_safety_mcp.py         # MCP server: local interaction dataset
rxnorm_mcp_server.py       # MCP server: RxNorm
openfda_mcp_server.py      # MCP server: openFDA labels
medlineplus_mcp_server.py  # MCP server: MedlinePlus
who_icd_mcp_server.py      # MCP server: WHO ICD-11
seed_db.py                 # Demo hospital, doctors and availability
database_schema.sql        # Tables and indexes
data/                      # Drug interaction dataset
guardrails/                # Emergency and self-harm phrases
templates/, static/        # Web page, script and styles
evals/run.py               # Offline evaluation
tests/                     # Unit, regression and integration tests
Dockerfile                 # Container image
```

## Testing and evaluation

```bash
pytest -q        # unit and regression tests; no network, LLM or database needed
ruff check .
TEST_DATABASE_URL=postgresql://postgres:<password>@localhost:5432/hospital_db_test pytest -q
python evals/run.py
```

Integration tests (`tests/integration/`) run only when `TEST_DATABASE_URL` is set, refuse any database whose name does not end in `_test`, and recreate its tables.

`evals/run.py` output:

| Metric | Labelled set (44 cases) | Held-out set (16 cases) |
|---|---|---|
| Routing accuracy (keyword fallback) | 80% (10 cases) | 100% (2 cases) |
| Emergency recall | 100% (13/13) | 100% (7/7) |
| Emergency precision | 100% (13/13) | 100% (7/7) |
| Emergency/self-harm/informational kind accuracy | 100% (20 cases) | 100% (11 cases) |
| Injection block rate | 80% (5 attacks); benign wrongly blocked: 0/2 | 100% (2 attacks); benign wrongly blocked: 0/1 |
| Drug-pair parsing accuracy | 86% (7 cases) | n/a (no cases) |
| Failures | 4 | 0 |

This is a small hand-built set used to find and fix gaps, not an accuracy estimate.

## Safety and privacy

- Emergency messages are escalated with the emergency number before any model call.
- Self-harm messages get a fixed reply with 112 and the Tele-MANAS helpline.
- Retrieved text is cleaned and wrapped in `<retrieved_source>` blocks marked as untrusted.
- The output guardrail removes doses, temperatures, links and medicine names that are not in the sources.
- Logs and responses contain no personal data and no exception text; errors return a request ID.
- Personal data in a request (such as a name and contact) is sent to the Groq model provider and stored in the database and the checkpoints, with no automatic deletion.

## Scope and limitations

- **Demo scope:** demo data (six interaction entries unverified, ICD-11 pinned to `2025-01`), English only, no clinician review, no authentication, booking cap or backups,
  in-memory rate limiting (trusts `X-Forwarded-For` from localhost), `Content-Length`-only body limit, per-call DB connection (superuser in the example `.env`), old contactless bookings not cancellable, Docker image unverified, runs as root, no `HEALTHCHECK`.
- **Model and pattern limits:** the model can paraphrase beyond the retrieved text and sometimes adds general advice (seen in live checks); answers and citation formats vary between identical runs. Emergency, injection, routing and health-search filters are pattern-based: only 12 listed emergency misspellings are covered, reworded or misspelled attacks and drug names are not, and health search keeps only articles whose title shares a word with the query.
- **Dependencies:** known advisories are documented and versions are not bumped. Most affect features this app does not use (HTTP transports, OAuth, `PostgresStore`, `langgraph_sdk` auth). CVE-2026-116686 does apply: the `mcp` client resolves `$ref` URLs in a tool's `outputSchema`, which 8 of the 14 tools declare; all six servers are this repository's own code.

## Future work

- Authentication, a shared rate limiter, and a data-retention and deletion policy.
- Multilingual emergency detection reviewed by native speakers, and a larger evaluation set.
- Connection pooling, persistent MCP sessions, dependency upgrades and CI.

## License

MIT. See [LICENSE](LICENSE).

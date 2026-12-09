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
    UI["Browser UI<br/>templates/index.html, static/script.js"] -->|POST /api/clinical| API["FastAPI<br/>app.py"]
    API --> G["LangGraph graph<br/>backend.py, prompts.py"]
    G -->|LLM calls| GROQ["Groq<br/>openai/gpt-oss-120b"]
    G -->|stdio, mcp_client.py| MCP

    subgraph MCP["MCP servers"]
        H["hospital_db_mcp.py"]
        D["drug_safety_mcp.py"]
        R["rxnorm_mcp_server.py"]
        F["openfda_mcp_server.py"]
        M["medlineplus_mcp_server.py"]
        W["who_icd_mcp_server.py"]
    end

    H --> PG[("PostgreSQL<br/>hospital data, checkpoints")]
    G -->|checkpoints| PG
    D --> J[("data/drug_interactions.json")]
    R --> RX["RxNav API"]
    F --> FDA["openFDA API"]
    M --> ML["MedlinePlus APIs"]
    W --> WHO["WHO ICD-11 API"]
```

Checkpoints go to PostgreSQL by default (`CHECKPOINTER=postgres`), or stay in memory with `CHECKPOINTER=memory`.

## Workflow

Generated from the compiled graph with `graph.get_graph().draw_mermaid()`:

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	input_guardrail(input_guardrail)
	triage_classifier(triage_classifier)
	supervisor(supervisor)
	specialist_orchestrator(specialist_orchestrator)
	final_response(final_response)
	output_guardrail(output_guardrail)
	appointment_action(appointment_action)
	__end__([<p>__end__</p>]):::last
	__start__ --> input_guardrail;
	final_response --> output_guardrail;
	input_guardrail -. &nbsp;end&nbsp; .-> __end__;
	input_guardrail -. &nbsp;triage&nbsp; .-> triage_classifier;
	output_guardrail -. &nbsp;end&nbsp; .-> __end__;
	output_guardrail -.-> appointment_action;
	specialist_orchestrator --> final_response;
	supervisor --> specialist_orchestrator;
	triage_classifier -. &nbsp;end&nbsp; .-> __end__;
	triage_classifier -.-> supervisor;
	appointment_action --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```

- `input_guardrail` checks length, emergencies, self-harm, prompt injection and harmful requests. Blocked, emergency and self-harm messages end here with a fixed reply.
- `triage_classifier` assigns an urgency level. An emergency ends here without an LLM call.
- `supervisor` picks the specialist agents, and `specialist_orchestrator` runs them concurrently.
- `final_response` writes the answer from the retrieved sources, and `output_guardrail` checks it.
- `appointment_action` runs only when a booking or cancel is staged. It pauses with `interrupt()` until the user confirms.

## Booking and cancel flow

```mermaid
sequenceDiagram
    actor U as User
    participant A as app.py
    participant G as LangGraph graph
    participant H as hospital_db_mcp.py
    participant DB as PostgreSQL

    U->>A: Book / cancel message
    A->>G: New turn on thread_id
    G->>G: input_guardrail checks the message
    G->>H: Look up doctor and slot, or the booking
    H->>DB: Read
    G->>G: Stage action with action_id and expiry
    G-->>U: interrupt(): confirmation card with the summary
    U->>A: Confirm (same thread_id, action_id)
    A->>G: Resume the interrupt
    G->>H: book_appointment / cancel_appointment
    H->>DB: Write
    G-->>U: Reply with booking reference, doctor, time, status
    Note over G: After PENDING_ACTION_TTL_SECONDS the action expires and nothing is written.
    Note over A: A confirmation on another thread_id finds no pending action, so nothing is written.
```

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

Prerequisites: Python 3.11, PostgreSQL, a Groq API key, and WHO ICD-11 API credentials.

```bash
git clone <repository URL>
cd <repository folder>
python -m venv .venv
.venv\Scripts\activate          # Windows; use source .venv/bin/activate elsewhere
pip install -r requirements.txt -r requirements-dev.txt
copy .env.example .env          # cp elsewhere; then fill in GROQ_API_KEY, DATABASE_URL and the WHO_ICD_* values
createdb -U postgres hospital_db
psql "<your DATABASE_URL>" -f database_schema.sql
python seed_db.py
python app.py
```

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
| Drug-pair parsing accuracy | 86% (7 cases) | 0% (0 cases) |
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

- **Demo scope:** demo data (one hospital, three doctors), six of seven interaction entries marked unverified, English only, no clinician review, no user accounts, authentication or per-caller booking cap, in-memory per-process rate limiting (`X-Forwarded-For` trusted from `127.0.0.1`), the 16 KB body limit read from `Content-Length` only, one database connection per tool call (the example `.env` connects as the `postgres` superuser), no backups, old bookings without a contact cannot be cancelled, the ICD-11 release pinned to `2025-01`, and a Docker image that is not verified and runs as root without a `HEALTHCHECK`.
- **Model and pattern limits:** the model can paraphrase beyond the retrieved text and sometimes adds general advice (seen in live checks); answers and citation formats vary between identical runs. Emergency, injection, routing and health-search filters are pattern-based: only 12 listed emergency misspellings are covered, reworded or misspelled attacks and drug names are not, and health search keeps only articles whose title shares a word with the query.
- **Dependencies:** known advisories are documented and versions are not bumped. Most affect features this app does not use (HTTP transports, OAuth, `PostgresStore`, `langgraph_sdk` auth). CVE-2026-116686 does apply: the `mcp` client resolves `$ref` URLs in a tool's `outputSchema`, which 8 of the 14 tools declare; all six servers are this repository's own code.

## Future work

- Authentication, a shared rate limiter, and a data-retention and deletion policy.
- Multilingual emergency detection reviewed by native speakers, and a larger evaluation set.
- Connection pooling, persistent MCP sessions, dependency upgrades and CI.

## License

MIT. See [LICENSE](LICENSE).

# Multi-Agent Clinical Triage System Using LangGraph, MCP, Supervisor, and Guardrails

## 1. Project Overview

The **Clinical Triage System** is an AI-powered clinical information and triage assistant developed using **LangGraph, Model Context Protocol (MCP), FastAPI, and PostgreSQL**.

The system handles different types of healthcare-related queries through a coordinated agent workflow. A supervisor identifies the user's intent and routes requests to the appropriate specialist agent.

The application provides the following functionality:

- General health information retrieval.
- Medication information and drug safety checks.
- Drug interaction checking using a demonstration dataset.
- Hospital and doctor searches.
- Appointment slot availability checking.
- Appointment booking and cancellation.
- Emergency-related input detection.
- Prompt-injection and harmful-request detection.

The project demonstrates how multiple specialized capabilities can be coordinated within a LangGraph workflow and connected to databases and external services through MCP.

It also provides a web interface built using FastAPI, HTML, CSS, and JavaScript, allowing users to interact with the system through a browser.

**Important:** This is an educational and demonstration project. It is not a replacement for professional medical advice, clinical diagnosis, emergency services, or treatment decisions.

---

## 2. Project Objectives

The primary objective of this project is to demonstrate how an agent-based architecture can be applied to healthcare information and basic clinical support workflows.

The main objectives are:

1. Develop a supervisor-based workflow using LangGraph to coordinate different healthcare-related tasks.
2. Use specialized agents to handle health information, medication safety, and hospital-related requests.
3. Integrate multiple MCP servers to connect the application with external healthcare information services and database operations.
4. Use PostgreSQL to store and retrieve hospital, doctor, department, appointment, and availability information.
5. Implement input guardrails to identify emergency-related requests and block potentially harmful or malicious inputs.
6. Build a web-based interface that allows users to interact with the clinical assistant.
7. Demonstrate appointment scheduling operations, including checking availability, booking, and cancellation.

---

## 3. Key Features

### 3.1 LangGraph-Based Agent Orchestration

The application uses LangGraph to coordinate the clinical workflow.

A supervisor evaluates the user's request and determines which specialist agent should handle it.

Depending on the request, the system can route the query to:

- Hospital Agent
- Health Information Agent
- Drug Safety Agent

The selected specialist processes the request and returns relevant information to the final response component.

This approach separates the responsibilities of different healthcare-related tasks while keeping the overall workflow coordinated.

### 3.2 Input Guardrails

The system includes input validation and guardrail checks before processing user requests.

The guardrails are designed to identify:

- Emergency-related symptoms and situations.
- Prompt-injection attempts.
- Harmful requests involving medication misuse or poisoning.
- Invalid or excessively long inputs.

For emergency-related inputs, the application displays an emergency warning and advises users to seek immediate medical attention.

Requests identified as harmful or attempting to override application instructions are blocked.

These guardrails provide basic application-level safeguards and are not a substitute for a clinically validated safety system.

### 3.3 Health Information Retrieval

The Health Information Agent retrieves patient-focused health information using the MedlinePlus MCP server.

It can respond to questions about:

- Common symptoms of diseases.
- General health conditions.
- Disease-related information.
- Health education and precautions.

Example queries:

- What are the common symptoms of diabetes?
- What are the symptoms of pneumonia?
- What is hypertension?
- What are the common symptoms of anemia?

### 3.4 Drug Safety and Medication Information

The Drug Safety Agent handles medication-related questions using the configured drug safety tools and external information sources.

The project integrates:

- **RxNorm:** Medication terminology and drug-related information.
- **OpenFDA:** Medication labeling and safety information.
- **Local JSON dataset:** Demonstration drug-interaction checks.

The system supports medication information queries and basic two-drug interaction checks when the required information is available.

Example queries:

- What are the side effects of paracetamol?
- What are the precautions associated with metformin?
- Can aspirin and warfarin interact?
- What are the common uses of amoxicillin?

**Dataset limitation:** The local drug-interaction dataset is limited demonstration data. It is not a comprehensive or clinically validated drug-interaction database. Users must consult a qualified healthcare professional or pharmacist for medication decisions.

### 3.5 Hospital Search

The Hospital Agent connects to the hospital database through the Hospital Database MCP server.

It supports hospital searches based on available database information.

Example query:

- Find hospitals in Bhopal.

The system can retrieve information such as:

- Hospital name.
- Hospital location.
- Available departments.
- Other hospital information stored in the database.

### 3.6 Doctor Search

The system can search for doctors using available hospital and specialization information.

Example queries:

- Find cardiologists at City Care Hospital.
- Find general physicians at City Care Hospital.
- Search for doctors in a particular department.

The results depend on the information stored in the PostgreSQL database.

### 3.7 Appointment Slot Availability

The application supports checking appointment availability for a selected doctor and date.

The Hospital Database MCP server retrieves available appointment slots from the database.

Example query:

`Check available slots for doctor ID 1 on 2026-12-08`

The response can include:

- Doctor ID.
- Doctor name.
- Specialization.
- Hospital name.
- Requested date.
- Timezone.
- Available appointment slots.

The system reports the slots returned by the database and does not assume that an appointment has been booked merely because availability was displayed.

### 3.8 Appointment Booking

The application supports booking appointments through the hospital database.

The booking workflow checks for the required information, including:

- Doctor ID.
- Patient name.
- Appointment date.
- Appointment time.
- User confirmation.

The system requires explicit confirmation before submitting the booking request.

After a successful booking, the response includes the appointment details returned by the hospital database, such as the appointment ID and booking status.

### 3.9 Appointment Cancellation

The system also supports cancelling existing appointments.

The cancellation workflow:

1. Identifies the appointment ID.
2. Requests explicit confirmation from the user.
3. Calls the hospital database cancellation operation after confirmation.
4. Returns the cancellation result.

This prevents an appointment from being cancelled merely because a user mentioned its ID without confirming the operation.

---

## 4. System Architecture

The project uses a supervisor-based LangGraph workflow connected to multiple MCP servers.

### 4.1 Overall System Architecture

The following diagram illustrates the relationship between the frontend, FastAPI backend, LangGraph workflow, specialist agents, MCP servers, and data sources.

```mermaid
flowchart TD
    U["User"] --> UI["Web Interface<br/>HTML, CSS, JavaScript"]
    UI --> API["FastAPI Application<br/>app.py"]
    API --> B["Clinical Agent Backend<br/>backend.py"]
    B --> G["Input Guardrails"]
    G -->|Valid request| S["LangGraph Supervisor"]

    S --> H["Hospital Agent"]
    S --> M["Health Information Agent"]
    S --> D["Drug Safety Agent"]

    H --> MCP["MCP Client"]
    M --> MCP
    D --> MCP

    MCP --> HM["Hospital Database MCP"]
    MCP --> MM["MedlinePlus MCP"]
    MCP --> RM["RxNorm MCP"]
    MCP --> FM["OpenFDA MCP"]
    MCP --> DM["Drug Safety MCP"]
    MCP --> WM["WHO ICD MCP"]

    HM --> DB[("PostgreSQL Database")]
    DM --> JSON[("Drug Interaction JSON")]

    MM --> R["Specialist Results"]
    RM --> R
    FM --> R
    WM --> R
    DB --> R
    JSON --> R

    R --> F["Final Response"]
    F --> API
    API --> UI
    UI --> U

    G -->|Emergency or blocked input| E["Safety Response"]
    E --> API
```

### 4.2 Architecture Explanation

**Step 1: User Query**

The user interacts with the application through the web interface.

**Step 2: FastAPI Application**

FastAPI receives the request and passes it to the clinical agent workflow.

**Step 3: Input Guardrails**

The input is checked for emergency-related content, harmful requests, prompt injection, and other configured validation conditions.

**Step 4: Supervisor**

If the request passes validation, the LangGraph supervisor evaluates the user's intent and selects the appropriate specialist agent.

**Step 5: Specialist Agent**

The selected agent processes the request using its relevant tools and MCP services.

**Step 6: MCP Tool Execution**

The specialist agent accesses the required database or external information service through the MCP client.

**Step 7: Final Response**

The retrieved information is passed to the final response component, which prepares the response for the user.

**Step 8: User Output**

The final result is returned through the FastAPI endpoint and displayed in the web interface.

---

## 5. Clinical Query Processing Workflow

This workflow explains how the application processes a user's clinical query from initial input validation to final response generation.

### 5.1 Clinical Workflow Diagram

```mermaid
flowchart TD
    A(["Start"]) --> B["Receive User Query"]
    B --> C["Input Validation and Guardrails"]
    C --> D{"Emergency Request?"}

    D -->|Yes| E["Generate Emergency Warning"]
    D -->|No| F{"Harmful or Injection Request?"}

    F -->|Yes| G["Block Request"]
    F -->|No| H["LangGraph Supervisor"]

    H --> I{"Identify User Intent"}

    I -->|Health Information| J["Health Information Agent"]
    I -->|Medication Safety| K["Drug Safety Agent"]
    I -->|Hospital or Appointment| L["Hospital Agent"]

    J --> M["Call Relevant MCP Tools"]
    K --> M
    L --> M

    M --> N["Retrieve Information or Execute Tool"]
    N --> O["Process Specialist Results"]
    O --> P["Generate Final Response"]

    E --> Q(["Return Response"])
    G --> Q
    P --> Q
```

### 5.2 Workflow Explanation

1. The workflow starts when the user submits a query.
2. Input guardrails check the request.
3. Emergency-related requests receive an emergency warning.
4. Harmful or prompt-injection requests are blocked.
5. Valid requests are passed to the LangGraph supervisor.
6. The supervisor identifies the user's intent.
7. The appropriate specialist agent is selected.
8. The specialist uses MCP tools to retrieve information or perform an operation.
9. The final response is generated and returned to the user.

---

## 6. Appointment Management Workflows

Appointment management is handled by the Hospital Agent using the Hospital Database MCP server.

### 6.1 Appointment Booking Workflow

The booking workflow ensures that the required appointment information is available and that the user explicitly confirms the booking before the database operation is performed.

```mermaid
flowchart TD
    A(["User Requests Appointment"]) --> B["Hospital Agent"]
    B --> C["Extract Doctor ID, Date, Time and Patient Name"]
    C --> D{"Required Details Available?"}

    D -->|No| E["Ask User for Missing Details"]
    E --> C

    D -->|Yes| F["Check Appointment Availability"]
    F --> G{"Requested Slot Available?"}

    G -->|No| H["Show Available Slots or Unavailability"]
    G -->|Yes| I["Request Explicit User Confirmation"]

    I --> J{"User Confirms?"}
    J -->|No| K["Do Not Book Appointment"]
    J -->|Yes| L["Call Booking Tool"]

    L --> M["Save Appointment in PostgreSQL"]
    M --> N["Return Booking Result"]
    N --> O(["End"])
    H --> O
    K --> O
```

**Booking workflow explanation:**

1. The user requests an appointment.
2. The Hospital Agent extracts the doctor ID, date, time, and patient name.
3. The system checks whether the required details are available.
4. If information is missing, the user is asked to provide it.
5. The system checks the requested appointment slot.
6. If the slot is unavailable, the system returns the available slots or an unavailability message.
7. If the slot is available, the system requests explicit confirmation.
8. The booking tool is called only after confirmation.
9. The appointment is stored in PostgreSQL.
10. The booking result is returned to the user.

### 6.2 Appointment Cancellation Workflow

The cancellation workflow requires explicit user confirmation before the cancellation operation is executed.

```mermaid
flowchart TD
    A(["User Requests Cancellation"]) --> B["Extract Appointment ID"]
    B --> C{"Appointment ID Available?"}

    C -->|No| D["Ask for Appointment ID"]
    D --> B

    C -->|Yes| E["Ask for Explicit Confirmation"]
    E --> F{"User Confirms Cancellation?"}

    F -->|No| G["Cancellation Not Performed"]
    F -->|Yes| H["Call Cancellation Tool"]

    H --> I["Update Appointment in PostgreSQL"]
    I --> J["Return Cancellation Result"]

    G --> K(["End"])
    J --> K
```

**Cancellation workflow explanation:**

1. The user requests cancellation.
2. The system extracts the appointment ID.
3. If the ID is missing, the user is asked to provide it.
4. The system requests explicit cancellation confirmation.
5. If the user does not confirm, cancellation is not performed.
6. If the user confirms, the cancellation tool is called.
7. The appointment record is updated in PostgreSQL.
8. The cancellation result is returned.

---

## 7. Drug Safety Workflow

The Drug Safety Agent handles medication information and drug interaction requests.

### 7.1 Drug Safety Diagram

```mermaid
flowchart TD
    A(["Medication Query"]) --> B["Drug Safety Agent"]
    B --> C{"Query Type"}

    C -->|Medication Information| D["RxNorm / OpenFDA Tools"]
    C -->|Drug Interaction| E["Extract Two Medication Names"]

    D --> F["Retrieve Medication Information"]
    E --> G["Check Local Drug Interaction Dataset"]

    G --> H{"Matching Interaction Found?"}
    H -->|Yes| I["Return Interaction Information"]
    H -->|No| J["Explain Dataset Limitation"]

    F --> K["Prepare Medication Response"]
    I --> L["Include Safety Disclaimer"]
    J --> L
    K --> L

    L --> M(["Return Response"])
```

### 7.2 Workflow Explanation

1. The user submits a medication-related query.
2. The Drug Safety Agent determines whether the request concerns general medication information or a drug interaction.
3. Medication information requests use the configured RxNorm and OpenFDA integrations.
4. Drug interaction requests extract the two medication names.
5. The local interaction dataset is checked for a matching record.
6. If a matching record is found, the interaction information is returned.
7. If no record is found, the system explains the limitations of its demonstration dataset.
8. A safety disclaimer is included in the response.

---

## 8. Main LangGraph Workflow

The diagram below is generated from the compiled graph with `build_graph().get_graph().draw_mermaid()`. Dotted arrows are conditional edges.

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

The nodes:

- **input_guardrail:** validates and normalizes the input and runs the shared emergency and self-harm check (`emergency.py`, phrases in `guardrails/emergency_terms.json`) before the prompt-injection and harmful-request checks. Self-harm language gets a fixed support reply with the emergency number and the configured mental-health helpline; no LLM is called. A question about an emergency topic ("what causes chest pain?") is answered normally with a warning-signs note. Blocked requests end here.
- **triage_classifier:** the same shared check provides the emergency rules on every message. Emergencies and self-harm end here, and no LLM is called. Questions about an emergency topic and clear hospital, appointment, drug, ICD and general-information requests get `not_applicable` without an LLM call. Everything else is classified by the LLM. Rules set a floor that the LLM can raise but never lower. If the LLM fails, the rule result is used with `confidence: low`.
- **supervisor:** an LLM router picks the specialists. Unknown names are dropped, and on failure or empty output it falls back to `keyword_fallback_router`. Booking and cancellation requests always reach `hospital_agent`; questions about an emergency topic always include `health_information_agent`.
- **specialist_orchestrator:** runs the selected specialists concurrently with per-specialist error isolation.
- **final_response:** writes the answer with the prompt in `prompts.py`. Every retrieved result is cleaned (HTML stripped, angle brackets and injection sentences neutralised, truncated) and wrapped in its own `<retrieved_source>` block, which the prompt marks as untrusted. Confirmation prompts and booking details are returned verbatim. If the LLM is unavailable, a degraded answer shows the truncated raw sources.
- **output_guardrail:** checks only LLM prose: removes URLs and doses (number plus unit, or a daily frequency) that are not in the retrieved sources, replaces a "safe to combine" claim with the deterministic drug-check result, removes echoed injection text and adds a disclaimer to medical content. The actions are returned as `output_guardrail_actions`. The warning-signs note, the confirmation block and the degraded reply are never modified.
- **appointment_action:** pauses with `interrupt()` for an explicit confirmation, then books or cancels the staged action.

---

## 9. Technology Stack

| Technology | Purpose |
|---|---|
| Python | Main programming language |
| LangGraph | Workflow orchestration |
| LangChain | LLM and tool integration |
| MCP | Communication between the application and external tools |
| FastAPI | Backend API and web application |
| PostgreSQL | Hospital and appointment data storage |
| SQL | Database schema and queries |
| HTML | Frontend structure |
| CSS | Frontend styling |
| JavaScript | Frontend interaction |
| MedlinePlus | Health information retrieval |
| RxNorm | Medication terminology and information |
| OpenFDA | Drug labeling and safety information |
| JSON | Local demonstration drug-interaction dataset |

---

## 10. Project Structure

The project is organized into backend orchestration, MCP servers, database resources, frontend assets, and tests.

```text
Clinical-Triage-Agent-System/
│
├── app.py
│
├── backend.py
├── emergency.py
├── prompts.py
│
├── mcp_client.py
│
├── hospital_db_mcp.py
├── drug_safety_mcp.py
├── rxnorm_mcp_server.py
├── medlineplus_mcp_server.py
├── who_icd_mcp_server.py
├── openfda_mcp_server.py
│
├── database_schema.sql
├── seed_db.py
│
├── data/
│   └── drug_interactions.json
│
├── guardrails/
│   └── emergency_terms.json
│
├── templates/
│   └── index.html
│
├── static/
│   ├── script.js
│   └── style.css
│
├── tests/
│
├── requirements.txt
├── .env.example
├── .gitignore
├── Dockerfile
│
└── README.md
```

The structure above represents the intended active project layout. The actual repository may contain additional test files, configuration files, and backup directories.

### Main Files and Their Responsibilities

| File | Responsibility |
|---|---|
| `app.py` | Creates the FastAPI application and exposes API endpoints |
| `backend.py` | Contains the main LangGraph workflow, supervisor, specialist agents, and final response handling |
| `emergency.py` | Shared emergency and self-harm check used by the input guardrail, the triage rules and the router; configured emergency number and helpline text |
| `guardrails/emergency_terms.json` | Emergency, self-harm, negation and intent phrase lists read by `emergency.py` |
| `prompts.py` | Final-answer prompt rules, grouped by section |
| `mcp_client.py` | Manages connections to the configured MCP servers and tool calls |
| `hospital_db_mcp.py` | Provides hospital, doctor, slot availability, booking, and cancellation tools |
| `drug_safety_mcp.py` | Provides local drug safety and interaction checking functionality |
| `rxnorm_mcp_server.py` | Connects to RxNorm medication information |
| `medlineplus_mcp_server.py` | Retrieves patient-focused health information |
| `who_icd_mcp_server.py` | Provides access to WHO ICD-related information |
| `openfda_mcp_server.py` | Retrieves drug labeling and safety information from OpenFDA |
| `database_schema.sql` | Defines the PostgreSQL database structure |
| `seed_db.py` | Initializes the database with demonstration data |
| `drug_interactions.json` | Contains the local demonstration drug-interaction dataset |
| `index.html` | Defines the clinical assistant web interface |
| `script.js` | Handles frontend requests and response rendering |
| `style.css` | Provides frontend styling |
| `tests/` | Contains automated tests for the application |

---

## 11. MCP Server Integrations

The project uses the Model Context Protocol (MCP) to connect the main application with specialized tools and data sources.

Each MCP server provides functionality for a particular domain.

### 11.1 Hospital Database MCP Server

File: `hospital_db_mcp.py`

Responsibilities:

- Search hospitals.
- Search departments.
- Search doctors.
- Find available appointment slots.
- Book appointments.
- Cancel appointments.

The server communicates with PostgreSQL to retrieve or update hospital-related records.

### 11.2 Drug Safety MCP Server

File: `drug_safety_mcp.py`

Responsibilities:

- Check medication interactions using the configured local dataset.
- Return interaction information when a matching record is available.
- Provide demonstration drug safety information.

### 11.3 RxNorm MCP Server

File: `rxnorm_mcp_server.py`

Provides access to RxNorm-related medication terminology and drug information.

### 11.4 MedlinePlus MCP Server

File: `medlineplus_mcp_server.py`

Provides access to patient-focused health information from MedlinePlus.

### 11.5 WHO ICD MCP Server

File: `who_icd_mcp_server.py`

Provides access to WHO ICD-related classification information through the configured integration.

### 11.6 OpenFDA MCP Server

File: `openfda_mcp_server.py`

Provides access to medication labeling and drug safety information available through OpenFDA.

---

## 12. Database Design

The application uses PostgreSQL to store demonstration hospital and appointment information.

The database is initialized using:

- `database_schema.sql`
- `seed_db.py`

The database includes information related to:

- Hospitals.
- Departments.
- Doctors.
- Doctor availability.
- Appointments.

The seed script inserts demonstration records that can be used to test hospital search, doctor search, appointment availability, booking, and cancellation.

### Example Demonstration Data

The current demonstration dataset includes:

- City Care Hospital in Bhopal.
- General Medicine, Cardiology, and Dermatology departments.
- Doctor records for the configured departments.
- Doctor availability windows.
- Demonstration appointment records.

The database contents can be initialized or validated using the project's seed script.

---

## 13. Installation and Setup

### Prerequisites

Before running the application, ensure that the following are installed:

- Python 3.10 or later.
- PostgreSQL.
- Git.
- pip.
- A code editor such as Visual Studio Code.
- Required API credentials for the configured language model and external integrations.

### Step 1: Clone the Repository

```bash
git clone <your-repository-url>
cd <your-project-folder>
```

Replace the placeholders with your actual repository URL and project directory.

### Step 2: Create a Virtual Environment

Windows CMD:

```cmd
python -m venv .venv
```

Activate the virtual environment:

```cmd
.venv\Scripts\activate
```

### Step 3: Install Dependencies

Install the required Python packages:

```cmd
pip install -r requirements.txt
```

### Step 4: Configure Environment Variables

Create a `.env` file in the project root using `.env.example` as a reference.

Add the required configuration values used by the application, including:

- PostgreSQL connection details.
- Language model provider API key.
- External service credentials, where required.

Example format:

```env
DATABASE_URL=your_postgresql_connection_string
OPENAI_API_KEY=your_api_key
```

The variable names above are examples. Use the exact variable names expected by the application code and MCP server configuration.

**Security:** Never upload your real `.env` file, API keys, passwords, or database credentials to GitHub.

### Step 5: Configure PostgreSQL

Create the PostgreSQL database required by the application.

Execute the SQL statements from:

`database_schema.sql`

Ensure that the database connection details in your `.env` file match the configured PostgreSQL database.

### Step 6: Initialize the Database

Run:

```cmd
python seed_db.py
```

This initializes the demonstration data used by the hospital and appointment functionality.

### Step 7: Start the FastAPI Application

Run the application using:

```cmd
uvicorn app:app --reload --host 127.0.0.1 --port 8000
```

The development server should start on:

`http://127.0.0.1:8000`

### Step 8: Open the Web Interface

Open your browser and visit:

**Frontend:**

http://127.0.0.1:8000/

**API Documentation:**

http://127.0.0.1:8000/docs

**Health Check:**

http://127.0.0.1:8000/health

---

## 14. API Endpoints

The FastAPI application exposes endpoints for interacting with the clinical assistant.

### 14.1 Home Page

**Method:** `GET`

**Endpoint:**

`/`

Serves the Clinical Triage Agent web interface.

### 14.2 Clinical Query Endpoint

**Method:** `POST`

**Endpoint:**

`/api/clinical`

Accepts a user query and passes it to the clinical agent workflow.

Example request format:

```json
{
  "message": "What are the common symptoms of diabetes?"
}
```

The application processes the request and returns the generated clinical information response.

### 14.3 Health Check Endpoint

**Method:** `GET`

**Endpoint:**

`/health`

Provides basic application health information.

For the exact request and response schemas, refer to the automatically generated FastAPI Swagger documentation at:

`http://127.0.0.1:8000/docs`

---

## 15. Example Use Cases

The following examples demonstrate the types of requests supported by the application.

### Health Information

**User:**

"What are the common symptoms of diabetes?"

**System:**

The Health Information Agent retrieves relevant information from MedlinePlus and generates a patient-friendly explanation of common symptoms.

### Medication Information

**User:**

"What are the side effects of paracetamol?"

**System:**

The Drug Safety Agent retrieves available medication information and presents relevant side effects and precautions.

### Drug Interaction Checking

**User:**

"Can aspirin and warfarin interact?"

**System:**

The system checks the configured drug-interaction dataset and returns the matching interaction information, when available.

### Hospital Search

**User:**

"Find hospitals in Bhopal."

**System:**

The Hospital Agent searches the PostgreSQL database and returns matching hospital information.

### Doctor Search

**User:**

"Find cardiologists at City Care Hospital."

**System:**

The Hospital Agent searches the hospital database for doctors matching the requested specialization and hospital.

### Appointment Availability

**User:**

"Check available slots for doctor ID 1 on 2026-12-08."

**System:**

The Hospital Agent calls the appointment availability tool and returns the slots available in the hospital database.

### Appointment Booking

**User:**

"Book an appointment with doctor ID 1 on 2026-12-08 at 09:00. Patient name: Test Patient."

**System:**

The system checks the required booking information and requests explicit confirmation before creating the appointment.

### Appointment Cancellation

**User:**

"Cancel appointment ID 4."

**System:**

The system requests explicit confirmation and proceeds with cancellation only after the user confirms.

---

## 16. Testing

The project includes automated tests for the implemented functionality.

To execute the test suite, run:

```cmd
pytest -q
```

The tests are intended to validate relevant application functionality, including:

- Input validation.
- Emergency detection.
- Prompt-injection detection.
- Harmful-request detection.
- Agent workflow behavior.
- Specialist functionality.
- Drug safety handling.
- Hospital and appointment operations.

The exact test coverage depends on the test cases included in the repository.

### Manual Testing

The application can also be tested through the browser.

Recommended test scenarios:

1. Search for hospitals in Bhopal.
2. Search for doctors by specialization.
3. Retrieve health information about a disease.
4. Retrieve medication side-effect information.
5. Check a drug interaction.
6. Check appointment slot availability.
7. Book an appointment using explicit confirmation.
8. Cancel an appointment using explicit confirmation.
9. Submit an emergency-related query.
10. Submit a prompt-injection attempt.
11. Submit a harmful request.

---

## 17. Safety, Scope, and Limitations

This project is developed for educational and demonstration purposes.

The application does not provide certified medical diagnosis, treatment recommendations, or autonomous clinical decision-making.

Important limitations include:

- Emergency detection is based on configured input patterns and cannot identify every possible emergency.
- The system cannot replace a qualified healthcare professional.
- Medication information depends on the data returned by the configured external services.
- The local drug-interaction dataset is limited and is not a validated clinical reference.
- External services may be unavailable or return incomplete information.
- Hospital and appointment information depends on the demonstration PostgreSQL database.
- Appointment availability may change as database records are updated.
- The application should not be used as a production healthcare platform without appropriate clinical validation, security reviews, privacy controls, and regulatory compliance.

Users should seek professional medical advice for personal health concerns and contact emergency services for urgent situations.

---

## 18. Future Enhancements

Potential future improvements include:

- Expanding the hospital and doctor database.
- Integrating additional verified clinical information sources.
- Improving drug-interaction dataset coverage and validation.
- Improving source attribution and response formatting.
- Adding more automated tests for edge cases.
- Improving appointment scheduling and hospital integration.
- Adding stronger authentication, authorization, and data privacy controls.
- Conducting clinical and security validation before any real-world deployment.

These are possible future improvements and are not necessarily implemented in the current version.

---

## 19. Learning Outcomes

This project demonstrates practical implementation of several AI application development concepts:

- Designing supervisor-based workflows using LangGraph.
- Coordinating specialized agents for different tasks.
- Integrating external tools through the Model Context Protocol.
- Connecting Python applications to PostgreSQL.
- Building APIs using FastAPI.
- Retrieving information from external healthcare information services.
- Implementing basic input guardrails.
- Handling appointment operations through database-backed tools.
- Building a browser-based interface for an AI application.
- Testing multi-component application workflows.

---

## License

This project is licensed under the MIT License.

You are free to use, copy, modify, merge, publish, distribute, sublicense, and sell copies of the software, subject to the conditions of the MIT License.

See the [LICENSE](LICENSE) file for the complete license text.

---

## 21. Acknowledgements

This project uses and builds upon technologies and services including:

- LangGraph
- LangChain
- Model Context Protocol (MCP)
- FastAPI
- PostgreSQL
- MedlinePlus
- RxNorm
- WHO ICD
- OpenFDA

Thanks to the developers and maintainers of these open-source tools and public healthcare information services.

---

**Project:** Clinical Triage Agent System using LangGraph and MCP

**Purpose:** Demonstration of agent orchestration, clinical information retrieval, medication safety tools, hospital database operations, and input guardrails.

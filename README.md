<p align="center">
  <img src="https://img.shields.io/badge/NVIDIA-NIM-76B900?style=for-the-badge&logo=nvidia&logoColor=white" alt="NVIDIA NIM" />
  <img src="https://img.shields.io/badge/Google_Cloud-Antigravity_SDK-4285F4?style=for-the-badge&logo=googlecloud&logoColor=white" alt="Google Cloud" />
  <img src="https://img.shields.io/badge/MongoDB-Observability-47A248?style=for-the-badge&logo=mongodb&logoColor=white" alt="MongoDB" />
  <img src="https://img.shields.io/badge/Python-3.11+-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python" />
  <img src="https://img.shields.io/badge/FastAPI-0.115+-009688?style=for-the-badge&logo=fastapi&logoColor=white" alt="FastAPI" />
</p>

<h1 align="center">⚡ OpsVanguard</h1>

<p align="center">
  <strong>Autonomous IT Infrastructure &amp; Incident Response Engine</strong><br/>
  <em>Multi-agent AI system that detects, diagnoses, and remediates production incidents — with human oversight at every critical step.</em>
</p>

<p align="center">
  <a href="#-system-overview">Overview</a> •
  <a href="#-architectural-strengths">Architecture</a> •
  <a href="#-the-digital-teammates">Agents</a> •
  <a href="#-deployment--setup">Setup</a> •
  <a href="#-api-reference">API</a> •
  <a href="#-project-structure">Structure</a>
</p>

---

## 🔭 System Overview

**OpsVanguard** is a fully autonomous incident response engine that transforms raw infrastructure alerts into investigated, diagnosed, and remediated incidents — all within seconds, not hours.

Traditional IT operations rely on human operators to manually triage alerts, sift through logs, inspect database health, and craft remediation scripts. OpsVanguard replaces this brittle, time-intensive workflow with a coordinated team of **four AI-powered specialist agents**, each with domain-specific tooling and an expert-level system prompt.

### How It Works

```
┌─────────────────────────────────────────────────────────────────────┐
│                        INFRASTRUCTURE ALERT                        │
│              (e.g., "CRITICAL: DB connection timeout 504")         │
└───────────────────────────────┬─────────────────────────────────────┘
                                │
                                ▼
                ┌───────────────────────────────┐
                │     🧠 Primary Orchestrator    │
                │   Chain-of-Thought Planning    │
                │   & State Machine Controller   │
                └──────┬────────────┬────────────┘
                       │            │
          ┌────────────▼──┐   ┌────▼──────────────┐
          │  📊 Log        │   │  🔍 SQL Inspector  │
          │  Analytics     │   │  Agent             │
          │  Agent         │   │                    │
          └────────┬───────┘   └────────┬───────────┘
                   │                    │
                   └────────┬───────────┘
                            ▼
                ┌───────────────────────────────┐
                │     🛠️ Remediation Agent        │
                │  Knowledge Base + Script Gen   │
                │  + Safety Validation           │
                └──────────────┬────────────────┘
                               ▼
                ┌───────────────────────────────┐
                │   🛡️ Human-in-the-Loop Gate    │
                │   Approval / Rejection         │
                └──────────────┬────────────────┘
                               ▼
                ┌───────────────────────────────┐
                │       ✅ INCIDENT RESOLVED      │
                └───────────────────────────────┘
```

### Incident Lifecycle State Machine

Every incident follows a deterministic, auditable state machine:

```
RECEIVED → ANALYZING → AWAITING_APPROVAL → APPROVED → REMEDIATED → CLOSED
                                          ↘ REJECTED → CLOSED
                                          ↘ TIMEOUT  → CLOSED
```

Each state transition is timestamped, attributed to the responsible agent, and persisted to MongoDB for complete post-incident traceability.

---

## 🏗️ Architectural Strengths

OpsVanguard is built on three foundational pillars, each chosen for production resilience and performance at scale.

### 1. Google Cloud Native Orchestration via Antigravity SDK

The system is developed and deployed using the **Antigravity SDK** — Google's advanced agentic AI development toolkit. Antigravity provides the scaffolding for multi-agent coordination, including:

- **Agentic Pair Programming** — Every component was designed, implemented, and iterated on within the Antigravity IDE, leveraging real-time AI-assisted development.
- **Cloud-Native Architecture** — The FastAPI application is structured for seamless deployment to Google Cloud Run, Cloud Functions, or GKE, with environment-driven configuration via Pydantic Settings.
- **Async-First Design** — Every I/O-bound operation (LLM calls, database queries, observability writes) uses Python `asyncio`, ensuring non-blocking concurrency across the entire agent pipeline.

### 2. NVIDIA NIM Acceleration — `meta/llama-3.1-70b-instruct`

All LLM inference is routed through the **NVIDIA NIM (NVIDIA Inference Microservice)** gateway, delivering enterprise-grade AI acceleration:

| Capability | Details |
|---|---|
| **Model** | `meta/llama-3.1-70b-instruct` — Meta's 70B parameter instruction-tuned LLM |
| **Gateway** | `https://integrate.api.nvidia.com/v1` — OpenAI-compatible API |
| **Client** | `AsyncOpenAI` from the `openai` Python SDK, pointed at the NIM endpoint |
| **Tool Calling** | Full OpenAI-format function calling with automatic dispatch |
| **Retry Strategy** | Exponential backoff (3 attempts, 1s → 2s → 4s base delay) |
| **Temperature** | `0.3` — low variance for deterministic, reliable incident analysis |
| **Max Tokens** | `2048` per completion — sufficient for structured investigation plans |

The NIM integration is abstracted through a shared `BaseAgent` class, so every specialist agent automatically inherits optimized LLM access with built-in retry logic and observability hooks.

### 3. Fault-Tolerant Observability via MongoDB

OpsVanguard implements a **zero-data-loss observability pipeline** using MongoDB as the primary telemetry store:

- **Structured Event Logging** — Every tool call, LLM interaction, and state transition emits a structured JSON event to the `observability_events` collection.
- **Fire-and-Forget Writes** — Observability hooks use `asyncio.create_task()` for non-blocking writes, ensuring the critical agent pipeline is never slowed by telemetry.
- **Graceful Degradation** — If MongoDB is unreachable, the system seamlessly falls back to an in-memory store (`MONGODB_FALLBACK_MEMORY=true`), guaranteeing the incident pipeline continues uninterrupted.
- **Full Audit Trail** — Incident state, agent memory traces, tool call records, approval decisions, and timeline entries are all durably persisted for post-incident review.

**Collections Schema:**

| Collection | Purpose |
|---|---|
| `incidents` | Full incident lifecycle documents |
| `application_logs` | Seeded application log entries for agent analysis |
| `observability_events` | Structured telemetry from InspectHook |
| `approval_requests` | HITL approval request/response records |
| `agent_turns` | Per-agent conversation turn history |
| `tool_calls` | Individual tool invocation records |

---

## 🤖 The Digital Teammates

OpsVanguard deploys **four specialized AI agents**, each with a focused domain, custom tools, and an expert-level persona. Together, they form a complete incident response team.

---

### 1. 🧠 Primary Orchestrator (`OrchestratorAgent`)

> **Role:** Senior Incident Commander — the central coordinator that drives the entire investigation and remediation lifecycle.

**What it does:**

- Receives upstream infrastructure alerts and initializes new incidents
- Generates a **Chain-of-Thought investigation plan** using step-by-step reasoning:
  1. Immediate impact assessment
  2. Hypothesis generation (≥ 3 root cause candidates)
  3. Log search strategy with specific patterns and services
  4. Infrastructure metrics to check
  5. Prioritized investigation order
- Delegates sub-tasks to specialist agents in sequence (Log Analytics → SQL Inspector)
- **Synthesizes** all specialist findings into a unified root cause analysis
- Submits the remediation plan to the Human-in-the-Loop gate
- Manages the full state machine: `RECEIVED → ANALYZING → AWAITING_APPROVAL → REMEDIATED/REJECTED`

**Key Design Decisions:**
- Does **not** use LLM tool calling itself — instead drives specialists via their high-level entry points
- Persists incident state to MongoDB after every pipeline step, ensuring crash recovery
- Computes human-readable incident duration for reporting

---

### 2. 📊 Log Analytics Agent (`LogAnalyticsAgent`)

> **Role:** Expert Log Forensics Analyst — parses unstructured application logs to extract error patterns, stack traces, and crash timelines.

**Registered Tools:**

| Tool | Description |
|---|---|
| `search_error_logs` | Regex-based search across MongoDB `application_logs` with optional service filtering |
| `parse_stack_traces` | Extracts exception classes, stack frames, timestamps, and correlation IDs from raw log messages |
| `get_error_frequency` | Aggregates error counts by type to identify trending failures |

**Built-In Intelligence:**
- Pre-compiled regex patterns for Java stack traces (`at com.example.Class(File.java:42)`), Python tracebacks (`File "script.py", line 10`), and generic stack frames
- Automatic extraction of correlation/request/trace IDs for distributed tracing
- Exception pattern matching: captures both the exception class and error message
- Results are capped and truncated to prevent LLM context window overflow

**Workflow:**
The LLM drives tool usage autonomously — it decides which logs to search, which stack traces to parse, and synthesizes findings into a structured analysis with timestamps, error types, and root cause assessment.

---

### 3. 🔍 SQL Inspector Agent (`SQLInspectorAgent`)

> **Role:** Expert Database Administrator (DBA) — inspects the relational infrastructure layer for performance bottlenecks, deadlocks, and capacity issues.

**Registered Tools:**

| Tool | Description |
|---|---|
| `get_server_overview` | High-level view of all database servers (hostname, status, resources) |
| `get_connection_pool_status` | Pool utilization per database, flagging any above 80% |
| `check_active_connections` | Active connections with client IPs, applications, and wait events |
| `find_long_running_queries` | Queries exceeding a configurable duration threshold (default: 5000ms) |
| `detect_deadlocks` | Lock contention analysis — identifies granted vs. waiting locks |
| `analyze_missing_indexes` | Tables lacking optimal index coverage with improvement estimates |

**Investigation Protocol:**
The agent follows a structured investigation sequence:
1. **Server overview** → understand infrastructure state
2. **Connection pool status** → check for saturation
3. **Long-running queries** → identify resource holders
4. **Deadlock detection** → find lock contention
5. **Missing indexes** → find optimization opportunities

All queries execute against a **read-only SQLite infrastructure ledger** — no risk of accidental data modification.

---

### 4. 🛠️ Remediation Agent (`RemediationAgent`) — with Human-in-the-Loop Oversight

> **Role:** Expert Site Reliability Engineer (SRE) — generates safe, targeted remediation scripts cross-referenced against a curated knowledge base.

**Registered Tools:**

| Tool | Description |
|---|---|
| `search_knowledge_base` | Keyword search across markdown runbook files (`knowledge_base/*.md`) with relevance scoring |
| `generate_mitigation_script` | Produces typed remediation scripts: `sql_index`, `connection_pool`, `kill_queries`, `config_change`, `service_restart` |
| `validate_patch_safety` | Scans generated scripts against a dangerous operations blacklist |

**Safety-First Design:**

Every generated script is validated against a compiled list of dangerous patterns before it can proceed:

```
🚫 DROP TABLE / DATABASE / INDEX / SCHEMA
🚫 TRUNCATE
🚫 DELETE FROM ... ; (without WHERE)
🚫 ALTER SYSTEM
🚫 rm -rf
🚫 shutdown
🚫 format
```

**Knowledge Base:**
The agent consults a curated library of operational runbooks:
- `db_timeout_runbook.md` — Database connection timeout procedures
- `deadlock_resolution.md` — Lock contention and deadlock resolution
- `index_optimization.md` — Index creation best practices

**Human-in-the-Loop (HITL) Gate:**

After the Remediation Agent generates and validates its plan, the pipeline **blocks at the HITL Gateway** — no remediation is ever executed without explicit human authorization.

```
┌─────────────────────────────────────────────────────────────────┐
│                  🛡️ HITL APPROVAL REQUIRED                      │
│  Incident: INC-A1B2C3D4E5F6                                    │
│  Remediation: "Create missing index on orders.customer_id"     │
│  Risk Level: HIGH                                               │
│  Awaiting human approval...                                     │
│                                                                 │
│  ┌──────────────┐   ┌──────────────┐                            │
│  │  ✅ Approve   │   │  ❌ Reject    │                            │
│  └──────────────┘   └──────────────┘                            │
└─────────────────────────────────────────────────────────────────┘
```

| Mode | Behavior |
|---|---|
| **Production** | Pipeline blocks; approval via `POST /api/v1/approve/{incident_id}` |
| **Development** | `HITL_AUTO_APPROVE=true` — auto-approves for rapid iteration |
| **Timeout** | Configurable timeout (default: 300s) — auto-rejects if no response |

---

## 🚀 Deployment & Setup

### Prerequisites

| Requirement | Version |
|---|---|
| Python | 3.11+ |
| pip | Latest |
| MongoDB | 6.0+ (optional — falls back to in-memory) |
| NVIDIA API Key | From [build.nvidia.com](https://build.nvidia.com) |

### 1. Clone & Install

```bash
# Clone the repository
git clone <repository-url>
cd opsVanguard

# Create virtual environment
python -m venv .venv

# Activate (Windows)
.venv\Scripts\activate

# Activate (macOS/Linux)
source .venv/bin/activate

# Install dependencies
pip install -r requirements.txt
```

### 2. Configure the Environment

Copy the `.env` template and set your NVIDIA API key:

```bash
# The .env file is already in the workspace — edit it directly
```

**Required configuration:**

```env
# ── NVIDIA NIM LLM (REQUIRED) ──────────────────────────────────
NVIDIA_API_KEY=nvapi-your-key-here
```

**Optional configuration (defaults shown):**

```env
# ── NVIDIA Model Override ───────────────────────────────────────
# NVIDIA_BASE_URL=https://integrate.api.nvidia.com/v1
# NVIDIA_MODEL=meta/llama-3.1-70b-instruct
# NVIDIA_MAX_TOKENS=2048
# NVIDIA_TEMPERATURE=0.3

# ── MongoDB ─────────────────────────────────────────────────────
# MONGODB_URI=mongodb://localhost:27017
# MONGODB_DB_NAME=opsvanguard
# MONGODB_FALLBACK_MEMORY=true        ← Runs without MongoDB!

# ── Human-in-the-Loop ──────────────────────────────────────────
# HITL_AUTO_APPROVE=false              ← Set true for testing
# HITL_TIMEOUT_SECONDS=300

# ── Application ────────────────────────────────────────────────
# LOG_LEVEL=INFO
# APP_HOST=0.0.0.0
# APP_PORT=8000
```

> **💡 Quick Start Tip:** The only required variable is `NVIDIA_API_KEY`. Everything else has sensible defaults. MongoDB is optional — the system gracefully falls back to an in-memory store.

### 3. Run the End-to-End Pipeline Test

The comprehensive test suite validates the full incident lifecycle:

```bash
# Run the integration test suite
pytest tests/test_incident_pipeline.py -v
```

This test suite covers:
- Agent initialization and tool registration
- Full orchestrator pipeline (alert → investigation → remediation → approval)
- HITL gateway approval and rejection flows
- MongoDB observability persistence
- Safety validation for generated scripts
- Incident state machine transitions

### 4. Run in CLI Mode (Quick Demo)

```bash
# Fire a simulated CRITICAL alert through the full pipeline
python main.py --cli
```

This will:
1. Initialize all runtime components (MongoDB, SQLite, agents)
2. Seed mock infrastructure data
3. Fire a `CRITICAL: Database connection timeout 504` alert
4. Run the full investigation pipeline
5. Auto-approve the remediation (CLI mode enables `HITL_AUTO_APPROVE`)
6. Print the incident timeline and remediation plan

### 5. Run as a FastAPI Server

```bash
# Start the server
uvicorn main:app --reload

# Or via the main script
python main.py --host 0.0.0.0 --port 8000
```

The API will be available at `http://localhost:8000` with interactive docs at `/docs`.

---

## 📡 API Reference

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/v1/health` | Health check — returns service status & MongoDB connectivity |
| `POST` | `/api/v1/alerts` | Submit an alert (async — returns immediately, processes in background) |
| `POST` | `/api/v1/alerts/sync` | Submit an alert (synchronous — blocks until pipeline completes) |
| `GET` | `/api/v1/incidents/{id}` | Retrieve incident status and summary |
| `GET` | `/api/v1/incidents/{id}/logs` | Retrieve full observability log stream for an incident |
| `POST` | `/api/v1/approve/{id}` | Submit HITL approval or rejection for a pending incident |
| `GET` | `/api/v1/approvals/pending` | List all incidents awaiting human approval |

**Example — Submit an Alert:**

```bash
curl -X POST http://localhost:8000/api/v1/alerts/sync \
  -H "Content-Type: application/json" \
  -d '{
    "severity": "CRITICAL",
    "source": "prod-db-01",
    "message": "Database connection timeout 504",
    "error_code": "504",
    "metadata": {
      "service": "order-service",
      "pool_active": 187,
      "pool_max": 200,
      "response_time_ms": 30000
    }
  }'
```

---

## 📂 Project Structure

```
opsVanguard/
│
├── main.py                        # FastAPI app + CLI entrypoint
├── config.py                      # Pydantic Settings (env-driven configuration)
├── requirements.txt               # Python dependencies
├── .env                           # Environment variables (NVIDIA_API_KEY, etc.)
│
├── agents/                        # 🤖 AI Agent Team
│   ├── base.py                    #    Abstract base: LLM client, tool dispatch, retry
│   ├── orchestrator.py            #    Primary Orchestrator (state machine + CoT)
│   ├── log_analytics.py           #    Log Forensics Specialist
│   ├── sql_inspector.py           #    Database Infrastructure Inspector
│   └── remediation.py             #    Remediation + Safety Validation
│
├── models/                        # 📦 Data Models (Pydantic)
│   ├── alerts.py                  #    AlertPayload, AlertSeverity
│   ├── incident.py                #    Incident, TimelineEntry, RemediationPlan
│   └── agent_state.py             #    AgentTurn, ToolCallRecord, MemoryTrace
│
├── database/                      # 💾 Data Layer
│   ├── mongo_client.py            #    Async MongoDB client (motor) + fallback
│   ├── sql_client.py              #    Async SQLite client (aiosqlite)
│   └── seed_data.py               #    Mock infrastructure data seeding
│
├── observability/                 # 🔍 Telemetry & Safety
│   ├── inspect_hooks.py           #    Non-blocking observability interceptor
│   └── hitl_gateway.py            #    Human-in-the-Loop approval gate
│
├── knowledge_base/                # 📚 Operational Runbooks
│   ├── db_timeout_runbook.md      #    Database timeout procedures
│   ├── deadlock_resolution.md     #    Deadlock resolution playbook
│   └── index_optimization.md      #    Index optimization best practices
│
└── tests/                         # ✅ Test Suite
    └── test_incident_pipeline.py  #    End-to-end integration tests
```

---

## 🔑 Key Technical Highlights

| Feature | Implementation |
|---|---|
| **Multi-Agent Orchestration** | Deterministic state machine with Chain-of-Thought planning |
| **LLM Tool Calling** | OpenAI-format function definitions with automatic argument parsing & dispatch |
| **Async Everything** | `asyncio` + `AsyncOpenAI` + `motor` + `aiosqlite` — zero blocking I/O |
| **Observability** | Non-blocking fire-and-forget telemetry via `asyncio.create_task()` |
| **Safety Validation** | Regex-based dangerous operation blacklist on all generated scripts |
| **Fault Tolerance** | MongoDB fallback, LLM retry with exponential backoff, graceful shutdown |
| **Human Oversight** | Blocking HITL gate with REST API approval, configurable timeout |
| **Knowledge Base** | Markdown runbook corpus with keyword search & relevance scoring |

---

## 🌐 Live Deployment

OpsVanguard uses a **fully decoupled architecture** — the AI-powered backend engine and the operator dashboard are deployed as independent services, communicating exclusively over REST APIs.

| Service | Stack | Live URL |
|---|---|---|
| **Backend API Engine** | FastAPI + NVIDIA NIM + MongoDB | [opsvanguard.onrender.com/docs](https://opsvanguard.onrender.com/docs) |
| **Production Dashboard** | Streamlit | [opsvanguard.streamlit.app](https://opsvanguard.streamlit.app) |

> **💡 Architecture Note:** The Streamlit dashboard (`app.py`) is a stateless, read/write client that consumes the FastAPI REST API. Either service can be scaled, restarted, or redeployed independently without affecting the other. This separation ensures the critical incident pipeline is never coupled to the presentation layer.

---

<p align="center">
  <strong>Built with 🧠 by the OpsVanguard Team</strong><br/>
  <em>Powered by Antigravity SDK • NVIDIA NIM • MongoDB</em>
</p>

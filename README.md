# Voyon Folks AI Attendance Agent

An AI-powered Attendance Agent for **Voyon Folks HRMS** that answers natural-language attendance questions by calling **real Voyon APIs** — no mock data in production.

Built with **LangGraph** (state machine orchestration), **Azure AI Foundry gpt-4.1-mini** (LLM), and **FastAPI** (versioned REST API). Designed with **Hexagonal Architecture** (Ports & Adapters) for clean separation and testability.

> **Demo video:** [`docs/ai-agent-demo.mp4`](docs/ai-agent-demo.mp4) — walkthrough of live queries, clarification, human-in-the-loop confirmation, and graceful error handling.

---

## Table of Contents

- [Features](#features)
- [Architecture Overview](#architecture-overview)
- [Prerequisites](#prerequisites)
- [Installation & Setup](#installation--setup)
  - [1. Clone the Repository](#1-clone-the-repository)
  - [2. Create Virtual Environment](#2-create-virtual-environment)
  - [3. Install Dependencies](#3-install-dependencies)
  - [4. Configure Environment](#4-configure-environment)
- [Running the Application](#running-the-application)
  - [Run the API Server](#run-the-api-server)
  - [Run the CLI](#run-the-cli)
  - [Run with Docker](#run-with-docker)
- [Frontend Setup (voyon-chat)](#frontend-setup-voyon-chat)
- [API Reference](#api-reference)
- [Testing](#testing)
- [Evaluation](#evaluation)
- [Project Structure](#project-structure)
- [Environment Variables Reference](#environment-variables-reference)
- [Troubleshooting](#troubleshooting)

---

## Features

- **Natural Language Queries** — "Who is absent today?", "Show my attendance yesterday", "Check me in now"
- **Live Voyon API Integration** — Real-time data from Voyon Folks HRMS mobile API (`/m/api/*`); no mock data in production
- **LangGraph State Machine** — 8-node deterministic pipeline with LLM reasoning at 3 nodes
- **Identity bound to the signed JWT** — "my attendance" and team scope are derived from the token's `EmployeeId`/`CompanyId` claims, never from client input (a user can't query someone else by spoofing an id)
- **Tiered employee resolution** — a name resolves team-first (your direct reports) → org-wide search; unique matches resolve silently, ambiguous ones disambiguate by ID
- **Human-in-the-Loop (HITL)** — clarification for ambiguous/missing input, confirmation for write operations (default-deny)
- **Versioned REST API** — `/api/v1/` with a unified `ApiResponse<T>` envelope
- **Graceful, honest error handling** — typed errors; transient failures retry, deterministic server errors are surfaced truthfully (not "temporarily unreachable"); writes are never auto-retried

---

## Architecture Overview

```
Frontend (voyon-chat)
    │
    ▼
FastAPI (/api/v1/)
    │
    ▼
LangGraph State Machine
    ├── detect_intent (LLM)
    ├── extract_parameters (LLM)
    ├── clarify (HITL interrupt)
    ├── select_tool (deterministic)
    ├── confirm_write (HITL interrupt)
    ├── execute_tool → AttendanceProvider
    ├── handle_error (retry/surface)
    └── generate_response (LLM)
            │
            ▼
    AttendanceProvider (Port)
        ├── VoyonAttendanceAdapter (Production → /m/api/*)
        └── InMemoryAttendanceProvider (Dev/Test)
```

**Supported intents → tools:** `present`, `absent`, `summary`, `team` (list direct reports) — all team-scoped via `team-attendance`; `daily` (one day, `AttendanceBasedOnDate`), `history` (one month, `MonthlyAttendance`), `search` (`search-employees`), `mark` (write, `AttendanceLog`).

> **Scope note:** the Voyon mobile API has no company-wide "present/absent today" endpoint — `present`/`absent`/`summary` are scoped to the caller's **direct reports**, and the agent says "your team" in its answers.

> For detailed architecture, see [docs/architecture.md](docs/architecture.md) and [docs/agent-design.md](docs/agent-design.md).

---

## Prerequisites

| Requirement | Version | Notes |
|---|---|---|
| **Python** | 3.11+ | Required for `X \| Y` union syntax |
| **pip** | 21+ | For installing dependencies |
| **Azure AI Foundry** | — | Deployment with `gpt-4.1-mini` (or compatible model) |
| **Voyon Folks HRMS** | — | Mobile API access (`/m/api/*`) for production mode |

**Optional:**
- **Docker** — For containerised deployment
- **Azure CLI** — For Entra ID (managed identity) auth instead of API key

---

## Installation & Setup

### 1. Clone the Repository

```bash
git clone <repository-url>
cd voyon-attendance-agent
```

### 2. Create Virtual Environment

**Windows (PowerShell):**
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

**Windows (CMD):**
```cmd
python -m venv .venv
.venv\Scripts\activate.bat
```

**Linux / macOS:**
```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3. Install Dependencies

**Using requirements.txt (recommended):**
```bash
pip install -r requirements.txt
```

**For development (includes test + lint tools):**
```bash
pip install -r requirements-dev.txt
```

**Or using pyproject.toml (editable install):**
```bash
pip install -e ".[dev]"
```

### 4. Configure Environment

Copy the example env file and fill in your values:

```bash
# Windows
copy .env.example .env

# Linux / macOS
cp .env.example .env
```

Open `.env` and configure:

```env
# --- Required: Azure AI Foundry ---
AZURE_OPENAI_ENDPOINT=https://your-resource.services.ai.azure.com/openai/v1
AZURE_OPENAI_DEPLOYMENT=gpt-4.1-mini
AZURE_OPENAI_API_KEY=your-api-key-here     # OR use Entra ID (az login)

# --- Required for production: Voyon HRMS ---
VOYON_BASE_URL=https://your-voyon-instance.com

# --- App Mode ---
APP_ENV=production      # 'production' | 'dev-stub' | 'test'
                        # Use 'dev-stub' for local dev without Voyon API access
```

> **Important:** `APP_ENV=dev-stub` uses the in-memory fake provider — no Voyon API needed. Perfect for testing the LLM pipeline locally.

---

## Running the Application

### Run the API Server

```bash
# Default (port 8000)
uvicorn voyon_agent.api.server:app --reload --port 8000

# Custom host/port
uvicorn voyon_agent.api.server:app --host 0.0.0.0 --port 8000 --reload
```

Once running:
- **Swagger UI (API docs):** http://localhost:8000/docs
- **ReDoc:** http://localhost:8000/redoc
- **Health check:** http://localhost:8000/api/v1/health

### Run the CLI

Interactive terminal-based agent:

```bash
# Using the console script
voyon-agent

# Or directly via Python
python -m voyon_agent.cli
```

The CLI will prompt you to log in, then enter attendance queries interactively.

### Run with Docker

```bash
# Build the image
docker build -t voyon-attendance-agent .

# Run with environment variables
docker run -p 8000:8000 \
  -e APP_ENV=production \
  -e AZURE_OPENAI_ENDPOINT=https://your-resource.services.ai.azure.com/openai/v1 \
  -e AZURE_OPENAI_DEPLOYMENT=gpt-4.1-mini \
  -e AZURE_OPENAI_API_KEY=your-key \
  -e VOYON_BASE_URL=https://your-voyon-instance.com \
  voyon-attendance-agent
```

---

## Frontend Setup (voyon-chat)

The `voyon-chat` frontend is a React + Vite app designed to work with this backend.

### 1. Install frontend dependencies

```bash
cd ../voyon-chat
npm install
```

### 2. Configure the frontend

```bash
# The .env is already configured to point to the Python backend
# Verify it contains:
cat .env
# VITE_API_BASE=http://localhost:8000
```

### 3. Start both services

**Terminal 1 — Backend:**
```bash
cd voyon-attendance-agent
.venv\Scripts\Activate.ps1    # Windows
uvicorn voyon_agent.api.server:app --reload --port 8000
```

**Terminal 2 — Frontend:**
```bash
cd voyon-chat
npm run dev
```

Open http://localhost:5173 — the Vite dev server proxies `/api` calls to the backend on port 8000.

### Auth Flow

1. User enters Voyon HRMS username + password on the login screen
2. Frontend calls `POST /api/v1/auth/login` → backend proxies to Voyon's `/m/api/Login/LoginUser`
3. On success, the JWT is stored in-memory (never localStorage) and attached as `Authorization: Bearer <token>` on all subsequent calls
4. Chat queries go to `POST /api/v1/chat`, interrupted conversations resume via `POST /api/v1/chat/{threadId}/resume`
5. **Identity binding:** the backend decodes the JWT on every chat turn (`security/jwt_claims.py`) to extract the caller's `EmployeeId`/`CompanyId`/`TimezoneOffset`. The frontend sends only `{query, thread_id}` — it never supplies an employee id — so a user can only ever query within their own authenticated identity/scope.

---

## API Reference

All endpoints are under `/api/v1/` and return a unified `ApiResponse<T>` envelope:

```json
{
  "success": true,
  "status_code": 200,
  "message": "Success",
  "data": { ... },
  "errors": null,
  "timestamp": "2026-06-18T12:00:00Z",
  "request_id": "uuid"
}
```

### Endpoints

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/api/v1/auth/login` | None | Authenticate with Voyon HRMS credentials |
| `POST` | `/api/v1/chat` | Bearer | Send a query to the attendance agent |
| `POST` | `/api/v1/chat/{threadId}/resume` | Bearer | Resume an interrupted conversation |
| `GET` | `/api/v1/health` | None | Health check |

### Login

```bash
curl -X POST http://localhost:8000/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username": "your_username", "password": "your_password"}'
```

### Chat

```bash
curl -X POST http://localhost:8000/api/v1/chat \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer <token_from_login>" \
  -d '{"query": "Who is absent today?"}'
```

### Resume (answer a clarification or confirm a write)

```bash
# Clarification answer (for an ambiguous employee, reply with the ID)
curl -X POST http://localhost:8000/api/v1/chat/<thread_id>/resume \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer <token>" \
  -d '{"value": "1074"}'

# Write confirmation
curl -X POST http://localhost:8000/api/v1/chat/<thread_id>/resume \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer <token>" \
  -d '{"value": {"approved": true}}'
```

---

## Testing

### Run all tests

```bash
pytest tests/ -v
```

### Run specific test suites

```bash
pytest tests/test_domain.py -v       # Domain models
pytest tests/test_mapping.py -v      # Anti-corruption layer (contract tests)
pytest tests/test_nodes.py -v        # Graph nodes
pytest tests/test_graph.py -v        # Routing logic
pytest tests/test_hitl.py -v         # Human-in-the-loop flows
pytest tests/test_api.py -v          # API wrapper & DTOs
```

### Linting & Type Checking

```bash
# Lint
ruff check src/ tests/

# Format
ruff format src/ tests/

# Type check
mypy src/
```

---

## Evaluation

The eval suite runs a labelled dataset of 40 queries (`eval/dataset.jsonl`) covering every intent (incl. `team`), self-resolution, ambiguous-employee disambiguation, missing-parameter clarification, per-day-vs-month handling, write confirmation, and prompt-injection resistance. It is network-free for Voyon (in-memory provider) but calls the real LLM.

```bash
# Full-graph mode (default) — drives each case through the compiled LangGraph,
# measuring real HITL behaviour (clarification + confirmation precision/recall)
python eval/run_eval.py --mode graph --output eval/results.md

# Fast intent-only mode — intent + tool accuracy + out-of-scope detection
python eval/run_eval.py --mode intent
```

The generated `eval/results.md` is the **Test Results** deliverable, reporting intent accuracy, tool/route accuracy, clarification precision/recall, and confirmation (HITL) precision/recall.

---

## Project Structure

```
voyon-attendance-agent/
├── src/voyon_agent/
│   ├── __init__.py
│   ├── config.py                  # Typed settings (pydantic-settings)
│   ├── logging_setup.py           # Structured JSON logging
│   ├── llm.py                     # Azure AI Foundry LLM factory
│   ├── cli.py                     # Interactive CLI entry point
│   │
│   ├── domain/                    # Domain layer (no external deps)
│   │   ├── models.py              #   Employee, AttendanceRecord, LoginResult, etc.
│   │   └── errors.py              #   Typed error taxonomy
│   │
│   ├── security/                  # Identity binding
│   │   └── jwt_claims.py          #   Decode Voyon JWT → SessionIdentity (employee_id, …)
│   │
│   ├── providers/                 # Ports & Adapters
│   │   ├── base.py                #   AttendanceProvider (abstract port)
│   │   ├── mapping.py             #   Anti-corruption layer (Voyon JSON → domain)
│   │   ├── voyon_adapter.py       #   Real adapter (calls /m/api/*)
│   │   ├── in_memory.py           #   Fake provider (dev/test, real employee names)
│   │   └── factory.py             #   DI factory (selects adapter by APP_ENV)
│   │
│   ├── agent/                     # LangGraph orchestration
│   │   ├── state.py               #   AgentState (TypedDict)
│   │   ├── schemas.py             #   LLM structured output schemas
│   │   ├── prompts.py             #   Prompt templates (intent, extract, respond)
│   │   ├── tools.py               #   Tool wrappers + registry
│   │   ├── nodes.py               #   8 graph nodes
│   │   └── graph.py               #   Graph assembly + compilation
│   │
│   ├── api/                       # FastAPI REST API
│   │   ├── server.py              #   App factory + lifespan
│   │   ├── middleware.py          #   RequestId + exception handler
│   │   └── v1/                    #   Versioned routes
│   │       ├── router.py          #     Login, chat, resume, health
│   │       ├── response.py        #     ApiResponse<T> wrapper
│   │       └── schemas.py         #     Request/response DTOs
│   │
│   └── observability/             # Tracing (Azure Monitor / OTel)
│       └── tracing.py
│
├── tests/                         # Test suite
│   ├── conftest.py                #   Shared fixtures
│   ├── test_domain.py             #   Domain model tests
│   ├── test_mapping.py            #   Contract tests (anti-corruption)
│   ├── test_nodes.py              #   Node tests
│   ├── test_graph.py              #   Routing tests
│   ├── test_hitl.py               #   HITL tests
│   └── test_api.py                #   API wrapper tests
│
├── eval/                          # Evaluation suite
│   ├── dataset.jsonl              #   40 labelled test cases
│   ├── run_eval.py                #   Eval runner (intent + full-graph HITL modes)
│   └── results.md                 #   Generated test report (Test Results deliverable)
│
├── docs/                          # Documentation
│   ├── architecture.md            #   Architecture + Mermaid diagram
│   ├── agent-design.md            #   Agent design document
│   ├── api-mapping.md             #   Voyon API mapping
│   └── ai-agent-demo.mp4          #   Demo video
│
├── requirements.txt               # Runtime dependencies
├── requirements-dev.txt            # Dev/test dependencies
├── pyproject.toml                  # Build config + tool settings
├── .env.example                    # Environment template
├── .gitignore
├── Dockerfile
└── README.md                       # ← You are here
```

---

## Environment Variables Reference

| Variable | Required | Default | Description |
|---|---|---|---|
| `APP_ENV` | No | `production` | App mode: `production`, `dev-stub`, or `test` |
| `AZURE_OPENAI_ENDPOINT` | **Yes** | — | Azure AI Foundry OpenAI-compatible endpoint URL |
| `AZURE_OPENAI_DEPLOYMENT` | No | `gpt-4.1-mini` | Model deployment name |
| `AZURE_AI_SCOPE` | No | `https://ai.azure.com/.default` | Entra ID token scope |
| `AZURE_OPENAI_API_KEY` | Conditional | — | API key (required if not using Entra ID / `az login`) |
| `VOYON_BASE_URL` | Prod only | — | Voyon HRMS base URL (required when `APP_ENV=production`) |
| `VOYON_VERIFY_SSL` | No | `true` | TLS cert verification. Set `false` only for local dev against a self-signed cert (e.g. IIS on localhost). **Keep `true` in production.** |
| `VOYON_TIMEOUT_SECONDS` | No | `10` | HTTP request timeout for Voyon API calls |
| `VOYON_MAX_RETRIES` | No | `3` | Max retry attempts for transient failures (reads only; writes are never auto-retried) |
| `CHECKPOINT_DB_PATH` | No | `./checkpoints.sqlite` | SQLite path for LangGraph HITL state |
| `LOG_LEVEL` | No | `INFO` | Logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `CORS_ORIGINS` | No | `["*"]` | Allowed CORS origins (JSON array) |
| `APPLICATIONINSIGHTS_CONNECTION_STRING` | No | — | Azure App Insights (enables OTel tracing) |

---

## Troubleshooting

### "VOYON_BASE_URL is required when APP_ENV=production"

You're running in production mode without a Voyon HRMS URL. Either:
- Set `VOYON_BASE_URL` in your `.env` to your Voyon instance URL, or
- Set `APP_ENV=dev-stub` to use the in-memory fake provider for local development

### "No token in login response"

The Voyon HRMS login endpoint did not return a JWT. Check:
- Your Voyon HRMS instance is running and accessible at `VOYON_BASE_URL`
- The `/m/api/Login/LoginUser` endpoint is available
- The credentials are valid

### LLM errors / "Could not initialize LLM"

- Verify `AZURE_OPENAI_ENDPOINT` is correct and accessible
- Ensure `AZURE_OPENAI_API_KEY` is set, OR you're logged in via `az login`
- Check the deployment name matches `AZURE_OPENAI_DEPLOYMENT`

### Frontend can't connect to backend

- Ensure the backend is running on port **8000** (not the old 5047)
- Check `voyon-chat/.env` contains `VITE_API_BASE=http://localhost:8000`
- If using the Vite proxy, ensure `vite.config.js` targets `http://localhost:8000`

### Tests fail with import errors

Make sure you installed the package in editable mode:
```bash
pip install -e ".[dev]"
```

---

## Known Limitations (live Voyon API)

These are **server-side** constraints/bugs in the Voyon `Business` layer, surfaced by the agent but outside its scope to fix. The agent handles all of them as graceful, honest failures (it never crashes or fabricates data). See [docs/api-mapping.md](docs/api-mapping.md) for the full analysis.

| Area | Behaviour | Cause | Agent handling |
|---|---|---|---|
| Present/absent/summary | Team-scoped, not company-wide | No org-wide endpoint on `/m/api`; only `team-attendance` (manager's reports) | Answers framed as "your team" |
| `MonthlyAttendance` (history) | HTTP 500 for some employees | Server `NullReferenceException` when the employee has **no WorkPattern** assigned (`AttendanceProvider.cs:229`) | Graceful "server error" message; not retried |
| `AttendanceLog` (mark) | HTTP 500 when checking in outside the shift window | Server returns `DateTime.MinValue` for an unmatched shift → `SqlDateTime overflow` in its own error handler | HITL confirm still works; honest error; not retried. **Workaround:** check in within the assigned shift window |

## No Mock Data Statement

This agent integrates with **real Voyon Folks Attendance APIs** in production mode (`APP_ENV=production`). The `InMemoryAttendanceProvider` exists solely as a **test double** behind the same port interface — it is used **only** when `APP_ENV=dev-stub` or `APP_ENV=test` for local development and automated testing. It is never wired into the delivered runtime.

---


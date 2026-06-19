# Architecture — Voyon Folks AI Attendance Agent

## System Overview

The Voyon Attendance Agent is a **deterministic LangGraph state machine** with an LLM acting as a reasoning component at three specific nodes (intent, parameter extraction, response). The architecture follows the **Ports & Adapters (Hexagonal)** pattern so the unknown/changing parts of the world — the Voyon API, the LLM host, and persistence — are each isolated behind an interface.

A key security property: **the caller's identity is derived from the signed Voyon JWT**, never from a client-supplied field. Every attendance query is scoped to the authenticated employee.

## Architecture Diagram

```mermaid
graph LR

subgraph ENTRY["Entry Layer"]
    FE["Frontend<br/>(voyon-chat React)"]
    CLI["CLI<br/>(cli.py)"]
end

subgraph API["API Layer (/api/v1)"]
    AUTH["/auth/login"]
    CHAT["/chat"]
    RESUME["/chat/{id}/resume"]

    MW["Middleware<br/>RequestId + ExceptionHandler"]
    WRAP["ApiResponse&lt;T&gt; Envelope"]
    JWT["jwt_claims.extract_identity()"]
end

subgraph ORCH["Orchestration Layer (LangGraph)"]
    START(("START"))

    DI["detect_intent<br/>(LLM)"]

    EP["extract_parameters<br/>(LLM)<br/>self-resolution<br/>missing-check"]

    CL["clarify<br/>(interrupt)"]

    ST["select_tool<br/>(deterministic)"]

    TYPE{"Tool Type"}

    CW["confirm_write<br/>(interrupt)"]

    ET["execute_tool<br/>+ disambiguation"]

    RESULT{"Result"}

    HE["handle_error"]

    GR["generate_response<br/>(LLM)"]

    END(("END"))
end


subgraph TOOLS["Tool Layer"]

    READ["Read Tools<br/><br/>
    get_present_employees<br/>
    get_absent_employees<br/>
    get_attendance_summary<br/>
    get_daily_attendance<br/>
    get_attendance_history<br/>
    search_employee"]

    WRITE["Write Tool<br/><br/>
    mark_attendance"]

    RES["_resolve_employee<br/>team-first → org"]

end


subgraph DOMAIN["Domain / Ports Layer"]

    PORT["AttendanceProvider (ABC)"]

    MODEL["Employee<br/>
    AttendanceRecord<br/>
    Summary<br/>
    MonthlySummary"]

    ERR["Typed Error Taxonomy"]

end


subgraph ADAPTERS["Adapters"]

    REAL["VoyonAttendanceAdapter<br/>(REAL)"]

    FAKE["InMemoryAttendanceProvider<br/>(TEST)"]

    MAP["mapping.py<br/>Anti-Corruption Layer"]

end


subgraph EXT["External Systems"]

    VOYON["Voyon Folks<br/>/m/api/*"]

    AI["Azure AI Foundry<br/>gpt-4.1-mini"]

    DB["SQLite Checkpointer"]

end


%% ENTRY
FE --> AUTH
FE --> CHAT
FE --> RESUME
CLI --> CHAT


%% API
AUTH --> MW
CHAT --> MW
RESUME --> MW

MW --> WRAP

CHAT --> JWT
RESUME --> JWT

JWT --> START


%% ORCHESTRATION

START --> DI

DI --> EP

DI -->|unknown| CL

EP -->|missing params| CL

CL --> DI

EP --> ST

ST --> TYPE

TYPE -->|read| ET

TYPE -->|write| CW

CW -->|approved| ET

CW -->|rejected| GR

ET --> RESULT

RESULT -->|success| GR

RESULT -->|error| HE

HE -->|retry| ET

HE -->|surface| GR

GR --> END


%% TOOLS

ET --> READ
ET --> WRITE

READ --> PORT

WRITE --> RES
WRITE --> PORT

RES --> PORT


%% DOMAIN

PORT -.-> REAL
PORT -.-> FAKE

REAL --> MAP

MAP --> VOYON


%% AI

DI -.-> AI
EP -.-> AI
GR -.-> AI


%% STATE

CL -.-> DB
CW -.-> DB


%% STYLE

classDef api fill:#e8f1ff,stroke:#3366cc,color:#000;
classDef orch fill:#f3ecff,stroke:#7b3fc7,color:#000;
classDef tools fill:#fff4df,stroke:#d98200,color:#000;
classDef domain fill:#e9f8ee,stroke:#2f8f46,color:#000;
classDef external fill:#fdeaea,stroke:#cc4444,color:#000;


class AUTH,CHAT,RESUME,MW,WRAP,JWT api;

class START,DI,EP,CL,ST,TYPE,CW,ET,RESULT,HE,GR,END orch;

class READ,WRITE,RES tools;

class PORT,MODEL,ERR domain;

class REAL,FAKE,MAP,VOYON,AI,DB external;
```

## Required Workflow (assignment) → implementation

The assignment prescribes:
`User Query → Intent Detection → Parameter Extraction → Tool Selection → API Execution → Response Generation`

This maps 1:1 to nodes `detect_intent → extract_parameters → select_tool → execute_tool → generate_response`, with three conditional branches added for production-grade behaviour: **clarify** (ambiguous/missing input), **confirm_write** (HITL for mutations), and **handle_error** (graceful failure / retry).

## Dependency Rule

**Arrows point inward.** `api/` and `cli.py` depend on `agent/`; `agent/` depends on `providers/base.py` and `domain/`; adapters depend on `domain/` but nothing depends on adapters except `factory.py`. If `agent/` ever imports `voyon_adapter`, the architecture is broken — it must only ever see the `AttendanceProvider` port.

## Layer Responsibilities

| Layer | Responsibility | Depends On |
|---|---|---|
| Entry (CLI/Frontend) | User interaction, login, request routing | API |
| API (`api/v1/`) | Versioned endpoints, `ApiResponse` envelope, **JWT identity extraction**, auth proxy | Agent, Domain, Security |
| Security (`security/`) | Decode the Voyon JWT → `SessionIdentity` (employee_id, company_id, tz) | — (leaf) |
| Orchestration (LangGraph) | State machine, node sequencing, HITL interrupts | Tools, LLM, Domain |
| Tools | Thin wrappers; deterministic intent→provider mapping; employee resolution | Port (interface only) |
| Domain | Models, errors — the agent's internal contract | Nothing (leaf) |
| Adapters | Wire protocol, mapping, retries, error classification | Domain, External APIs |

## Key Design Decisions

1. **Identity from the signed token, not the client.** [`security/jwt_claims.py`](../src/voyon_agent/security/jwt_claims.py) decodes the Voyon JWT's `EmployeeId`/`CompanyId`/`TimezoneOffset` claims and injects them into graph state. A user cannot query another employee's "self" data by spoofing an id — identity is bound to their token, exactly as Voyon scopes it server-side.
2. **Deterministic tool selection.** The LLM classifies intent; a pure dict lookup (`TOOL_REGISTRY[intent]`) selects the tool. No LLM-driven tool choice → an entire class of failure removed.
3. **Deterministic clarification.** Required-parameter checking is computed in code (`_compute_missing`), not left to the LLM, so the clarify path is predictable and testable.
4. **Tiered employee resolution.** A name resolves **team-first** (the caller's direct reports), then **org-wide** search; unique matches resolve silently, multiple matches disambiguate by id, off-team matches are flagged.
5. **Anti-corruption layer.** All Voyon field-name/casing/status knowledge is quarantined in `mapping.py`; the wire format never leaks past the adapter.
6. **Default-deny writes.** Any mutation routes through a `confirm_write` interrupt; it executes only on explicit approval, and writes are **not** auto-retried (avoids duplicate side effects).
7. **Error classification.** Transient infra failures (timeout / 502 / 503 / 504) are retryable `ProviderUnavailable`; deterministic app errors (HTTP 500) are non-retryable `VoyonApiError` — surfaced honestly and logged with the real server response, never as a misleading "temporarily unreachable".

## Scope reality (live API constraints)

The Voyon mobile API has **no company-wide "present/absent today" endpoint**. `present`/`absent`/`summary` are served by `team-attendance`, which is **scoped to the caller's direct reports**. The agent states this scope in its answers ("your team"). See [api-mapping.md](api-mapping.md) for the full mapping and known server-side limitations.

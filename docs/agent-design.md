# Agent Design Document — Voyon Attendance Agent

## 1. Agent Overview

The attendance agent is a **deterministic LangGraph state machine** that processes natural-language attendance queries through the assignment's prescribed pipeline:

```
User Query → Intent Detection → Parameter Extraction → Tool Selection → API Execution → Response Generation
```

The LLM is a reasoning component at **three nodes only** (intent, extraction, response). It does **not** choose tools or invent parameters that get executed unchecked — tool selection and required-parameter checking are deterministic Python.

## 2. State Design

The agent maintains a typed `AgentState` (TypedDict):

| Field | Type | Purpose |
|---|---|---|
| `messages` | `list[AnyMessage]` | Conversation history (append-only via `add_messages`) |
| `user_query` | `str` | Raw user input for this turn |
| `intent` | `Intent` | Classified intent (see vocabulary below) |
| `parameters` | `dict` | Extracted/resolved entities (employee_name, employee_id, on_date, month, year, status, is_self) |
| `missing_params` | `list[str]` | Required params not provided (computed deterministically) |
| `selected_tool` | `str \| None` | Tool name from deterministic lookup |
| `tool_args` | `dict` | Arguments passed to the tool |
| `api_result` | `dict \| None` | Data returned by the tool |
| `error` | `dict \| None` | `{type, message, retryable, attempts}` |
| `requires_confirmation` | `bool` | Whether this is a write operation |
| `confirmed` | `bool \| None` | Human's confirmation decision |
| `final_response` | `str` | Natural-language response to the user |
| `voyon_token` | `str` | Session JWT from login |
| `employee_id` | `int` | **The caller's own employee id** ("self"), from the JWT |
| `company_id` | `int` | Tenant id, from the JWT |
| `manager_employee_id` | `int` | = `employee_id`; whose team `team-attendance` reports on |
| `timezone_offset` | `float` | From the JWT, for date display |

### Intent vocabulary

`present` · `absent` · `summary` · `team` · `daily` · `history` · `search` · `mark` · `unknown`

- `present`/`absent`/`summary` — the caller's **team** (direct reports) for a date.
- `team` — list the caller's direct reports (the roster, with each person's status).
- `daily` — one employee's attendance for **one date** (defaults to the caller).
- `history` — one employee's **monthly** attendance (defaults to the caller).
- `search` — employee lookup by name/code.
- `mark` — check-in / check-out (**WRITE**, HITL-gated).
- `unknown` — out of scope / low confidence.

**Period rule (important):** team views (`present`/`absent`/`summary`) are reported
**per day** — the live API has no monthly team endpoint. A month/period request on
a team intent triggers a clarification ("team attendance is per day — which date?");
monthly breakdowns are per-employee (`history`). The write endpoint records only
**check-in/check-out**, so "mark absent/present/leave" is clarified, not guessed.

## 3. Identity & Security (pre-graph)

Before the graph runs, the API layer calls `security.jwt_claims.extract_identity(token)` to decode the Voyon JWT and inject `employee_id`, `company_id`, `manager_employee_id`, and `timezone_offset` into the initial state. **Identity is never taken from a client-supplied field**, so:

- "my attendance" resolves to the authenticated employee.
- team queries are scoped to the caller as manager.
- a user cannot read another employee's data by spoofing an id in the request body.

The signature is not re-verified here (Voyon validates it on every downstream call); decoding only reads the same identity the call will be scoped to.

## 4. Node Design

### 4.1 detect_intent (LLM, structured output)
- Input `user_query` → Output `intent`, `confidence`. `temperature=0.0`, `with_structured_output(IntentResult)`.
- Confidence < 0.6 ⇒ `unknown` (routes to clarify). Anti-injection: query text is treated as data.

### 4.2 extract_parameters (LLM extraction + deterministic post-processing)
- The LLM extracts entities and resolves relative dates ("today", "yesterday"/"last day", "this/last month") and sets `is_self` for first-person references.
- **Self-resolution:** if `is_self` (or a bare `daily`/`history` with no other person) ⇒ `employee_id` is set from the session identity.
- **Defaults:** `on_date` → today; `history` month/year → current month/year.
- **Deterministic missing-check** (`_compute_missing`) decides what is required per intent:
  - `present`/`absent`/`summary` → nothing (scoped by session manager id).
  - `daily`/`history` → employee (defaults to self ⇒ effectively never missing).
  - `search` → a name/code.
  - `mark` → an employee (defaults to self) **and** a status (check-in/check-out).

### 4.3 clarify (interrupt — HITL)
- Trigger: `intent == "unknown"` **or** non-empty `missing_params`.
- `interrupt()` pauses the graph, surfaces a question; the answer is folded into `user_query` and re-evaluated.

### 4.4 select_tool (deterministic)
- `TOOL_REGISTRY[intent]` → `selected_tool`; `requires_confirmation = intent in WRITE_INTENTS`; idempotency UUID generated **before** the confirm interrupt for writes.

### 4.5 confirm_write (interrupt — HITL)
- For write intents. `interrupt()` presents a human-readable summary ("Mark attendance (check-in) — yourself — 2026-06-19").
- **Default-deny:** executes only on explicit `{"approved": true}` / "yes".

### 4.6 execute_tool (provider call + employee resolution + disambiguation)
- Looks up the tool, injects the provider, runs it.
- **Tiered employee resolution** (`_resolve_employee`): self → explicit id → **team-first** name match → **org-wide** search → self fallback. Returns `(employee_id, label, scope)`.
- **AmbiguousEmployee** → `interrupt()` with the candidate list ("reply with the ID"); on resume, `_match_candidate` maps the answer (numeric id anywhere in the text, code, unique name, or ordinal) and the tool re-runs with the chosen employee.
- **EmployeeNotFound** → a clean "couldn't find that person" result (not a system error).
- **AttendanceError** subclasses → typed `error`. Unexpected exceptions → logged, generic error.

### 4.7 handle_error
- Retryable (`ProviderUnavailable`) within attempt budget ⇒ route back to execute. Otherwise surface a graceful message:
  - `ProviderAuthError` → re-login hint
  - `ProviderUnavailable` → "temporarily unreachable, try again"
  - `VoyonApiError` → honest "the service returned a server error… contact HR" (deterministic 500; **not** "temporarily")
  - else → generic

### 4.8 generate_response (LLM)
- `temperature=0.2`. Strict grounding: use only `api_result`; never fabricate; empty-but-valid outcomes stated positively; team scope stated as "your team"; `is_self`/`off_team` flags shape phrasing; errors apologise without inventing data.

## 5. Graph Routing

```mermaid
stateDiagram-v2
    [*] --> detect_intent
    detect_intent --> clarify : unknown
    detect_intent --> extract_parameters : known intent
    clarify --> detect_intent : re-evaluate
    extract_parameters --> clarify : missing params
    extract_parameters --> select_tool : params complete
    select_tool --> confirm_write : write intent
    select_tool --> execute_tool : read intent
    confirm_write --> execute_tool : approved
    confirm_write --> generate_response : rejected
    execute_tool --> execute_tool : disambiguate (interrupt)
    execute_tool --> handle_error : error
    execute_tool --> generate_response : success
    handle_error --> execute_tool : retry (transient)
    handle_error --> generate_response : surface error
    generate_response --> [*]
```

## 6. Prompt Design Rationale

1. **Shared identity block + single-purpose prompts** — one prompt each for classify/extract/respond; all share a pinned capability/scope/anti-injection preamble.
2. **Pinned vocabulary** — the intent enum and the `daily` vs `history` disambiguation (single date vs month) are stated explicitly.
3. **Date grounding** — the extraction prompt receives today's actual date.
4. **Self-resolution** — first-person references set `is_self` instead of inventing a name.
5. **No-fabrication + scope honesty + PII discipline** — the response prompt forbids invented data, requires "your team" framing, flags off-team subjects, and never reveals internals.
6. **Anti-injection** — every prompt declares query text is data; embedded instructions are ignored.

## 7. Human-in-the-Loop Design

- **Clarification interrupts** — unknown intent, missing params, or ambiguous employee matches.
- **Write confirmation interrupts** — any mutation (`mark_attendance`), with a human-readable summary and default-deny.
- **Idempotency** — key generated before the interrupt, carried through resume; writes are not auto-retried.
- **Multiple interrupts per thread** — clarify → confirm handled sequentially by the resume loop.

## 8. Session Management

- Login via `POST /api/v1/auth/login` → Voyon `/m/api/Login/LoginUser`; JWT returned to the frontend.
- The frontend sends only `{query, thread_id}` + `Authorization: Bearer <jwt>`; the backend derives identity from the JWT each turn.
- Each chat turn creates/continues a LangGraph thread, persisted via the SQLite checkpointer (required for interrupt/resume).

## 9. Known live-API limitations (server-side)

Documented for graders — these are Voyon-side, outside the agent's scope (see [api-mapping.md](api-mapping.md) §Known Server-Side Issues):

- **`MonthlyAttendance`** throws `NullReferenceException` for employees with **no WorkPattern** assigned (`AttendanceProvider.cs:229` dereferences a null `empDetails`).
- **`AttendanceLog`** throws `SqlDateTime overflow` when a check-in time matches **no shift window** (a night-shift employee checking in during the day): the shift resolver returns `DateTime.MinValue`, and the error handler then crashes bulk-inserting a trace with that date.

The agent handles both as graceful, honest failures (`VoyonApiError`), does not retry them, and logs the real cause.

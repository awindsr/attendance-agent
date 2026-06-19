"""Graph nodes — each is a small function ``state → dict`` (merged into state).

Node responsibilities:
  1. detect_intent      — LLM classifies query → Intent
  2. extract_parameters — LLM extracts entities, resolves dates, reports missing
  3. clarify            — interrupt: pause, surface question, resume
  4. select_tool        — deterministic: intent → TOOL_REGISTRY lookup
  5. confirm_write      — interrupt: human confirms write operation
  6. execute_tool       — call the tool, handle errors
  7. handle_error       — retry-vs-surface decision
  8. generate_response  — LLM phrases final answer from api_result
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import date
from functools import partial
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.types import interrupt

from voyon_agent.agent.prompts import (
    CLARIFICATION_TEMPLATE,
    CONFIRMATION_TEMPLATE,
    EXTRACTION_SYSTEM,
    INTENT_SYSTEM,
    RESPONSE_SYSTEM,
)
from voyon_agent.agent.schemas import ExtractedParameters, IntentResult
from voyon_agent.agent.tools import TOOL_REGISTRY, WRITE_INTENTS
from voyon_agent.domain.errors import (
    AmbiguousEmployee,
    AttendanceError,
    EmployeeNotFound,
)
from voyon_agent.llm import get_llm
from voyon_agent.providers.base import AttendanceProvider

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Node 1: Intent Detection (LLM, structured output)
# ---------------------------------------------------------------------------

def _recent_history(messages: list[Any], limit: int = 6) -> str:
    """Render the last few real user/assistant turns as a plain transcript.

    Gives the intent and extraction nodes the conversational context needed to
    resolve follow-ups ("what about Greeshma?", "today's attendance") that only
    make sense relative to earlier turns.
    """
    turns: list[str] = []
    for m in messages:
        content = getattr(m, "content", "")
        if not content:
            continue
        role = getattr(m, "type", "")
        if role == "human":
            turns.append(f"User: {content}")
        elif role == "ai":
            turns.append(f"Assistant: {content}")
    return "\n".join(turns[-limit:])


async def detect_intent(state: dict[str, Any]) -> dict[str, Any]:
    """Classify the user's query into one of the known intents."""
    llm = get_llm(temperature=0.0).with_structured_output(IntentResult)

    # Prior turns (the current query is the last message, so exclude it).
    history = _recent_history(state.get("messages", [])[:-1])
    user_block = state["user_query"]
    if history:
        user_block = f"Recent conversation:\n{history}\n\nCurrent message: {state['user_query']}"

    result: IntentResult = await llm.ainvoke([
        {"role": "system", "content": INTENT_SYSTEM},
        {"role": "user", "content": user_block},
    ])
    logger.info("Intent detected: %s (confidence=%.2f)", result.intent, result.confidence)

    # Low confidence → treat as unknown to trigger clarification
    intent = result.intent if result.confidence >= 0.6 else "unknown"

    return {"intent": intent}


# ---------------------------------------------------------------------------
# Node 2: Parameter Extraction (LLM, structured output)
# ---------------------------------------------------------------------------

async def extract_parameters(state: dict[str, Any]) -> dict[str, Any]:
    """Extract entities, resolve "self", default dates, and compute missing params.

    The set of *required* parameters is decided deterministically here (not by
    the LLM) so the clarification path is predictable and testable.  The LLM is
    used only to pull entities and resolve relative dates out of the free text.
    """
    today = date.today()
    intent = state.get("intent", "unknown")
    system_prompt = EXTRACTION_SYSTEM.format(today=today.isoformat())

    llm = get_llm(temperature=0.0).with_structured_output(ExtractedParameters)
    history = _recent_history(state.get("messages", [])[:-1])
    context = f"Intent: {intent}\nQuery: {state['user_query']}"
    if history:
        context = f"Recent conversation:\n{history}\n\n{context}"
    result: ExtractedParameters = await llm.ainvoke([
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": context},
    ])

    params: dict[str, Any] = {}
    if result.employee_name:
        params["employee_name"] = result.employee_name
    if result.employee_id:
        params["employee_id"] = result.employee_id
    if result.employee_code:
        params["employee_code"] = result.employee_code
    # Validate the date; fall back to today if the model returned a non-ISO value.
    params["on_date"] = _safe_iso_date(result.on_date, today)
    if result.month:
        params["month"] = result.month
    if result.year:
        params["year"] = result.year
    # Normalise the write direction. The AttendanceLog endpoint ONLY supports
    # check-in / check-out — statuses like "absent"/"present"/"leave" are not
    # markable here, so they normalise to None and trigger a clarification.
    if result.status:
        norm = _normalise_status(result.status)
        if norm:
            params["status"] = norm

    self_employee_id = state.get("employee_id") or 0

    # --- Resolve "self" → the caller's own employee id (from the JWT) ---------
    references_other = bool(
        params.get("employee_name") or params.get("employee_id") or params.get("employee_code")
    )
    if result.is_self and self_employee_id:
        params["employee_id"] = self_employee_id
        params["is_self"] = True
        params.pop("employee_name", None)
        params.pop("employee_code", None)
    elif intent in ("daily", "history") and not references_other and self_employee_id:
        # "show my attendance" / bare "attendance history" → default to self.
        params["employee_id"] = self_employee_id
        params["is_self"] = True

    # --- Defaults for month/year on history ----------------------------------
    if intent == "history":
        params.setdefault("month", today.month)
        params.setdefault("year", today.year)

    # --- Deterministic required-parameter check ------------------------------
    missing = _compute_missing(intent, params, self_employee_id)

    # Team views (present/absent/summary) are reported PER DAY — there is no
    # monthly team endpoint. If the user asked for a month/period (a month was
    # extracted but no specific day), don't silently answer "today": clarify.
    if intent in ("present", "absent", "summary") and result.month and not result.on_date:
        missing = ["team_period"]

    # PII discipline: log keys and counts, not employee names.
    logger.info(
        "Params for intent=%s: keys=%s is_self=%s missing=%s",
        intent, sorted(params.keys()), params.get("is_self", False), missing,
    )

    return {
        "parameters": params,
        "missing_params": missing,
    }


def _safe_iso_date(value: str | None, today: date) -> str:
    """Return a valid ISO date string, defaulting to today on missing/garbage."""
    if not value:
        return today.isoformat()
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except (ValueError, TypeError):
        return today.isoformat()


def _normalise_status(raw: str) -> str | None:
    """Map free-text status to 'check-in'/'check-out', or None if unsupported.

    The mobile write endpoint only records check-in/check-out. 'absent',
    'present', 'leave', etc. are NOT markable and return None so the agent asks
    the user which of the two supported actions they meant.
    """
    s = (raw or "").strip().lower()
    if "out" in s:
        return "check-out"
    if "in" in s:  # check-in, checkin, "in for the day"
        return "check-in"
    return None


def _compute_missing(intent: str, params: dict[str, Any], self_employee_id: int) -> list[str]:
    """Return the list of required-but-absent parameter names for an intent."""
    has_employee = bool(
        params.get("employee_id") or params.get("employee_name") or params.get("employee_code")
    )

    if intent == "search":
        return [] if has_employee else ["employee_name"]

    if intent == "mark":
        missing: list[str] = []
        if not has_employee and not self_employee_id:
            missing.append("employee_name")
        if not params.get("status"):
            missing.append("status")
        return missing

    if intent in ("daily", "history"):
        # Employee defaults to self upstream; only missing if we truly have none.
        return [] if (has_employee or self_employee_id) else ["employee_name"]

    # present / absent / summary are scoped by the session manager id — nothing
    # the user must supply.
    return []


# ---------------------------------------------------------------------------
# Node 3: Clarification (interrupt — HITL, read path)
# ---------------------------------------------------------------------------

async def clarify(state: dict[str, Any]) -> dict[str, Any]:
    """Pause the graph and ask the user for missing information."""
    missing = state.get("missing_params", [])
    intent = state.get("intent", "unknown")

    if intent == "unknown":
        question = (
            "I'm not sure I understood your question. I can help with:\n"
            "• Who is present/absent today\n"
            "• Attendance summary for today\n"
            "• Listing your team / who reports to you\n"
            "• A person's attendance for a day, or their monthly history\n"
            "• Searching for an employee\n"
            "• Marking attendance (check-in/check-out)\n\n"
            "Could you rephrase your question?"
        )
    elif missing:
        param_descriptions = {
            "employee_name": "Which employee are you asking about?",
            "employee_id": "What is the employee ID?",
            "month": "Which month? (e.g. June, or 6)",
            "year": "Which year?",
            "on_date": "For which date?",
            "status": "I can record a check-in or a check-out — which one? (I can't mark someone 'absent' or 'on leave' here.)",
            "team_period": (
                "Team attendance is reported per day, not for a whole month. "
                "Which date would you like the summary for? "
                "(For a monthly breakdown, ask for a specific employee's attendance history instead.)"
            ),
        }
        questions = [param_descriptions.get(p, f"Please provide: {p}") for p in missing]
        question = "\n".join(f"• {q}" for q in questions)
    else:
        question = "Could you provide more details about what you need?"

    formatted = CLARIFICATION_TEMPLATE.format(question=question)

    # Interrupt — graph pauses here, resumes with human's answer
    answer = interrupt({"type": "clarification", "question": formatted})

    # On resume, fold the answer back into the query for re-extraction
    return {
        "user_query": f"{state.get('user_query', '')} {answer}",
        "messages": [HumanMessage(content=str(answer))],
        "missing_params": [],  # clear so we re-evaluate
    }


# ---------------------------------------------------------------------------
# Node 4: Tool Selection (deterministic)
# ---------------------------------------------------------------------------

def select_tool(state: dict[str, Any]) -> dict[str, Any]:
    """Map intent → tool name.  Pure function, no LLM."""
    intent = state.get("intent", "unknown")
    tool_name = intent if intent in TOOL_REGISTRY else None

    # Build tool args from extracted parameters
    tool_args = dict(state.get("parameters", {}))

    # For write intents, generate an idempotency key BEFORE the interrupt
    if intent in WRITE_INTENTS:
        tool_args["idempotency_key"] = str(uuid.uuid4())

    logger.info("Selected tool: %s (requires_confirmation=%s)", tool_name, intent in WRITE_INTENTS)

    return {
        "selected_tool": tool_name,
        "requires_confirmation": intent in WRITE_INTENTS,
        "tool_args": tool_args,
    }


# ---------------------------------------------------------------------------
# Node 5: Write Confirmation (interrupt — HITL, write path)
# ---------------------------------------------------------------------------

async def confirm_write(state: dict[str, Any]) -> dict[str, Any]:
    """Pause the graph and ask the user to confirm a write operation."""
    tool_args = state.get("tool_args", {})
    intent = state.get("intent", "mark")

    # Build a human-readable summary of the action
    if tool_args.get("is_self") or tool_args.get("employee_id") == state.get("employee_id"):
        emp = "yourself"
    else:
        emp = tool_args.get("employee_name") or f"employee #{tool_args.get('employee_id', 'unknown')}"
    action_date = tool_args.get("on_date", date.today().isoformat())
    status = tool_args.get("status", "check-in")

    details = (
        f"• **Employee:** {emp}\n"
        f"• **Date:** {action_date}\n"
        f"• **Action:** {status}"
    )
    message = CONFIRMATION_TEMPLATE.format(action=f"Mark attendance ({status})", details=details)

    # Interrupt — graph pauses, resumes with approval/rejection
    decision = interrupt({
        "type": "confirm",
        "action": intent,
        "details": tool_args,
        "message": message,
    })

    approved = bool(decision and (
        (isinstance(decision, dict) and decision.get("approved"))
        or (isinstance(decision, str) and decision.lower() in ("yes", "y", "approve", "confirm"))
    ))

    logger.info("Write confirmation: approved=%s", approved)
    return {"confirmed": approved}


# ---------------------------------------------------------------------------
# Node 6: Tool Execution (calls provider)
# ---------------------------------------------------------------------------

def _match_candidate(candidates: list, answer: str):
    """Map a user's disambiguation answer to one of the candidate employees.

    Robust to the user pasting back a full option label like
    ``"Greeshma (ID: 1074, Dept: ByCycle)"`` — the numeric id is extracted and
    matched first, since same-named people can ONLY be told apart by id.

    Resolution order: explicit id (anywhere in the text) → employee code →
    exact name → unique name containment (either direction) → single-digit
    ordinal ("2"). Returns the chosen ``Employee`` or ``None`` if not unique.
    """
    ans = (answer or "").strip().lower()
    if not ans:
        return None

    # 1) Any numeric id appearing in the answer that matches a candidate id.
    nums = {int(n) for n in re.findall(r"\d+", ans)}
    id_hits = [c for c in candidates if c.employee_id in nums]
    if len(id_hits) == 1:
        return id_hits[0]
    # If multiple ids matched (e.g. the answer contained several), bail to avoid
    # guessing — better to re-ask than mark the wrong person.
    if len(id_hits) > 1:
        return None

    # 2) Employee badge code.
    for c in candidates:
        if c.employee_code and c.employee_code.lower() in ans:
            return c

    # 3) Exact name — only if it identifies a single candidate (same-named
    #    people can't be told apart by name, so stay ambiguous and re-ask).
    exact = [c for c in candidates if ans == c.name.lower()]
    if len(exact) == 1:
        return exact[0]

    # 4) Name containment, either direction, must be unique.
    name_hits = [
        c for c in candidates
        if c.name.lower() in ans or ans in c.name.lower()
    ]
    if len(name_hits) == 1:
        return name_hits[0]

    # 5) Ordinal pick ("1", "2", …) when the whole answer is a small index.
    if ans.isdigit():
        idx = int(ans) - 1
        if 0 <= idx < len(candidates):
            return candidates[idx]

    return None


def make_execute_tool(provider: AttendanceProvider):
    """Factory that injects the provider into the execute node via closure."""

    async def execute_tool(state: dict[str, Any]) -> dict[str, Any]:
        """Look up the tool, call it, write api_result or error."""
        tool_name = state.get("selected_tool")
        if not tool_name or tool_name not in TOOL_REGISTRY:
            return {
                "error": {
                    "type": "no_tool",
                    "message": "No appropriate tool found for this query.",
                    "retryable": False,
                    "attempts": 0,
                },
            }

        tool_fn = TOOL_REGISTRY[tool_name]
        token = state.get("voyon_token", "")
        args = state.get("tool_args", {})

        try:
            result = await tool_fn(provider, token, args, state)
            logger.info("Tool %s executed successfully", tool_name)
            return {
                "api_result": result,
                "error": None,
            }
        except AmbiguousEmployee as exc:
            # Pause for disambiguation, then re-run the tool with the chosen
            # employee in this same node (interrupt() replays the node on resume).
            candidates = [
                f"• {c.name} (ID: {c.employee_id}, Dept: {c.department or 'N/A'})"
                for c in exc.candidates[:10]
            ]
            question = (
                "Multiple employees matched your query. Which one did you mean? "
                "Reply with the ID number.\n" + "\n".join(candidates)
            )
            answer = interrupt({"type": "clarification", "question": question})

            chosen = _match_candidate(exc.candidates, str(answer))
            if chosen is None:
                # Couldn't map the answer to a candidate — surface gently.
                return {
                    "api_result": {
                        "error": "I couldn't match your choice to one of the listed people.",
                    },
                    "error": None,
                }
            resolved_args = {
                **args,
                "employee_id": chosen.employee_id,
                "is_self": False,
            }
            resolved_args.pop("employee_name", None)
            resolved_args.pop("employee_code", None)
            try:
                result = await tool_fn(provider, token, resolved_args, state)
                return {"api_result": result, "error": None, "tool_args": resolved_args}
            except AttendanceError as exc2:
                return {
                    "error": {
                        "type": type(exc2).__name__,
                        "message": exc2.message,
                        "retryable": exc2.retryable,
                        "attempts": 1,
                    },
                }
        except EmployeeNotFound as exc:
            return {
                "api_result": {"error": exc.message, "count": 0},
                "error": None,  # Not a system error — valid empty outcome
            }
        except AttendanceError as exc:
            logger.warning("Tool %s failed: %s (retryable=%s)", tool_name, exc, exc.retryable)
            prev_error = state.get("error") or {}
            attempts = prev_error.get("attempts", 0) + 1
            return {
                "error": {
                    "type": type(exc).__name__,
                    "message": exc.message,
                    "retryable": exc.retryable,
                    "attempts": attempts,
                },
            }
        except Exception as exc:
            logger.exception("Unexpected error in tool %s", tool_name)
            return {
                "error": {
                    "type": "UnexpectedError",
                    "message": str(exc),
                    "retryable": False,
                    "attempts": 1,
                },
            }

    return execute_tool


# ---------------------------------------------------------------------------
# Node 7: Error Handling
# ---------------------------------------------------------------------------

async def handle_error(state: dict[str, Any]) -> dict[str, Any]:
    """Decide retry-vs-surface based on error type and attempt count."""
    error = state.get("error", {})
    if not error:
        return {}

    error_type = error.get("type", "Unknown")
    retryable = error.get("retryable", False)
    attempts = error.get("attempts", 0)
    max_retries = 2

    if retryable and attempts <= max_retries:
        logger.info("Retrying after %s (attempt %d/%d)", error_type, attempts, max_retries)
        # Route back to execute_tool via the graph's conditional edge
        return {"error": error}  # keep error state for retry tracking

    # Not retryable or max retries exceeded — surface gracefully
    if error_type == "ProviderAuthError":
        msg = "There seems to be an authentication issue. Please try logging in again."
    elif error_type == "ProviderUnavailable":
        msg = "The attendance service is temporarily unreachable. Please try again shortly."
    elif error_type == "VoyonApiError":
        # A deterministic server-side rejection (not transient). Give an honest,
        # intent-aware message that points to the working alternative where one
        # exists. The raw cause stays in the logs, not the reply.
        intent = state.get("intent", "")
        if intent == "history":
            msg = (
                "I couldn't load the monthly attendance history for that employee — "
                "the attendance service returned an error (this can happen when the "
                "employee's work schedule isn't fully configured on their record). "
                "I can still show their attendance for a specific day if you'd like."
            )
        elif intent == "mark":
            msg = (
                "I couldn't record that attendance — the service returned an error. "
                "This often happens when marking outside the assigned shift window; "
                "please try within your shift hours or contact HR if it persists."
            )
        else:
            msg = (
                "The attendance service couldn't complete that action — it returned a "
                "server error. Please try again later or contact HR if it persists."
            )
    elif error_type == "no_tool":
        msg = "I'm not sure how to help with that. I can assist with attendance queries, history lookups, and marking attendance."
    else:
        msg = "Something went wrong while processing your request. Please try again."

    return {
        "api_result": {"error": msg},
        "error": None,  # clear so generate_response handles it
    }


# ---------------------------------------------------------------------------
# Node 8: Response Generation (LLM)
# ---------------------------------------------------------------------------

async def generate_response(state: dict[str, Any]) -> dict[str, Any]:
    """Generate a natural-language response from the API result."""
    api_result = state.get("api_result")
    intent = state.get("intent", "unknown")

    # If write was rejected
    if state.get("requires_confirmation") and state.get("confirmed") is False:
        return {
            "final_response": "Understood — the action has been cancelled. No changes were made.",
            "messages": [AIMessage(content="Action cancelled by user.")],
        }

    # No result at all (shouldn't happen but be safe)
    if api_result is None:
        return {
            "final_response": "I wasn't able to process your request. Could you try rephrasing?",
            "messages": [AIMessage(content="No result available.")],
        }

    # Format the result for the LLM
    result_str = json.dumps(api_result, indent=2, default=str)
    system_prompt = RESPONSE_SYSTEM.format(intent=intent, api_result=result_str)

    llm = get_llm(temperature=0.2)
    response = await llm.ainvoke([
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": state.get("user_query", "")},
    ])

    final_text = response.content if hasattr(response, "content") else str(response)
    logger.info("Response generated for intent=%s", intent)

    return {
        "final_response": final_text,
        "messages": [AIMessage(content=final_text)],
    }

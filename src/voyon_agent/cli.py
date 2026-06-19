"""CLI entry point — interactive attendance agent in the terminal.

Usage:
    python -m voyon_agent.cli

The CLI builds the graph once, creates a session, and loops:
  1. Read a query from stdin
  2. Run a turn through the graph
  3. Handle interrupts (clarification / confirmation) inline
  4. Print the final response
"""

from __future__ import annotations

import asyncio
import logging
import sys
import uuid

from voyon_agent.config import get_settings
from voyon_agent.logging_setup import setup_logging

logger = logging.getLogger(__name__)


async def _run_cli() -> None:
    """Main CLI loop."""
    settings = get_settings()
    setup_logging(level=settings.log_level)

    print("\n╔══════════════════════════════════════════════════╗")
    print("║   Voyon Folks AI Attendance Agent                ║")
    print("║   Type your question or 'quit' to exit.          ║")
    print("╚══════════════════════════════════════════════════╝\n")

    # --- Build provider and graph ---
    from voyon_agent.providers.factory import build_provider

    provider = build_provider(settings)

    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    checkpointer = AsyncSqliteSaver.from_conn_string(settings.checkpoint_db_path)

    from voyon_agent.agent.graph import build_graph

    graph = build_graph(provider, checkpointer=checkpointer)

    # --- Login ---
    token = ""
    employee_id = 0
    company_id = 0

    print("Please log in to Voyon HRMS:")
    username = input("  Username: ").strip()
    password = input("  Password: ").strip()

    try:
        login_result = await provider.login(username, password)
        token = login_result.token
        employee_id = login_result.employee_id or 0
        company_id = login_result.company_id
        print(f"\n✓ Logged in as {login_result.short_name}\n")
    except Exception as exc:
        print(f"\n✗ Login failed: {exc}")
        print("  Continuing in limited mode (no live API calls).\n")

    mgr_id = settings.voyon_manager_employee_id or employee_id
    thread_id = str(uuid.uuid4())

    # --- Chat loop ---
    while True:
        try:
            query = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye!")
            break

        if not query:
            continue
        if query.lower() in ("quit", "exit", "q"):
            print("Goodbye!")
            break

        config = {"configurable": {"thread_id": thread_id}}
        state = {
            "user_query": query,
            "messages": [],
            "voyon_token": token,
            "employee_id": employee_id,
            "company_id": company_id,
            "manager_employee_id": mgr_id,
        }

        try:
            result = await graph.ainvoke(state, config)

            # Handle interrupts (clarification / confirmation)
            while "__interrupt__" in result and result["__interrupt__"]:
                interrupt_data = result["__interrupt__"][0]
                payload = interrupt_data.value if hasattr(interrupt_data, "value") else interrupt_data

                if isinstance(payload, dict):
                    prompt_text = payload.get("question") or payload.get("message") or str(payload)
                else:
                    prompt_text = str(payload)

                print(f"\nAgent: {prompt_text}")
                human_input = input("You: ").strip()

                # For confirmations, parse yes/no
                if isinstance(payload, dict) and payload.get("type") == "confirm":
                    resume_value = {"approved": human_input.lower() in ("yes", "y", "approve", "confirm")}
                else:
                    resume_value = human_input

                from langgraph.types import Command

                result = await graph.ainvoke(Command(resume=resume_value), config)

            # Print final response
            final = result.get("final_response", "I couldn't process that request.")
            print(f"\nAgent: {final}\n")

        except Exception as exc:
            logger.exception("Error processing query")
            print(f"\nAgent: Sorry, something went wrong: {exc}\n")

    # Cleanup
    if hasattr(provider, "aclose"):
        await provider.aclose()


def main() -> None:
    """Entry point for ``voyon-agent`` console script."""
    asyncio.run(_run_cli())


if __name__ == "__main__":
    main()

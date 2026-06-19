"""FastAPI application — the main API entry point.

Lifespan:
  - Build the provider (real or fake based on APP_ENV)
  - Build and compile the LangGraph with a checkpointer
  - Initialize logging and observability

Run:
  ``uvicorn voyon_agent.api.server:app --reload``
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from voyon_agent.api.middleware import ExceptionHandlerMiddleware, RequestIdMiddleware
from voyon_agent.api.v1.router import router as v1_router
from voyon_agent.config import get_settings
from voyon_agent.logging_setup import setup_logging

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):  # type: ignore[no-untyped-def]
    """Application lifespan — startup and shutdown logic."""
    settings = get_settings()
    setup_logging(level=settings.log_level)
    logger.info("Starting Voyon Attendance Agent API (env=%s)", settings.app_env.value)

    # --- Build provider ---
    from voyon_agent.providers.factory import build_provider

    provider = build_provider(settings)
    app.state.provider = provider
    app.state.settings = settings

    # --- Build graph with checkpointer ---
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    async with AsyncSqliteSaver.from_conn_string(settings.checkpoint_db_path) as checkpointer:
        from voyon_agent.agent.graph import build_graph

        app.state.graph = build_graph(provider, checkpointer=checkpointer)
        logger.info("Agent graph compiled successfully.")

        yield  # --- App is running ---

    # --- Shutdown ---
    if hasattr(provider, "aclose"):
        await provider.aclose()
    logger.info("Voyon Attendance Agent API shut down.")


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

app = FastAPI(
    title="Voyon Attendance Agent API",
    description=(
        "AI-powered Attendance Agent for Voyon Folks HRMS.  "
        "Uses LangGraph for orchestration and real Voyon APIs for live data."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

# --- Middleware (order matters: outermost first) ---
app.add_middleware(ExceptionHandlerMiddleware)
app.add_middleware(RequestIdMiddleware)

settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# --- Routes ---
app.include_router(v1_router)


@app.get("/", include_in_schema=False)
async def root():
    """Root redirect to API docs."""
    from fastapi.responses import RedirectResponse

    return RedirectResponse(url="/docs")

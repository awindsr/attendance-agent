"""OpenTelemetry tracing — exports spans to Azure Application Insights.

Two pillars:
  1. Structured JSON logs with ``thread_id`` correlation (see ``logging_setup.py``)
  2. Distributed tracing via OpenTelemetry, attached to the LangGraph as a callback

Tracing is a no-op when ``APPLICATIONINSIGHTS_CONNECTION_STRING`` is absent,
so local dev runs don't require Azure.
"""

from __future__ import annotations

import logging
from typing import Any

from voyon_agent.config import get_settings

logger = logging.getLogger(__name__)


def get_tracer_callback() -> Any | None:
    """Return an OTel tracer callback for LangGraph, or ``None`` if not configured.

    Usage::

        tracer = get_tracer_callback()
        if tracer:
            graph = graph.with_config({"callbacks": [tracer]})

    Returns ``None`` when ``APPLICATIONINSIGHTS_CONNECTION_STRING`` is not set.
    """
    settings = get_settings()

    if not settings.applicationinsights_connection_string:
        logger.info("No Application Insights connection string; tracing disabled.")
        return None

    try:
        from azure.monitor.opentelemetry import configure_azure_monitor

        configure_azure_monitor(
            connection_string=settings.applicationinsights_connection_string,
        )
        logger.info("Azure Monitor OpenTelemetry tracing configured.")

        # Try to get the LangChain Azure AI tracer if available
        try:
            from langchain_azure_ai.callbacks import AzureOpenTelemetryCallbackHandler

            return AzureOpenTelemetryCallbackHandler()
        except ImportError:
            logger.info("langchain-azure-ai not installed; using base OTel only.")
            return None

    except ImportError:
        logger.warning(
            "azure-monitor-opentelemetry not installed; tracing disabled. "
            "Install with: pip install azure-monitor-opentelemetry"
        )
        return None
    except Exception:
        logger.exception("Failed to configure Azure Monitor tracing")
        return None

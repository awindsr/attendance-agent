"""LLM factory — Azure AI Foundry gpt-4.1-mini via OpenAI-compatible endpoint.

A factory so the model is swappable and the rest of the code is Azure-agnostic.
Supports both Entra ID (``DefaultAzureCredential``) and API-key fallback.
"""

from __future__ import annotations

from functools import lru_cache

from langchain_openai import ChatOpenAI

from voyon_agent.config import get_settings


@lru_cache
def _token_provider():  # type: ignore[no-untyped-def]
    """Create a bearer-token provider for Entra ID auth."""
    from azure.identity import DefaultAzureCredential, get_bearer_token_provider

    settings = get_settings()
    return get_bearer_token_provider(
        DefaultAzureCredential(), settings.azure_ai_scope,
    )


def get_llm(temperature: float = 0.0, **kwargs) -> ChatOpenAI:  # type: ignore[no-untyped-def]
    """Return a configured ``ChatOpenAI`` instance for the Foundry deployment.

    Parameters
    ----------
    temperature:
        0.0 for classification/extraction (deterministic);
        slightly higher for response generation (natural phrasing).
    **kwargs:
        Forwarded to ``ChatOpenAI``.
    """
    settings = get_settings()

    # If API key provided, use it directly; else use Entra ID token provider.
    api_key = settings.azure_openai_api_key
    if not api_key:
        api_key = _token_provider()  # type: ignore[assignment]

    return ChatOpenAI(
        model=settings.azure_openai_deployment,
        base_url=settings.azure_openai_endpoint,
        api_key=api_key,  # type: ignore[arg-type]
        temperature=temperature,
        max_retries=2,
        timeout=30,
        **kwargs,
    )

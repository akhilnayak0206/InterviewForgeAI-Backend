"""
Workflow LLM Factory
=====================

Provides a single function `get_workflow_llm()` that returns a LangChain
BaseChatModel configured from application settings.

WHY THIS EXISTS:
    Workflow nodes should not know which LLM provider is being used.
    They call `get_workflow_llm()` and get a model back. When you change
    LLM_PROVIDER in .env, no node code changes.

    This mirrors the existing `app/core/providers.py` pattern but returns
    a LangChain-compatible model instead of a raw streaming provider.

PROVIDER SUPPORT:
    - "openai"    → ChatOpenAI (also works for Groq, OpenRouter, etc.)
    - "anthropic" → ChatAnthropic (requires `langchain-anthropic` package)
"""

from __future__ import annotations

import logging
from functools import lru_cache

from langchain_anthropic import ChatAnthropic
from langchain_openai import ChatOpenAI
from openai import APIError

from app.core.config import settings

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def get_workflow_llm():
    """
    Return a LangChain chat model configured from application settings.

    Cached so the same instance is reused across all nodes and requests.
    Thread-safe — LangChain models use httpx connection pooling internally.
    """

    provider = settings.LLM_PROVIDER.lower()

    if provider == "openai":
        fallback_model = settings.OPENAI_FALLBACK_MODEL

        def build(model: str, **options) -> ChatOpenAI:
            return ChatOpenAI(
                model=model,
                api_key=settings.OPENAI_API_KEY,
                temperature=settings.OPENAI_TEMPERATURE,
                max_tokens=settings.OPENAI_MAX_TOKENS,
                base_url="https://api.groq.com/openai/v1",
                **options,
            )

        if fallback_model:
            # No retries on the first model: the SDK would wait up to a minute at a
            # rate limit, while the second model can answer now.
            llm = build(settings.OPENAI_MODEL, max_retries=0).with_fallbacks(
                [build(fallback_model)], exceptions_to_handle=(APIError,)
            )
        else:
            llm = build(settings.OPENAI_MODEL)
        logger.info(
            "Workflow LLM initialized | provider=openai | model=%s | fallback=%s",
            settings.OPENAI_MODEL,
            fallback_model,
        )
        return llm

    if provider == "anthropic":
        if not settings.ANTHROPIC_API_KEY:
            raise ValueError(
                "ANTHROPIC_API_KEY is required when LLM_PROVIDER=anthropic"
            )

        llm = ChatAnthropic(
            model=settings.ANTHROPIC_MODEL,
            api_key=settings.ANTHROPIC_API_KEY,
            temperature=settings.OPENAI_TEMPERATURE,
            max_tokens=settings.OPENAI_MAX_TOKENS,
        )
        logger.info(
            "Workflow LLM initialized | provider=anthropic | model=%s",
            settings.ANTHROPIC_MODEL,
        )
        return llm

    raise ValueError(
        f"Unsupported LLM_PROVIDER: '{settings.LLM_PROVIDER}'. "
        f"Supported: 'openai', 'anthropic'"
    )

"""How workflow steps talk to the AI.

Steps call ask() or ask_for(). They do not know which provider or model answers:
that comes from the settings.

    ask(prompt)               a text, checked to be usable
    ask_for(Shape, prompt)    an object in that shape (see contracts.py)

Both take simple=True for easy reading tasks. These go to OPENAI_SIMPLE_MODEL when it is
set. Groq counts its limits per model, so this also leaves more room for the main model.

What happens when a call fails:
    refused or unreachable  -> the other model answers (if one is configured)
    unusable answer         -> asked once more
    still failing           -> the error stops the turn. Everything before it is saved
                               in the checkpoint, so "Try again" continues from here.

PROVIDERS (LLM_PROVIDER): "openai" (also Groq and other compatible APIs) or "anthropic".
"""

from __future__ import annotations

import logging
from functools import lru_cache

from langchain_anthropic import ChatAnthropic
from langchain_core.exceptions import OutputParserException
from langchain_core.language_models import BaseChatModel
from langchain_openai import ChatOpenAI
from openai import APIError, LengthFinishReasonError
from pydantic import BaseModel, ValidationError

from app.core.config import settings
from app.guardrails import BadAIOutput, clean_output

logger = logging.getLogger(__name__)

ATTEMPTS = 2
UNUSABLE = (BadAIOutput, OutputParserException, ValidationError, LengthFinishReasonError)


def _model(name: str, **options) -> BaseChatModel:
    if settings.LLM_PROVIDER.lower() == "anthropic":
        if not settings.ANTHROPIC_API_KEY:
            raise ValueError("ANTHROPIC_API_KEY is required when LLM_PROVIDER=anthropic")
        return ChatAnthropic(
            model=name,
            api_key=settings.ANTHROPIC_API_KEY,
            temperature=settings.OPENAI_TEMPERATURE,
            max_tokens=settings.OPENAI_MAX_TOKENS,
            timeout=settings.AI_TIMEOUT_SECONDS,
            **options,
        )
    return ChatOpenAI(
        model=name,
        api_key=settings.OPENAI_API_KEY,
        temperature=settings.OPENAI_TEMPERATURE,
        max_tokens=settings.OPENAI_MAX_TOKENS,
        timeout=settings.AI_TIMEOUT_SECONDS,
        base_url="https://api.groq.com/openai/v1",
        **options,
    )


def _model_names(simple: bool) -> list[str]:
    """The model to use and, after it, the one to fall back to."""
    provider = settings.LLM_PROVIDER.lower()
    if provider == "anthropic":
        return [settings.ANTHROPIC_MODEL]
    if provider != "openai":
        raise ValueError(
            f"Unsupported LLM_PROVIDER: '{settings.LLM_PROVIDER}'. Supported: 'openai', 'anthropic'"
        )
    names = [settings.OPENAI_MODEL, settings.OPENAI_FALLBACK_MODEL]
    if simple and settings.OPENAI_SIMPLE_MODEL:
        names.insert(0, settings.OPENAI_SIMPLE_MODEL)
    return list(dict.fromkeys(name for name in names if name))[:2]


@lru_cache(maxsize=16)
def get_workflow_llm(*, simple: bool = False, shape: type[BaseModel] | None = None):
    """The LangChain model for a task. Cached: it holds a pool of open connections."""

    def build(name: str, **options):
        model = _model(name, **options)
        return model.with_structured_output(shape, method="json_schema") if shape else model

    first, *others = _model_names(simple)
    if not others:
        return build(first)
    # No retries on the first model: the SDK would wait up to a minute at a rate limit,
    # while the second model can answer now.
    return build(first, max_retries=0).with_fallbacks(
        [build(name) for name in others], exceptions_to_handle=(APIError,)
    )


async def ask(prompt: str, *, simple: bool = False) -> str:
    """Ask for a text."""
    llm = get_workflow_llm(simple=simple)
    return await _usable(lambda: llm.ainvoke(prompt), lambda reply: clean_output(reply.text))


async def ask_for[Shape: BaseModel](shape: type[Shape], prompt: str, *, simple=False) -> Shape:
    """Ask for an object in a fixed shape."""
    llm = get_workflow_llm(simple=simple, shape=shape)

    def check(reply) -> Shape:
        if not isinstance(reply, shape):
            raise BadAIOutput(f"expected {shape.__name__}, got {type(reply).__name__}")
        return reply

    return await _usable(lambda: llm.ainvoke(prompt), check)


async def _usable(call, check):
    for attempt in range(1, ATTEMPTS + 1):
        try:
            return check(await call())
        except UNUSABLE as exc:
            logger.warning(
                "Unusable AI answer | attempt=%d/%d | %s", attempt, ATTEMPTS, type(exc).__name__
            )
            if attempt == ATTEMPTS:
                raise

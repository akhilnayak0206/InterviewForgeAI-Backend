"""Optional scores from Ragas, a library for measuring RAG systems.

    uv run --extra eval python -m app.evaluation run --ragas

faithfulness    splits the answer into claims and checks each one against the sources
context_recall  checks whether the sources contain what the reference answer says

Three more AI requests per question, so it is not part of a normal run. Ragas also has
context precision and answer relevancy; our own rules and judge cover these for less.
"""

from __future__ import annotations

import warnings

from openai import AsyncOpenAI

from app.core.config import settings


async def ragas_scores(question: dict, found: list[str], answer: str, model: str) -> dict:
    if not found:
        return {}
    try:
        from ragas.llms import llm_factory
        from ragas.metrics.collections import ContextRecall, Faithfulness
    except ImportError as exc:
        raise SystemExit("Ragas is not installed here. Use: uv run --extra eval ...") from exc

    # The client waits by itself when the provider's limit is reached.
    client = AsyncOpenAI(
        api_key=settings.OPENAI_API_KEY,
        base_url="https://api.groq.com/openai/v1",
        max_retries=8,
    )
    llm = llm_factory(model, client=client, max_tokens=4000)
    asked = {"user_input": question["question"], "retrieved_contexts": found}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        scores = {
            "ragas_faithfulness": await Faithfulness(llm=llm).ascore(**asked, response=answer)
        }
        if question["evidence"]:
            scores["ragas_context_recall"] = await ContextRecall(llm=llm).ascore(
                **asked, reference=question["reference"]
            )
    # An answer without any claim has no faithfulness: Ragas returns "not a number" then.
    return {name: float(s.value) for name, s in scores.items() if s.value == s.value}

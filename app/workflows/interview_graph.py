"""
Interview Workflow Graph — Production
======================================

This file defines the structure of the multi-turn interview workflow.

WORKFLOW:

      START
        │
        ▼
    load_session
        │
        ▼
    retrieve_context → route_by_turn
              │
        ┌─────┴─────┐
        ▼           ▼
    FIRST TURN   SUBSEQUENT TURN
        │           │
  analyze_resume   evaluate_answer
        │           │
  determine_        ├──────────────────┐
  difficulty        ▼                  ▼  (not after the last answer)
        │      generate_feedback   generate_question
        ▼           │                  │
  generate_question │ last answer      ▼
        │           ▼             persist_question
        ▼      generate_report         │
  persist_question  │                  ▼
        │           ▼             wait_for_answer
        ▼      persist_results
  wait_for_answer   │
        │          END
    INTERRUPT
    (pauses, returns question)

WHY THERE IS NO SUPERVISOR AND THERE ARE NO SEPARATE AGENTS:
    The order of the steps is always the same and two comparisons decide every branch.
    A supervisor would pay an AI to make those decisions, slower and sometimes wrongly.
    The steps do use the ideas behind agents: one job each, their own prompt, a fixed
    output shape (contracts.py), a model that fits the task, and a limit on every loop.

LIMITS:
    An interview with N questions makes at most 4N + 3 AI calls when nothing is retried.
    N is at most 20, each call has a time limit, and an unusable answer is asked for once more.

CHECKPOINTING:
    The graph is compiled with a PostgreSQL checkpointer so state
    persists between turns. Each session_id is used as the thread_id.

HUMAN-IN-THE-LOOP:
    The `wait_for_answer` node calls `interrupt()` which pauses the
    graph and returns control to the API. When the user submits an
    answer, the API calls `graph.ainvoke(Command(resume=answer))`.
"""

from __future__ import annotations

import logging

from langgraph.graph import END, START, StateGraph

from app.workflows.interview_nodes import (
    after_evaluation,
    after_feedback,
    analyze_resume,
    determine_difficulty,
    evaluate_answer,
    generate_feedback,
    generate_question,
    generate_report,
    load_session,
    persist_question,
    persist_results,
    retrieve_context,
    route_by_turn,
    wait_for_answer,
)
from app.workflows.interview_state import InterviewState

logger = logging.getLogger(__name__)


def build_interview_workflow() -> StateGraph:
    """
    Build the StateGraph (uncompiled) for the interview workflow.

    Returns the uncompiled workflow so the caller can compile it
    with the appropriate checkpointer.
    """

    workflow = StateGraph(InterviewState)

    # — Nodes ——————————————————————————

    # DB nodes
    workflow.add_node("load_session", load_session)
    workflow.add_node("persist_question", persist_question)
    workflow.add_node("persist_results", persist_results)

    # RAG node - retrieves document context before LLM nodes
    workflow.add_node("retrieve_context", retrieve_context)

    # LLM nodes — first turn
    workflow.add_node("analyze_resume", analyze_resume)
    workflow.add_node("determine_difficulty", determine_difficulty)

    # LLM nodes — every turn
    workflow.add_node("generate_question", generate_question)

    # LLM nodes — subsequent turns
    workflow.add_node("evaluate_answer", evaluate_answer)
    workflow.add_node("generate_feedback", generate_feedback)

    # LLM nodes — final turn
    workflow.add_node("generate_report", generate_report)

    # Control nodes
    workflow.add_node("wait_for_answer", wait_for_answer)

    # — Edges ——————————————————————————

    # Entry: START -> load_session -> retrieve_context -> route
    workflow.add_edge(START, "load_session")
    workflow.add_edge("load_session", "retrieve_context")

    # Conditional: route by turn type (after retrieval)
    workflow.add_conditional_edges(
        "retrieve_context",
        route_by_turn,
        {
            "first_turn": "analyze_resume",
            "subsequent_turn": "evaluate_answer",
        },
    )

    # First turn path: analyze → difficulty → question
    workflow.add_edge("analyze_resume", "determine_difficulty")
    workflow.add_edge("determine_difficulty", "generate_question")

    # Subsequent turn path: evaluate → feedback and next question together
    workflow.add_conditional_edges(
        "evaluate_answer", after_evaluation, ["generate_feedback", "generate_question"]
    )
    workflow.add_conditional_edges(
        "generate_feedback", after_feedback, {"finish": "generate_report", "wait": END}
    )

    # Question path: generate → persist → wait for answer (interrupt)
    workflow.add_edge("generate_question", "persist_question")
    workflow.add_edge("persist_question", "wait_for_answer")

    # After user answers, go back to load_session to start the next turn
    workflow.add_edge("wait_for_answer", "load_session")

    # Finish path: report → persist → END
    workflow.add_edge("generate_report", "persist_results")
    workflow.add_edge("persist_results", END)

    return workflow

"""The exact shape of what the AI must return in steps whose result is used by code.

The provider is asked to follow these shapes, and Pydantic checks them again. A wrong
answer is an error that gets retried, instead of a guess such as "no score found: 50".
"""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator


class CandidateProfile(BaseModel):
    """What the interview needs to know about a resume."""

    summary: str = Field(
        description="Concise bullet points: domain, seniority, strengths, gaps to probe"
    )
    years_of_experience: float = Field(
        description="Total professional experience in years, estimated if not stated. 0 if none"
    )
    skills: list[str] = Field(
        description="Technical skills named in the resume: languages, frameworks, databases, "
        "tools, cloud platforms, methods. No soft skills"
    )


class Evaluation(BaseModel):
    """Marks from 0 to 100 for one answer, and the reasons."""

    accuracy: int = Field(description="0-100: is it technically correct?")
    depth: int = Field(description="0-100: deep understanding or surface knowledge?")
    completeness: int = Field(description="0-100: are the key points covered?")
    relevance: int = Field(description="0-100: does it answer the question and fit the role?")
    communication: int = Field(description="0-100: is it clear and well structured?")
    reasoning: str = Field(description="The reasons for the marks, in 2-3 concise paragraphs")

    @field_validator("accuracy", "depth", "completeness", "relevance", "communication")
    @classmethod
    def _in_range(cls, mark: int) -> int:
        if not 0 <= mark <= 100:
            raise ValueError("a mark must be between 0 and 100")
        return mark

    @property
    def score(self) -> int:
        """The overall score. Code calculates it, so the same marks always give the same score."""
        return round(
            0.35 * self.accuracy
            + 0.25 * self.depth
            + 0.20 * self.completeness
            + 0.10 * self.relevance
            + 0.10 * self.communication
        )

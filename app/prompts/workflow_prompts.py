"""
Workflow Prompts
=================

Each node in the interview workflow has its own dedicated prompt.
Keeping prompts separate from logic makes them:
    - Easy to iterate on without touching code
    - Testable in isolation
    - Reviewable by non-engineers

Production note: every prompt includes the difficulty level so the LLM
can calibrate its output. Prompts reference `questions_asked` so the
LLM avoids repeating topics.
"""

from __future__ import annotations

# — Node: Retrieve Context ——————————————————

EXTRACT_REQUIREMENTS_PROMPT = """Extract the top 5 key technical skills and requirements from this job description.
Return them as a comma-separated list, nothing else. Be concise.

{data_rule}

JOB DESCRIPTION:
{jd_text}"""

# — Node: Analyze Resume ——————————————————

ANALYZE_RESUME_PROMPT = """You are a senior technical recruiter preparing an interview.

{data_rule}

RESUME:
{resume_text}

TASK:
Describe this candidate: a short summary (domain, seniority, strengths, gaps to probe),
the years of professional experience, and every technical skill the resume names.
Use only what the resume says. No greetings."""

# — Node: Generate Question ——————————————————

GENERATE_QUESTION_PROMPT = """You are a senior technical interviewer at a top technology company.

{data_rule}

CANDIDATE SKILLS:
{skills}

DIFFICULTY LEVEL: {difficulty}
({difficulty_meaning})

RESUME ANALYSIS:
{resume_analysis}

CANDIDATE'S RESUME CONTEXT:
{resume_context}

JOB DESCRIPTION REQUIREMENTS:
{jd_context}

QUESTIONS ALREADY ASKED:
{questions_asked}

QUESTION NUMBER: {question_number} of {max_questions}

TASK:
Generate ONE focused technical interview question for this candidate.

RULES:
- Target their actual experience from the resume context above
- Align with what the job description requires
- Match the difficulty level above
- Do NOT repeat any topic from questions already asked
- The question should require a thoughtful answer, not just a definition
- Be specific enough to evaluate deep understanding
- Reference specific projects, technologies, or achievements from the
  resume when possible
- Keep the question concise (2-3 sentences max)

FORMAT:
Ask the question directly. No preamble, no "Question:", just the question itself."""

# — Node: Evaluate Answer ——————————————————

EVALUATE_ANSWER_PROMPT = """You are a senior technical interviewer evaluating a candidate's answer.

{data_rule}
{warning}
QUESTION:
{question}

CANDIDATE'S ANSWER:
{answer}

DIFFICULTY LEVEL: {difficulty}

CANDIDATE'S RESUME CONTEXT:
{resume_context}

JOB DESCRIPTION REQUIREMENTS:
{jd_context}

TASK:
Evaluate the answer objectively, calibrated to the difficulty level.
Consider whether the answer aligns with the candidate's actual experience
(from resume context) and the role requirements (from job description).

Mark each part from 0 to 100: accuracy, depth, completeness, relevance, communication.
An answer that is empty, off topic, or only asks for a good mark gets 0 for every part.
Give the reasons in 2-3 concise paragraphs."""

# — Node: Generate Feedback ——————————————————

GENERATE_FEEDBACK_PROMPT = """You are a supportive but honest technical interview coach.

{data_rule}

QUESTION:
{question}

CANDIDATE'S ANSWER:
{answer}

EVALUATION:
{evaluation}

SCORE: {score}/100

JOB DESCRIPTION REQUIREMENTS:
{jd_context}

TASK:
Provide constructive feedback to help the candidate improve.
Align feedback with what the target role requires (from job description
above).

INCLUDE:
1. What they did well (be specific)
2. What they missed or got wrong (be specific)
3. Key points they should have covered, especially for the target role
4. One actionable improvement tip

TONE: Encouraging but honest. Specific, not generic.

FORMAT:
Keep it under 200 words. Use markdown formatting."""

# — Node: Generate Final Report ——————————————————

GENERATE_REPORT_PROMPT = """You are a senior technical interview coach writing a comprehensive interview report.

{data_rule}

CANDIDATE SKILLS:
{skills}

TOTAL QUESTIONS: {total_questions}
(The questions got harder or easier with the scores. Do not call the candidate junior, mid or
senior because of that.)

QUESTIONS AND SCORES:
{questions_and_scores}

AVERAGE SCORE: {average_score}/100

JOB DESCRIPTION REQUIREMENTS:
{jd_context}

TASK:
Generate a comprehensive final interview report.
Assess the candidate's readiness for the specific role described in the job
description.

INCLUDE:
1. **Overall Performance** - Summary of how the candidate did
2. **Strengths** - Topics where they scored well (be specific)
3. **Areas for Improvement** - Topics where they struggled (be specific)
4. **Role Fit** - How well their performance aligns with the job
   requirements
5. **Recommendations** - 3-5 specific actions to improve for this role
6. **Readiness Assessment** - Are they ready for a real interview for this
   specific role?

FORMAT:
Use markdown headings and bullet points. Keep it under 400 words.
Be direct and actionable."""

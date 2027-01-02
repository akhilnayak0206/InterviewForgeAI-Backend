"""Measures how good the AI is, so that a change can be proven better or worse.

Tests check that the code works. This checks that the answers are good. It runs by hand,
never for a user's request, and leaves no documents behind.

    python -m app.evaluation run                     everything (22 AI requests, more with --ragas)
    python -m app.evaluation run --only search       only the document search (no Groq requests)
    python -m app.evaluation run --mode vector       the same questions, another setup
    python -m app.evaluation compare OLD NEW         what got better or worse
    python -m app.evaluation report [RUN]            the result and every failure

Files: dataset.json (the questions), runner.py (asks them), scoring.py (marks the answers),
report.py (shows and compares).
"""

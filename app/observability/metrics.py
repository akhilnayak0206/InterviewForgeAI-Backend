"""Counters and timings, served at /metrics when METRICS_TOKEN is set.

Labels only hold values from short lists (routes, models, purposes). A user id or a
session id as a label would create a new time series for every user.
"""

from prometheus_client import Counter, Histogram

HTTP_SECONDS = Histogram(
    "http_request_seconds",
    "Time until a response is finished, streams included",
    ["method", "route", "status"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60),
)
AI_SECONDS = Histogram(
    "ai_call_seconds",
    "Time of one AI call",
    ["purpose", "model", "result"],
    buckets=(0.25, 0.5, 1, 2, 4, 8, 15, 30, 60),
)
AI_TOKENS = Counter("ai_tokens", "Tokens used", ["purpose", "model", "direction"])
AI_COST = Counter("ai_cost_usd", "Estimated cost in US dollars", ["purpose", "model"])

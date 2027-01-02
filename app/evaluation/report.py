"""Shows a run, and compares two."""

from __future__ import annotations

from sqlmodel import col, select

from app.db.session import SessionLocal
from app.evaluation.models import EvaluationResult, EvaluationRun

# AI answers vary, so a small change says nothing. With this few questions, one question
# more or less already moves a score by about 0.1.
NOTICEABLE = 0.05


def load(name: str) -> tuple[EvaluationRun, list[EvaluationResult]]:
    """A run by the start of its id, or "last"."""
    with SessionLocal() as db:
        runs = db.exec(select(EvaluationRun).order_by(col(EvaluationRun.created_at).desc())).all()
        matches = runs[:1] if name == "last" else [r for r in runs if str(r.id).startswith(name)]
        if len(matches) != 1:
            raise SystemExit(
                f"No single run matches '{name}'. Known: {[str(r.id)[:8] for r in runs]}"
            )
        results = db.exec(
            select(EvaluationResult)
            .where(EvaluationResult.run_id == matches[0].id)
            .order_by(col(EvaluationResult.created_at))
        ).all()
        return matches[0], list(results)


def show(name: str) -> str:
    run, results = load(name)
    lines = [f"Run {str(run.id)[:8]}  {run.dataset}  {run.created_at:%Y-%m-%d %H:%M}", ""]
    lines += [f"  {key:<20} {value}" for key, value in run.setup.items() if value is not None]
    lines += ["", "Scores (0 bad, 1 good)"]
    lines += [
        f"  {key:<20} {value:.2f}  {'#' * round(value * 20)}" for key, value in run.scores.items()
    ]

    failed = [r for r in results if r.problem]
    lines += ["", f"{len(results) - len(failed)} of {len(results)} questions without a problem"]
    for result in failed:
        lines += ["", f"  ✘ {result.question_id}   problem: {result.problem}"]
        details = dict(result.details)
        if found := details.pop("found", None):
            details["found"] = " | ".join(text[:60].replace("\n", " ") for text in found)
        if result.answer:
            details["answer"] = result.answer
        lines += [f"      {key}: {str(value)[:400]}" for key, value in details.items()]
    return "\n".join(lines)


def compare(old_name: str, new_name: str) -> tuple[str, bool]:
    """The differences, and whether something got noticeably worse."""
    (old, old_results), (new, new_results) = load(old_name), load(new_name)
    if old.dataset_hash != new.dataset_hash:
        raise SystemExit("These runs used different questions, so their scores cannot be compared.")

    ignore = {"ai_calls", "estimated_cost_usd"}
    changed = [k for k in new.setup if k not in ignore and old.setup.get(k) != new.setup[k]]
    lines = [f"{str(old.id)[:8]} -> {str(new.id)[:8]}", "", "Changed in the setup:"]
    lines += [f"  {k}: {old.setup.get(k)} -> {new.setup[k]}" for k in changed] or ["  nothing"]
    if len(changed) > 1:
        lines.append("  Careful: several things changed, so the cause of a difference is unclear.")

    worse = False
    lines += ["", "Scores:"]
    for name in sorted(old.scores.keys() & new.scores.keys()):
        difference = new.scores[name] - old.scores[name]
        word = "same"
        if abs(difference) >= NOTICEABLE:
            word = "BETTER" if difference > 0 else "WORSE"
            worse |= difference < 0
        lines.append(f"  {name:<20} {old.scores[name]:.2f} -> {new.scores[name]:.2f}  {word}")

    before = {r.question_id: r.problem for r in old_results}
    moved = [
        r for r in new_results if r.question_id in before and before[r.question_id] != r.problem
    ]
    lines += ["", "Questions that changed:"]
    lines += [
        f"  {r.question_id}: {before[r.question_id] or 'fine'} -> {r.problem or 'fine'}"
        for r in moved
    ] or ["  none"]
    return "\n".join(lines), worse

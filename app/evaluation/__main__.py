"""The command line, see __init__.py."""

import argparse
import asyncio

from app.evaluation.report import compare, show
from app.evaluation.runner import Setup, run
from app.observability.logs import configure_logging
from app.rag.retriever import SearchMode


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m app.evaluation")
    commands = parser.add_subparsers(dest="command", required=True)

    new = commands.add_parser("run", help="ask all questions and store the scores")
    new.add_argument("--mode", choices=[m.value for m in SearchMode], default=Setup.mode)
    new.add_argument("--top-k", type=int, default=Setup.top_k)
    new.add_argument("--chunk-size", type=int, default=Setup.chunk_size)
    new.add_argument("--chunk-overlap", type=int, default=Setup.chunk_overlap)
    new.add_argument("--model", default=Setup.model, help="the model to test")
    new.add_argument("--judge", help="the model that marks the answers")
    new.add_argument("--only", choices=["search", "answers", "marking"])
    new.add_argument("--ragas", action="store_true", help="add the Ragas scores")
    new.add_argument("--baseline", help="compare with this run; exit code 1 if it got worse")

    old = commands.add_parser("report", help="show a run")
    old.add_argument("run", nargs="?", default="last")

    two = commands.add_parser("compare", help="compare two runs; exit code 1 if it got worse")
    two.add_argument("old")
    two.add_argument("new", nargs="?", default="last")

    options = vars(parser.parse_args())
    command = options.pop("command")
    if command == "report":
        print(show(options["run"]))
        return 0
    if command == "run":
        configure_logging()
        baseline = options.pop("baseline")
        run_id = str(asyncio.run(run(Setup(**options))))
        print(show(run_id))
        if not baseline:
            return 0
        options = {"old": baseline, "new": run_id}
        print()
    text, worse = compare(options["old"], options["new"])
    print(text)
    return int(worse)


if __name__ == "__main__":
    raise SystemExit(main())

"""Log setup shared by the API and the worker."""

from __future__ import annotations

import logging
from contextvars import ContextVar

# The request (or job) the current code works for. A ContextVar follows the work through
# async code and asyncio.to_thread, so it does not need to be passed around.
request_id: ContextVar[str] = ContextVar("request_id", default="-")


def _add_request_id(record: logging.LogRecord) -> bool:
    record.request_id = request_id.get()
    return True


def configure_logging() -> None:
    """Show the app's own messages from INFO up. Without this, Python only shows warnings."""
    handler = logging.StreamHandler()
    handler.addFilter(_add_request_id)
    handler.setFormatter(
        logging.Formatter("%(asctime)s | %(levelname)-8s | %(request_id)s | %(name)s | %(message)s")
    )
    logger = logging.getLogger("app")
    logger.handlers = [handler]
    logger.setLevel(logging.INFO)
    logger.propagate = False

"""Logs as one JSON object per line, so they can be searched and counted, not only read.

Every line has the time (UTC), level, logger and message, the run id and task when the
code runs inside `run_scope`, and any fields passed with `extra=`:

    logger.info("llm_usage", extra={"model": "gpt-6-luna", "cost_usd": "0.0004"})
"""

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any, TextIO

from apply_pipeline.run_context import current_run_id, current_task

# Attributes every LogRecord has; anything else on a record came from `extra=`.
_STANDARD_FIELDS = frozenset(
    vars(logging.LogRecord("", logging.INFO, "", 0, "", None, None)).keys()
) | {"message", "asctime", "taskName"}

# Libraries that log every HTTP request at INFO would drown the run's own lines.
_QUIET_LOGGERS = ("httpx", "httpx2", "httpcore", "openai", "anthropic", "urllib3")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        run_id = current_run_id()
        if run_id is not None:
            entry["run_id"] = run_id
        task = current_task()
        if task is not None:
            entry["task"] = task

        for key, value in vars(record).items():
            if key not in _STANDARD_FIELDS and not key.startswith("_"):
                entry[key] = value

        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)

        # Decimal, UUID, datetime and enums become their string form.
        return json.dumps(entry, ensure_ascii=False, default=str)


def configure_logging(level: str = "INFO", *, stream: TextIO | None = None) -> None:
    """Send every log line, as JSON, to `stream` (stdout by default).

    Called once per process: the worker logs to stdout, scripts to stderr so their own
    printed report stays readable.
    """
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(JsonFormatter())

    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())

    for name in _QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)

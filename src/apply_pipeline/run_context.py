"""Which run the code being executed belongs to.

A run is one task of the worker or one script call. Its id is on every log line the
run writes (see `logs.py`) and on the rows it stores (`source_runs`, `judge_decisions`),
so a run found in the database can be matched to its log lines and back.
"""

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from uuid import uuid4

_run_id: ContextVar[str | None] = ContextVar("run_id", default=None)
_task: ContextVar[str | None] = ContextVar("task", default=None)


def current_run_id() -> str | None:
    return _run_id.get()


def current_task() -> str | None:
    return _task.get()


@contextmanager
def run_scope(task: str, run_id: str | None = None) -> Generator[str]:
    """Mark the code inside as one run of `task`; yields the run id.

    A worker passes its task id, so Celery's own lines about the task carry the same
    id; a script gets a new one. Asyncio tasks started inside copy the context, so the
    id follows the code into coroutines.
    """
    current = run_id or str(uuid4())
    run_token = _run_id.set(current)
    task_token = _task.set(task)
    try:
        yield current
    finally:
        _task.reset(task_token)
        _run_id.reset(run_token)

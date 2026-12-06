import io
import json
import logging
from collections.abc import Iterator
from decimal import Decimal
from uuid import UUID

import pytest

from apply_pipeline.logs import JsonFormatter, configure_logging
from apply_pipeline.run_context import current_run_id, current_task, run_scope


@pytest.fixture
def stream() -> Iterator[io.StringIO]:
    root = logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level
    buffer = io.StringIO()
    configure_logging("INFO", stream=buffer)
    try:
        yield buffer
    finally:
        root.handlers[:] = saved_handlers
        root.setLevel(saved_level)


def _lines(stream: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def test_every_line_is_one_json_object(stream: io.StringIO) -> None:
    logging.getLogger("apply_pipeline.test").info("hello %s", "world")

    (line,) = _lines(stream)
    assert line["message"] == "hello world"
    assert line["level"] == "INFO"
    assert line["logger"] == "apply_pipeline.test"
    assert str(line["time"]).endswith("+00:00")
    assert "run_id" not in line


def test_lines_inside_a_run_carry_its_id_and_task(stream: io.StringIO) -> None:
    with run_scope("ingest_source", run_id="abc"):
        logging.getLogger("apply_pipeline.test").info("inside")
    logging.getLogger("apply_pipeline.test").info("outside")

    inside, outside = _lines(stream)
    assert inside["run_id"] == "abc"
    assert inside["task"] == "ingest_source"
    assert "run_id" not in outside


def test_extra_fields_are_kept_with_their_values(stream: io.StringIO) -> None:
    logging.getLogger("apply_pipeline.test").info(
        "llm_usage",
        extra={"cost_usd": Decimal("0.0004"), "user_id": UUID(int=1), "input_tokens": 2300},
    )

    (line,) = _lines(stream)
    assert line["cost_usd"] == "0.0004"
    assert line["user_id"] == str(UUID(int=1))
    assert line["input_tokens"] == 2300


def test_exceptions_are_kept_in_the_line(stream: io.StringIO) -> None:
    try:
        raise RuntimeError("broken")
    except RuntimeError:
        logging.getLogger("apply_pipeline.test").exception("failed")

    (line,) = _lines(stream)
    assert "RuntimeError: broken" in str(line["exception"])


def test_noisy_http_loggers_are_quiet(stream: io.StringIO) -> None:
    logging.getLogger("httpx").info("HTTP Request: GET https://example.com")

    assert _lines(stream) == []


def test_cyrillic_stays_readable() -> None:
    record = logging.LogRecord("x", logging.INFO, "", 0, "Київ", None, None)

    assert "Київ" in JsonFormatter().format(record)


def test_a_run_scope_gives_a_new_id_and_restores_the_old_one() -> None:
    with run_scope("outer") as outer:
        with run_scope("inner") as inner:
            assert current_run_id() == inner
            assert current_task() == "inner"
        assert current_run_id() == outer
        assert current_task() == "outer"
        assert inner != outer
    assert current_run_id() is None

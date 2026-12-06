from typing import Any

import pytest
from pydantic import SecretStr, ValidationError

from apply_pipeline.adapters.db.unit_of_work import SqlAlchemyUnitOfWork
from apply_pipeline.adapters.sources.link import LinkReader
from apply_pipeline.config import Settings
from apply_pipeline.domain.transitions import Source
from apply_pipeline.entrypoints.bootstrap import build_container, utc_now
from apply_pipeline.services.add_vacancy import AddVacancyService
from apply_pipeline.services.ingest import IngestService
from apply_pipeline.services.judging import JudgingService


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": "postgresql+psycopg://user:password@127.0.0.1:5433/db",
        "redis_url": "redis://127.0.0.1:6379/0",
        "openai_api_key": SecretStr("sk-test"),
        **overrides,
    }
    return Settings(_env_file=None, **values)


async def test_container_is_wired_without_touching_the_network() -> None:
    # Building must not connect: the engine connects lazily, the model calls nothing.
    container = build_container(_settings())

    try:
        assert isinstance(container.judging, JudgingService)
        assert container.engine.url.database == "db"
        assert isinstance(container.link_reader, LinkReader)
        assert isinstance(container.ingest, IngestService)
        assert isinstance(container.add_vacancy, AddVacancyService)
    finally:
        await container.aclose()


async def test_every_call_gives_a_new_unit_of_work() -> None:
    container = build_container(_settings())

    try:
        first = container.uow_factory()
        second = container.uow_factory()

        assert isinstance(first, SqlAlchemyUnitOfWork)
        assert first is not second
    finally:
        await container.aclose()


def test_clock_is_timezone_aware() -> None:
    assert utc_now().utcoffset() is not None


async def test_sources_are_wired_with_an_honest_client() -> None:
    container = build_container(
        _settings(http_user_agent="apply-pipeline/test (+https://example.org)")
    )

    try:
        assert [source.source for source in container.sources] == [
            Source.DJINNI,
            Source.DOU,
            Source.HAPPY_MONDAY,
            Source.REMOTE_OK,
            Source.DCZ,
        ]
        assert (
            container.http_client.headers["User-Agent"]
            == "apply-pipeline/test (+https://example.org)"
        )
        assert container.http_client.follow_redirects is False
    finally:
        await container.aclose()
    assert container.http_client.is_closed


async def test_enabled_sources_choose_the_adapters_in_a_fixed_order() -> None:
    container = build_container(
        _settings(enabled_sources=[Source.ROBOTA_UA, Source.WORK_UA, Source.DJINNI])
    )

    try:
        assert [source.source for source in container.sources] == [
            Source.DJINNI,
            Source.WORK_UA,
            Source.ROBOTA_UA,
        ]
    finally:
        await container.aclose()


def test_unknown_source_name_is_rejected() -> None:
    with pytest.raises(ValidationError):
        _settings(enabled_sources=["linkedin"])

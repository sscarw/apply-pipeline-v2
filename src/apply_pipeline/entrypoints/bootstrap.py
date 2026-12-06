"""Composition root: the only place where concrete adapters are wired together."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial

import httpx
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from apply_pipeline.adapters.db.engine import create_engine, create_session_factory
from apply_pipeline.adapters.db.unit_of_work import SqlAlchemyUnitOfWork
from apply_pipeline.adapters.llm.judge_agent import build_judge_agent
from apply_pipeline.adapters.llm.judge_graph import LangGraphVacancyJudge, build_judge_graph
from apply_pipeline.adapters.llm.models import build_judge_model
from apply_pipeline.adapters.redis.locks import RedisLocks
from apply_pipeline.adapters.sources.dcz import DczSource
from apply_pipeline.adapters.sources.djinni import DjinniSource
from apply_pipeline.adapters.sources.dou import DouSource
from apply_pipeline.adapters.sources.happymonday import HappyMondaySource
from apply_pipeline.adapters.sources.http import PoliteHttp, build_http_client
from apply_pipeline.adapters.sources.link import LinkReader
from apply_pipeline.adapters.sources.remoteok import RemoteOkSource
from apply_pipeline.adapters.sources.robota import RobotaUaSource
from apply_pipeline.adapters.sources.workua import WorkUaSource
from apply_pipeline.config import Settings
from apply_pipeline.domain.ports import Locks, UnitOfWork, VacancyLinkReader, VacancySource
from apply_pipeline.domain.transitions import Source
from apply_pipeline.services.add_vacancy import AddVacancyService
from apply_pipeline.services.backfill import BackfillService
from apply_pipeline.services.ingest import IngestService
from apply_pipeline.services.judging import JudgingService


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class Container:
    engine: AsyncEngine
    uow_factory: Callable[[], UnitOfWork]
    judging: JudgingService
    ingest: IngestService
    add_vacancy: AddVacancyService
    backfill: BackfillService
    http_client: httpx.AsyncClient
    sources: tuple[VacancySource, ...]
    link_reader: VacancyLinkReader
    redis: "Redis"
    locks: Locks

    async def aclose(self) -> None:
        """Close pooled connections and clients; call once when the process is done."""
        try:
            await self.http_client.aclose()
            await self.redis.aclose()
        finally:
            await self.engine.dispose()


def build_container(settings: Settings) -> Container:
    engine = create_engine(settings)
    session_factory = create_session_factory(engine)
    # A factory, not an instance: every transaction gets its own unit of work.
    uow_factory: Callable[[], UnitOfWork] = partial(SqlAlchemyUnitOfWork, session_factory)

    judge = LangGraphVacancyJudge(
        build_judge_graph(
            build_judge_agent(build_judge_model(settings)),
            call_timeout_seconds=settings.judge_call_timeout_seconds,
        )
    )
    judging = JudgingService(
        uow_factory,
        judge,
        clock=utc_now,
        global_monthly_budget_usd=settings.global_monthly_budget_usd,
    )
    # Connects on first use, so scripts that never lock pay nothing for it.
    redis = Redis.from_url(str(settings.redis_url))

    http_client = build_http_client(
        user_agent=settings.http_user_agent,
        timeout_seconds=settings.http_timeout_seconds,
    )
    # One PoliteHttp for all sources: the pause is kept per host, across sources.
    http = PoliteHttp(http_client, delay_seconds=settings.source_delay_seconds)
    available: dict[Source, VacancySource] = {
        Source.DJINNI: DjinniSource(
            http,
            search_urls=settings.djinni_search_urls,
            max_pages=settings.djinni_max_pages,
        ),
        Source.DOU: DouSource(http, feed_urls=settings.dou_feed_urls),
        Source.WORK_UA: WorkUaSource(
            http,
            search_urls=settings.work_ua_search_urls,
            max_pages=settings.work_ua_max_pages,
        ),
        Source.ROBOTA_UA: RobotaUaSource(
            http,
            search_urls=settings.robota_ua_search_urls,
            max_pages=settings.robota_ua_max_pages,
        ),
        Source.HAPPY_MONDAY: HappyMondaySource(
            http,
            search_urls=settings.happy_monday_search_urls,
            max_pages=settings.happy_monday_max_pages,
        ),
        Source.REMOTE_OK: RemoteOkSource(
            http,
            api_url=settings.remote_ok_api_url,
            tags=settings.remote_ok_tags,
        ),
        Source.DCZ: DczSource(
            http,
            dataset_url=settings.dcz_dataset_url,
            keywords=settings.dcz_keywords,
            max_age_days=settings.dcz_max_age_days,
            max_bytes=settings.dcz_max_bytes,
            clock=utc_now,
        ),
    }
    # In the order of `Source`, whatever the order in the setting.
    sources = tuple(
        adapter for source, adapter in available.items() if source in settings.enabled_sources
    )
    # Its own PoliteHttp: a user's link must not wait for a whole collection run to
    # release the shared lock. Same client, so the same User-Agent and timeout.
    link_reader = LinkReader(
        PoliteHttp(http_client, delay_seconds=settings.source_delay_seconds),
        max_bytes=settings.link_max_bytes,
        max_redirects=settings.link_max_redirects,
    )

    return Container(
        engine=engine,
        uow_factory=uow_factory,
        judging=judging,
        ingest=IngestService(
            uow_factory,
            sources,
            clock=utc_now,
            archive_after_days=settings.vacancy_archive_days,
            details_fresh_days=settings.vacancy_details_fresh_days,
        ),
        add_vacancy=AddVacancyService(uow_factory, link_reader, clock=utc_now),
        backfill=BackfillService(
            uow_factory,
            clock=utc_now,
            days=settings.backfill_days,
            sources=frozenset(settings.enabled_sources),
        ),
        http_client=http_client,
        sources=sources,
        link_reader=link_reader,
        redis=redis,
        locks=RedisLocks(redis),
    )

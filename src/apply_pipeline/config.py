from functools import lru_cache
from typing import Literal

from pydantic import PostgresDsn, RedisDsn, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from apply_pipeline.domain.transitions import Source


class Settings(BaseSettings):
    app_env: Literal["dev", "test", "prod"] = "dev"
    log_level: str = "INFO"
    database_url: PostgresDsn
    redis_url: RedisDsn
    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-6-luna"
    openai_fallback_model: str = "gpt-5.6-luna"
    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-haiku-5-5"

    # Vacancy collection. The User-Agent names the project and how to reach it, never a
    # person's e-mail; every host gets at most one request per `source_delay_seconds`.
    http_user_agent: str = "apply-pipeline/0.1 (+https://github.com/sscarw/apply-pipeline-v2)"
    http_timeout_seconds: float = 30.0
    source_delay_seconds: float = 4.0
    # Lists come from the environment as JSON, e.g. DOU_FEED_URLS='["https://..."]'.
    # work.ua and robota.ua answer our client with a Cloudflare challenge (checked
    # 2026-12-05); we never try to pass one, so they stay off until a site allows us.
    enabled_sources: list[Source] = [
        Source.DJINNI,
        Source.DOU,
        Source.HAPPY_MONDAY,
        Source.REMOTE_OK,
        Source.DCZ,
    ]
    djinni_search_urls: list[str] = [
        "https://djinni.co/jobs/?primary_keyword=Python&exp_level=no_exp&exp_level=1y",
        "https://djinni.co/jobs/?primary_keyword=ML+AI&exp_level=no_exp&exp_level=1y",
        "https://djinni.co/jobs/?primary_keyword=Data+Science&exp_level=no_exp&exp_level=1y",
    ]
    djinni_max_pages: int = 3
    dou_feed_urls: list[str] = [
        "https://jobs.dou.ua/vacancies/feeds/?category=Python&exp=0-1",
        "https://jobs.dou.ua/vacancies/feeds/?category=AI%2FML&exp=0-1",
        "https://jobs.dou.ua/vacancies/feeds/?category=Data%20Science&exp=0-1",
    ]
    # work.ua forbids experience/salary filters in robots.txt, so searches are categories.
    work_ua_search_urls: list[str] = [
        "https://www.work.ua/jobs-python/",
        "https://www.work.ua/jobs-machine+learning/",
        "https://www.work.ua/jobs-data+science/",
    ]
    work_ua_max_pages: int = 2
    # The internal API of robota.ua (the site itself is behind a challenge). 20 per page,
    # and every vacancy costs one more request for its description.
    robota_ua_search_urls: list[str] = [
        "https://api.robota.ua/vacancy/search?keyWords=python&sortBy=Date",
        "https://api.robota.ua/vacancy/search?keyWords=machine+learning&sortBy=Date",
        "https://api.robota.ua/vacancy/search?keyWords=data+science&sortBy=Date",
    ]
    robota_ua_max_pages: int = 1
    # Category pages, 10 vacancies each; every vacancy costs one more request.
    happy_monday_search_urls: list[str] = [
        "https://happymonday.ua/jobs-search/python-django-developer",
        "https://happymonday.ua/jobs-search/machine-learning-engineer",
        "https://happymonday.ua/jobs-search/ai-specialist",
        "https://happymonday.ua/jobs-search/data-scientist",
    ]
    happy_monday_max_pages: int = 1
    # One request returns ~100 recent vacancies; empty tags keep them all.
    remote_ok_api_url: str = "https://remoteok.com/api"
    remote_ok_tags: list[str] = []
    # State Employment Service open data: one ~117 MB XML a day with ~33 000 vacancies
    # of every profession. Until per-user keywords exist (block 11), keep only titles with
    # these words; an empty list keeps everything.
    dcz_dataset_url: str = (
        "https://data.gov.ua/api/3/action/package_show?id=a95174b2-ff4b-43f8-bee2-a89d3a258215"
    )
    dcz_keywords: list[str] = ["програміст", "розробник", "тестувальник", "python", "data"]
    dcz_max_age_days: int = 7
    dcz_max_bytes: int = 300_000_000
    # A vacancy not seen in a complete run of its source for this long is archived.
    vacancy_archive_days: int = 30
    # A source that reads each vacancy's page skips those read within this many days;
    # 0 reads every page every run. A change in a skipped page shows up within a week.
    vacancy_details_fresh_days: int = 7
    # A vacancy link a user adds: the page size cap and how many redirects to follow.
    link_max_bytes: int = 3_000_000
    link_max_redirects: int = 3

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()

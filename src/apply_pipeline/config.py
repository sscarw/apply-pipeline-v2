from functools import lru_cache
from typing import Literal

from pydantic import PostgresDsn, RedisDsn, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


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

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()

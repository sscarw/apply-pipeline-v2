"""The fallback chain check, with fake models instead of paid ones."""

from typing import Any

import pytest
from pydantic import SecretStr
from pydantic_ai.exceptions import ModelAPIError, ModelHTTPError
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from apply_pipeline.adapters.llm.health import LinkCheck, LinkStatus, check_chain, check_link
from apply_pipeline.adapters.llm.models import ChainLink, judge_chain
from apply_pipeline.config import Settings


def _says(text: str) -> FunctionModel:
    def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[TextPart(text)])

    return FunctionModel(answer)


def _raises(error: Exception) -> FunctionModel:
    def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise error

    return FunctionModel(answer)


@pytest.mark.parametrize(
    ("model", "status"),
    [
        (_says("OK"), LinkStatus.OK),
        (_says("ok."), LinkStatus.OK),
        (_says("I cannot help with that"), LinkStatus.BAD_ANSWER),
        (_raises(ModelHTTPError(401, "gpt-6-luna")), LinkStatus.REJECTED),
        (_raises(ModelHTTPError(404, "gpt-6-luna")), LinkStatus.REJECTED),
        (_raises(ModelHTTPError(429, "gpt-6-luna")), LinkStatus.UNAVAILABLE),
        (_raises(ModelHTTPError(503, "gpt-6-luna")), LinkStatus.UNAVAILABLE),
        (_raises(ModelAPIError("gpt-6-luna", "connection reset")), LinkStatus.UNAVAILABLE),
    ],
)
async def test_each_outcome_is_named(model: FunctionModel, status: LinkStatus) -> None:
    check = await check_link(ChainLink("gpt-6-luna", model), timeout_seconds=5)

    assert check.status is status
    assert check.failed is (status is not LinkStatus.OK)


async def test_a_rejection_reports_only_the_status_not_the_providers_message() -> None:
    body = {"error": {"message": "Incorrect API key provided: sk-proj-****abcd"}}
    model = _raises(ModelHTTPError(401, "gpt-6-luna", body))

    check = await check_link(ChainLink("gpt-6-luna", model), timeout_seconds=5)

    assert check.detail == "HTTP 401"


async def test_a_missing_key_is_reported_and_is_not_a_failure() -> None:
    check = await check_link(ChainLink("claude-haiku-5-5", None), timeout_seconds=5)

    assert check == LinkCheck("claude-haiku-5-5", LinkStatus.NO_KEY)
    assert not check.failed


async def test_every_model_is_checked_even_after_a_failure() -> None:
    links = [
        ChainLink("a", _raises(ModelHTTPError(401, "a"))),
        ChainLink("b", _says("OK")),
        ChainLink("c", None),
    ]

    checks = await check_chain(links, timeout_seconds=5)

    assert [check.status for check in checks] == [
        LinkStatus.REJECTED,
        LinkStatus.OK,
        LinkStatus.NO_KEY,
    ]


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": "postgresql+psycopg://user:password@127.0.0.1:5433/db",
        "redis_url": "redis://127.0.0.1:6379/0",
        "openai_api_key": SecretStr("sk-test"),
        "anthropic_api_key": None,
        **overrides,
    }
    return Settings(_env_file=None, **values)


def test_the_chain_lists_all_three_models_in_order() -> None:
    links = judge_chain(_settings(anthropic_api_key=SecretStr("sk-ant-test")))

    assert [link.name for link in links] == ["gpt-6-luna", "gpt-5.6-luna", "claude-haiku-5-5"]
    assert all(link.model is not None for link in links)


def test_a_model_without_a_key_stays_in_the_chain_without_a_model() -> None:
    links = judge_chain(_settings(openai_api_key=None))

    assert [link.model for link in links] == [None, None, None]

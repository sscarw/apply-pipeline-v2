"""The prompt cache key and the deadline of one judge call (block 9)."""

import asyncio
from dataclasses import replace
from typing import Any

import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.usage import RequestUsage

from apply_pipeline.adapters.llm.judge_agent import build_judge_agent
from apply_pipeline.adapters.llm.judge_graph import LangGraphVacancyJudge, build_judge_graph
from apply_pipeline.adapters.llm.prompts import prompt_cache_key
from apply_pipeline.domain.judge import JudgeFailure
from apply_pipeline.domain.models import Vacancy
from apply_pipeline.domain.profile import CandidateProfile
from apply_pipeline.domain.user import Language

ANSWERS: list[dict[str, Any]] = [
    {"criterion_id": "python", "status": "met", "evidence": "agents in Python"},
]


def _judge(model: FunctionModel, *, timeout: float = 60.0) -> LangGraphVacancyJudge:
    return LangGraphVacancyJudge(
        build_judge_graph(build_judge_agent(model), call_timeout_seconds=timeout)
    )


def _answer(info: AgentInfo) -> ModelResponse:
    return ModelResponse(
        parts=[ToolCallPart(info.output_tools[0].name, {"answers": ANSWERS, "summary": "Ок."})],
        usage=RequestUsage(input_tokens=100, output_tokens=10),
    )


def test_cache_key_is_the_same_for_one_profile_version(profile: CandidateProfile) -> None:
    assert prompt_cache_key(profile) == prompt_cache_key(replace(profile, skills=("Go",)))


def test_cache_key_changes_with_the_profile_version_and_the_user(
    profile: CandidateProfile,
) -> None:
    keys = {
        prompt_cache_key(profile),
        prompt_cache_key(replace(profile, version=profile.version + 1)),
        prompt_cache_key(replace(profile, user_id=profile.user_id.__class__(int=7))),
    }

    assert len(keys) == 3


def test_cache_key_does_not_reveal_the_user(profile: CandidateProfile) -> None:
    key = prompt_cache_key(profile)

    assert str(profile.user_id) not in key
    assert str(profile.user_id).replace("-", "") not in key
    assert len(key) <= 64


async def test_the_call_carries_the_cache_key_and_puts_the_vacancy_last(
    vacancy: Vacancy, profile: CandidateProfile
) -> None:
    seen: list[AgentInfo] = []
    sent: list[list[ModelMessage]] = []

    def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen.append(info)
        sent.append(messages)
        return _answer(info)

    await _judge(FunctionModel(answer)).judge(vacancy, profile, language=Language.UK)

    settings = seen[0].model_settings or {}
    assert settings.get("openai_prompt_cache_key") == prompt_cache_key(profile)
    # Instructions (rules and the profile) are the same for every vacancy; the vacancy
    # is the only part that changes, and it comes after them.
    assert seen[0].instructions is not None
    assert vacancy.description not in seen[0].instructions
    assert vacancy.description in str(sent[0][-1])


async def test_a_call_past_its_deadline_is_unavailable(
    vacancy: Vacancy, profile: CandidateProfile
) -> None:
    async def hang(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        await asyncio.sleep(5)
        return _answer(info)

    verdict = await _judge(FunctionModel(hang), timeout=0.05).judge(
        vacancy, profile, language=Language.UK
    )

    assert verdict.failure is JudgeFailure.UNAVAILABLE
    assert verdict.usage is None


def test_the_deadline_must_be_positive() -> None:
    def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return _answer(info)

    with pytest.raises(ValueError, match="positive"):
        build_judge_graph(build_judge_agent(FunctionModel(answer)), call_timeout_seconds=0)

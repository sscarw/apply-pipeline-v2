from dataclasses import dataclass

from pydantic_ai.exceptions import ModelAPIError, ModelHTTPError
from pydantic_ai.models import Model
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIChatModelSettings
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.openai import OpenAIProvider

from apply_pipeline.config import Settings

# GPT-6 Luna and GPT-5.6 Luna are reasoning models. On Chat Completions they accept
# function tools (our structured output) and temperature only with reasoning off;
# any other effort is rejected with HTTP 400. Such a rejection is our bug, so it
# must not switch to the fallback model (see is_availability_error).
OPENAI_SETTINGS = OpenAIChatModelSettings(openai_reasoning_effort="none")

RATE_LIMITED = 429
SERVER_ERROR = 500


def is_rejection(error: BaseException) -> bool:
    """True for an HTTP 4xx (except 429): the provider refused our request itself."""
    return (
        isinstance(error, ModelHTTPError)
        and error.status_code != RATE_LIMITED
        and error.status_code < SERVER_ERROR
    )


def is_availability_error(error: Exception) -> bool:
    """Whether the model is unreachable or overloaded, so the next model may help.

    True for HTTP 429, 5xx and for API errors with no HTTP status (timeout, dropped
    connection). Other 4xx mean our request or config is wrong; a fallback model
    would only hide that, so they propagate.
    """
    if isinstance(error, ModelHTTPError):
        return not is_rejection(error)

    return isinstance(error, ModelAPIError)


@dataclass(frozen=True, slots=True)
class ChainLink:
    """One model of the judge's fallback chain; `model` is None when its key is missing."""

    name: str
    model: Model | None


def judge_chain(settings: Settings) -> list[ChainLink]:
    """The judge's models in the order they are tried: two OpenAI models, then Anthropic.

    The Anthropic model protects against a full OpenAI outage, which the OpenAI
    fallback cannot; it is used only when its key is configured.
    """
    openai_provider = (
        None
        if settings.openai_api_key is None
        else OpenAIProvider(api_key=settings.openai_api_key.get_secret_value())
    )
    anthropic_provider = (
        None
        if settings.anthropic_api_key is None
        else AnthropicProvider(api_key=settings.anthropic_api_key.get_secret_value())
    )

    def openai(name: str) -> ChainLink:
        if openai_provider is None:
            return ChainLink(name, None)
        return ChainLink(
            name, OpenAIChatModel(name, provider=openai_provider, settings=OPENAI_SETTINGS)
        )

    anthropic = ChainLink(
        settings.anthropic_model,
        None
        if anthropic_provider is None
        else AnthropicModel(settings.anthropic_model, provider=anthropic_provider),
    )

    return [openai(settings.openai_model), openai(settings.openai_fallback_model), anthropic]


def build_judge_model(settings: Settings) -> Model:
    if settings.openai_api_key is None:
        raise ValueError("OPENAI_API_KEY is required to build the judge model")

    models = [link.model for link in judge_chain(settings) if link.model is not None]
    primary, *fallbacks = models

    return FallbackModel(primary, *fallbacks, fallback_on=is_availability_error)

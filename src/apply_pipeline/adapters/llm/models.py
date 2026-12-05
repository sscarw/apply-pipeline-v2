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


def build_judge_model(settings: Settings) -> Model:
    if settings.openai_api_key is None:
        raise ValueError("OPENAI_API_KEY is required to build the judge model")

    openai_provider = OpenAIProvider(api_key=settings.openai_api_key.get_secret_value())

    primary_model = OpenAIChatModel(
        settings.openai_model,
        provider=openai_provider,
        settings=OPENAI_SETTINGS,
    )

    fallback_models: list[Model] = [
        OpenAIChatModel(
            settings.openai_fallback_model,
            provider=openai_provider,
            settings=OPENAI_SETTINGS,
        )
    ]

    # A second provider protects against a full OpenAI outage, which the
    # OpenAI fallback above cannot. It is added only when a key is configured.
    if settings.anthropic_api_key is not None:
        anthropic_provider = AnthropicProvider(
            api_key=settings.anthropic_api_key.get_secret_value()
        )

        fallback_models.append(
            AnthropicModel(
                settings.anthropic_model,
                provider=anthropic_provider,
            )
        )

    return FallbackModel(primary_model, *fallback_models, fallback_on=is_availability_error)

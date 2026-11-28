from pydantic_ai.models import Model
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIChatModelSettings
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.openai import OpenAIProvider

from apply_pipeline.config import Settings

# GPT-6 Luna and GPT-5.6 Luna are reasoning models. On Chat Completions they accept
# function tools (our structured output) and temperature only with reasoning off;
# any other effort is rejected with HTTP 400, which FallbackModel would silently
# treat as "primary is down" on every call.
OPENAI_SETTINGS = OpenAIChatModelSettings(openai_reasoning_effort="none")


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

    return FallbackModel(primary_model, *fallback_models)

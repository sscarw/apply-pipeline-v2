"""Check that every model of the judge's chain answers, one tiny request each.

The fallback chain is only tried when the primary model fails, so a broken fallback
(an expired key, a renamed model) stays hidden until the day it is needed. This sends
each model a request of a few tokens on its own and says how it went. It costs money
(about $0.001 for the chain), so it is run by hand, never in tests or CI.
"""

import asyncio
import time
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from pydantic_ai import Agent
from pydantic_ai.exceptions import AgentRunError, ModelAPIError, ModelHTTPError
from pydantic_ai.usage import RunUsage

from apply_pipeline.adapters.llm.models import ChainLink, is_rejection

CHECK_PROMPT = "Reply with the single word OK."


class LinkStatus(StrEnum):
    OK = "ok"
    # The provider refused the request (4xx other than 429): key, model name, parameters.
    REJECTED = "rejected"
    # No answer: 429, 5xx, a timeout or a dropped connection.
    UNAVAILABLE = "unavailable"
    # An answer that was not what a model should give for this prompt.
    BAD_ANSWER = "bad_answer"
    NO_KEY = "no key"


@dataclass(frozen=True, slots=True)
class LinkCheck:
    name: str
    status: LinkStatus
    seconds: float = 0.0
    cost_usd: Decimal | None = None
    detail: str = ""

    @property
    def failed(self) -> bool:
        """A model with a key that did not work; a missing key is not a failure."""
        return self.status not in (LinkStatus.OK, LinkStatus.NO_KEY)


async def check_link(link: ChainLink, *, timeout_seconds: float) -> LinkCheck:
    if link.model is None:
        return LinkCheck(link.name, LinkStatus.NO_KEY)

    agent = Agent(link.model, output_type=str, instructions=CHECK_PROMPT)
    usage = RunUsage()
    started = time.perf_counter()
    try:
        async with asyncio.timeout(timeout_seconds):
            result = await agent.run("ping", usage=usage)
    except TimeoutError:
        status, detail = LinkStatus.UNAVAILABLE, f"no answer in {timeout_seconds:.0f}s"
    except ModelAPIError as error:
        status = LinkStatus.REJECTED if is_rejection(error) else LinkStatus.UNAVAILABLE
        # Only the status: a provider's error body can quote part of the key.
        detail = (
            f"HTTP {error.status_code}"
            if isinstance(error, ModelHTTPError)
            else type(error).__name__
        )
    except AgentRunError as error:
        status, detail = LinkStatus.BAD_ANSWER, str(error)
    else:
        answered = result.output.strip().strip(".").upper() == "OK"
        status = LinkStatus.OK if answered else LinkStatus.BAD_ANSWER
        detail = "" if answered else f"answered {result.output[:40]!r}"

    return LinkCheck(
        link.name,
        status,
        seconds=time.perf_counter() - started,
        cost_usd=usage.cost if usage.requests else None,
        detail=detail,
    )


async def check_chain(links: list[ChainLink], *, timeout_seconds: float) -> list[LinkCheck]:
    """Check the models one after another, in the order the judge tries them."""
    return [await check_link(link, timeout_seconds=timeout_seconds) for link in links]

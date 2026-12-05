from collections.abc import Callable
from pathlib import Path

import httpx

from apply_pipeline.adapters.sources.http import PoliteHttp

FIXTURES = Path(__file__).parent / "fixtures"

Handler = Callable[[httpx.Request], httpx.Response]


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


async def _no_sleep(seconds: float) -> None:
    return None


def polite_http(handler: Handler) -> PoliteHttp:
    """PoliteHttp over a fake transport that never really waits."""
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return PoliteHttp(client, delay_seconds=4.0, sleep=_no_sleep)

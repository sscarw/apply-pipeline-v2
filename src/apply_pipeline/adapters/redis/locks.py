"""Locks in Redis, shared by every worker process.

A lock is a key set only if absent (`SET NX`) with a random token and an expiry. Only
the run that holds the token deletes it, in one atomic step (a Lua script), so a run
that outlived its expiry never frees a lock another run has taken since. The expiry
frees the lock of a run that died without releasing it.
"""

import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from redis.asyncio import Redis

_RELEASE = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""


class RedisLocks:
    def __init__(self, client: "Redis", *, prefix: str = "apply-pipeline:lock:") -> None:
        self._client = client
        self._prefix = prefix

    @asynccontextmanager
    async def hold(self, name: str, *, ttl_seconds: int) -> AsyncIterator[bool]:
        if ttl_seconds < 1:
            raise ValueError("ttl_seconds must be at least 1")
        key = self._prefix + name
        token = secrets.token_hex(16)
        taken = bool(await self._client.set(key, token, nx=True, ex=ttl_seconds))
        try:
            yield taken
        finally:
            if taken:
                await self._client.eval(_RELEASE, 1, key, token)

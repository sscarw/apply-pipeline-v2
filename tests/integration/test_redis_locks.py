"""Redis locks against a real Redis in Docker (testcontainers)."""

import asyncio
from collections.abc import AsyncIterator, Iterator

import pytest
from docker.errors import DockerException
from redis.asyncio import Redis
from testcontainers.community.redis import RedisContainer

from apply_pipeline.adapters.redis.locks import RedisLocks

# The same image as docker-compose.yml.
REDIS_IMAGE = "redis:7-alpine"


@pytest.fixture(scope="session")
def redis_url() -> Iterator[str]:
    container = RedisContainer(REDIS_IMAGE)
    try:
        container.start()
    except DockerException as error:
        pytest.skip(f"Docker is not available, Redis tests skipped: {error}")
    try:
        host = container.get_container_host_ip()
        if host == "localhost":
            host = "127.0.0.1"
        yield f"redis://{host}:{container.get_exposed_port(6379)}/0"
    finally:
        container.stop()


@pytest.fixture
async def client(redis_url: str) -> AsyncIterator[Redis]:
    client = Redis.from_url(redis_url)
    await client.flushdb()
    try:
        yield client
    finally:
        await client.aclose()


async def test_a_held_lock_is_not_given_twice(client: Redis) -> None:
    locks = RedisLocks(client)

    async with locks.hold("judge:1", ttl_seconds=60) as first:
        async with locks.hold("judge:1", ttl_seconds=60) as second:
            assert first is True
            assert second is False
        # The run that did not get the lock does not release it.
        assert await client.exists("apply-pipeline:lock:judge:1") == 1

    async with locks.hold("judge:1", ttl_seconds=60) as again:
        assert again is True


async def test_different_names_do_not_block_each_other(client: Redis) -> None:
    locks = RedisLocks(client)

    async with (
        locks.hold("ingest:dou", ttl_seconds=60) as dou,
        locks.hold("ingest:djinni", ttl_seconds=60) as djinni,
    ):
        assert dou and djinni


async def test_a_lock_is_released_after_an_error(client: Redis) -> None:
    locks = RedisLocks(client)

    with pytest.raises(RuntimeError):
        async with locks.hold("judge:1", ttl_seconds=60):
            raise RuntimeError("task failed")

    assert await client.exists("apply-pipeline:lock:judge:1") == 0


async def test_a_lock_of_a_dead_run_expires(client: Redis) -> None:
    locks = RedisLocks(client)
    # A run that died: it took the lock and never released it.
    await client.set("apply-pipeline:lock:judge:1", "dead-run", ex=1)

    async with locks.hold("judge:1", ttl_seconds=60) as taken:
        assert taken is False
    await asyncio.sleep(1.5)
    async with locks.hold("judge:1", ttl_seconds=60) as taken:
        assert taken is True


async def test_an_expired_owner_never_frees_the_next_owners_lock(client: Redis) -> None:
    locks = RedisLocks(client)
    slow = locks.hold("judge:1", ttl_seconds=1)
    assert await slow.__aenter__()
    await asyncio.sleep(1.5)  # the slow run outlived its expiry

    async with locks.hold("judge:1", ttl_seconds=60) as next_run:
        assert next_run
        await slow.__aexit__(None, None, None)  # the slow run ends now
        # Its token no longer matches, so the next run keeps its lock.
        assert await client.get("apply-pipeline:lock:judge:1") is not None

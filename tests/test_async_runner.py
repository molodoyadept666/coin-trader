import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from utils.async_runner import AsyncRunner


@pytest.fixture
def runner():
    with AsyncRunner("test-runner") as instance:
        yield instance


def test_returns_coroutine_result(runner):
    async def add(a, b):
        return a + b

    assert runner.run(add(2, 3)) == 5


def test_propagates_exceptions(runner):
    async def boom():
        raise ValueError("boom")

    with pytest.raises(ValueError, match="boom"):
        runner.run(boom())


def test_runs_in_background_thread(runner):
    async def thread_name():
        return threading.current_thread().name

    assert runner.run(thread_name()) == "test-runner"
    assert threading.current_thread().name != "test-runner"


def test_all_calls_share_one_loop(runner):
    async def current_loop():
        return asyncio.get_running_loop()

    assert runner.run(current_loop()) is runner.run(current_loop())


def test_state_bound_to_loop_survives_between_calls(runner):
    # asyncio.Lock и Queue привязаны к loop: с asyncio.run() на каждый вызов это ломается.
    lock = asyncio.Lock()
    results = []

    async def locked_append(value):
        async with lock:
            results.append(value)

    runner.run(locked_append(1))
    runner.run(locked_append(2))

    assert results == [1, 2]


def test_concurrent_calls_from_many_threads(runner):
    async def double(x):
        await asyncio.sleep(0.01)
        return x * 2

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda x: runner.run(double(x)), range(20)))

    assert results == [x * 2 for x in range(20)]


def test_timeout_cancels_coroutine(runner):
    cancelled = threading.Event()

    async def slow():
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    with pytest.raises(TimeoutError):
        runner.run(slow(), timeout=0.05)

    assert cancelled.wait(1)


def test_run_from_runner_thread_is_rejected(runner):
    async def inner():
        return 1

    async def outer():
        coro = inner()
        try:
            runner.run(coro)
        except RuntimeError as exc:
            return str(exc)

    assert "нельзя вызывать" in runner.run(outer())


def test_run_after_close_is_rejected():
    runner = AsyncRunner()
    runner.close()

    async def noop():
        return 1

    with pytest.raises(RuntimeError, match="закрыт"):
        runner.run(noop())


def test_close_is_idempotent():
    runner = AsyncRunner()

    runner.close()
    runner.close()


def test_close_stops_thread_and_loop():
    runner = AsyncRunner()
    thread = runner._thread

    runner.close()

    assert not thread.is_alive()
    assert runner._loop.is_closed()


def test_close_cancels_pending_tasks():
    runner = AsyncRunner()
    cancelled = threading.Event()
    started = threading.Event()

    async def background():
        started.set()
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    async def spawn():
        asyncio.get_running_loop().create_task(background())

    runner.run(spawn())
    assert started.wait(1)

    started_at = time.monotonic()
    runner.close()

    assert cancelled.is_set()
    assert time.monotonic() - started_at < 2

import asyncio
import gc
import weakref
from unittest import mock

import async_timeout
import pytest

from channels.exceptions import StopConsumer
from channels.utils import await_many_dispatch


class _Payload:
    def __init__(self, data):
        self.data = data


@pytest.mark.asyncio
async def test_await_many_dispatch_releases_dispatched_result_while_idle():
    """
    Ensures await_many_dispatch does not retain references to the last
    dispatched message or completed task while waiting for the next event.
    """
    queue = asyncio.Queue()
    dispatched = asyncio.Event()

    payload = _Payload(bytearray(1024 * 1024))
    payload_ref = weakref.ref(payload)
    queue.put_nowait(payload)
    del payload

    async def dispatch(message):
        assert isinstance(message, _Payload)
        dispatched.set()

    runner = asyncio.create_task(await_many_dispatch([queue.get], dispatch))
    try:
        async with async_timeout.timeout(2):
            await dispatched.wait()
        # Allow the dispatch loop to suspend back on asyncio.wait()
        await asyncio.sleep(0)
        gc.collect()
        assert payload_ref() is None
    finally:
        runner.cancel()
        with pytest.raises(asyncio.CancelledError):
            await runner


@pytest.mark.asyncio
async def test_await_many_dispatch_cancel_callback_on_timeout():
    async def sleep_task():
        await asyncio.sleep(10)

    cancel_callback = mock.AsyncMock()
    with pytest.raises(asyncio.TimeoutError):
        async with async_timeout.timeout(0.05):
            await await_many_dispatch(
                [sleep_task], sleep_task, cancel_callback=cancel_callback
            )
    cancel_callback.assert_awaited_once()


@pytest.mark.asyncio
async def test_await_many_dispatch_cancel_callback_when_sibling_already_done():
    """
    Even if a sibling callable already completed before StopConsumer is raised,
    cancel_callback must still be invoked exactly once on exit.
    """
    q1 = asyncio.Queue()
    q2 = asyncio.Queue()
    q1.put_nowait({"type": "stop"})
    q2.put_nowait({"type": "queued.message"})

    cancel_callback = mock.AsyncMock()

    async def dispatch(message):
        if message["type"] == "stop":
            raise StopConsumer()

    with pytest.raises(StopConsumer):
        await await_many_dispatch(
            [q1.get, q2.get], dispatch, cancel_callback=cancel_callback
        )
    cancel_callback.assert_awaited_once()

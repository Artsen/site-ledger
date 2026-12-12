"""Controlled async ordering tests for the production task request fence."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from app.browser.task_probe_fence import (
    FENCE_FIELD,
    FENCE_VERSION,
    TaskRequestFence,
    validate_frozen_fence,
)


@pytest.mark.asyncio
async def test_pending_route_is_rechecked_after_metadata_wait() -> None:
    fence = TaskRequestFence()
    route = AsyncMock()
    metadata_started = asyncio.Event()
    metadata_finished = asyncio.Event()

    async def route_handler() -> None:
        if await fence.abort_if_engaged(route):
            return
        metadata_started.set()
        await metadata_finished.wait()
        if await fence.abort_if_engaged(route):
            return
        await route.continue_()

    task = asyncio.create_task(route_handler())
    await metadata_started.wait()
    fence.engage()
    metadata_finished.set()
    await task
    route.abort.assert_awaited_once_with("blockedbyclient")
    route.continue_.assert_not_awaited()
    assert fence.blocked == 1


@pytest.mark.asyncio
async def test_ordinary_route_is_not_blocked_and_engagement_is_monotonic() -> None:
    fence = TaskRequestFence()
    route = AsyncMock()
    assert not await fence.abort_if_engaged(route)
    route.abort.assert_not_awaited()
    fence.engage()
    assert await fence.abort_if_engaged(route)
    fence.engage()
    assert await fence.abort_if_engaged(route)
    assert fence.blocked == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("close_fails", [False, True])
async def test_close_retains_routes_and_blocks_teardown_requests(close_fails: bool) -> None:
    fence = TaskRequestFence()
    route = AsyncMock()
    context = AsyncMock()

    async def close() -> None:
        assert await fence.abort_if_engaged(route)
        if close_fails:
            raise RuntimeError("fixture close failed")

    context.close.side_effect = close
    if close_fails:
        with pytest.raises(RuntimeError, match="fixture close failed"):
            await fence.close_context(context)
    else:
        await fence.close_context(context)
    context.close.assert_awaited_once()
    context.unroute_all.assert_not_awaited()
    assert await fence.abort_if_engaged(route)
    assert fence.blocked == 2


@pytest.mark.asyncio
async def test_cancelled_close_does_not_remove_fence() -> None:
    fence = TaskRequestFence()
    context = AsyncMock()
    context.close.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        await fence.close_context(context)
    assert await fence.abort_if_engaged(AsyncMock())
    context.unroute_all.assert_not_awaited()


def test_frozen_fence_compatibility() -> None:
    validate_frozen_fence({})
    validate_frozen_fence({"task_probe": "keyboard-focus-v1"})
    validate_frozen_fence({"task_probe": "keyboard-focus-v1", FENCE_FIELD: FENCE_VERSION})
    for configuration in (
        {"task_probe": "keyboard-focus-v1", FENCE_FIELD: "unsupported"},
        {"task_probe": "keyboard-focus-v1", FENCE_FIELD: None},
        {FENCE_FIELD: FENCE_VERSION},
    ):
        with pytest.raises(ValueError, match="incompatible"):
            validate_frozen_fence(configuration)

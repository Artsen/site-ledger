"""Monotonic request fence for the lifetime of an opted-in task probe context.

This complements offline/CDP controls; it is not a network-isolation proof.
A route callback which began before the fence must check again after its
asynchronous metadata/destination work and before continuing the request.
"""

from __future__ import annotations

from typing import Any

FENCE_VERSION = "close-before-unroute-v1"
FENCE_FIELD = "task_probe_fence_version"


def validate_frozen_fence(configuration: dict[str, Any]) -> None:
    """Historical Runs lack the marker; new Runs freeze the producer contract."""
    if FENCE_FIELD in configuration and (
        configuration[FENCE_FIELD] != FENCE_VERSION or configuration.get("task_probe") is None
    ):
        raise ValueError("Render Run has an incompatible task probe fence requirement.")


class TaskRequestFence:
    def __init__(self) -> None:
        self._active = False
        self._blocked = 0

    @property
    def blocked(self) -> int:
        return self._blocked

    def engage(self) -> None:
        self._active = True

    async def abort_if_engaged(self, route: Any) -> bool:
        if not self._active:
            return False
        self._blocked += 1
        await route.abort("blockedbyclient")
        return True

    async def close_context(self, context: Any) -> None:
        # Keep the installed route handler present even on an exception or
        # cancellation. Never unroute first, even if offline setup failed.
        self.engage()
        await context.close()

"""Shared HTTP retry/backoff, secret redaction, and TTL+singleflight cache helpers."""

from __future__ import annotations

import asyncio
import copy
import random
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Any

import httpx


def redact_secret(text: str, secret: str) -> str:
    """Replace any occurrence of secret in text with [REDACTED]."""
    if secret and secret in text:
        return text.replace(secret, "[REDACTED]")
    return text


def retry_delay(
    response: httpx.Response | None,
    attempt: int,
    *,
    base: float = 0.5,
    cap: float = 10.0,
    jitter: bool = True,
) -> float:
    """Compute retry delay honoring numeric Retry-After, else exponential backoff + jitter."""
    if response is not None:
        raw = response.headers.get("Retry-After", "").strip()
        if raw.isdigit():
            return min(max(float(raw), 0.5), cap)
    delay = min(base * (2 ** max(attempt - 1, 0)), cap)
    if jitter:
        delay *= random.uniform(0.85, 1.15)
    return delay


class SingleflightTTLCache:
    """LRU TTL cache with in-flight request deduplication (singleflight).

    Stores a deep copy on write. Reads return a shallow top-level copy so callers
    can safely attach metadata flags (e.g. ``cached=True``) without recursively
    deepcopying every nested row on every cache hit.
    """

    def __init__(self, ttl_seconds: float, max_items: int = 256) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_items = max_items
        self._items: OrderedDict[tuple[Any, ...], tuple[float, dict[str, Any]]] = OrderedDict()
        self._inflight: dict[tuple[Any, ...], asyncio.Task[dict[str, Any]]] = {}
        self._inflight_loop: asyncio.AbstractEventLoop | None = None

    def clear(self) -> None:
        self._items.clear()
        self._inflight.clear()
        self._inflight_loop = None

    def get(self, key: tuple[Any, ...]) -> dict[str, Any] | None:
        entry = self._items.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if expires_at < time.monotonic():
            self._items.pop(key, None)
            return None
        self._items.move_to_end(key)
        return dict(value)

    def put(self, key: tuple[Any, ...], value: dict[str, Any]) -> None:
        if self.ttl_seconds <= 0:
            return
        self._items[key] = (time.monotonic() + self.ttl_seconds, copy.deepcopy(value))
        self._items.move_to_end(key)
        while len(self._items) > self.max_items:
            self._items.popitem(last=False)

    def _sync_loop(self) -> None:
        loop = asyncio.get_running_loop()
        if self._inflight_loop is not loop:
            self._inflight.clear()
            self._inflight_loop = loop

    async def get_or_load(
        self,
        key: tuple[Any, ...],
        loader: Callable[[], Awaitable[dict[str, Any]]],
    ) -> tuple[dict[str, Any], bool]:
        """Return (result, from_cache). Concurrent misses share one loader task."""
        cached = self.get(key)
        if cached is not None:
            return cached, True

        self._sync_loop()
        task = self._inflight.get(key)
        if task is None:
            async def _run() -> dict[str, Any]:
                try:
                    return await loader()
                finally:
                    self._inflight.pop(key, None)

            task = asyncio.create_task(_run())
            self._inflight[key] = task
            result = await task
            return dict(result), False

        result = await asyncio.shield(task)
        return dict(result), True

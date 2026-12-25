from __future__ import annotations

import asyncio
import unittest

import httpx

from travel_mcp.http_client import SingleflightTTLCache, redact_secret, retry_delay


class HttpClientHelpersTests(unittest.IsolatedAsyncioTestCase):
    def test_redact_secret_replaces_all_occurrences(self) -> None:
        self.assertEqual(redact_secret("k=abc&x=abc", "abc"), "k=[REDACTED]&x=[REDACTED]")
        self.assertEqual(redact_secret("no-secret", ""), "no-secret")

    def test_retry_delay_honors_retry_after_header(self) -> None:
        resp = httpx.Response(429, headers={"Retry-After": "3"})
        self.assertEqual(retry_delay(resp, 1, base=0.5, cap=10.0), 3.0)
        resp_big = httpx.Response(429, headers={"Retry-After": "999"})
        self.assertEqual(retry_delay(resp_big, 1, base=0.5, cap=10.0), 10.0)

    def test_retry_delay_exponential_backoff_without_jitter(self) -> None:
        self.assertEqual(retry_delay(None, 1, base=0.5, cap=10.0, jitter=False), 0.5)
        self.assertEqual(retry_delay(None, 2, base=0.5, cap=10.0, jitter=False), 1.0)
        self.assertEqual(retry_delay(None, 3, base=0.5, cap=10.0, jitter=False), 2.0)
        self.assertEqual(retry_delay(None, 10, base=0.5, cap=5.0, jitter=False), 5.0)

    async def test_singleflight_deduplicates_concurrent_cold_requests(self) -> None:
        cache = SingleflightTTLCache(ttl_seconds=60.0, max_items=16)
        calls = 0

        async def loader() -> dict:
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.03)
            data = {"ok": True, "calls": calls}
            cache.put(("k",), data)
            return data

        results = await asyncio.gather(*[cache.get_or_load(("k",), loader) for _ in range(10)])
        self.assertEqual(calls, 1)
        self.assertEqual(sum(1 for _, from_cache in results if not from_cache), 1)
        self.assertEqual(sum(1 for _, from_cache in results if from_cache), 9)
        self.assertTrue(all(item["ok"] for item, _ in results))

    async def test_singleflight_cleans_up_on_error(self) -> None:
        cache = SingleflightTTLCache(ttl_seconds=60.0, max_items=16)
        calls = 0

        async def failing_loader() -> dict:
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.01)
            raise RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            await cache.get_or_load(("err",), failing_loader)
        self.assertEqual(calls, 1)

        async def ok_loader() -> dict:
            return {"recovered": True}

        val, from_cache = await cache.get_or_load(("err",), ok_loader)
        self.assertFalse(from_cache)
        self.assertEqual(val, {"recovered": True})


if __name__ == "__main__":
    unittest.main()

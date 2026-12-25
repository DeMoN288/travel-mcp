"""Baseline + regression tests for the weak spots found during project review.

The five "known gap" tests were recorded as expected failures before fixes
(see docs/baseline.json) and now must pass normally.
"""

from __future__ import annotations

import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from travel_mcp import flights, server, tourvisor
from travel_mcp.errors import ProviderAccessError


class FakeResponse:
    def __init__(self, data=None, status_code=200, headers=None):
        self.data = data
        self.status_code = status_code
        self.headers = headers or {}

    def json(self):
        return self.data


class FakeAsyncClient:
    def __init__(self, response):
        self.response = response
        self.is_closed = False
        self.get = AsyncMock(return_value=response)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None


# ------------------------------------------------------------------ contract (passing now)


class ContractBaselineTests(unittest.TestCase):
    def setUp(self):
        flights.clear_cache()

    def test_server_registers_17_tools(self):
        expected = {
            "find_departure", "find_country", "resolve_destination", "resolve_airport",
            "travel_status", "tours_min_prices", "tours_hot_deals", "tours_search",
            "tours_continue_search", "tours_result_page", "tour_details", "compare_tours",
            "flights_search", "flights_calendar", "flights_link", "flights_ribbon",
            "flights_open",
        }

        async def run():
            return {t.name for t in await server.mcp.list_tools()}

        self.assertEqual(asyncio.run(run()), expected)

    def test_tourvisor_get_maps_401_to_access_error(self):
        async def run():
            def handler(request: httpx.Request) -> httpx.Response:
                return httpx.Response(401, json={"error": "denied"})

            real_client = httpx.AsyncClient
            with patch.object(
                tourvisor.httpx,
                "AsyncClient",
                side_effect=lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw),
            ):
                with self.assertRaises(ProviderAccessError):
                    await tourvisor._get("https://tourvisor.ru/xml/test.php")

        asyncio.run(run())

    def test_tourvisor_get_retries_429_then_succeeds(self):
        async def run():
            calls = {"n": 0}

            def handler(request: httpx.Request) -> httpx.Response:
                calls["n"] += 1
                if calls["n"] == 1:
                    return httpx.Response(429, headers={"Retry-After": "1"}, json={"error": "slow"})
                return httpx.Response(200, json={"ok": True})

            real_client = httpx.AsyncClient
            with patch.object(
                tourvisor.httpx,
                "AsyncClient",
                side_effect=lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw),
            ), patch.object(tourvisor.asyncio, "sleep", new=AsyncMock()):
                payload = await tourvisor._get("https://tourvisor.ru/xml/test.php")
            return calls["n"], payload

        attempts, payload = asyncio.run(run())
        self.assertEqual(attempts, 2)
        self.assertEqual(payload, {"ok": True})

    def test_continue_search_without_state_degrades_to_snapshot(self):
        async def run():
            page = {"request_id": "gone", "progress": 100, "operators": {}, "blocks": [], "decode": {}}
            tourvisor._SEARCH_STATES.pop("gone", None)
            with patch.object(tourvisor, "result_page", new=AsyncMock(return_value=page)):
                return await tourvisor.continue_search("gone", wait_seconds=0)

        res = asyncio.run(run())
        self.assertEqual(res["request_id"], "gone")
        self.assertEqual(res["warnings"][0]["code"], "state_missing")


# ------------------------------------------------------------------ regression: fixed gaps


class KnownGapBaselineTests(unittest.TestCase):
    def setUp(self):
        flights.clear_cache()

    def test_flights_tp_get_retries_transient_transport_error(self):
        """_tp_get retries a transient network error."""
        async def run():
            calls = {"n": 0}

            def handler(request: httpx.Request) -> httpx.Response:
                calls["n"] += 1
                if calls["n"] == 1:
                    raise httpx.ConnectError("transient", request=request)
                return httpx.Response(200, json={"success": True, "data": []})

            real_client = httpx.AsyncClient
            with patch.dict("os.environ", {"TRAVELPAYOUTS_TOKEN": "test-token"}), patch.object(
                flights.httpx,
                "AsyncClient",
                side_effect=lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw),
            ), patch.object(flights.asyncio, "sleep", new=AsyncMock()):
                raw = await flights._tp_get("/aviasales/v3/prices_for_dates", {"origin": "MOW"})
            return calls["n"], raw

        attempts, raw = asyncio.run(run())
        self.assertEqual(attempts, 2)
        self.assertIs(raw.get("success"), True)

    def test_flights_calendar_response_is_cached(self):
        """Repeated identical flights_calendar calls reuse the cached response."""
        async def run():
            raw = {"success": True, "data": {"2027-01-03": {"price": 25000}}}
            mock = AsyncMock(return_value=raw)
            with patch.object(flights, "_tp_get", new=mock):
                first = await flights.flight_calendar("MOW", "SYX", "2027-01", currency="rub")
                second = await flights.flight_calendar("MOW", "SYX", "2027-01", currency="rub")
            return mock.await_count, first["count"], second["count"]

        calls, first_count, second_count = asyncio.run(run())
        self.assertEqual(calls, 1)
        self.assertEqual((first_count, second_count), (1, 1))

    def test_flights_reuses_shared_http_client(self):
        """flights.py keeps one shared AsyncClient per event loop."""
        created = {"n": 0}

        class CountingClient:
            def __init__(self, **kwargs):
                created["n"] += 1
                self.is_closed = False
                self.response = FakeResponse({"success": True, "data": []})
                self.get = AsyncMock(return_value=self.response)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return None

        async def run():
            with patch.dict("os.environ", {"TRAVELPAYOUTS_TOKEN": "test-token"}), patch.object(
                flights.httpx, "AsyncClient", CountingClient
            ):
                await flights._tp_get("/aviasales/v3/prices_for_dates", {"origin": "MOW"})
                await flights._tp_get("/aviasales/v3/prices_for_dates", {"origin": "MOW"})

        asyncio.run(run())
        self.assertEqual(created["n"], 1)

    def test_price_ribbon_retries_on_429(self):
        """Ribbon retries on HTTP 429 instead of failing immediately."""
        async def run():
            client = FakeAsyncClient(None)
            client.get = AsyncMock(
                side_effect=[
                    FakeResponse(None, status_code=429, headers={"Retry-After": "1"}),
                    FakeResponse({"prices": []}, status_code=200),
                ]
            )
            with patch.object(flights.httpx, "AsyncClient", side_effect=lambda **kw: client):
                with patch.object(flights.asyncio, "sleep", new=AsyncMock()):
                    res = await flights.price_ribbon(
                        "KZN", "HRG", "2027-01-03", "2027-01-05", "2027-01-11", "2027-01-12"
                    )
            return client.get.await_count, res["count"]

        attempts, count = asyncio.run(run())
        self.assertEqual(attempts, 2)
        self.assertEqual(count, 0)

    def test_concurrent_continue_search_serializes_polls(self):
        """Two concurrent continue_search calls for one request_id poll one at a time."""
        async def run():
            state = tourvisor.SearchState(
                request_id="req-conc",
                departure_id=1,
                country_id=1,
                params={
                    "departure": "1",
                    "country": "1",
                    "datefrom": "03.01.2027",
                    "dateto": "03.01.2027",
                    "nightsfrom": "6",
                    "nightsto": "14",
                    "adults": "2",
                    "child": "0",
                    "currency": "0",
                },
                filters={
                    "region": "",
                    "return_from": "",
                    "return_to": "",
                    "min_stars": 0,
                    "min_rating": 0.0,
                },
                adults=2,
                children=[],
                currency=0,
            )
            tourvisor._SEARCH_STATES[state.request_id] = state
            active = {"now": 0, "max": 0}

            async def fake_result_page(_rid):
                active["now"] += 1
                active["max"] = max(active["max"], active["now"])
                await asyncio.sleep(0.05)
                active["now"] -= 1
                return {"request_id": "req-conc", "progress": 100, "operators": {}, "blocks": [], "decode": {}}

            try:
                with patch.object(tourvisor, "result_page", new=fake_result_page):
                    await asyncio.gather(
                        tourvisor.continue_search("req-conc", wait_seconds=0.3),
                        tourvisor.continue_search("req-conc", wait_seconds=0.3),
                    )
            finally:
                tourvisor._SEARCH_STATES.pop("req-conc", None)
            return active["max"]

        self.assertEqual(asyncio.run(run()), 1)


if __name__ == "__main__":
    unittest.main()

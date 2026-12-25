import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from travel_mcp import flights
from travel_mcp.errors import NoTokenError, ProviderAccessError, ProviderProtocolError


class FakeResponse:
    def __init__(self, data=None, status_code=200):
        self.data = data
        self.status_code = status_code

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


class FlightTests(unittest.TestCase):
    def setUp(self):
        flights.clear_cache()

    def test_passenger_validation_rejects_invalid_counts(self):
        with self.assertRaises(ValueError):
            flights._normalize_passengers(0, 0, 0)
        with self.assertRaises(ValueError):
            flights._normalize_passengers(1, -1, 0)
        with self.assertRaises(ValueError):
            flights._normalize_passengers(1, 0, 2)
        self.assertEqual(
            flights._normalize_passengers(2, 1, 1),
            {"adults": 2, "children": 1, "infants": 1},
        )

    def test_aviasales_link_keeps_passenger_counts_and_validates(self):
        self.assertEqual(
            flights.aviasales_link("KZN", "HRG", "2027-01-03", "2027-01-11", 3, 1, 0),
            "https://www.aviasales.ru/search/KZN0301HRG1101KZN310",
        )
        with self.assertRaises(ValueError):
            flights.aviasales_link("MOSCOW", "SYX", "2027-01-03")
        with self.assertRaises(ValueError):
            flights.aviasales_link("MOW", "MOW", "2027-01-03")
        with self.assertRaises(ValueError):
            flights.aviasales_link("MOW", "SYX", "2027-01-11", "2027-01-03")

    def test_exact_day_filters_month_cache_locally(self):
        async def run():
            sample = {
                "success": True,
                "data": [
                    {"origin": "MOW", "destination": "SYX", "price": 50000, "departure_at": "2027-01-02T10:00:00Z"},
                    {"origin": "MOW", "destination": "SYX", "price": "70000", "departure_at": "2027-01-03T12:00:00+03:00", "link": "/search/MOW0301SYX1"},
                    {"origin": "MOW", "destination": "SYX", "price": 60000, "departure_at": "2027-01-03T18:00:00+03:00", "link": "https://evil.example/x"},
                ],
            }
            with patch.object(flights, "_tp_get", new=AsyncMock(return_value=sample)):
                result = await flights.flight_prices("MOW", "SYX", "2027-01-03", limit=10)
            self.assertEqual(result["count"], 2)
            self.assertEqual(result["date_precision"], "day")
            self.assertFalse(result["coverage_complete"])
            self.assertEqual([r["price"] for r in result["results"]], [60000, 70000])
            self.assertIsNone(result["results"][0]["link"])
            self.assertEqual(result["results"][1]["link"], "https://www.aviasales.ru/search/MOW0301SYX1")
        asyncio.run(run())

    def test_round_trip_and_one_way_validation(self):
        async def run():
            with self.assertRaises(ValueError):
                await flights.flight_prices("MOW", "SYX", "2027-01-03", one_way=False)
            with self.assertRaises(ValueError):
                await flights.flight_prices("MOW", "SYX", "2027-01-03", return_date="2027-01-11", one_way=True)
            with self.assertRaises(ValueError):
                await flights.flight_prices("MOW", "SYX", "2027-13")
        asyncio.run(run())

    def test_tp_get_uses_header_and_never_leaks_token(self):
        async def run():
            secret = "SECRET_TEST_TOKEN_123456"
            seen = {}

            def handler(request: httpx.Request) -> httpx.Response:
                seen["url"] = str(request.url)
                seen["header"] = request.headers.get("X-Access-Token")
                return httpx.Response(401, json={"error": "unauthorized"})

            with patch.dict("os.environ", {"TRAVELPAYOUTS_TOKEN": secret}):
                real_client = httpx.AsyncClient
                with patch.object(
                    flights.httpx,
                    "AsyncClient",
                    side_effect=lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw),
                ):
                    with self.assertRaises(ProviderAccessError) as ctx:
                        await flights._tp_get("/aviasales/v3/prices_for_dates", {"origin": "MOW", "destination": "SYX"})
            self.assertNotIn(secret, seen["url"])
            self.assertEqual(seen["header"], secret)
            self.assertNotIn(secret, str(ctx.exception))
        asyncio.run(run())

    def test_missing_token_raises_no_token_error(self):
        async def run():
            with patch.dict("os.environ", {"TRAVELPAYOUTS_TOKEN": ""}):
                with self.assertRaises(NoTokenError):
                    await flights.flight_prices("MOW", "IST", "2027-01-03")
        asyncio.run(run())

    def test_negative_limit_is_clamped(self):
        async def run():
            data = {
                "success": True,
                "data": [
                    {"price": 100, "departure_at": "2027-01-03"},
                    {"price": 200, "departure_at": "2027-01-04"},
                ],
            }
            with patch.object(flights, "_tp_get", new=AsyncMock(return_value=data)):
                result = await flights.flight_prices("MOW", "IST", "2027-01", limit=-1)
            self.assertEqual(result["count"], 1)
        asyncio.run(run())

    def test_calendar_sorts_chronologically_and_skips_invalid(self):
        async def run():
            raw = {
                "success": True,
                "data": {
                    "2027-01-10": {"price": 10000},
                    "2027-01-03": {"price": 25000},
                    "2027-02-01": {"price": 5000},
                    "bad-date": {"price": 1000},
                },
            }
            with patch.object(flights, "_tp_get", new=AsyncMock(return_value=raw)):
                result = await flights.flight_calendar("MOW", "SYX", "2027-01")
            self.assertEqual([r["date"] for r in result["results"]], ["2027-01-03", "2027-01-10"])
            self.assertEqual(result["cheapest_date"], "2027-01-10")
            self.assertEqual(result["skipped_invalid"], 2)
        asyncio.run(run())

    def test_ribbon_validations_and_dedup(self):
        async def run():
            client = FakeAsyncClient(
                FakeResponse(
                    {
                        "prices": [
                            {"depart_date": "2027-01-03", "return_date": "2027-01-11", "value": "55000.4"},
                            {"depart_date": "2027-01-03", "return_date": "2027-01-11", "value": 52000},
                            {"depart_date": "2027-01-03", "return_date": "2027-01-11", "value": float("nan")},
                        ]
                    }
                )
            )
            with patch.object(flights.httpx, "AsyncClient", return_value=client):
                res = await flights.price_ribbon(
                    "KZN", "HRG", "2027-01-03", "2027-01-05", "2027-01-11", "2027-01-12", adults=2, children=1, infants=0
                )
            self.assertEqual(res["count"], 1)
            self.assertEqual(res["results"][0]["price"], 52000)

            with self.assertRaises(ValueError):
                await flights.price_ribbon("KZN", "HRG", "2027-01-10", "2027-01-15", "2027-01-01", "2027-01-05")
            with self.assertRaises(ValueError):
                await flights.price_ribbon("KZN", "HRG", "2027-01-03", "2027-01-05", "2027-01-11", "2027-01-12", one_way=True)
            with self.assertRaises(ValueError):
                await flights.price_ribbon("KZN", "HRG", "2027-01-01", "2027-03-01", one_way=True)
        asyncio.run(run())

    def test_ribbon_rejects_unexpected_json_shape(self):
        async def run():
            client = FakeAsyncClient(FakeResponse({"message": "bad response"}))
            with patch.object(flights.httpx, "AsyncClient", return_value=client):
                with self.assertRaisesRegex(ProviderProtocolError, "no prices list"):
                    await flights.price_ribbon("KZN", "HRG", "2027-01-03", "2027-01-05", "2027-01-11", "2027-01-12")
        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()

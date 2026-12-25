import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from travel_mcp import tourvisor


def sample_page(tours, *, region="Хургада", country="Египет"):
    return {
        "operators": {1: "Operator A", 2: "Operator B"},
        "blocks": [
            {
                "id": index,
                "operator": item.get("operator", 1),
                "hotel": [
                    {
                        "id": item.get("hotel_id", 101),
                        "tour": [
                            {
                                "id": item["id"],
                                "pr": item["price"],
                                "prclean": item.get("clean"),
                                "prfuel": item.get("fuel", 0),
                                "dt": item["depart"],
                                "nt": item["nights"],
                                "ml": 7,
                                "rm": 1,
                                "ct": item.get("city_id", 1),
                            }
                        ],
                    }
                ],
            }
            for index, item in enumerate(tours, start=1)
        ],
        "decode": {
            "hotels": {
                "101": {
                    "name": "Test Hotel",
                    "stars": "4",
                    "rating": "4,2",
                    "region": region,
                    "country": country,
                    "countrycode": "1",
                    "pic": "https://example.test/hotel.jpg",
                }
            },
            "meal": {"7": {"name": "AI"}},
            "rooms": {"1": {"name": "Standard"}},
            "tourname": {},
            "cityto": {"1": {"name": region}},
        },
    }


class TourvisorTests(unittest.TestCase):
    def test_search_tours_filters_before_best_by_hotel(self):
        page = sample_page(
            [
                {"id": "cheap-jan9", "price": 70000, "depart": "2027-01-03", "nights": 6},
                {"id": "jan11", "price": 80000, "depart": "2027-01-03", "nights": 8},
            ]
        )
        page["progress"] = 100
        page["request_id"] = "999"

        async def run():
            with patch.object(
                tourvisor,
                "start_search",
                new=AsyncMock(
                    return_value={
                        "request_id": "999",
                        "departure_id": 1,
                        "country_id": 1,
                        "operators": [],
                        "params": {
                            "departure": "1",
                            "country": "1",
                            "datefrom": "03.01.2027",
                            "dateto": "03.01.2027",
                            "nightsfrom": "6",
                            "nightsto": "8",
                            "adults": "2",
                            "child": "2",
                            "currency": "0",
                        },
                    }
                ),
            ), patch.object(tourvisor, "result_page", new=AsyncMock(return_value=page)):
                return await tourvisor.search_tours(
                    departure="Москва",
                    country="Египет",
                    date_from="2027-01-03",
                    adults=2,
                    children=[5, 9],
                    region="Хургада",
                    return_from="2027-01-11",
                    return_to="2027-01-12",
                )

        res = asyncio.run(run())
        self.assertEqual([row["tour_id"] for row in res["results"]], ["jan11"])
        self.assertEqual(res["results"][0]["total_price"], 320000)
        self.assertIn("s_j_date_from=03.01.2027", res["result_link"])
        self.assertIn("s_j_date_to=03.01.2027", res["result_link"])

    def test_aggregate_handles_string_prices_and_bad_records(self):
        page = sample_page(
            [
                {"id": "str-high", "price": "120000", "fuel": "12000", "depart": "03.01.2027", "nights": 7},
                {"id": "num-low", "price": 90000, "fuel": "5000", "depart": "2027-01-03", "nights": 7},
                {"id": "bad-neg", "price": -100, "depart": "2027-01-03", "nights": 7},
                {"id": "bad-bool", "price": True, "depart": "2027-01-03", "nights": 7},
            ]
        )
        rows = tourvisor.aggregate(page, pax=2, limit=10)
        self.assertEqual([r["tour_id"] for r in rows], ["num-low", "str-high"])
        self.assertEqual(rows[1]["price_per_person"], 120000)
        self.assertEqual(rows[1]["total_price"], 240000)
        self.assertEqual(rows[1]["total_price_clean"], 228000)
        self.assertEqual(rows[0]["rating"], 4.2)

    def test_aggregate_operator_string_id_matches(self):
        page = sample_page([{"id": "t1", "price": 50000, "operator": "2", "depart": "2027-01-03", "nights": 7}])
        rows = tourvisor.aggregate(page)
        self.assertEqual(rows[0]["operator"], "Operator B")
        self.assertEqual(rows[0]["operator_id"], 2)

    def test_tour_detail_strict_actsuccess_and_currency(self):
        raw = {
            "data": {
                "result": {
                    "actsuccess": "0",
                    "cleanprice": {"value": "100000"},
                    "contents": "Трансфер",
                    "flights": {
                        "defaultSet": {
                            "fuelCharge": {"value": "15000"},
                            "forward": [{"number": "SU204", "maxWeightBaggageKg": 0}],
                            "reverse": [],
                        }
                    },
                }
            }
        }
        detail = tourvisor._norm_tour_detail(raw, "123", requested_currency=3)
        self.assertFalse(detail["actual"])
        self.assertEqual(detail["price"], 115000)
        self.assertIsNone(detail["currency"])
        self.assertEqual(detail["requested_currency"], "KZT")
        self.assertEqual(detail["services"], ["Трансфер"])
        self.assertEqual(detail["flights"][0]["baggage_kg"], 0)

    def test_compare_tours_rejects_currency_mismatch(self):
        async def run():
            d1 = {"tour_id": "t1", "actual": True, "price": 100000, "currency": "RUB"}
            d2 = {"tour_id": "t2", "actual": True, "price": 50000, "currency": "KZT"}
            with patch.object(tourvisor, "tour_details", new=AsyncMock(side_effect=[d1, d2])):
                res = await tourvisor.compare_tours(["t1", "t2", "t1"])
            self.assertFalse(res["comparison_available"])
            self.assertEqual(res["comparison_error"], "currency_mismatch")
            self.assertEqual(res["count"], 2)
        asyncio.run(run())

    def test_partial_date_range_uses_given_boundary(self):
        with patch.object(tourvisor, "_get", new=AsyncMock(return_value={"result": {"requestid": 10}})) as get:
            asyncio.run(tourvisor.start_search("Москва", "Египет", date_from="2027-01-03"))
        params = get.await_args.args[1]
        self.assertEqual(params["datefrom"], "03.01.2027")
        self.assertEqual(params["dateto"], "03.01.2027")

    def test_invalid_date_and_return_range_fail_before_network(self):
        with patch.object(tourvisor, "_get", new=AsyncMock()) as get:
            with self.assertRaises(ValueError):
                asyncio.run(tourvisor.start_search("Москва", "Египет", "2027-01-05", "2027-01-03"))
            with self.assertRaises(ValueError):
                asyncio.run(tourvisor.search_tours("Москва", "Египет", return_from="2027-01-15", return_to="2027-01-10"))
            with self.assertRaises(ValueError):
                asyncio.run(tourvisor.search_tours("Москва", "Турция", region="Санья"))
        get.assert_not_awaited()

    def test_return_date_supports_ddmmyyyy_and_rejects_overflow(self):
        self.assertEqual(tourvisor._return_date({"depart_date": "03.01.2027", "nights": 8}).isoformat(), "2027-01-11")
        self.assertIsNone(tourvisor._return_date({"depart_date": "03.01.2027", "nights": 9999999}))
        self.assertIsNone(tourvisor._return_date({"depart_date": "03.01.2027", "nights": -3}))

    def test_limit_is_clamped_consistently(self):
        self.assertEqual(tourvisor._normalize_limit(-4), 1)
        self.assertEqual(tourvisor._normalize_limit(0), 1)
        self.assertEqual(tourvisor._normalize_limit(1000), 100)

    def test_tour_details_link_uses_shortid_hash(self):
        def raw_with_tour(tour_meta):
            return {
                "data": {
                    "tour": tour_meta,
                    "result": {
                        "actsuccess": "1",
                        "flights": {"defaultSet": {"price": {"value": "100000", "currency": "RUB"}}},
                    },
                }
            }

        detail = tourvisor._norm_tour_detail(
            raw_with_tour({"shortid": 8133463631, "hotelcode": 59226}), "43325707710410"
        )
        self.assertEqual(detail["link"], "https://tourvisor.ru/search.php?s_hotel=59226#tvtourid=8133463631")

        async def run():
            detailed = {
                "data": {
                    "result": {
                        "actsuccess": "1",
                        "flights": {"defaultSet": {"price": {"value": "292160", "currency": "RUB"}}},
                    }
                }
            }
            plain = raw_with_tour({"shortid": 8133488072, "hotelcode": 59226})
            get = AsyncMock(side_effect=[detailed, plain])
            with patch.object(tourvisor, "_get", new=get):
                res = await tourvisor.tour_details("18325707626794")
            self.assertEqual(res["link"], "https://tourvisor.ru/search.php?s_hotel=59226#tvtourid=8133488072")
            first_params = get.await_args_list[0].args[1]
            second_params = get.await_args_list[1].args[1]
            self.assertEqual(first_params.get("detailed"), 1)
            self.assertNotIn("detailed", second_params)

        asyncio.run(run())

    def test_tour_details_link_is_none_when_shortid_missing(self):
        async def run():
            detailed = {
                "data": {
                    "result": {
                        "actsuccess": "1",
                        "flights": {"defaultSet": {"price": {"value": "100000", "currency": "RUB"}}},
                    }
                }
            }
            get = AsyncMock(side_effect=[detailed, {"data": {"tour": {"hotelcode": "59226"}}}])
            with patch.object(tourvisor, "_get", new=get):
                res = await tourvisor.tour_details("123")
            self.assertIsNone(res["link"])

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()

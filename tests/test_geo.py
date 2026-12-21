import unittest
from collections import Counter

from travel_mcp import geo


class GeoTests(unittest.TestCase):
    def test_departure_aliases_and_normalization(self):
        for q in ("СПб", "спб", "Питер", "С.Петербург", "Санкт Петербург", "Санкт-Петербург"):
            self.assertEqual(geo.resolve_departure_id(q), 5, q)
        for q in ("Нижний", "Н. Новгород", "Нижний Новгород", "НН"):
            self.assertEqual(geo.resolve_departure_id(q), 8, q)
        for q in ("Екб", "Екатеринбург", "екат"):
            self.assertEqual(geo.resolve_departure_id(q), 3, q)

    def test_country_aliases_fix_thai_vs_china(self):
        # Crucial regression: previously "Тай" matched "Китай" (13) instead of "Таиланд" (2)!
        self.assertEqual(geo.resolve_country_id("Тай"), 2)
        self.assertEqual(geo.resolve_country_id("Тайланд"), 2)
        self.assertEqual(geo.resolve_country_id("Таиланд"), 2)
        self.assertEqual(geo.resolve_country_id(" КНР "), 13)
        self.assertEqual(geo.resolve_country_id("Китай"), 13)
        self.assertEqual(geo.resolve_country_id("ОАЭ"), 9)
        self.assertEqual(geo.resolve_country_id("Эмираты"), 9)

    def test_china_destinations_and_airports(self):
        hainan = geo.resolve_destination("Хайнань")
        self.assertEqual(hainan["country_id"], 13)
        self.assertEqual(hainan["region"], "Хайнань")
        self.assertEqual({a["iata"] for a in hainan["airports"]}, {"SYX", "HAK"})

        self.assertEqual(geo.resolve_airport("Санья")["results"][0]["iata"], "SYX")
        self.assertEqual(geo.resolve_airport("Sanya")["results"][0]["iata"], "SYX")
        self.assertEqual(geo.resolve_airport("三亚")["results"][0]["iata"], "SYX")
        self.assertEqual(geo.resolve_airport("Хайкоу")["results"][0]["iata"], "HAK")
        self.assertEqual(geo.resolve_airport("Пекин Дасин")["results"][0]["iata"], "PKX")
        self.assertEqual(geo.resolve_airport("Шанхай Пудун")["results"][0]["iata"], "PVG")
        self.assertEqual(geo.resolve_airport("Гуанчжоу")["results"][0]["iata"], "CAN")

        hainan_ap = geo.resolve_airport("Хайнань")
        self.assertTrue(hainan_ap["ambiguous"])
        self.assertEqual([a["iata"] for a in hainan_ap["results"]], ["SYX", "HAK"])

        self.assertTrue(geo.region_matches_query("Хайнань", "Санья", ""))
        self.assertTrue(geo.region_matches_query("Санья", "Хайнань", "Санья"))

    def test_empty_and_invalid_ids(self):
        self.assertEqual(len(geo.find_country("")), len(geo.COUNTRIES))
        popular = geo.find_departure("")
        self.assertTrue(popular)
        self.assertTrue(all(d.get("popular") == 1 for d in popular))
        with self.assertRaises(ValueError):
            geo.resolve_departure_id("")
        with self.assertRaises(ValueError):
            geo.resolve_departure_id("   ")
        with self.assertRaises(ValueError):
            geo.resolve_departure_id(True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            geo.resolve_country_id(999999)

    def test_catalog_integrity(self):
        c_ids = Counter(r["id"] for r in geo.COUNTRIES)
        d_ids = Counter(r["id"] for r in geo.DEPARTURES)
        self.assertFalse([k for k, v in c_ids.items() if v > 1])
        self.assertFalse([k for k, v in d_ids.items() if v > 1])


if __name__ == "__main__":
    unittest.main()

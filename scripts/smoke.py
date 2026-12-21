"""Live smoke test for the travel MCP tools. Writes secret-safe JSON report next to itself."""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from travel_mcp import flights, geo, tourvisor  # noqa: E402
from travel_mcp.errors import ProviderError  # noqa: E402


async def step(name: str, coro):
    try:
        result = await coro
        if isinstance(result, dict) and (result.get("ok") is False or result.get("error")):
            return name, {"ok": False, "error": result.get("error")}
        return name, {"ok": True, "result": result}
    except ProviderError as exc:
        return name, {"ok": False, "error": exc.to_public_dict()}
    except Exception as exc:  # noqa: BLE001
        return name, {"ok": False, "error": {"type": type(exc).__name__, "message": "Unexpected error"}}


async def main() -> int:
    depart = (date.today() + timedelta(days=30)).isoformat()
    report: dict[str, dict] = {}

    steps = [
        ("find_departure_spb", lambda: asyncio.to_thread(tourvisor.find_departure, "СПб")),
        ("find_country_thai", lambda: asyncio.to_thread(tourvisor.find_country, "Тай")),
        ("find_country_china", lambda: asyncio.to_thread(tourvisor.find_country, "КНР")),
        ("resolve_sanya", lambda: asyncio.to_thread(geo.resolve_destination, "Санья")),
        ("resolve_airport_cjk", lambda: asyncio.to_thread(geo.resolve_airport, "三亚")),
        ("min_prices", lambda: tourvisor.min_prices("Москва", limit=5)),
        ("hot_deals", lambda: tourvisor.hot_deals("Москва", limit=5)),
        (
            "search_tours",
            lambda: tourvisor.search_tours(
                departure="Москва",
                country="Турция",
                nights_from=6,
                nights_to=8,
                adults=2,
                wait_seconds=6,
                limit=5,
            ),
        ),
        (
            "flights_link",
            lambda: asyncio.to_thread(flights.aviasales_link, "MOW", "SYX", depart, None, 2),
        ),
    ]

    try:
        for name, factory in steps:
            key, value = await step(name, factory())
            report[key] = value
    finally:
        await tourvisor.aclose()

    out = Path(__file__).resolve().parent / "smoke_report.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    failed = [name for name, res in report.items() if not res["ok"]]
    print(f"report: {out} ok={len(report) - len(failed)}/{len(report)} failed={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

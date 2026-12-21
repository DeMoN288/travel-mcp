"""Verify the MCP server over real stdio: initialize, list tools, call key tools (incl. China/UTF-8)."""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import date, timedelta
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
PYTHON = Path(sys.executable)


def _extract_json(result) -> dict:
    assert not getattr(result, "is_error", getattr(result, "isError", False)), f"MCP tool returned error: {result.content}"
    texts = [c.text for c in result.content if hasattr(c, "text")]
    assert texts, "MCP tool returned no text content"
    return json.loads(texts[0])


async def main() -> int:
    depart = (date.today() + timedelta(days=30)).isoformat()
    params = StdioServerParameters(
        command=str(PYTHON),
        args=["-X", "utf8", "-m", "travel_mcp"],
        cwd=str(ROOT),
    )
    async with asyncio.timeout(30):
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                names = [t.name for t in tools.tools]
                for required in (
                    "find_country",
                    "find_departure",
                    "resolve_destination",
                    "resolve_airport",
                    "travel_status",
                    "tours_search",
                    "tours_continue_search",
                    "flights_link",
                ):
                    assert required in names, f"Missing tool: {required}"

                country_cn = _extract_json(await session.call_tool("find_country", {"query": "КНР"}))
                assert country_cn["results"][0]["id"] == 13, country_cn

                country_thai = _extract_json(await session.call_tool("find_country", {"query": "Тай"}))
                assert country_thai["results"][0]["id"] == 2, country_thai

                dep_spb = _extract_json(await session.call_tool("find_departure", {"query": "СПб"}))
                assert dep_spb["results"][0]["id"] == 5, dep_spb

                airport_cjk = _extract_json(await session.call_tool("resolve_airport", {"query": "三亚"}))
                assert airport_cjk["results"][0]["iata"] == "SYX", airport_cjk

                dest_hainan = _extract_json(await session.call_tool("resolve_destination", {"query": "Хайнань"}))
                assert dest_hainan["country_id"] == 13 and dest_hainan["region"] == "Хайнань", dest_hainan

                link = _extract_json(
                    await session.call_tool(
                        "flights_link",
                        {"origin": "MOW", "destination": "SYX", "depart_date": depart, "adults": 2},
                    )
                )
                assert "aviasales.ru/search/MOW" in link["url"], link

                status = _extract_json(await session.call_tool("travel_status", {}))

                report = {
                    "ok": True,
                    "tools": names,
                    "checks": {
                        "find_country_cn": country_cn["results"][0],
                        "find_country_thai": country_thai["results"][0],
                        "find_departure_spb": dep_spb["results"][0],
                        "resolve_airport_cjk": airport_cjk["results"][0],
                        "resolve_destination_hainan": dest_hainan,
                        "flights_link": link,
                        "travel_status": status,
                    },
                }

    out = Path(__file__).resolve().parent / "mcp_report.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"report: {out} ok=True tools={len(names)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

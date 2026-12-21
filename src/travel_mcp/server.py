"""MCP server: package tours via Tourvisor + flight prices via Travelpayouts/Aviasales."""

from __future__ import annotations

import os
from typing import Any

from mcp.server.mcpserver import MCPServer

from . import flights, geo, tourvisor
from .errors import ProviderError

mcp = MCPServer(
    "travel",
    instructions=(
        "Для пакетных туров (Tourvisor) используй find_departure / find_country / resolve_destination: "
        "они возвращают внутренние ID Tourvisor (и подсказки регионов, например Хайнань/Санья → Китай). "
        "Для авиабилетов (Travelpayouts/Aviasales) используй resolve_airport: он возвращает IATA-коды "
        "(MOW, LED, SYX, HAK, PEK, PKX, SHA, PVG, CAN и т.д.). Не подставляй ID Tourvisor вместо IATA. "
        "Цены поисковой выдачи ориентировочные; для проверки конкретного тура используй tour_details. "
        "Валюта туров: 0=RUB, 2=BYN, 3=KZT. Без TRAVELPAYOUTS_TOKEN работают flights_link и flights_ribbon."
    ),
)


def _error_payload(code: str, message: str, *, retryable: bool = False, alternatives: list[str] | None = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message, "retryable": retryable}
    if alternatives:
        err["alternatives"] = alternatives
    return {"ok": False, "error": err}


async def _run_async(coro: Any) -> dict[str, Any]:
    try:
        return await coro
    except ValueError as exc:
        return _error_payload("invalid_argument", str(exc))
    except ProviderError as exc:
        d = exc.to_public_dict()
        return {"ok": False, "error": d}
    except Exception as exc:  # noqa: BLE001
        return _error_payload("internal_error", f"{type(exc).__name__}: непредвиденная ошибка сервера")


def _run_sync(fn: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
    try:
        return fn(*args, **kwargs)
    except ValueError as exc:
        return _error_payload("invalid_argument", str(exc))
    except ProviderError as exc:
        return {"ok": False, "error": exc.to_public_dict()}
    except Exception as exc:  # noqa: BLE001
        return _error_payload("internal_error", f"{type(exc).__name__}: непредвиденная ошибка сервера")


# ------------------------------------------------------------------------ lookup


@mcp.tool()
def find_departure(query: str = "") -> dict[str, Any]:
    """Найти город вылета Tourvisor по названию или алиасу ('Москва', 'СПб', 'Питер', 'Екб', 'НН').

    Возвращает id и название. Пустой query — список популярных городов вылета.
    """
    rows = tourvisor.find_departure(query)
    return {"query": query, "count": len(rows), "results": rows}


@mcp.tool()
def find_country(query: str = "") -> dict[str, Any]:
    """Найти страну Tourvisor по названию или алиасу ('Турция', 'Тай', 'КНР', 'Китай', 'ОАЭ').

    Возвращает id и название. Пустой query — весь доступный список стран.
    """
    rows = tourvisor.find_country(query)
    return {"query": query, "count": len(rows), "results": rows}


@mcp.tool()
def resolve_destination(query: str) -> dict[str, Any]:
    """Разрешить страну или курорт (включая Китай: Хайнань, Санья, Пекин, Шанхай, Гуанчжоу).

    Возвращает country_id Tourvisor, рекомендуемый фильтр region и IATA-коды аэропортов.
    """
    return _run_sync(geo.resolve_destination, query)


@mcp.tool()
def resolve_airport(query: str) -> dict[str, Any]:
    """Найти город или аэропорт и получить IATA-коды (поддерживает RU/EN/中文, например 'Санья', '三亚', 'Хайнань')."""
    return _run_sync(geo.resolve_airport, query)


@mcp.tool()
def travel_status() -> dict[str, Any]:
    """Безопасный статус конфигурации MCP-сервера (без вывода токенов и паролей)."""
    return {
        "tourvisor": {
            "configured": True,
            "proxy_configured": bool(os.getenv("TOURVISOR_PROXY", "").strip()),
        },
        "travelpayouts": {
            "token_configured": bool(os.getenv("TRAVELPAYOUTS_TOKEN", "").strip()),
        },
        "aviasales": {
            "link_available": True,
            "ribbon_available": True,
        },
        "catalog": {
            "countries": len(geo.COUNTRIES),
            "departures": len(geo.DEPARTURES),
            "airports": len(geo.AIRPORTS),
        },
    }


# ------------------------------------------------------------------------- tours


@mcp.tool()
async def tours_min_prices(
    departure: str | int = "Москва",
    currency: int = 0,
    limit: int = 30,
) -> dict[str, Any]:
    """Минимальные цены на туры по странам из выбранного города вылета."""
    return await _run_async(tourvisor.min_prices(departure=departure, currency=currency, limit=limit))


@mcp.tool()
async def tours_hot_deals(
    departure: str | int = "Москва",
    currency: int = 0,
    limit: int = 20,
) -> dict[str, Any]:
    """Горящие туры: отель, звёзды, рейтинг, старая/новая цена, дата, ночей."""
    return await _run_async(tourvisor.hot_deals(departure=departure, currency=currency, limit=limit))


@mcp.tool()
async def tours_search(
    departure: str | int = "Москва",
    country: str | int | None = None,
    date_from: str = "",
    date_to: str = "",
    nights_from: int = 6,
    nights_to: int = 14,
    adults: int = 2,
    children: list[int] | None = None,
    currency: int = 0,
    wait_seconds: float = 10.0,
    limit: int = 20,
    min_stars: int = 0,
    min_rating: float = 0.0,
    operators: list[int] | None = None,
    regions: list[int] | None = None,
    hotels: list[int] | None = None,
    price_from: int = 0,
    price_to: int = 0,
    region: str = "",
    return_from: str = "",
    return_to: str = "",
) -> dict[str, Any]:
    """Полноценный поиск пакетных туров в Tourvisor.

    Укажи country (например 'Турция', 'Китай', 'Тай') и/или region (например 'Санья', 'Хайнань').
    Если country не задан, но передан известный region — страна определится автоматически.
    Даты: 'YYYY-MM-DD' или 'DD.MM.YYYY'. children — возрасты детей (0–17).
    """
    return await _run_async(
        tourvisor.search_tours(
            departure=departure,
            country=country,
            date_from=date_from,
            date_to=date_to,
            nights_from=nights_from,
            nights_to=nights_to,
            adults=adults,
            children=children,
            currency=currency,
            wait_seconds=wait_seconds,
            limit=limit,
            min_stars=min_stars,
            min_rating=min_rating,
            operators=operators,
            regions=regions,
            hotels=hotels,
            price_from=price_from,
            price_to=price_to,
            region=region,
            return_from=return_from,
            return_to=return_to,
        )
    )


@mcp.tool()
async def tours_continue_search(
    request_id: str | int,
    wait_seconds: float = 5.0,
    limit: int = 20,
) -> dict[str, Any]:
    """Продолжить опрос незавершённого поиска по request_id с сохранением исходных фильтров."""
    return await _run_async(
        tourvisor.continue_search(request_id=request_id, wait_seconds=wait_seconds, limit=limit)
    )


@mcp.tool()
async def tours_result_page(request_id: str | int) -> dict[str, Any]:
    """Сырой срез выдачи по request_id (диагностический инструмент)."""
    return await _run_async(tourvisor.result_page(request_id))


@mcp.tool()
async def tour_details(tour_id: str, currency: int = 0) -> dict[str, Any]:
    """Детали конкретного тура: разбивка цены, перелёт с багажом, услуги."""
    return await _run_async(tourvisor.tour_details(tour_id, currency=currency))


@mcp.tool()
async def compare_tours(tour_ids: list[str], currency: int = 0) -> dict[str, Any]:
    """Сравнить до 5 туров по подтверждённой цене в одной валюте, перелёту, багажу и услугам."""
    return await _run_async(tourvisor.compare_tours(tour_ids, currency=currency))


# ----------------------------------------------------------------------- flights


@mcp.tool()
async def flights_search(
    origin: str,
    destination: str,
    depart_date: str,
    return_date: str | None = None,
    one_way: bool = True,
    currency: str = "rub",
    limit: int = 20,
    direct: bool = False,
) -> dict[str, Any]:
    """Цены на авиабилеты по маршруту (Travelpayouts/Aviasales, кэш).

    origin/destination — строгие 3-буквенные IATA-коды ('MOW', 'SYX', 'PEK', 'IST').
    Для поиска кода по названию города используй resolve_airport.
    depart_date — 'YYYY-MM-DD' или 'YYYY-MM'. Для туда-обратно: one_way=false и return_date.
    """
    return await _run_async(
        flights.flight_prices(
            origin=origin,
            destination=destination,
            depart_date=depart_date,
            return_date=return_date,
            one_way=one_way,
            currency=currency,
            limit=limit,
            direct=direct,
        )
    )


@mcp.tool()
async def flights_calendar(
    origin: str,
    destination: str,
    month: str,
    currency: str = "rub",
    sort_by: str = "date",
) -> dict[str, Any]:
    """Календарь минимальных цен по дням месяца ('YYYY-MM'). sort_by: 'date' или 'price'."""
    return await _run_async(
        flights.flight_calendar(
            origin=origin,
            destination=destination,
            month=month,
            currency=currency,
            sort_by=sort_by,
        )
    )


@mcp.tool()
def flights_link(
    origin: str,
    destination: str,
    depart_date: str,
    return_date: str | None = None,
    adults: int = 1,
    children: int = 0,
    infants: int = 0,
) -> dict[str, Any]:
    """Ссылка на живой поиск Aviasales (работает без токена и ключей)."""
    return _run_sync(
        lambda: {
            "url": flights.aviasales_link(
                origin=origin,
                destination=destination,
                depart_date=depart_date,
                return_date=return_date,
                adults=adults,
                children=children,
                infants=infants,
            )
        }
    )


@mcp.tool()
async def flights_ribbon(
    origin: str,
    destination: str,
    depart_from: str,
    depart_to: str,
    return_from: str = "",
    return_to: str = "",
    adults: int = 1,
    children: int = 0,
    infants: int = 0,
    currency: str = "rub",
    one_way: bool = False,
) -> dict[str, Any]:
    """Сетка минимальных цен Aviasales по парам дат (кэш, без токена)."""
    return await _run_async(
        flights.price_ribbon(
            origin=origin,
            destination=destination,
            depart_from=depart_from,
            depart_to=depart_to,
            return_from=return_from,
            return_to=return_to,
            adults=adults,
            children=children,
            infants=infants,
            currency=currency,
            one_way=one_way,
        )
    )


@mcp.tool()
def flights_open(
    origin: str,
    destination: str,
    depart_date: str,
    return_date: str | None = None,
    adults: int = 1,
    children: int = 0,
    infants: int = 0,
) -> dict[str, Any]:
    """Открыть живой поиск Aviasales в браузере пользователя (по явному запросу)."""
    import webbrowser

    def _open() -> dict[str, Any]:
        url = flights.aviasales_link(
            origin=origin,
            destination=destination,
            depart_date=depart_date,
            return_date=return_date,
            adults=adults,
            children=children,
            infants=infants,
        )
        return {"url": url, "opened": webbrowser.open(url)}

    return _run_sync(_open)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()

"""Unofficial client for the public Tourvisor widget API.

Only the endpoints the site's own embedded widget calls are used.
No authentication, no scraping of private data, personal use only.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx

from . import geo
from .errors import (
    ProviderAccessError,
    ProviderHTTPError,
    ProviderProtocolError,
    ProviderRateLimitError,
    ProviderTimeoutError,
)
from .http_client import retry_delay
from .parsing import (
    fix_text,
    normalize_tour_id,
    optional_text,
    parse_api_bool,
    parse_api_day,
    parse_day,
    parse_limit,
    parse_money,
    parse_nonnegative_int,
    parse_positive_int,
    parse_rating,
    parse_stars,
)

BASE = "https://tourvisor.ru"
RESULT_HOST = "https://search3.tourvisor.ru"
MODULE_ID = os.getenv("TOURVISOR_MODULE_ID", "9958021")

SUPPORTED_CURRENCIES = {0, 2, 3}
CURRENCY_CODES = {0: "RUB", 2: "BYN", 3: "KZT"}

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_HEADERS = {
    "User-Agent": _UA,
    "Referer": BASE + "/",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
}

DEPARTURES = geo.DEPARTURES
COUNTRIES = geo.COUNTRIES

_MIN_INTERVAL = 0.4  # politeness delay between requests, seconds
_MAX_CONCURRENCY = 2
_MAX_SEARCH_STATES = 32
_SEARCH_STATE_TTL = 1800.0  # 30 minutes
_DEFAULT_PROXY = os.getenv("TOURVISOR_PROXY", "").strip() or None

_client: httpx.AsyncClient | None = None
_client_loop: asyncio.AbstractEventLoop | None = None
_pace_lock: asyncio.Lock | None = None
_semaphore: asyncio.Semaphore | None = None
_last_request = 0.0


@dataclass
class SearchState:
    request_id: str
    departure_id: int
    country_id: int
    params: dict[str, str]
    filters: dict[str, Any]
    adults: int
    children: list[int]
    currency: int
    operators: dict[int, str] = field(default_factory=dict)
    blocks: dict[tuple[int | None, int | str], dict[str, Any]] = field(default_factory=dict)
    decode: dict[str, dict[str, Any]] = field(default_factory=dict)
    progress: int = 0
    polls: int = 0
    expires_at: float = field(default_factory=lambda: time.monotonic() + _SEARCH_STATE_TTL)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False, compare=False)


_SEARCH_STATES: dict[str, SearchState] = {}


# --------------------------------------------------------------------------- http


def _ensure_loop_primitives() -> tuple[httpx.AsyncClient, asyncio.Lock, asyncio.Semaphore]:
    """Bind AsyncClient/Lock/Semaphore to the active event loop safely."""
    global _client, _client_loop, _pace_lock, _semaphore
    loop = asyncio.get_running_loop()
    if _client_loop is not loop or _client is None or _client.is_closed:
        _client_loop = loop
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=10.0),
            headers=_HEADERS,
            follow_redirects=True,
            proxy=_DEFAULT_PROXY,
            trust_env=True,
        )
        _pace_lock = asyncio.Lock()
        _semaphore = asyncio.Semaphore(_MAX_CONCURRENCY)
    assert _client is not None and _pace_lock is not None and _semaphore is not None
    return _client, _pace_lock, _semaphore


async def aclose() -> None:
    """Cleanly close the shared HTTP client (important on Windows shutdown)."""
    global _client, _client_loop, _pace_lock, _semaphore
    client, _client = _client, None
    _client_loop = None
    _pace_lock = None
    _semaphore = None
    if client is not None and not client.is_closed:
        await client.aclose()


async def _rate_limit(lock: asyncio.Lock) -> None:
    global _last_request
    async with lock:
        wait = _MIN_INTERVAL - (time.monotonic() - _last_request)
        if wait > 0:
            await asyncio.sleep(wait)
        _last_request = time.monotonic()


def _retry_after_seconds(response: httpx.Response, default: float = 1.5) -> float:
    return retry_delay(response, 1, base=default, cap=10.0, jitter=False)


async def _get(
    url: str,
    params: dict[str, Any] | None = None,
    *,
    idempotent: bool = True,
) -> Any:
    """Perform a rate-limited GET with unified retry and safe error mapping."""
    client, lock, sem = _ensure_loop_primitives()
    max_attempts = 2 if idempotent else 1

    last_error: Exception | None = None
    for attempt in range(max_attempts):
        async with sem:
            await _rate_limit(lock)
            try:
                response = await client.get(url, params=params)
            except httpx.TimeoutException as exc:
                last_error = exc
                if attempt + 1 < max_attempts:
                    await asyncio.sleep(retry_delay(None, attempt + 1, base=1.0))
                    continue
                raise ProviderTimeoutError("Таймаут запроса к Tourvisor") from None
            except httpx.TransportError as exc:
                last_error = exc
                if attempt + 1 < max_attempts:
                    await asyncio.sleep(retry_delay(None, attempt + 1, base=1.0))
                    continue
                raise ProviderHTTPError(
                    f"Сетевая ошибка при обращении к Tourvisor ({type(exc).__name__})",
                    retryable=True,
                ) from None

        status = response.status_code
        if status in (401, 403):
            raise ProviderAccessError(
                "Tourvisor отказал в доступе (HTTP "
                f"{status}). Проверь TOURVISOR_MODULE_ID и настройки TOURVISOR_PROXY."
            )
        if status == 429:
            if attempt + 1 < max_attempts:
                await asyncio.sleep(_retry_after_seconds(response))
                continue
            raise ProviderRateLimitError("Tourvisor ограничил частоту запросов (HTTP 429)")
        if status in (502, 503, 504):
            if attempt + 1 < max_attempts:
                await asyncio.sleep(retry_delay(None, attempt + 1, base=1.0))
                continue
            raise ProviderHTTPError(f"Tourvisor временно недоступен (HTTP {status})", retryable=True)
        if status >= 400:
            raise ProviderHTTPError(f"Tourvisor HTTP {status}", retryable=False)

        try:
            payload = response.json()
        except ValueError:
            last_error = ProviderProtocolError("Tourvisor вернул некорректный JSON")
            if attempt + 1 < max_attempts:
                await asyncio.sleep(retry_delay(None, attempt + 1, base=0.5))
                continue
            raise last_error from None

        if not isinstance(payload, dict):
            raise ProviderProtocolError("Tourvisor: ожидался JSON object")
        return payload

    raise ProviderHTTPError(f"Tourvisor request failed: {last_error}", retryable=True)


# ----------------------------------------------------------------------- lookups


def find_departure(query: str = "") -> list[dict[str, Any]]:
    return geo.find_departure(query)


def find_country(query: str = "") -> list[dict[str, Any]]:
    return geo.find_country(query)


def _departure_id(value: str | int) -> int:
    return geo.resolve_departure_id(value)


def _country_id(value: str | int | None) -> int:
    return geo.resolve_country_id(value)


# ------------------------------------------------------------------- helper API


def _api_date(value: str) -> str:
    """Tourvisor expects DD.MM.YYYY in modsearch; ISO dates are silently ignored."""
    return parse_day(value, "date").strftime("%d.%m.%Y")


def _default_dates() -> tuple[str, str]:
    start = date.today() + timedelta(days=7)
    return start.isoformat(), (start + timedelta(days=3)).isoformat()


def _normalize_limit(limit: int, maximum: int = 100) -> int:
    return parse_limit(limit, maximum=maximum)


def _as_date(value: str) -> date:
    return parse_day(value, "date")


def _validate_range(start: str, end: str, label: str) -> None:
    if parse_day(start, label) > parse_day(end, label):
        raise ValueError(f"{label}: начало диапазона позже конца")


def _resolve_departure_dates(date_from: str, date_to: str) -> tuple[str, str]:
    start = str(date_from or "").strip()
    end = str(date_to or "").strip()
    if not start and not end:
        return _default_dates()
    if not start:
        day = parse_day(end, "date_to").isoformat()
        return day, day
    if not end:
        day = parse_day(start, "date_from").isoformat()
        return day, day
    start_day = parse_day(start, "date_from")
    end_day = parse_day(end, "date_to")
    if start_day > end_day:
        raise ValueError("Даты вылета: начало диапазона позже конца")
    return start_day.isoformat(), end_day.isoformat()


def _validate_currency(currency: int) -> int:
    if isinstance(currency, bool) or currency not in SUPPORTED_CURRENCIES:
        raise ValueError(f"Неподдерживаемая валюта {currency!r}. Допустимые: 0=RUB, 2=BYN, 3=KZT")
    return currency


def _validate_id_list(values: list[int] | None, name: str) -> list[int]:
    if not values:
        return []
    out: list[int] = []
    for item in values:
        parsed = parse_positive_int(item)
        if parsed is None:
            raise ValueError(f"{name}: все ID должны быть положительными целыми числами")
        out.append(parsed)
    return list(dict.fromkeys(out))


def _hotel_link(
    departure_id: int,
    country_id: Any,
    hotel_id: Any,
    adults: int = 2,
    children: int = 0,
    currency: int = 0,
    search_params: dict[str, str] | None = None,
) -> str:
    if not hotel_id:
        return f"{BASE}/search.php"
    if search_params:
        params: dict[str, Any] = {
            "ts_dosearch": 1,
            "s_flyfrom": search_params.get("departure", departure_id),
            "s_country": search_params.get("country", country_id or 0),
            "s_j_date_from": search_params.get("datefrom", ""),
            "s_j_date_to": search_params.get("dateto", ""),
            "s_nights_from": search_params.get("nightsfrom", 6),
            "s_nights_to": search_params.get("nightsto", 14),
            "s_adults": search_params.get("adults", adults),
            "s_child": search_params.get("child", children),
            "s_currency": search_params.get("currency", currency),
            "s_hotel": hotel_id,
        }
        clean_params = {k: v for k, v in params.items() if v not in ("", None)}
    else:
        clean_params = {
            "ts_dosearch": 1,
            "s_flyfrom": departure_id,
            "s_adults": max(1, adults),
            "s_child": max(0, children),
            "s_currency": currency,
            "s_hotel": hotel_id,
        }
        if country_id:
            clean_params["s_country"] = country_id
    return f"{BASE}/search.php?{urlencode(clean_params)}"


def _tour_link(hotel_id: Any, short_id: Any) -> str | None:
    """Tourvisor card link: search.php?s_hotel=<hotel>#tvtourid=<shortid>."""
    hotel = parse_positive_int(hotel_id)
    short = parse_positive_int(short_id)
    if hotel is None or short is None:
        return None
    return f"{BASE}/search.php?s_hotel={hotel}#tvtourid={short}"


def _build_search_link(params: dict[str, str]) -> str:
    link_params = {
        "ts_dosearch": 1,
        "s_flyfrom": params["departure"],
        "s_country": params["country"],
        "s_j_date_from": params["datefrom"],
        "s_j_date_to": params["dateto"],
        "s_nights_from": params["nightsfrom"],
        "s_nights_to": params["nightsto"],
        "s_adults": params["adults"],
        "s_child": params["child"],
        "s_currency": params["currency"],
    }
    return f"{BASE}/search.php?{urlencode(link_params)}"


def _return_date(row: dict[str, Any]) -> date | None:
    """Estimated return date: depart_date + nights (may differ from arrival date for night flights)."""
    depart = parse_api_day(row.get("depart_date"))
    nights = parse_positive_int(row.get("nights"))
    if depart is None or nights is None or nights > 365:
        return None
    try:
        return depart + timedelta(days=nights)
    except OverflowError:
        return None


# --------------------------------------------------------------------- endpoints


async def min_prices(departure: str | int = 1, currency: int = 0, limit: int = 30) -> dict[str, Any]:
    dep = _departure_id(departure)
    currency = _validate_currency(currency)
    limit = _normalize_limit(limit)
    raw = await _get(
        f"{BASE}/xml/modmin.php",
        {"format": "json", "moduleId": MODULE_ID, "departure": dep, "currency": currency},
    )
    data = raw.get("data")
    items = (data.get("minprice") if isinstance(data, dict) else None) or []
    if not isinstance(items, list):
        raise ProviderProtocolError("Tourvisor modmin: некорректный формат minprice")

    rows = []
    for item in items:
        if not isinstance(item, dict):
            continue
        price = parse_money(item.get("price"))
        if price is None or price <= 0:
            continue
        depart_day = parse_api_day(item.get("flydate"))
        rows.append(
            {
                "country": fix_text(item.get("country", "")),
                "country_id": parse_positive_int(item.get("countrycode")),
                "price": price,
                "currency": item.get("currency") or CURRENCY_CODES.get(currency),
                "depart_date": depart_day.isoformat() if depart_day else optional_text(item.get("flydate")),
                "nights": parse_positive_int(item.get("nights")),
                "stars": parse_stars(item.get("stars")),
                "operator_id": parse_positive_int(item.get("operator")),
                "departure": fix_text(item.get("departure", "")),
                "link": item.get("link"),
            }
        )
    rows.sort(key=lambda r: (r["price"], r["country"]))
    results = rows[:limit]
    return {
        "departure_id": dep,
        "currency": currency,
        "count": len(results),
        "total_available": len(rows),
        "note": (
            "Цены из виджета минимальных цен; как правило за человека — "
            "точный состав и итог уточняй в tours_search / tour_details."
        ),
        "results": results,
    }


async def hot_deals(departure: str | int = 1, currency: int = 0, limit: int = 20) -> dict[str, Any]:
    dep = _departure_id(departure)
    currency = _validate_currency(currency)
    limit = _normalize_limit(limit)
    raw = await _get(
        f"{BASE}/xml/modhot.php",
        {"format": "json", "moduleId": MODULE_ID, "departure": dep, "currency": currency},
    )
    data = raw.get("data") if isinstance(raw.get("data"), dict) else raw
    items = data.get("hot") or []
    if not isinstance(items, list):
        raise ProviderProtocolError("Tourvisor modhot: некорректный формат hot")

    seen_ids: set[str] = set()
    rows = []
    for item in items:
        if not isinstance(item, dict):
            continue
        price = parse_money(item.get("price"))
        if price is None or price <= 0:
            continue
        raw_tour_id = item.get("tourid")
        tour_id = str(raw_tour_id).strip() if raw_tour_id is not None else ""
        if tour_id:
            if tour_id in seen_ids:
                continue
            seen_ids.add(tour_id)
        hotel_id = parse_positive_int(item.get("hotelcode"))
        country_id = parse_positive_int(item.get("countrycode"))
        country_name = fix_text(item.get("countryname", ""))
        if country_id is None and country_name:
            matches = geo.find_country(country_name)
            if len(matches) == 1:
                country_id = int(matches[0]["id"])
        depart_day = parse_api_day(item.get("flydate"))
        rows.append(
            {
                "hotel": fix_text(item.get("hotelname", "")),
                "hotel_id": hotel_id,
                "stars": parse_stars(item.get("hotelstars")),
                "rating": parse_rating(item.get("hotelrating")),
                "country": country_name,
                "country_id": country_id,
                "region": fix_text(item.get("hotelregionname", "")),
                "departure": fix_text(item.get("departurefrom", "")),
                "price": price,
                "old_price": parse_money(item.get("priceold")),
                "depart_date": depart_day.isoformat() if depart_day else optional_text(item.get("flydate")),
                "nights": parse_positive_int(item.get("nights")),
                "tour_id": tour_id or None,
                "picture": item.get("hotelpicture"),
                "link": _hotel_link(dep, country_id, hotel_id, currency=currency),
            }
        )
    rows.sort(key=lambda r: (r["price"], r["depart_date"] or "9999-12-31"))
    results = rows[:limit]
    return {
        "departure_id": dep,
        "currency": currency,
        "count": len(results),
        "total_available": len(rows),
        "provider_total": parse_nonnegative_int(data.get("hotcount")),
        "note": (
            "Цены как в виджете горящих туров (по умолчанию 2 взрослых). "
            "Точный состав и итог — через tours_search + tour_details."
        ),
        "results": results,
    }


def filter_results(
    rows: list[dict[str, Any]],
    region: str = "",
    return_from: str = "",
    return_to: str = "",
    limit: int | None = 100,
) -> list[dict[str, Any]]:
    low = parse_day(return_from, "return_from") if return_from else None
    high = parse_day(return_to, "return_to") if return_to else None
    if low and high and low > high:
        raise ValueError("Даты возврата: начало диапазона позже конца")

    filtered: list[dict[str, Any]] = []
    for row in rows:
        if region and not geo.region_matches_query(
            region,
            row.get("region") or "",
            row.get("city") or "",
        ):
            continue
        if low is not None or high is not None:
            ret = _return_date(row)
            if ret is None:
                continue
            if low is not None and ret < low:
                continue
            if high is not None and ret > high:
                continue
        filtered.append(row)
    return filtered if limit is None else filtered[: _normalize_limit(limit, maximum=100000)]


def _search_params(
    departure_id: int,
    country_id: int,
    date_from: str,
    date_to: str,
    nights_from: int,
    nights_to: int,
    adults: int,
    children: list[int],
    currency: int,
    operators: list[int],
    regions: list[int],
    hotels: list[int],
    price_from: int,
    price_to: int,
) -> dict[str, str]:
    params = {
        "moduleId": MODULE_ID,
        "format": "json",
        "adults": str(adults),
        "child": str(len(children)),
        "country": str(country_id),
        "currency": str(currency),
        "datefrom": _api_date(date_from),
        "dateto": _api_date(date_to),
        "departure": str(departure_id),
        "nightsfrom": str(nights_from),
        "nightsto": str(nights_to),
        "operators": ",".join(str(x) for x in operators),
        "pricefrom": str(price_from),
        "priceto": str(price_to),
        "pricetype": "1",
        "regular": "0",
        "limit": "1",
    }
    for index, age in enumerate(children, start=1):
        params[f"childage{index}"] = str(age)
    if regions:
        params["regions"] = ",".join(str(x) for x in regions)
    if hotels:
        params["hotels"] = ",".join(str(x) for x in hotels)
    return params


async def start_search(
    departure: str | int,
    country: str | int,
    date_from: str = "",
    date_to: str = "",
    nights_from: int = 6,
    nights_to: int = 14,
    adults: int = 2,
    children: list[int] | None = None,
    currency: int = 0,
    operators: list[int] | None = None,
    regions: list[int] | None = None,
    hotels: list[int] | None = None,
    price_from: int = 0,
    price_to: int = 0,
) -> dict[str, Any]:
    dep = _departure_id(departure)
    cid = _country_id(country)
    currency = _validate_currency(currency)
    date_from, date_to = _resolve_departure_dates(date_from, date_to)
    child_ages = list(children or [])
    if nights_from < 1 or nights_to < nights_from:
        raise ValueError("Диапазон ночей должен быть положительным и упорядоченным")
    if adults < 1 or any(isinstance(age, bool) or age < 0 or age > 17 for age in child_ages):
        raise ValueError("Проверь количество взрослых и возраст детей (0–17)")
    if price_from < 0 or price_to < 0:
        raise ValueError("Цена не может быть отрицательной")
    if price_to and price_from > price_to:
        raise ValueError("price_from больше price_to")
    op_ids = _validate_id_list(operators, "operators")
    reg_ids = _validate_id_list(regions, "regions")
    hotel_ids = _validate_id_list(hotels, "hotels")

    params = _search_params(
        dep,
        cid,
        date_from,
        date_to,
        nights_from,
        nights_to,
        adults,
        child_ages,
        currency,
        op_ids,
        reg_ids,
        hotel_ids,
        price_from,
        price_to,
    )
    # modsearch.php creates a server-side search job — do not blindly retry on ambiguous timeout.
    raw = await _get(f"{BASE}/xml/modsearch.php", params, idempotent=False)
    result = raw.get("result")
    if not isinstance(result, dict) or not result.get("requestid"):
        raise ProviderProtocolError(
            f"Tourvisor did not start a search: {json.dumps(raw, ensure_ascii=False)[:300]}"
        )
    raw_ops = result.get("operators")
    parsed_ops = []
    if isinstance(raw_ops, list):
        for op in raw_ops:
            if not isinstance(op, dict):
                continue
            oid = parse_positive_int(op.get("id"))
            if oid is None:
                continue
            parsed_ops.append({"id": oid, "name": fix_text(op.get("name")), "status": op.get("status")})
    return {
        "request_id": str(result["requestid"]),
        "departure_id": dep,
        "country_id": cid,
        "operators": parsed_ops,
        "params": {k: v for k, v in params.items() if k not in ("moduleId", "format")},
    }


async def result_page(request_id: int | str) -> dict[str, Any]:
    req_id = str(request_id).strip()
    if not req_id:
        raise ValueError("Пустой request_id")
    raw = await _get(f"{RESULT_HOST}/modresult.php", {"requestid": req_id})
    data = raw.get("data")
    if not isinstance(data, dict):
        if raw.get("error"):
            raise ProviderProtocolError(f"Tourvisor modresult error: {raw['error']}")
        raise ProviderProtocolError("Tourvisor modresult: отсутствует data")

    status = data.get("status")
    if status is None:
        status = {}
    elif not isinstance(status, dict):
        raise ProviderProtocolError("Tourvisor modresult: некорректный status")

    progress_val = parse_nonnegative_int(status.get("progress"))
    progress = min(progress_val, 100) if progress_val is not None else 0

    ops_map: dict[int, str] = {}
    raw_ops = data.get("operators")
    if isinstance(raw_ops, list):
        for op in raw_ops:
            if not isinstance(op, dict):
                continue
            oid = parse_positive_int(op.get("id"))
            if oid is not None:
                ops_map[oid] = fix_text(op.get("name"))

    blocks = data.get("block") or []
    if not isinstance(blocks, list):
        raise ProviderProtocolError("Tourvisor modresult: block должен быть списком")
    decode = data.get("decode") or {}
    if not isinstance(decode, dict):
        decode = {}

    return {
        "request_id": str(status.get("requestid") or req_id),
        "progress": progress,
        "operators": ops_map,
        "blocks": blocks,
        "decode": decode,
    }


def _decode_name(mapping: dict[str, Any], key: Any) -> str | None:
    if key is None or not isinstance(mapping, dict):
        return None
    entry = mapping.get(str(key))
    if isinstance(entry, dict):
        return optional_text(entry.get("name"))
    return None


def aggregate(
    page: dict[str, Any],
    limit: int | None = 20,
    min_stars: int = 0,
    min_rating: float = 0.0,
    departure_id: int = 1,
    pax: int = 1,
    search_params: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    decode = page.get("decode") or {}
    hotels_meta = decode.get("hotels") if isinstance(decode.get("hotels"), dict) else {}
    meals = decode.get("meal") if isinstance(decode.get("meal"), dict) else {}
    rooms = decode.get("rooms") if isinstance(decode.get("rooms"), dict) else {}
    tours = decode.get("tourname") if isinstance(decode.get("tourname"), dict) else {}
    cities = decode.get("cityto") if isinstance(decode.get("cityto"), dict) else {}
    operators = page.get("operators") or {}
    pax = max(1, pax)

    offers: dict[tuple[Any, ...], dict[str, Any]] = {}
    for block in page.get("blocks") or []:
        if not isinstance(block, dict):
            continue
        operator_id = parse_positive_int(block.get("operator"))
        operator_name = operators.get(operator_id, str(operator_id) if operator_id is not None else "")
        hotel_list = block.get("hotel")
        if not isinstance(hotel_list, list):
            continue
        for hotel in hotel_list:
            if not isinstance(hotel, dict):
                continue
            hotel_id = parse_positive_int(hotel.get("id"))
            if hotel_id is None:
                continue
            meta = hotels_meta.get(str(hotel_id))
            if not isinstance(meta, dict):
                meta = {}
            stars = parse_stars(meta.get("stars"))
            rating = parse_rating(meta.get("rating"))
            rating_for_filter = rating if rating is not None else 0.0
            if stars < min_stars or rating_for_filter < min_rating:
                continue
            tour_list = hotel.get("tour")
            if not isinstance(tour_list, list):
                continue
            for tour in tour_list:
                if not isinstance(tour, dict):
                    continue
                price = parse_money(tour.get("pr"))
                if price is None or price <= 0:
                    continue
                raw_tid = tour.get("id")
                tour_id = str(raw_tid).strip() if raw_tid is not None and str(raw_tid).strip() else None
                depart_day = parse_api_day(tour.get("dt"))
                depart_str = depart_day.isoformat() if depart_day else optional_text(tour.get("dt"))
                nights = parse_positive_int(tour.get("nt"))

                if tour_id:
                    offer_key: tuple[Any, ...] = ("tour", operator_id, tour_id)
                else:
                    offer_key = (
                        "fallback",
                        hotel_id,
                        operator_id,
                        depart_str,
                        nights,
                        tour.get("ml"),
                        tour.get("rm"),
                        tour.get("ct"),
                        tour.get("nm"),
                    )

                fuel = parse_money(tour.get("prfuel"))
                clean = parse_money(tour.get("prclean"))
                total = price * pax
                estimated_return = None
                if depart_day is not None and nights is not None and nights <= 365:
                    estimated_return = (depart_day + timedelta(days=nights)).isoformat()

                offer = {
                    "hotel_id": hotel_id,
                    "hotel": fix_text(meta.get("name")) or f"Hotel {hotel_id}",
                    "stars": stars,
                    "rating": rating,
                    "reviews": parse_nonnegative_int(meta.get("reviews")) or 0,
                    "region": fix_text(meta.get("region")),
                    "country": fix_text(meta.get("country")),
                    "pax": pax,
                    "price_per_person": price,
                    "listed_price": price,
                    "listed_clean_price": clean,
                    "total_price": total,
                    "total_fuel": fuel,
                    "total_price_clean": (total - fuel) if fuel is not None else None,
                    "price_confirmed": False,
                    "operator_id": operator_id,
                    "operator": operator_name,
                    "tour_id": tour_id,
                    "tour_name": _decode_name(tours, tour.get("nm")),
                    "depart_date": depart_str,
                    "nights": nights,
                    "estimated_return_date": estimated_return,
                    "meal": _decode_name(meals, tour.get("ml")),
                    "room": _decode_name(rooms, tour.get("rm")),
                    "city": _decode_name(cities, tour.get("ct")),
                    "picture": meta.get("pic"),
                    "link": _hotel_link(
                        departure_id,
                        meta.get("countrycode"),
                        hotel_id,
                        search_params=search_params,
                    ),
                }
                current = offers.get(offer_key)
                if current is None or current["price_per_person"] > price:
                    offers[offer_key] = offer

    rows = sorted(
        offers.values(),
        key=lambda r: (
            r["price_per_person"],
            r["depart_date"] or "9999-12-31",
            r["hotel_id"],
            r["tour_id"] or "",
        ),
    )
    return rows if limit is None else rows[: _normalize_limit(limit, maximum=100000)]


def _merge_page_into_state(state: SearchState, page: dict[str, Any]) -> None:
    state.polls += 1
    state.progress = max(state.progress, page["progress"])
    state.operators.update(page["operators"])
    for idx, block in enumerate(page["blocks"]):
        if not isinstance(block, dict):
            continue
        op_id = parse_positive_int(block.get("operator"))
        raw_bid = block.get("id")
        if raw_bid is not None and str(raw_bid).strip():
            key: tuple[int | None, int | str] = (op_id, str(raw_bid).strip())
        else:
            # Preserve blocks without an ID instead of overwriting under key 0.
            key = (op_id, f"noid_{state.polls}_{idx}")
        state.blocks[key] = block

    for section, entries in page["decode"].items():
        if not isinstance(entries, dict):
            continue
        target = state.decode.setdefault(section, {})
        for item_id, item in entries.items():
            prev = target.get(item_id)
            if isinstance(prev, dict) and isinstance(item, dict):
                target[item_id] = {**prev, **item}
            else:
                target[item_id] = item


def _store_state(state: SearchState) -> None:
    now = time.monotonic()
    expired = [k for k, v in _SEARCH_STATES.items() if v.expires_at < now]
    for k in expired:
        _SEARCH_STATES.pop(k, None)
    if len(_SEARCH_STATES) >= _MAX_SEARCH_STATES:
        oldest_key = min(_SEARCH_STATES, key=lambda k: _SEARCH_STATES[k].expires_at)
        _SEARCH_STATES.pop(oldest_key, None)
    _SEARCH_STATES[state.request_id] = state


def _finalize_state(state: SearchState, limit: int, timed_out: bool, warnings: list[dict[str, str]]) -> dict[str, Any]:
    merged = {
        "request_id": state.request_id,
        "progress": state.progress,
        "operators": state.operators,
        "blocks": list(state.blocks.values()),
        "decode": state.decode,
    }
    filters = state.filters
    rows = aggregate(
        merged,
        limit=None,
        min_stars=filters["min_stars"],
        min_rating=filters["min_rating"],
        departure_id=state.departure_id,
        pax=max(1, state.adults) + len(state.children),
        search_params=state.params,
    )
    candidates_before_return = len(rows)
    rows = filter_results(
        rows,
        region=filters["region"],
        return_from=filters["return_from"],
        return_to=filters["return_to"],
        limit=None,
    )
    # Keep the cheapest matching tour per hotel, after all requested filters.
    best_by_hotel: dict[int, dict[str, Any]] = {}
    for row in rows:
        hotel_id = row["hotel_id"]
        current = best_by_hotel.get(hotel_id)
        if current is None or row["price_per_person"] < current["price_per_person"]:
            best_by_hotel[hotel_id] = row
    deduped = sorted(
        best_by_hotel.values(),
        key=lambda row: (row["price_per_person"], row["depart_date"] or "9999-12-31", row["hotel_id"]),
    )
    found = len(deduped)
    results = deduped[: _normalize_limit(limit)]
    return {
        "request_id": state.request_id,
        "progress": state.progress,
        "complete": state.progress >= 100,
        "timed_out": timed_out,
        "polls": state.polls,
        "blocks_received": len(state.blocks),
        "operators_received": len({b.get("operator") for b in state.blocks.values() if isinstance(b, dict)}),
        "found": found,
        "offers_matching": len(rows),
        "returned": len(results),
        "candidates_before_region_return": candidates_before_return,
        "filters": filters,
        "price_confirmed": False,
        "price_note": (
            "price_per_person — цена из списка; total_price — оценка списка для pax. "
            "Не является гарантированной ценой продажи: проверяй tour_details и actual."
        ),
        "warnings": warnings,
        "search": state.params,
        "results": results,
        "result_link": _build_search_link(state.params),
    }


async def _poll_state(state: SearchState, wait_seconds: float) -> tuple[bool, list[dict[str, str]]]:
    if not math.isfinite(wait_seconds) or not 0 <= wait_seconds <= 60:
        raise ValueError("wait_seconds должен быть числом от 0 до 60")
    deadline = time.monotonic() + wait_seconds
    timed_out = False
    warnings: list[dict[str, str]] = []

    if wait_seconds == 0 and state.polls > 0:
        return False, warnings

    while True:
        remaining = deadline - time.monotonic()
        if state.polls > 0 and remaining <= 0:
            timed_out = state.progress < 100
            break
        try:
            if wait_seconds > 0:
                async with asyncio.timeout(max(0.5, remaining)):
                    page = await result_page(state.request_id)
            else:
                page = await result_page(state.request_id)
        except (TimeoutError, ProviderTimeoutError):
            timed_out = True
            if state.blocks:
                warnings.append({"code": "poll_timeout", "message": "Возвращены частичные результаты"})
                break
            raise ProviderTimeoutError("Таймаут ожидания выдачи Tourvisor") from None
        except ProviderHTTPError as exc:
            if exc.retryable and state.blocks:
                warnings.append({"code": "poll_error", "message": exc.message})
                break
            raise

        _merge_page_into_state(state, page)
        if state.progress >= 100:
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timed_out = True
            break
        await asyncio.sleep(min(2.0, remaining))

    return timed_out, warnings


def _resolve_country_and_region(country: str | int | None, region: str) -> tuple[int, str]:
    """Allow country=None when region uniquely resolves to a country (e.g. 'Санья' -> Китай)."""
    region_clean = str(region or "").strip()
    if country is None or (isinstance(country, str) and not country.strip()):
        if not region_clean:
            raise ValueError("Укажи country (страну) или region (например 'Хайнань', 'Санья')")
        resolved = geo.resolve_destination(region_clean)
        if resolved.get("kind") == "region":
            return int(resolved["country_id"]), resolved["region"] or region_clean
        if resolved.get("kind") == "country":
            return int(resolved["country_id"]), ""
        raise ValueError(f"Не удалось определить страну по region={region!r}. Укажи country явно.")

    cid = _country_id(country)
    if region_clean:
        resolved = geo.resolve_destination(region_clean)
        if resolved.get("kind") == "region" and int(resolved["country_id"]) != cid:
            expected_country = resolved["country"]
            raise ValueError(
                f"Конфликт параметров: region={region!r} относится к стране {expected_country!r} "
                f"(id={resolved['country_id']}), а передан country id={cid}"
            )
    return cid, region_clean


async def search_tours(
    departure: str | int,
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
    # Validate ALL parameters BEFORE issuing any HTTP request.
    limit = _normalize_limit(limit)
    if not math.isfinite(wait_seconds) or not 0 <= wait_seconds <= 60:
        raise ValueError("wait_seconds должен быть числом от 0 до 60")
    if return_from and return_to:
        _validate_range(return_from, return_to, "Даты возврата")
    else:
        if return_from:
            parse_day(return_from, "return_from")
        if return_to:
            parse_day(return_to, "return_to")

    cid, resolved_region = _resolve_country_and_region(country, region)
    started = await start_search(
        departure=departure,
        country=cid,
        date_from=date_from,
        date_to=date_to,
        nights_from=nights_from,
        nights_to=nights_to,
        adults=adults,
        children=children,
        currency=currency,
        operators=operators,
        regions=regions,
        hotels=hotels,
        price_from=price_from,
        price_to=price_to,
    )
    state = SearchState(
        request_id=started["request_id"],
        departure_id=started["departure_id"],
        country_id=started["country_id"],
        params=started["params"],
        filters={
            "region": resolved_region,
            "return_from": return_from,
            "return_to": return_to,
            "min_stars": min_stars,
            "min_rating": min_rating,
        },
        adults=adults,
        children=list(children or []),
        currency=currency,
        operators={op["id"]: op["name"] for op in started["operators"]},
    )
    _store_state(state)
    async with state.lock:
        timed_out, warnings = await _poll_state(state, wait_seconds)
        return _finalize_state(state, limit=limit, timed_out=timed_out, warnings=warnings)


async def continue_search(
    request_id: int | str,
    wait_seconds: float = 5.0,
    limit: int = 20,
) -> dict[str, Any]:
    """Continue polling a previously started search while preserving its filters."""
    req_id = str(request_id).strip()
    state = _SEARCH_STATES.get(req_id)
    if state is None or state.expires_at < time.monotonic():
        # No saved state: fetch one fresh page and return normalized summary without prior filters.
        page = await result_page(req_id)
        rows = aggregate(page, limit=limit)
        return {
            "request_id": page["request_id"],
            "progress": page["progress"],
            "complete": page["progress"] >= 100,
            "found": len(rows),
            "results": rows,
            "warnings": [
                {"code": "state_missing", "message": "Контекст предыдущих фильтров не найден; показан свежий снимок."}
            ],
        }
    async with state.lock:
        timed_out, warnings = await _poll_state(state, wait_seconds)
        return _finalize_state(state, limit=limit, timed_out=timed_out, warnings=warnings)


# ------------------------------------------------------------------ tour details


def _norm_segment(segment: dict[str, Any], direction: str) -> dict[str, Any]:
    if not isinstance(segment, dict):
        return {"direction": direction}
    dep = segment.get("departure") if isinstance(segment.get("departure"), dict) else {}
    arr = segment.get("arrival") if isinstance(segment.get("arrival"), dict) else {}
    company = segment.get("company") if isinstance(segment.get("company"), dict) else {}
    dep_port = dep.get("port") if isinstance(dep.get("port"), dict) else {}
    arr_port = arr.get("port") if isinstance(arr.get("port"), dict) else {}
    baggage = segment.get("maxWeightBaggageKg")
    if baggage is None:
        baggage = segment.get("baggage")
    return {
        "direction": direction,
        "flight": segment.get("number"),
        "airline": fix_text(company.get("name")),
        "from": dep_port.get("id"),
        "from_city": fix_text(dep_port.get("shortName") or dep_port.get("name")),
        "to": arr_port.get("id"),
        "to_city": fix_text(arr_port.get("shortName") or arr_port.get("name")),
        "depart_date": dep.get("date"),
        "depart_time": dep.get("time"),
        "arrive_date": arr.get("date"),
        "arrive_time": arr.get("time"),
        "baggage_kg": baggage,
        "carry_on": fix_text(str(segment.get("carryOn") or "")),
        "class": segment.get("class"),
    }


def _norm_error(error: Any) -> dict[str, Any] | None:
    if not error:
        return None
    if isinstance(error, str):
        return {"code": None, "reason": fix_text(error), "description": ""}
    if isinstance(error, dict):
        return {
            "code": error.get("code"),
            "reason": fix_text(error.get("reason") or error.get("message")),
            "description": fix_text(error.get("description")),
        }
    return {"code": None, "reason": fix_text(str(error)), "description": ""}


def _norm_tour_detail(raw: dict[str, Any], tour_id: str, requested_currency: int | None = None) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ProviderProtocolError("Tourvisor modact: ожидался JSON object")
    data = raw.get("data") if isinstance(raw.get("data"), dict) else {}
    result = data.get("result") if isinstance(data.get("result"), dict) else {}
    norm_error = _norm_error(data.get("error") or raw.get("error"))
    if not result and not norm_error:
        raise ProviderProtocolError("Tourvisor modact: пустой ответ без result и error")

    flights = result.get("flights") if isinstance(result.get("flights"), dict) else {}
    default_set = flights.get("defaultSet") if isinstance(flights.get("defaultSet"), dict) else {}

    segments: list[dict[str, Any]] = []
    return_dep_date: str | None = None
    return_arr_date: str | None = None
    for direction, key in (("forward", "forward"), ("reverse", "reverse")):
        raw_segs = default_set.get(key)
        if not isinstance(raw_segs, list):
            continue
        for segment in raw_segs:
            norm_seg = _norm_segment(segment, direction)
            segments.append(norm_seg)
            if direction == "reverse":
                if return_dep_date is None and norm_seg.get("depart_date"):
                    return_dep_date = norm_seg["depart_date"]
                if norm_seg.get("arrive_date"):
                    return_arr_date = norm_seg["arrive_date"]

    price_obj = default_set.get("price") if isinstance(default_set.get("price"), dict) else {}
    fuel_obj = default_set.get("fuelCharge") if isinstance(default_set.get("fuelCharge"), dict) else {}
    clean_obj = result.get("cleanprice") if isinstance(result.get("cleanprice"), dict) else {}

    total = parse_money(price_obj.get("value"))
    clean_val = parse_money(clean_obj.get("value"))
    fuel_val = parse_money(fuel_obj.get("value"))

    clean_cur = optional_text(clean_obj.get("currency"))
    price_cur = optional_text(price_obj.get("currency"))
    fuel_cur = optional_text(fuel_obj.get("currency"))
    confirmed_currency = price_cur or clean_cur

    if total is None and clean_val is not None:
        if fuel_val is not None and (not clean_cur or not fuel_cur or clean_cur == fuel_cur):
            total = clean_val + fuel_val
        elif fuel_val is None:
            total = clean_val

    raw_contents = result.get("contents")
    if isinstance(raw_contents, str):
        services = [fix_text(raw_contents)] if raw_contents.strip() else []
    elif isinstance(raw_contents, list):
        services = [fix_text(x) for x in raw_contents if isinstance(x, str) and fix_text(x)]
    else:
        services = []

    actual = parse_api_bool(result.get("actsuccess")) is True and norm_error is None
    tour_meta = data.get("tour") if isinstance(data.get("tour"), dict) else {}
    link = _tour_link(tour_meta.get("hotelcode"), tour_meta.get("shortid"))

    return {
        "tour_id": tour_id,
        "actual": actual,
        "price": total,
        "price_clean": clean_val,
        "fuel_surcharge": fuel_val,
        "currency": confirmed_currency,
        "requested_currency": CURRENCY_CODES.get(requested_currency) if requested_currency is not None else None,
        "price_note": "Цена карточки за всех пассажиров; доступность проверяй по actual.",
        "services": services,
        "conditions": result.get("conditions"),
        "flights": segments,
        "return_departure_date": return_dep_date,
        "return_arrival_date": return_arr_date,
        "flight_key": default_set.get("flightkey"),
        "link": link,
        "error": norm_error,
    }


async def _fetch_tour_link(tour_id: str, currency: int) -> str | None:
    """Look up shortid/hotelcode for the card link (detailed=1 omits data.tour)."""
    try:
        raw = await _get(
            f"{BASE}/xml/modact.php",
            {
                "format": "json",
                "moduleId": MODULE_ID,
                "tourid": tour_id,
                "currency": currency,
            },
        )
    except ProviderError:
        return None
    data = raw.get("data") if isinstance(raw.get("data"), dict) else {}
    tour_meta = data.get("tour") if isinstance(data.get("tour"), dict) else {}
    return _tour_link(tour_meta.get("hotelcode"), tour_meta.get("shortid"))


async def tour_details(tour_id: str | int, currency: int = 0) -> dict[str, Any]:
    """Full tour card: price split, flights with baggage, included services."""
    tid = normalize_tour_id(tour_id)
    currency = _validate_currency(currency)
    raw = await _get(
        f"{BASE}/xml/modact.php",
        {
            "format": "json",
            "moduleId": MODULE_ID,
            "tourid": tid,
            "currency": currency,
            "detailed": 1,
        },
    )
    detail = _norm_tour_detail(raw, tid, requested_currency=currency)
    if detail.get("link") is None:
        detail["link"] = await _fetch_tour_link(tid, currency)
    return detail


async def compare_tours(tour_ids: list[str | int], currency: int = 0) -> dict[str, Any]:
    """Fetch details for up to 5 tours and compare confirmed prices in matching currency."""
    currency = _validate_currency(currency)
    if not isinstance(tour_ids, list):
        raise ValueError("tour_ids должен быть списком")
    items = list(dict.fromkeys(normalize_tour_id(x) for x in tour_ids))
    if not items:
        raise ValueError("Передай хотя бы один tour_id")
    if len(items) > 5:
        raise ValueError("Можно сравнить не более 5 туров за один запрос")

    details: list[dict[str, Any]] = []
    for tid in items:
        try:
            details.append(await tour_details(tid, currency=currency))
        except ProviderError as exc:
            details.append({"tour_id": tid, "actual": False, "error": exc.to_public_dict()})

    priced = [
        d for d in details
        if d.get("actual") is True and isinstance(d.get("price"), int) and d["price"] > 0
    ]
    currencies = {d.get("currency") for d in priced if d.get("currency")}
    comparison_error: str | None = None
    cheapest: dict[str, Any] | None = None
    if priced:
        if len(currencies) > 1:
            comparison_error = "currency_mismatch"
        else:
            cheapest = min(priced, key=lambda d: d["price"])

    return {
        "count": len(details),
        "comparison_available": cheapest is not None,
        "comparison_error": comparison_error,
        "cheapest_tour_id": cheapest.get("tour_id") if cheapest else None,
        "cheapest_price": cheapest.get("price") if cheapest else None,
        "cheapest_currency": cheapest.get("currency") if cheapest else None,
        "tours": details,
    }

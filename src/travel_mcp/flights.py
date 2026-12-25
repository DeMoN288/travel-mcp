"""Flight prices via Travelpayouts (Aviasales) public API + deep-link builder."""

from __future__ import annotations

import asyncio
import copy
import os
import time
from collections import OrderedDict
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from . import geo
from .errors import (
    NoTokenError,
    ProviderAccessError,
    ProviderHTTPError,
    ProviderProtocolError,
    ProviderRateLimitError,
    ProviderTimeoutError,
)
from .parsing import (
    parse_api_day,
    parse_iso_day,
    parse_limit,
    parse_money_number,
    parse_month,
    parse_period,
)

TP_BASE = "https://api.travelpayouts.com"
AVIASALES = "https://www.aviasales.ru"
RIBBON_URL = "https://tickets-api.aviasales.ru/search/prices/ribbon"
MAX_RIBBON_DAYS = 31

_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
_ALLOWED_AVIASALES_HOSTS = {"aviasales.ru", "www.aviasales.ru"}

_HTTP_TIMEOUT = httpx.Timeout(20.0, connect=8.0)
_MAX_ATTEMPTS = 3
_BACKOFF_BASE = 0.5
CACHE_TTL_SECONDS = float(os.getenv("TRAVEL_MCP_FLIGHTS_CACHE_TTL", "300"))
_CACHE_MAX_ITEMS = 256

_client: httpx.AsyncClient | None = None
_client_loop: asyncio.AbstractEventLoop | None = None
_cache: "OrderedDict[tuple[Any, ...], tuple[float, dict[str, Any]]]" = OrderedDict()


def _http_client() -> httpx.AsyncClient:
    """Return the shared AsyncClient bound to the current event loop."""
    global _client, _client_loop
    loop = asyncio.get_running_loop()
    if _client_loop is not loop or _client is None or _client.is_closed:
        _client_loop = loop
        _client = httpx.AsyncClient(timeout=_HTTP_TIMEOUT, headers={"User-Agent": _UA})
    return _client


async def aclose() -> None:
    """Close the shared HTTP client (call on server shutdown)."""
    global _client, _client_loop
    client, _client = _client, None
    _client_loop = None
    if client is not None and not client.is_closed:
        await client.aclose()


def clear_cache() -> None:
    _cache.clear()


def _cache_get(key: tuple[Any, ...]) -> dict[str, Any] | None:
    entry = _cache.get(key)
    if entry is None:
        return None
    expires_at, value = entry
    if expires_at < time.monotonic():
        _cache.pop(key, None)
        return None
    _cache.move_to_end(key)
    return copy.deepcopy(value)


def _cache_put(key: tuple[Any, ...], value: dict[str, Any]) -> None:
    if CACHE_TTL_SECONDS <= 0:
        return
    _cache[key] = (time.monotonic() + CACHE_TTL_SECONDS, copy.deepcopy(value))
    _cache.move_to_end(key)
    while len(_cache) > _CACHE_MAX_ITEMS:
        _cache.popitem(last=False)


def _retry_delay(response: httpx.Response | None, attempt: int) -> float:
    if response is not None:
        raw = response.headers.get("Retry-After", "").strip()
        if raw.isdigit():
            return min(max(float(raw), 0.5), 10.0)
    return _BACKOFF_BASE * attempt


def _normalize_limit(limit: int, maximum: int = 100) -> int:
    return parse_limit(limit, maximum=maximum)


def _normalize_passengers(adults: int, children: int, infants: int) -> dict[str, int]:
    """Validate passenger counts strictly (no silent rewriting of invalid input)."""
    if isinstance(adults, bool) or isinstance(children, bool) or isinstance(infants, bool):
        raise ValueError("Количество пассажиров должно быть целым числом")
    a, c, i = int(adults), int(children), int(infants)
    if a < 1:
        raise ValueError("Нужен хотя бы один взрослый пассажир (adults >= 1)")
    if c < 0 or i < 0:
        raise ValueError("Количество детей и младенцев не может быть отрицательным")
    if i > a:
        raise ValueError("Младенцев не может быть больше, чем взрослых")
    if a + c + i > 9:
        raise ValueError("Максимум 9 пассажиров за один запрос")
    return {"adults": a, "children": c, "infants": i}


def _parse_date(value: str, name: str):
    return parse_iso_day(value, name)


def _token() -> str:
    token = os.getenv("TRAVELPAYOUTS_TOKEN", "").strip()
    if not token:
        raise NoTokenError(
            "Нет TRAVELPAYOUTS_TOKEN. Бесплатный токен берётся в кабинете Travelpayouts "
            "(travelpayouts.com) → Профиль → API-токен. "
            "Без токена работают flights_link и flights_ribbon.",
            alternatives=["flights_link", "flights_ribbon"],
        )
    return token


def _redact(text: str, secret: str) -> str:
    if secret and secret in text:
        return text.replace(secret, "[REDACTED]")
    return text


async def _tp_get(path: str, params: dict[str, Any]) -> dict[str, Any]:
    token = _token()
    # Send token via X-Access-Token header so it never appears in URLs or HTTPX error messages.
    headers = {
        "Accept": "application/json",
        "X-Access-Token": token,
    }
    url = TP_BASE + path
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        client = _http_client()
        try:
            response = await client.get(url, params=params, headers=headers)
        except httpx.TimeoutException:
            if attempt < _MAX_ATTEMPTS:
                await asyncio.sleep(_retry_delay(None, attempt))
                continue
            raise ProviderTimeoutError("Таймаут запроса к Travelpayouts") from None
        except httpx.TransportError as exc:
            if attempt < _MAX_ATTEMPTS:
                await asyncio.sleep(_retry_delay(None, attempt))
                continue
            raise ProviderHTTPError(
                _redact(f"Сетевая ошибка Travelpayouts ({type(exc).__name__})", token),
                retryable=True,
            ) from None

        status = response.status_code
        if status in (401, 403):
            raise ProviderAccessError("Travelpayouts отклонил токен доступа (проверь TRAVELPAYOUTS_TOKEN)")
        if status == 429:
            if attempt < _MAX_ATTEMPTS:
                await asyncio.sleep(_retry_delay(response, attempt))
                continue
            raise ProviderRateLimitError("Travelpayouts ограничил частоту запросов (HTTP 429)")
        if status >= 500:
            if attempt < _MAX_ATTEMPTS:
                await asyncio.sleep(_retry_delay(response, attempt))
                continue
            raise ProviderHTTPError(f"Travelpayouts HTTP {status}", retryable=True)
        if status >= 400:
            raise ProviderHTTPError(f"Travelpayouts HTTP {status}", retryable=False)

        try:
            raw = response.json()
        except ValueError:
            raise ProviderProtocolError("Travelpayouts вернул некорректный JSON") from None
        if not isinstance(raw, dict):
            raise ProviderProtocolError("Travelpayouts: ожидался JSON object")
        return raw

    raise ProviderHTTPError("Travelpayouts request failed", retryable=True)


def _ddmm(value: str) -> str:
    return _parse_date(value, "date").strftime("%d%m")


def _aviasales_result_link(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    url = urljoin(AVIASALES + "/", value.strip())
    parsed = urlparse(url)
    if parsed.scheme != "https" or (parsed.hostname or "").lower() not in _ALLOWED_AVIASALES_HOSTS:
        return None
    return url


def aviasales_link(
    origin: str,
    destination: str,
    depart_date: str,
    return_date: str | None = None,
    adults: int = 1,
    children: int = 0,
    infants: int = 0,
) -> str:
    """Aviasales search deep link: /search/MOW1012IST1 ..."""
    orig = geo.normalize_iata(origin, "origin")
    dest = geo.normalize_iata(destination, "destination")
    if orig == dest:
        raise ValueError("origin и destination не могут совпадать")
    depart = _parse_date(depart_date, "depart_date")
    returned = None
    if return_date:
        returned = _parse_date(return_date, "return_date")
        if returned < depart:
            raise ValueError("Дата возврата раньше даты вылета")

    passengers_count = _normalize_passengers(adults, children, infants)
    segment = f"{orig}{depart.strftime('%d%m')}{dest}"
    if returned:
        segment += f"{returned.strftime('%d%m')}{orig}"
    passengers = str(passengers_count["adults"])
    if passengers_count["children"] or passengers_count["infants"]:
        passengers += f"{passengers_count['children']}{passengers_count['infants']}"
    return f"{AVIASALES}/search/{segment}{passengers}"


async def flight_prices(
    origin: str,
    destination: str,
    depart_date: str,
    return_date: str | None = None,
    one_way: bool = True,
    currency: str = "rub",
    limit: int = 20,
    direct: bool = False,
) -> dict[str, Any]:
    """Cached prices for a route (Travelpayouts v3 prices_for_dates).

    Exact YYYY-MM-DD dates are preserved by filtering month-cache rows locally
    before applying limit.
    """
    orig = geo.normalize_iata(origin, "origin")
    dest = geo.normalize_iata(destination, "destination")
    if orig == dest:
        raise ValueError("origin и destination не могут совпадать")
    limit = _normalize_limit(limit)

    dep_val, dep_prec = parse_period(depart_date, "depart_date")
    ret_val: str | None = None
    ret_prec: str | None = None
    if not one_way:
        if not return_date:
            raise ValueError("Для перелёта туда-обратно (one_way=False) требуется return_date")
        ret_val, ret_prec = parse_period(return_date, "return_date")
        if dep_prec == "day" and ret_prec == "day" and ret_val < dep_val:
            raise ValueError("return_date раньше depart_date")
        if dep_prec == "month" and ret_prec == "month" and ret_val < dep_val:
            raise ValueError("return_date раньше depart_date")
    elif return_date:
        raise ValueError("return_date несовместим с one_way=True")

    cache_key = (
        "prices", orig, dest, dep_val, dep_prec, ret_val, ret_prec,
        one_way, currency.strip().lower(), limit, bool(direct),
    )
    cached = _cache_get(cache_key)
    if cached is not None:
        cached["cached"] = True
        return cached

    params: dict[str, Any] = {
        "origin": orig,
        "destination": dest,
        "departure_at": dep_val[:7],
        "currency": currency.strip().lower(),
        "sorting": "price",
        "direct": str(bool(direct)).lower(),
        # Fetch a fuller page when filtering locally to an exact day.
        "limit": 100 if (dep_prec == "day" or ret_prec == "day") else limit,
        "page": 1,
        "one_way": str(bool(one_way)).lower(),
    }
    if ret_val and not one_way:
        params["return_at"] = ret_val[:7]

    raw = await _tp_get("/aviasales/v3/prices_for_dates", params)
    if raw.get("success") is not True:
        return {
            "error": raw.get("error") or "travelpayouts_error",
            "origin": orig,
            "destination": dest,
        }

    data = raw.get("data")
    if data is None:
        data = []
    if not isinstance(data, list):
        raise ProviderProtocolError("Travelpayouts prices_for_dates: data должен быть списком")

    rows = []
    for item in data:
        if not isinstance(item, dict):
            continue
        price = parse_money_number(item.get("price"))
        if price is None or price <= 0:
            continue
        item_dep = parse_api_day(item.get("departure_at"))
        item_ret = parse_api_day(item.get("return_at"))

        if dep_prec == "day" and (item_dep is None or item_dep.isoformat() != dep_val):
            continue
        if not one_way:
            if item_ret is None:
                continue
            if ret_prec == "day" and item_ret.isoformat() != ret_val:
                continue
        else:
            if item_ret is not None:
                continue

        rows.append(
            {
                "origin": item.get("origin"),
                "destination": item.get("destination"),
                "price": price,
                "currency": currency.strip().lower(),
                "airline": item.get("airline"),
                "flight_number": item.get("flight_number"),
                "departure_at": item.get("departure_at"),
                "return_at": item.get("return_at"),
                "transfers": item.get("transfers"),
                "duration": item.get("duration"),
                "link": _aviasales_result_link(item.get("link")),
            }
        )

    rows.sort(key=lambda r: (r["price"], r["departure_at"] or ""))
    results = rows[:limit]
    result = {
        "origin": orig,
        "destination": dest,
        "requested_departure": dep_val,
        "requested_return": ret_val,
        "date_precision": dep_prec,
        "one_way": one_way,
        "source": "travelpayouts_cache",
        "coverage_complete": False,
        "count": len(results),
        "total_matching": len(rows),
        "results": results,
        "note": "Это кэш Aviasales/Travelpayouts, не live-поиск. Цены и наличие могут отличаться.",
    }
    _cache_put(cache_key, result)
    return result


async def flight_calendar(
    origin: str,
    destination: str,
    month: str,
    currency: str = "rub",
    sort_by: str = "date",
) -> dict[str, Any]:
    """Cheapest price per departure date for a month (YYYY-MM)."""
    orig = geo.normalize_iata(origin, "origin")
    dest = geo.normalize_iata(destination, "destination")
    if orig == dest:
        raise ValueError("origin и destination не могут совпадать")
    norm_month = parse_month(month, "month")
    cur = currency.strip().lower()

    cache_key = ("calendar", orig, dest, norm_month, cur, sort_by)
    cached = _cache_get(cache_key)
    if cached is not None:
        cached["cached"] = True
        return cached

    raw = await _tp_get(
        "/v1/prices/calendar",
        {
            "origin": orig,
            "destination": dest,
            "depart_date": norm_month,
            "calendar_type": "departure_date",
            "currency": cur,
        },
    )
    if raw.get("success") is not True:
        return {"error": raw.get("error") or "travelpayouts_error", "origin": orig, "destination": dest}
    data = raw.get("data")
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ProviderProtocolError("Travelpayouts calendar: data должен быть объектом")

    rows = []
    skipped = 0
    for day_key, item in sorted(data.items()):
        if not isinstance(item, dict):
            skipped += 1
            continue
        parsed_day = parse_api_day(str(day_key))
        if parsed_day is None or parsed_day.isoformat()[:7] != norm_month:
            skipped += 1
            continue
        price = parse_money_number(item.get("price"))
        if price is None or price <= 0:
            skipped += 1
            continue
        ret_day = parse_api_day(item.get("return_at"))
        day_iso = parsed_day.isoformat()
        rows.append(
            {
                "date": day_iso,
                "return_date": ret_day.isoformat() if ret_day else None,
                "price": price,
                "airline": item.get("airline"),
                "flight_number": item.get("flight_number"),
                "transfers": item.get("transfers"),
                "link": aviasales_link(orig, dest, day_iso, ret_day.isoformat() if ret_day else None),
            }
        )

    cheapest = min(rows, key=lambda r: r["price"]) if rows else None
    if sort_by == "price":
        rows.sort(key=lambda r: (r["price"], r["date"]))
    else:
        rows.sort(key=lambda r: r["date"])

    result = {
        "origin": orig,
        "destination": dest,
        "month": norm_month,
        "currency": cur,
        "count": len(rows),
        "skipped_invalid": skipped,
        "cheapest_date": cheapest["date"] if cheapest else None,
        "cheapest_price": cheapest["price"] if cheapest else None,
        "results": rows,
    }
    _cache_put(cache_key, result)
    return result


async def price_ribbon(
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
    """Aviasales price ribbon: cached min price per departure/return date pair (no token)."""
    orig = geo.normalize_iata(origin, "origin")
    dest = geo.normalize_iata(destination, "destination")
    if orig == dest:
        raise ValueError("origin и destination не могут совпадать")

    passengers = _normalize_passengers(adults, children, infants)
    depart_start = _parse_date(depart_from, "depart_from")
    depart_end = _parse_date(depart_to, "depart_to")
    if depart_start > depart_end:
        raise ValueError("depart_from must be on or before depart_to")
    if (depart_end - depart_start).days > MAX_RIBBON_DAYS:
        raise ValueError(f"Диапазон вылета не должен превышать {MAX_RIBBON_DAYS} дней")

    return_start = None
    return_end = None
    if one_way:
        if return_from or return_to:
            raise ValueError("return_from/return_to несовместимы с one_way=True")
    else:
        if not return_from or not return_to:
            raise ValueError("return_from and return_to are required for round trips")
        return_start = _parse_date(return_from, "return_from")
        return_end = _parse_date(return_to, "return_to")
        if return_start > return_end:
            raise ValueError("return_from must be on or before return_to")
        if (return_end - return_start).days > MAX_RIBBON_DAYS:
            raise ValueError(f"Диапазон возврата не должен превышать {MAX_RIBBON_DAYS} дней")
        if return_end < depart_start:
            raise ValueError("Весь диапазон возврата находится раньше вылета")

    params: dict[str, Any] = {
        "origin": orig,
        "origin_type": "city",
        "destination": dest,
        "destination_type": "city",
        "currency": currency.strip().upper(),
        "brand": "AS",
        "market": "ru",
        "trip_class": "Y",
        "passengers_adults": passengers["adults"],
        "passengers_children": passengers["children"],
        "passengers_infants": passengers["infants"],
        "is_one_way": str(bool(one_way)).lower(),
        "filters_state": "{}",
        "depart_date_min": depart_start.isoformat(),
        "depart_date_max": depart_end.isoformat(),
    }
    if not one_way and return_start and return_end:
        params["return_date_min"] = return_start.isoformat()
        params["return_date_max"] = return_end.isoformat()

    cache_key = ("ribbon", tuple(sorted(params.items())))
    cached = _cache_get(cache_key)
    if cached is not None:
        cached["cached"] = True
        return cached

    headers = {"Accept": "application/json", "Referer": AVIASALES + "/"}
    raw: dict[str, Any] | None = None
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        client = _http_client()
        try:
            response = await client.get(RIBBON_URL, params=params, headers=headers)
        except httpx.TimeoutException:
            if attempt < _MAX_ATTEMPTS:
                await asyncio.sleep(_retry_delay(None, attempt))
                continue
            raise ProviderTimeoutError("Таймаут запроса к Aviasales ribbon") from None
        except httpx.TransportError as exc:
            if attempt < _MAX_ATTEMPTS:
                await asyncio.sleep(_retry_delay(None, attempt))
                continue
            raise ProviderHTTPError(f"Сетевая ошибка Aviasales ribbon ({type(exc).__name__})", retryable=True) from None

        status = response.status_code
        if status == 429 or status >= 500:
            if attempt < _MAX_ATTEMPTS:
                await asyncio.sleep(_retry_delay(response, attempt))
                continue
            raise ProviderHTTPError(f"Aviasales ribbon HTTP {status}", retryable=True)
        if status >= 400:
            raise ProviderHTTPError(f"Aviasales ribbon HTTP {status}", retryable=False)

        try:
            raw = response.json()
        except ValueError:
            raise ProviderProtocolError("Aviasales ribbon returned invalid JSON") from None
        if not isinstance(raw, dict):
            raise ProviderProtocolError("Aviasales ribbon returned an unexpected response")
        break

    if raw is None:
        raise ProviderHTTPError("Aviasales ribbon request failed", retryable=True)
    if raw.get("error"):
        raise ProviderProtocolError(f"Aviasales ribbon error: {raw['error']}")
    prices = raw.get("prices")
    if not isinstance(prices, list):
        raise ProviderProtocolError("Aviasales ribbon response has no prices list")

    deduped: dict[tuple[str, str | None], dict[str, Any]] = {}
    for item in prices:
        if not isinstance(item, dict):
            continue
        dep_day = parse_api_day(item.get("depart_date"))
        if dep_day is None or dep_day < depart_start or dep_day > depart_end:
            continue
        ret_iso: str | None = None
        if not one_way and return_start and return_end:
            ret_day = parse_api_day(item.get("return_date"))
            if ret_day is None or ret_day < dep_day or ret_day < return_start or ret_day > return_end:
                continue
            ret_iso = ret_day.isoformat()
        price = parse_money_number(item.get("value"))
        if price is None or price <= 0:
            continue
        dep_iso = dep_day.isoformat()
        key = (dep_iso, ret_iso)
        existing = deduped.get(key)
        if existing is None or price < existing["price"]:
            deduped[key] = {
                "depart_date": dep_iso,
                "return_date": ret_iso,
                "price": price,
                "no_direct": item.get("no_directs"),
            }

    rows = sorted(deduped.values(), key=lambda r: (r["depart_date"], r["return_date"] or ""))
    result = {
        "origin": orig,
        "destination": dest,
        "passengers": passengers,
        "currency": currency.strip().lower(),
        "source": "aviasales_ribbon_cache",
        "price_basis": "indicative_cache",
        "count": len(rows),
        "note": (
            "Кэш Aviasales: ориентировочные минимальные цены. "
            "Живая выдача может быть заметно дороже — проверяй по flights_link."
        ),
        "results": rows,
    }
    _cache_put(cache_key, result)
    return result

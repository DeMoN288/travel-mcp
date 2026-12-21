"""Strict parsers for money, numbers, booleans, dates, and Tourvisor mojibake text."""

from __future__ import annotations

import math
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DMY_DATE_RE = re.compile(r"^\d{2}\.\d{2}\.\d{4}$")
_ISO_MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
_ISO_DT_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:[T\s].*)?$")


def _cyr_count(s: str) -> int:
    return sum(1 for c in s if 0x410 <= ord(c) <= 0x44F or ord(c) in (0x401, 0x451))


def fix_text(value: Any) -> str:
    """Repair Tourvisor's cp866<->cp1251 mojibake and stray NBSP/soft hyphens."""
    if not isinstance(value, str):
        return ""
    if not value:
        return ""
    if any(0x2500 <= ord(c) <= 0x259F for c in value):
        try:
            decoded = value.encode("cp866").decode("cp1251")
        except (UnicodeEncodeError, UnicodeDecodeError):
            decoded = value
        if _cyr_count(decoded) > _cyr_count(value):
            value = decoded
    return value.replace("\u00a0", " ").replace("\u00ad", "").strip()


def optional_text(value: Any) -> str | None:
    text = fix_text(value)
    return text or None


def parse_money(value: Any) -> int | None:
    """Parse a non-negative finite integer monetary amount; reject bool/NaN/negative."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    try:
        raw = str(value).strip().replace("\u00a0", "").replace(" ", "")
        if not raw:
            return None
        amount = Decimal(raw)
    except (InvalidOperation, ValueError):
        return None
    if not amount.is_finite() or amount < 0:
        return None
    if amount != amount.to_integral_value():
        return int(amount.to_integral_value()) if abs(amount - amount.to_integral_value()) < Decimal("0.001") else None
    return int(amount)


def parse_money_number(value: Any) -> int | None:
    """Parse a finite non-negative monetary amount, rounding half-away-from-zero when fractional."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    try:
        raw = str(value).strip().replace("\u00a0", "").replace(" ", "")
        if not raw:
            return None
        amount = Decimal(raw)
    except (InvalidOperation, ValueError):
        return None
    if not amount.is_finite() or amount < 0:
        return None
    return int(amount.quantize(Decimal("1")))


def parse_positive_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.isascii() and stripped.isdigit():
            number = int(stripped)
            return number if number > 0 else None
    return None


def parse_nonnegative_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.isascii() and stripped.isdigit():
            return int(stripped)
    return None


def parse_stars(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, int):
        return max(0, min(5, value))
    if isinstance(value, str):
        match = re.match(r"^\s*([0-5])\s*[*+]?\s*$", value)
        if match:
            return int(match.group(1))
    return 0


def parse_rating(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(str(value).strip().replace(",", "."))
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def parse_api_bool(value: Any) -> bool | None:
    """Strictly parse API booleans so '0' and 'false' are False, not True."""
    if isinstance(value, bool):
        return value
    if type(value) is int and value in (0, 1):
        return value == 1
    if isinstance(value, str):
        lowered = value.strip().casefold()
        if lowered in {"1", "true", "yes"}:
            return True
        if lowered in {"0", "false", "no"}:
            return False
    return None


def parse_day(value: Any, name: str = "date") -> date:
    """Parse strict user date: YYYY-MM-DD or DD.MM.YYYY."""
    if not isinstance(value, str):
        raise ValueError(f"{name}: ожидается строка даты (YYYY-MM-DD или DD.MM.YYYY)")
    text = value.strip()
    if _ISO_DATE_RE.fullmatch(text):
        try:
            return date.fromisoformat(text)
        except ValueError as exc:
            raise ValueError(f"{name}: несуществующая дата {text!r}") from exc
    if _DMY_DATE_RE.fullmatch(text):
        try:
            return datetime.strptime(text, "%d.%m.%Y").date()
        except ValueError as exc:
            raise ValueError(f"{name}: несуществующая дата {text!r}") from exc
    raise ValueError(f"{name}: ожидается YYYY-MM-DD или DD.MM.YYYY")


def parse_iso_day(value: Any, name: str = "date") -> date:
    """Parse strict ISO user date: YYYY-MM-DD."""
    if not isinstance(value, str):
        raise ValueError(f"{name}: ожидается строка YYYY-MM-DD")
    text = value.strip()
    if not _ISO_DATE_RE.fullmatch(text):
        raise ValueError(f"{name}: ожидается YYYY-MM-DD")
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{name}: несуществующая дата {text!r}") from exc


def parse_api_day(value: Any) -> date | None:
    """Parse a date or ISO datetime returned by an external API into a local calendar date."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if _ISO_DATE_RE.fullmatch(text):
        try:
            return date.fromisoformat(text)
        except ValueError:
            return None
    if _DMY_DATE_RE.fullmatch(text):
        try:
            return datetime.strptime(text, "%d.%m.%Y").date()
        except ValueError:
            return None
    match = _ISO_DT_PREFIX_RE.fullmatch(text)
    if match:
        try:
            return date.fromisoformat(match.group(1))
        except ValueError:
            return None
    return None


def parse_month(value: Any, name: str = "month") -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name}: ожидается строка YYYY-MM")
    text = value.strip()
    if not _ISO_MONTH_RE.fullmatch(text):
        raise ValueError(f"{name}: ожидается YYYY-MM")
    try:
        date.fromisoformat(f"{text}-01")
    except ValueError as exc:
        raise ValueError(f"{name}: несуществующий месяц {text!r}") from exc
    return text


def parse_period(value: Any, name: str = "date") -> tuple[str, str]:
    """Return (normalized_value, precision) where precision is 'day' or 'month'."""
    if not isinstance(value, str):
        raise ValueError(f"{name}: ожидается строка YYYY-MM или YYYY-MM-DD")
    text = value.strip()
    if _ISO_MONTH_RE.fullmatch(text):
        return parse_month(text, name), "month"
    if _ISO_DATE_RE.fullmatch(text):
        return parse_iso_day(text, name).isoformat(), "day"
    raise ValueError(f"{name}: ожидается YYYY-MM или YYYY-MM-DD")


def parse_limit(limit: int, maximum: int = 100) -> int:
    return min(max(int(limit), 1), maximum)


def normalize_tour_id(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError("Некорректный tour_id")
    result = str(value).strip()
    if not result:
        raise ValueError("Пустой tour_id")
    return result

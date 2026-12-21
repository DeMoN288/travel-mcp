"""Geography catalog: normalization, aliases, destinations (incl. China), and IATA airports."""

from __future__ import annotations

import json
import re
import unicodedata
from importlib.resources import files
from typing import Any

_SEP_RE = re.compile(r"[\s.\-\u2010-\u2015_,/]+")
_INVISIBLE_RE = re.compile(r"[\u00ad\u200b\u200c\u200d\ufeff]")
_IATA_RE = re.compile(r"^[A-Z]{3}$")


def normalize_name(value: Any) -> str:
    """Normalize text for lookup while preserving CJK/Unicode letters."""
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFKC", value)
    text = _INVISIBLE_RE.sub("", text)
    text = text.casefold().replace("ё", "е")
    text = _SEP_RE.sub(" ", text)
    return text.strip()


def _load_json(name: str) -> Any:
    return json.loads(files("travel_mcp").joinpath("data").joinpath(name).read_text(encoding="utf-8"))


DEPARTURES: list[dict[str, Any]] = _load_json("departures.json")
COUNTRIES: list[dict[str, Any]] = _load_json("countries.json")

DEPARTURES_BY_ID: dict[int, dict[str, Any]] = {int(row["id"]): row for row in DEPARTURES}
COUNTRIES_BY_ID: dict[int, dict[str, Any]] = {int(row["id"]): row for row in COUNTRIES}

# Exact aliases have priority over substring search (fixes "Тай" matching "Китай"!).
COUNTRY_ALIASES: dict[str, int] = {
    "тай": 2,
    "таи": 2,
    "таиланд": 2,
    "тайланд": 2,
    "thailand": 2,
    "thai": 2,
    "китай": 13,
    "кнр": 13,
    "china": 13,
    "cn": 13,
    "оаэ": 9,
    "эмираты": 9,
    "uae": 9,
    "египет": 1,
    "egypt": 1,
    "турция": 4,
    "turkey": 4,
    "turkiye": 4,
    "вьетнам": 16,
    "vietnam": 16,
    "индонезия": 7,
    "бали": 7,
    "indonesia": 7,
    "индия": 3,
    "india": 3,
    "мальдивы": 8,
    "maldives": 8,
    "шри ланка": 12,
    "sri lanka": 12,
    "тунис": 5,
    "tunisia": 5,
    "филиппины": 26,
    "philippines": 26,
    "малайзия": 36,
    "malaysia": 36,
    "танзания": 41,
    "tanzania": 41,
    "абхазия": 46,
    "россия": 47,
    "рф": 47,
    "russia": 47,
    "грузия": 54,
    "georgia": 54,
    "катар": 79,
    "qatar": 79,
    "иордания": 29,
    "jordan": 29,
    "маврикий": 27,
    "сейшелы": 28,
}

DEPARTURE_ALIASES: dict[str, int] = {
    "москва": 1,
    "мск": 1,
    "moscow": 1,
    "спб": 5,
    "питер": 5,
    "петербург": 5,
    "санкт петербург": 5,
    "с петербург": 5,
    "spb": 5,
    "нижний": 8,
    "нижний новгород": 8,
    "н новгород": 8,
    "нн": 8,
    "екб": 3,
    "екатеринбург": 3,
    "екат": 3,
    "казань": 10,
    "самара": 7,
    "уфа": 4,
    "новосибирск": 9,
    "нск": 9,
    "пермь": 2,
    "красноярск": 12,
    "краснодар": 11,
    "сочи": 56,
    "владивосток": 23,
    "хабаровск": 20,
    "иркутск": 22,
    "минводы": 39,
    "мин воды": 39,
    "минеральные воды": 39,
    "наб челны": 61,
    "набережные челны": 61,
    "ю сахалинск": 24,
    "южно сахалинск": 24,
    "п камчатский": 43,
    "петропавловск камчатский": 43,
}

# Resorts/regions mapped to (country_id, region_filter, related_region_terms, airports).
TOUR_DESTINATIONS: dict[str, dict[str, Any]] = {
    "хайнань": {
        "country_id": 13,
        "region": "Хайнань",
        "match_terms": ["хайнань", "санья", "ялунвань", "дадунхай", "саньябей", "хайтан", "хайкоу", "sanya", "haikou", "hainan"],
        "airports": ["SYX", "HAK"],
    },
    "санья": {
        "country_id": 13,
        "region": "Санья",
        "match_terms": ["санья", "ялунвань", "дадунхай", "саньябей", "хайтан", "sanya"],
        "airports": ["SYX"],
    },
    "хайкоу": {
        "country_id": 13,
        "region": "Хайкоу",
        "match_terms": ["хайкоу", "haikou"],
        "airports": ["HAK"],
    },
    "пекин": {
        "country_id": 13,
        "region": "Пекин",
        "match_terms": ["пекин", "beijing"],
        "airports": ["PEK", "PKX"],
    },
    "шанхай": {
        "country_id": 13,
        "region": "Шанхай",
        "match_terms": ["шанхай", "shanghai"],
        "airports": ["SHA", "PVG"],
    },
    "гуанчжоу": {
        "country_id": 13,
        "region": "Гуанчжоу",
        "match_terms": ["гуанчжоу", "guangzhou"],
        "airports": ["CAN"],
    },
    "шэньчжэнь": {
        "country_id": 13,
        "region": "Шэньчжэнь",
        "match_terms": ["шэньчжэнь", "шенчжень", "shenzhen"],
        "airports": ["SZX"],
    },
    "дубай": {
        "country_id": 9,
        "region": "Дубай",
        "match_terms": ["дубай", "dubai"],
        "airports": ["DXB"],
    },
    "пхукет": {
        "country_id": 2,
        "region": "Пхукет",
        "match_terms": ["пхукет", "phuket"],
        "airports": ["HKT"],
    },
    "паттайя": {
        "country_id": 2,
        "region": "Паттайя",
        "match_terms": ["паттайя", "pattaya"],
        "airports": ["UTP", "BKK"],
    },
    "хургада": {
        "country_id": 1,
        "region": "Хургада",
        "match_terms": ["хургада", "hurghada"],
        "airports": ["HRG"],
    },
    "шарм эль шейх": {
        "country_id": 1,
        "region": "Шарм-эль-Шейх",
        "match_terms": ["шарм", "sharm"],
        "airports": ["SSH"],
    },
}

DESTINATION_ALIASES: dict[str, str] = {
    "хайнань": "хайнань",
    "о хайнань": "хайнань",
    "hainan": "хайнань",
    "海南": "хайнань",
    "санья": "санья",
    "саньи": "санья",
    "sanya": "санья",
    "三亚": "санья",
    "хайкоу": "хайкоу",
    "haikou": "хайкоу",
    "海口": "хайкоу",
    "пекин": "пекин",
    "beijing": "пекин",
    "北京": "пекин",
    "шанхай": "шанхай",
    "shanghai": "шанхай",
    "上海": "шанхай",
    "гуанчжоу": "гуанчжоу",
    "guangzhou": "гуанчжоу",
    "广州": "гуанчжоу",
    "шэньчжэнь": "шэньчжэнь",
    "шенчжень": "шэньчжэнь",
    "shenzhen": "шэньчжэнь",
    "深圳": "шэньчжэнь",
    "дубай": "дубай",
    "dubai": "дубай",
    "пхукет": "пхукет",
    "phuket": "пхукет",
    "паттайя": "паттайя",
    "pattaya": "паттайя",
    "хургада": "хургада",
    "hurghada": "хургада",
    "шарм": "шарм эль шейх",
    "шарм эль шейх": "шарм эль шейх",
    "sharm": "шарм эль шейх",
}

AIRPORTS: list[dict[str, Any]] = [
    {"iata": "MOW", "name": "Москва (все аэропорты)", "type": "city", "country": "Россия", "aliases": ["москва", "мск", "moscow", "mow"]},
    {"iata": "SVO", "name": "Москва Шереметьево", "type": "airport", "city_iata": "MOW", "country": "Россия", "aliases": ["шереметьево", "sheremetyevo", "svo"]},
    {"iata": "DME", "name": "Москва Домодедово", "type": "airport", "city_iata": "MOW", "country": "Россия", "aliases": ["домодедово", "domodedovo", "dme"]},
    {"iata": "VKO", "name": "Москва Внуково", "type": "airport", "city_iata": "MOW", "country": "Россия", "aliases": ["внуково", "vnukovo", "vko"]},
    {"iata": "LED", "name": "Санкт-Петербург", "type": "city", "country": "Россия", "aliases": ["санкт петербург", "спб", "питер", "петербург", "с петербург", "пулково", "led"]},
    {"iata": "SVX", "name": "Екатеринбург (Кольцово)", "type": "airport", "city_iata": "SVX", "country": "Россия", "aliases": ["екатеринбург", "екб", "кольцово", "svx"]},
    {"iata": "GOJ", "name": "Нижний Новгород (Стригино)", "type": "airport", "city_iata": "GOJ", "country": "Россия", "aliases": ["нижний новгород", "н новгород", "нижний", "нн", "стригино", "goj"]},
    {"iata": "KZN", "name": "Казань", "type": "airport", "city_iata": "KZN", "country": "Россия", "aliases": ["казань", "kazan", "kzn"]},
    {"iata": "AER", "name": "Сочи", "type": "airport", "city_iata": "AER", "country": "Россия", "aliases": ["сочи", "sochi", "aer"]},
    {"iata": "OVB", "name": "Новосибирск", "type": "airport", "city_iata": "OVB", "country": "Россия", "aliases": ["новосибирск", "нск", "толмачево", "ovb"]},
    {"iata": "VVO", "name": "Владивосток", "type": "airport", "city_iata": "VVO", "country": "Россия", "aliases": ["владивосток", "vladivostok", "vvo"]},
    # China
    {"iata": "SYX", "name": "Санья (Феникс)", "type": "airport", "city_iata": "SYX", "region": "Хайнань", "country": "Китай", "aliases": ["санья", "саньи", "sanya", "三亚", "syx"]},
    {"iata": "HAK", "name": "Хайкоу (Мэйлань)", "type": "airport", "city_iata": "HAK", "region": "Хайнань", "country": "Китай", "aliases": ["хайкоу", "haikou", "海口", "hak"]},
    {"iata": "PEK", "name": "Пекин (Столичный)", "type": "airport", "city_iata": "BJS", "country": "Китай", "aliases": ["пекин столичный", "beijing capital", "pek"]},
    {"iata": "PKX", "name": "Пекин (Дасин)", "type": "airport", "city_iata": "BJS", "country": "Китай", "aliases": ["пекин дасин", "дасин", "daxing", "pkx"]},
    {"iata": "SHA", "name": "Шанхай (Хунцяо)", "type": "airport", "city_iata": "SHA", "country": "Китай", "aliases": ["шанхай хунцяо", "hongqiao", "sha"]},
    {"iata": "PVG", "name": "Шанхай (Пудун)", "type": "airport", "city_iata": "SHA", "country": "Китай", "aliases": ["шанхай пудун", "пудун", "pudong", "pvg"]},
    {"iata": "CAN", "name": "Гуанчжоу (Байюнь)", "type": "airport", "city_iata": "CAN", "country": "Китай", "aliases": ["гуанчжоу", "guangzhou", "广州", "can"]},
    {"iata": "SZX", "name": "Шэньчжэнь (Баоань)", "type": "airport", "city_iata": "SZX", "country": "Китай", "aliases": ["шэньчжэнь", "шенчжень", "shenzhen", "深圳", "szx"]},
    {"iata": "TFU", "name": "Чэнду (Тяньфу)", "type": "airport", "city_iata": "CTU", "country": "Китай", "aliases": ["чэнду тяньфу", "тяньфу", "tfu"]},
    {"iata": "CTU", "name": "Чэнду (Шуанлю)", "type": "airport", "city_iata": "CTU", "country": "Китай", "aliases": ["чэнду шуанлю", "чэнду", "chengdu", "成都", "ctu"]},
    {"iata": "XIY", "name": "Сиань (Сяньян)", "type": "airport", "city_iata": "XIY", "country": "Китай", "aliases": ["сиань", "xian", "西安", "xiy"]},
    {"iata": "HKG", "name": "Гонконг", "type": "airport", "city_iata": "HKG", "country": "Китай", "aliases": ["гонконг", "hong kong", "香港", "hkg"]},
    # Other popular destinations
    {"iata": "IST", "name": "Стамбул", "type": "city", "country": "Турция", "aliases": ["стамбул", "istanbul", "ist"]},
    {"iata": "AYT", "name": "Анталья", "type": "airport", "city_iata": "AYT", "country": "Турция", "aliases": ["анталья", "анталии", "antalya", "ayt"]},
    {"iata": "DXB", "name": "Дубай", "type": "airport", "city_iata": "DXB", "country": "ОАЭ", "aliases": ["дубай", "dubai", "dxb"]},
    {"iata": "HRG", "name": "Хургада", "type": "airport", "city_iata": "HRG", "country": "Египет", "aliases": ["хургада", "hurghada", "hrg"]},
    {"iata": "SSH", "name": "Шарм-эль-Шейх", "type": "airport", "city_iata": "SSH", "country": "Египет", "aliases": ["шарм", "шарм эль шейх", "sharm", "ssh"]},
    {"iata": "BKK", "name": "Бангкок", "type": "city", "country": "Таиланд", "aliases": ["бангкок", "bangkok", "bkk"]},
    {"iata": "HKT", "name": "Пхукет", "type": "airport", "city_iata": "HKT", "country": "Таиланд", "aliases": ["пхукет", "phuket", "hkt"]},
]

# Multi-airport/region queries that MUST be returned as ambiguous choices rather than picking one arbitrarily.
AIRPORT_GROUPS: dict[str, list[str]] = {
    "хайнань": ["SYX", "HAK"],
    "hainan": ["SYX", "HAK"],
    "海南": ["SYX", "HAK"],
    "пекин": ["PEK", "PKX"],
    "beijing": ["PEK", "PKX"],
    "北京": ["PEK", "PKX"],
    "шанхай": ["SHA", "PVG"],
    "shanghai": ["SHA", "PVG"],
    "上海": ["SHA", "PVG"],
    "китай": ["PEK", "PKX", "SHA", "PVG", "SYX", "HAK", "CAN", "SZX", "HKG"],
    "china": ["PEK", "PKX", "SHA", "PVG", "SYX", "HAK", "CAN", "SZX", "HKG"],
    "кнр": ["PEK", "PKX", "SHA", "PVG", "SYX", "HAK", "CAN", "SZX", "HKG"],
}

_AIRPORTS_BY_IATA: dict[str, dict[str, Any]] = {a["iata"]: a for a in AIRPORTS}


def _assert_aliases_valid() -> None:
    for alias, cid in COUNTRY_ALIASES.items():
        if cid not in COUNTRIES_BY_ID:
            raise ValueError(f"COUNTRY_ALIASES[{alias!r}] -> unknown country_id {cid}")
    for alias, did in DEPARTURE_ALIASES.items():
        if did not in DEPARTURES_BY_ID:
            raise ValueError(f"DEPARTURE_ALIASES[{alias!r}] -> unknown departure_id {did}")


_assert_aliases_valid()


def _match_catalog(
    rows: list[dict[str, Any]],
    by_id: dict[int, dict[str, Any]],
    aliases: dict[str, int],
    query: str,
    *,
    limit: int = 8,
) -> list[dict[str, Any]]:
    raw = query.strip()
    if raw.isdigit():
        row = by_id.get(int(raw))
        return [row] if row else []

    norm = normalize_name(raw)
    if not norm:
        return []

    # 1. Exact canonical name
    exact = [row for row in rows if normalize_name(row.get("name")) == norm]
    if exact:
        return exact

    # 2. Exact alias (priority over substring so "Тай" -> Таиланд, not Китай)
    if norm in aliases:
        target = by_id.get(aliases[norm])
        return [target] if target else []

    # 3. Exact namefrom
    exact_from = [row for row in rows if normalize_name(row.get("namefrom")) == norm]
    if exact_from:
        return exact_from

    # 4. Substring on normalized name / namefrom
    hits = [row for row in rows if norm in normalize_name(row.get("name"))]
    if not hits:
        hits = [row for row in rows if norm in normalize_name(row.get("namefrom"))]
    return hits[:limit]


def find_departure(query: str = "") -> list[dict[str, Any]]:
    if not str(query).strip():
        return [row for row in DEPARTURES if row.get("popular") == 1][:10]
    return _match_catalog(DEPARTURES, DEPARTURES_BY_ID, DEPARTURE_ALIASES, str(query))


def find_country(query: str = "") -> list[dict[str, Any]]:
    if not str(query).strip():
        return list(COUNTRIES)
    return _match_catalog(COUNTRIES, COUNTRIES_BY_ID, COUNTRY_ALIASES, str(query))


def _resolve_unique(
    value: str | int,
    rows: list[dict[str, Any]],
    by_id: dict[int, dict[str, Any]],
    aliases: dict[str, int],
    label: str,
) -> int:
    if isinstance(value, bool):
        raise ValueError(f"Некорректный ID ({label})")
    if isinstance(value, int):
        if value not in by_id:
            raise ValueError(f"{label} с id={value} не найден в справочнике")
        return value
    if not isinstance(value, str):
        raise ValueError(f"Некорректное значение ({label})")
    text = value.strip()
    if not text:
        raise ValueError(f"Не указан(а) {label}")
    hits = _match_catalog(rows, by_id, aliases, text)
    if not hits:
        sample = ", ".join(f"{r['name']} ({r['id']})" for r in rows[:12])
        raise ValueError(f"{label} {value!r} не найден(а). Доступные: {sample}")
    if len(hits) > 1:
        choices = ", ".join(f"{r['name']} ({r['id']})" for r in hits)
        raise ValueError(f"Неоднозначный запрос {value!r} ({label}): {choices}")
    return int(hits[0]["id"])


def resolve_departure_id(value: str | int) -> int:
    return _resolve_unique(value, DEPARTURES, DEPARTURES_BY_ID, DEPARTURE_ALIASES, "город вылета")


def resolve_country_id(value: str | int | None) -> int:
    if value is None:
        return 0
    if isinstance(value, str) and not value.strip():
        return 0
    return _resolve_unique(value, COUNTRIES, COUNTRIES_BY_ID, COUNTRY_ALIASES, "страна")


def resolve_destination(query: str) -> dict[str, Any]:
    """Resolve a country, resort, or Chinese region into structured tour + flight hints."""
    norm = normalize_name(query)
    if not norm:
        raise ValueError("Укажи название страны, региона или курорта")

    dest_key = DESTINATION_ALIASES.get(norm)
    if dest_key:
        info = TOUR_DESTINATIONS[dest_key]
        country = COUNTRIES_BY_ID[info["country_id"]]
        airports = [
            {"iata": code, "name": _AIRPORTS_BY_IATA[code]["name"]}
            for code in info["airports"]
            if code in _AIRPORTS_BY_IATA
        ]
        return {
            "query": query,
            "kind": "region",
            "country": country["name"],
            "country_id": country["id"],
            "region": info["region"],
            "airports": airports,
        }

    country_hits = find_country(query)
    if len(country_hits) == 1:
        country = country_hits[0]
        airports = [
            {"iata": a["iata"], "name": a["name"]}
            for a in AIRPORTS
            if normalize_name(a.get("country")) == normalize_name(country["name"])
        ][:10]
        return {
            "query": query,
            "kind": "country",
            "country": country["name"],
            "country_id": country["id"],
            "region": None,
            "airports": airports,
        }

    if len(country_hits) > 1:
        return {
            "query": query,
            "kind": "ambiguous",
            "candidates": country_hits,
        }

    return {"query": query, "kind": "not_found", "candidates": []}


def region_matches_query(query: str, region: str, city: str) -> bool:
    """Check if a tour's region/city matches the requested region (with resort hierarchy)."""
    needle = normalize_name(query)
    if not needle:
        return True
    haystacks = [normalize_name(region), normalize_name(city)]
    if any(needle in h for h in haystacks if h):
        return True
    dest_key = DESTINATION_ALIASES.get(needle)
    if dest_key:
        terms = [normalize_name(t) for t in TOUR_DESTINATIONS[dest_key]["match_terms"]]
        return any(term in h for term in terms for h in haystacks if h)
    return False


def normalize_iata(value: str, name: str = "iata") -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name}: ожидается трёхбуквенный IATA-код")
    code = value.strip().upper()
    if not _IATA_RE.fullmatch(code):
        raise ValueError(f"{name}: ожидается трёхбуквенный IATA-код (например 'MOW', 'SYX'), получено {value!r}")
    return code


def resolve_airport(query: str) -> dict[str, Any]:
    """Resolve city, resort, Chinese name, or IATA code into airport candidates."""
    raw = str(query).strip()
    if not raw:
        raise ValueError("Укажи город, аэропорт или IATA-код")

    upper = raw.upper()
    if _IATA_RE.fullmatch(upper) and upper in _AIRPORTS_BY_IATA:
        entry = _AIRPORTS_BY_IATA[upper]
        return {"query": query, "ambiguous": False, "results": [_public_airport(entry)]}

    norm = normalize_name(raw)
    if norm in AIRPORT_GROUPS:
        items = [_public_airport(_AIRPORTS_BY_IATA[c]) for c in AIRPORT_GROUPS[norm] if c in _AIRPORTS_BY_IATA]
        return {"query": query, "ambiguous": len(items) > 1, "results": items}

    exact = [
        a for a in AIRPORTS
        if norm == normalize_name(a["iata"]) or any(norm == normalize_name(al) for al in a["aliases"])
    ]
    if exact:
        return {
            "query": query,
            "ambiguous": len(exact) > 1,
            "results": [_public_airport(a) for a in exact],
        }

    partial = [
        a for a in AIRPORTS
        if norm in normalize_name(a["name"]) or any(norm in normalize_name(al) for al in a["aliases"])
    ]
    return {
        "query": query,
        "ambiguous": len(partial) > 1,
        "results": [_public_airport(a) for a in partial],
    }


def _public_airport(entry: dict[str, Any]) -> dict[str, Any]:
    out = {
        "iata": entry["iata"],
        "name": entry["name"],
        "type": entry["type"],
        "country": entry["country"],
    }
    if entry.get("city_iata"):
        out["city_iata"] = entry["city_iata"]
    if entry.get("region"):
        out["region"] = entry["region"]
    return out

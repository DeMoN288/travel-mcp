# travel-mcp

Личный MCP-сервер для поиска **пакетных туров** и **авиабилетов** (включая Китай, ОАЭ, Египет, Таиланд, Турцию и др. направления).

- **Туры** — публичный widget-API Tourvisor (`modmin`, `modhot`, `modsearch`, `modresult`, `modact`).
- **Авиабилеты** — Travelpayouts / Aviasales (`X-Access-Token` в заголовке, локальная фильтрация точных дат, плюс публичный `prices/ribbon` и генератор ссылок без токена).
- **География и Китай** — нормализация RU/EN/中文 (`ё`→`е`, алиасы `СПб`/`Питер`/`Екб`/`НН`/`Тай`→Таиланд/`КНР`→Китай), `resolve_destination` (`Хайнань`, `Санья`, `Пекин`, `Шанхай`, `Гуанчжоу`) и `resolve_airport` (`SYX`, `HAK`, `PEK`, `PKX`, `SHA`, `PVG`, `CAN`, `SZX`, `HKG`, `三亚`).

## Инструменты (17)

| Tool | Назначение |
|---|---|
| `find_departure(query)` | город вылета Tourvisor → id (`"Москва"`, `"СПб"`, `"Екб"`, `"НН"`) |
| `find_country(query)` | страна Tourvisor → id (`"Турция"`, `"Тай"`, `"КНР"`, `"ОАЭ"`) |
| `resolve_destination(query)` | страна/курорт → `country_id`, фильтр `region`, аэропорты |
| `resolve_airport(query)` | город/аэропорт (RU/EN/中文) → IATA-коды |
| `travel_status()` | безопасный статус конфигурации (без токенов и паролей) |
| `tours_min_prices(departure, currency, limit)` | минимальные цены по странам |
| `tours_hot_deals(departure, currency, limit)` | горящие туры |
| `tours_search(...)` | полный поиск туров (если `country=None` и задан `region`, страна определяется автоматически) |
| `tours_continue_search(request_id, ...)` | продолжить поллинг незавершённого поиска с сохранением фильтров |
| `tours_result_page(request_id)` | сырой диагностический срез выдачи |
| `tour_details(tour_id, currency)` | карточка тура: реальная цена, `actual`, перелёт, багаж, услуги |
| `compare_tours(tour_ids, currency)` | сравнить до 5 туров по подтверждённой цене в одной валюте |
| `flights_search(origin, destination, depart_date, ...)` | кэш цен Travelpayouts (нужен `TRAVELPAYOUTS_TOKEN`) |
| `flights_calendar(origin, destination, month, ...)` | календарь минимальных цен за месяц (нужен токен) |
| `flights_ribbon(origin, destination, ...)` | сетка мин. цен Aviasales по датам (кэш, без токена) |
| `flights_link(...)` | прямая ссылка на поиск Aviasales (работает без токена) |
| `flights_open(...)` | открыть живой поиск Aviasales в браузере |

`currency`: `0` = RUB, `2` = BYN, `3` = KZT.

## Установка

```powershell
uv sync
```

## Проверка

```powershell
python -X utf8 -m unittest discover -s tests -v
python -X utf8 scripts/mcp_check.py
python -X utf8 scripts/smoke.py
```

## Подключение к MCP-клиенту (Windows / UTF-8)

```json
{
  "mcp": {
    "servers": {
      "travel": {
        "type": "stdio",
        "command": "<path-to-repo>\\.venv\\Scripts\\python.exe",
        "args": ["-X", "utf8", "-m", "travel_mcp"],
        "enabled": true,
        "env": {
          "PYTHONIOENCODING": "utf-8",
          "PYTHONUTF8": "1",
          "TRAVELPAYOUTS_TOKEN": "",
          "TOURVISOR_PROXY": "",
          "TOURVISOR_MODULE_ID": ""
        }
      }
    }
  }
}
```

- `TRAVELPAYOUTS_TOKEN` — опционально (передаётся в заголовке `X-Access-Token`, не попадает в URL и ошибки). Без него работают `flights_link` и `flights_ribbon`.
- `TOURVISOR_PROXY` — опционально, HTTP-прокси для запросов к Tourvisor.
- `TOURVISOR_MODULE_ID` — опционально, переопределяет ID виджета Tourvisor.

## Пример использования

- «Найди туры на Хайнань на 7–10 ночей» → `resolve_destination("Хайнань")` / `tours_search(country=None, region="Хайнань")`
- «Проверь реальную цену и рейс по туру» → `tour_details(tour_id)` (показывает `actual`, итоговую цену карточки, сегменты перелёта, багаж и услуги)
- «Сравни 2–5 вариантов» → `compare_tours([id1, id2, ...])`
- «Какие коды аэропортов в Санье / 三亚?» → `resolve_airport("三亚")` → `SYX`

Ссылка на конкретный тур из `tour_details` / `compare_tours` строится в формате
`https://tourvisor.ru/search.php?s_hotel=<hotel_id>#tvtourid=<shortid>`, где `shortid` берётся
из `modact.php` без `detailed=1` (`data.tour.shortid`, `data.tour.hotelcode`). `shortid` привязан
к моменту запроса и может меняться, поэтому ссылку нужно получать свежей через `tour_details`.

## Архитектура

```text
src/travel_mcp/
├── server.py     # 17 MCP-тулов, единый контракт ошибок
├── tourvisor.py  # клиент Tourvisor, polling, SearchState, compare_tours
├── flights.py    # Travelpayouts (X-Access-Token) + Aviasales ribbon/links
├── geo.py        # нормализация Unicode/CJK, алиасы, Китай, IATA
├── parsing.py    # безопасный парсинг денег, дат, bool, fix_text
├── errors.py     # доменные исключения без утечки секретов
└── data/         # countries.json, departures.json
```

## Лицензия и дисклеймер

- **Лицензия:** [GNU AGPL-3.0](LICENSE) — любое распространение, модификация или запуск изменённой версии как сетевого сервиса требуют раскрытия исходного кода под той же лицензией и сохранения уведомления об авторстве.
- API Tourvisor неофициальный и может меняться без предупреждения. Проект предназначен только для личного и образовательного использования.
- Цены поисковой выдачи Tourvisor и кэша Aviasales ориентировочные: перед оплатой всегда проверяйте `tour_details` (`actual=true`) и живую выдачу по ссылке.

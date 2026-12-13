"""Tesla tariff (cloud only): normalise Tesla's two tariff formats, find the
current period and rates, and validate time-of-use settings before a write.

Tesla returns a tariff in one shape (get_tariff, "tariff_content") and takes
writes in another (time_of_use_settings with "tariff_content_v2"):

- v1: energy_charges[season][period] = rate, and
  seasons[season]["tou_periods"][period] = [range, ...]
- v2: energy_charges[season]["rates"][period] = rate, and
  seasons[season]["tou_periods"][period]["periods"] = [range, ...]

Sell rates use the same layout under "sell_tariff", which has its own
seasons: they can differ from the buy side's (a flat feed-in price in one
year-round season next to buy rates with a summer and a winter), so each side
finds its season and period in its own seasons.

Tesla leaves zero-valued fields out of what it returns (a range ending on
Monday has no toDayOfWeek, a free period no rate), so a missing field is 0.
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

# Keys only the read format has at its top level.
READ_FORMAT_KEYS = ("energy_charges", "seasons", "code", "utility", "daily_charges")
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
MAX_WARNINGS = 5  # per kind of warning, then "... and N more"


def _rates(charges: Any) -> dict[str, dict[str, float]]:
    """{season: {period: rate}} from v1 or v2 energy_charges."""
    out: dict[str, dict[str, float]] = {}
    if not isinstance(charges, dict):
        return out
    for season, value in charges.items():
        if not isinstance(value, dict):
            continue
        periods = value.get("rates") if isinstance(value.get("rates"), dict) else value
        out[season] = {p: float(r) for p, r in periods.items()
                       if isinstance(r, (int, float)) and not isinstance(r, bool)}
    return out


def _ranges(tou_period: Any) -> list[dict[str, Any]]:
    if isinstance(tou_period, dict):
        tou_period = tou_period.get("periods")
    return [r for r in tou_period or [] if isinstance(r, dict)]


def _seasons(raw: Any) -> dict[str, dict[str, Any]]:
    seasons: dict[str, dict[str, Any]] = {}
    for name, season in (raw or {}).items() if isinstance(raw, dict) else ():
        if not isinstance(season, dict):
            continue
        seasons[name] = {
            "from_month": season.get("fromMonth", 0), "to_month": season.get("toMonth", 0),
            "from_day": season.get("fromDay", 0), "to_day": season.get("toDay", 0),
            "periods": {p: _ranges(v) for p, v in (season.get("tou_periods") or {}).items()},
        }
    return seasons


def normalize(tariff: Any) -> dict[str, Any] | None:
    """One shape for either format, or None when it isn't a tariff.
    "sell_seasons" is empty when the sell tariff has no seasons of its own
    (then the buy side's are used)."""
    if not isinstance(tariff, dict) or not tariff:
        return None
    sell = tariff.get("sell_tariff") if isinstance(tariff.get("sell_tariff"), dict) else {}
    return {
        "name": tariff.get("name") or tariff.get("code"),
        "utility": tariff.get("utility"),
        "code": tariff.get("code"),
        "seasons": _seasons(tariff.get("seasons")),
        "sell_seasons": _seasons(sell.get("seasons")),
        "buy": _rates(tariff.get("energy_charges")),
        "sell": _rates(sell.get("energy_charges")),
    }


def _side(norm: dict[str, Any], side: str) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, float]]]:
    """(seasons, rates) for "buy" or "sell"."""
    if side == "sell":
        return norm.get("sell_seasons") or norm["seasons"], norm["sell"]
    return norm["seasons"], norm["buy"]


def _season_at(seasons: dict[str, dict[str, Any]], table: dict[str, dict[str, float]],
               now: datetime) -> str | None:
    season = next((n for n, s in seasons.items() if _in_season(s, now)), None)
    if season is None and len(table) == 1:
        season = next(iter(table))
    return season


def _in_season(season: dict[str, Any], now: datetime) -> bool:
    if not season["from_month"] or not season["to_month"]:
        return False  # an empty season (Tesla left its zero months out)
    start = (season["from_month"], season["from_day"])
    end = (season["to_month"], season["to_day"])
    today = (now.month, now.day)
    if start <= end:
        return start <= today <= end
    return today >= start or today <= end  # wraps over the new year


def _in_range(rng: dict[str, Any], now: datetime) -> bool:
    # Tesla numbers the days of the week from Monday = 0 (Python's weekday()).
    return now.weekday() in _days(rng) and _minutes(rng)[now.hour * 60 + now.minute]


def _days(rng: dict[str, Any]) -> set[int]:
    dow_from, dow_to = rng.get("fromDayOfWeek", 0), rng.get("toDayOfWeek", 0)
    if dow_from <= dow_to:
        return set(range(dow_from, dow_to + 1))
    return set(range(dow_from, 7)) | set(range(dow_to + 1))  # wraps over Sunday


def _minutes(rng: dict[str, Any]) -> list[bool]:
    """For each minute of the day, whether the range covers it."""
    start = rng.get("fromHour", 0) * 60 + rng.get("fromMinute", 0)
    end = rng.get("toHour", 0) * 60 + rng.get("toMinute", 0)
    if start == end:
        return [True] * 1440  # the whole day
    if start < end:
        return [start <= m < end for m in range(1440)]
    return [m >= start or m < end for m in range(1440)]  # over midnight


def current(norm: dict[str, Any] | None, now: datetime) -> dict[str, Any]:
    """Season, period and buy/sell rates for `now` (local time). "season" and
    "period" are the buy side's; "sell_season" and "sell_period" the sell
    side's, from the sell tariff's own seasons where it has them."""
    result: dict[str, Any] = {"season": None, "period": None, "buy_rate": None,
                              "sell_season": None, "sell_period": None, "sell_rate": None}
    if not norm:
        return result
    for side, prefix in (("buy", ""), ("sell", "sell_")):
        seasons, table = _side(norm, side)
        season = _season_at(seasons, table, now)
        period = None
        if season in seasons:
            period = next((p for p, ranges in seasons[season]["periods"].items()
                           if any(_in_range(r, now) for r in ranges)), None)
        result[f"{prefix}season"], result[f"{prefix}period"] = season, period
        result[f"{side}_rate"] = _period_rate(table, season, period)
    return result


def validate_write(tou_settings: Any) -> list[str]:
    """Problems with a time_of_use_settings payload (empty when it looks right)."""
    if not isinstance(tou_settings, dict):
        return ["tou_settings must be an object"]
    content = tou_settings.get("tariff_content_v2")
    if content is None:
        if any(key in tou_settings for key in READ_FORMAT_KEYS):
            return ["this looks like the format get_tariff returns; writes need it wrapped and converted "
                    "as {\"tariff_content_v2\": {...}} (see docs/tesla-tariff.md)"]
        return ["tariff_content_v2 is missing"]
    if other := sorted(set(tou_settings) - {"tariff_content_v2"}):
        return [f"only tariff_content_v2 can be sent; remove {', '.join(other)}"]
    if not isinstance(content, dict):
        return ["tariff_content_v2 must be an object"]
    errors = []
    for key in ("seasons", "energy_charges"):
        if not isinstance(content.get(key), dict) or not content.get(key):
            errors.append(f"tariff_content_v2.{key} must be a non-empty object")
    if not errors:
        errors = _layout_errors("tariff_content_v2", content)
        if isinstance(content.get("sell_tariff"), dict):
            errors += _layout_errors("tariff_content_v2.sell_tariff", content["sell_tariff"])
    return errors


def _layout_errors(path: str, side: dict[str, Any]) -> list[str]:
    """Where one side (the tariff, or its sell_tariff) isn't in the write
    layout. Tesla can't read the layout get_tariff returns placed inside
    tariff_content_v2 (#52). An empty season or period ({}) is a shape Tesla
    accepts: it leaves zero-valued fields out, so there's nothing to check."""
    errors = []
    charges, seasons = side.get("energy_charges"), side.get("seasons")
    for season, value in charges.items() if isinstance(charges, dict) else ():
        if not isinstance(value, dict) or (value and not isinstance(value.get("rates"), dict)):
            errors.append(f"{path}.energy_charges.{season} needs a \"rates\" object")
    for season, value in seasons.items() if isinstance(seasons, dict) else ():
        if not isinstance(value, dict) or not isinstance(value.get("tou_periods", {}), dict):
            errors.append(f"{path}.seasons.{season} needs a \"tou_periods\" object")
            continue
        if bad := [p for p, v in value.get("tou_periods", {}).items()
                   if not isinstance(v, dict) or (v and not isinstance(v.get("periods"), list))]:
            errors.append(f"{path}.seasons.{season}.tou_periods: write {', '.join(bad)} as "
                          "{\"periods\": [...]}; a list on its own is the format get_tariff returns "
                          "(see docs/tesla-tariff.md)")
    return errors


def _resolve(table: dict[str, dict[str, float]], season: str, period: str) -> float | None:
    for s_key, p_key in ((season, period), (season, "ALL"), ("ALL", period), ("ALL", "ALL")):
        if p_key in table.get(s_key, {}):
            return table[s_key][p_key]
    return None


def as_tesla_stores(norm: dict[str, Any]) -> dict[tuple[str, str, str], float]:
    """{(buy|sell, season, period): rate} the way Tesla keeps them: negative
    rates raised to 0, a buy rate below the sell rate raised to match, and
    zero rates left out (Tesla drops them, "ALL": 0 placeholders included)."""
    buy = {(s, p): max(r, 0.0) for s, rates in norm["buy"].items() for p, r in rates.items()}
    sell = {(s, p): max(r, 0.0) for s, rates in norm["sell"].items() for p, r in rates.items()}
    for (s, p), r in sell.items():
        if (s, p) in buy and buy[(s, p)] < r:
            buy[(s, p)] = r
    out = {("buy", s, p): round(r, 4) for (s, p), r in buy.items()}
    out.update({("sell", s, p): round(r, 4) for (s, p), r in sell.items()})
    return {k: v for k, v in out.items() if v}


def same_rates(a: dict[str, Any] | None, b: dict[str, Any] | None) -> bool:
    """Whether two normalised tariffs have the same buy and sell rates, once
    Tesla's own changes are allowed for (see as_tesla_stores). The periods'
    times aren't compared: see same_tariff."""
    if not a or not b:
        return False
    return as_tesla_stores(a) == as_tesla_stores(b)


def _intervals(rng: dict[str, Any]) -> list[tuple[int, int]]:
    """The minutes of the day a range covers, as [from, to) intervals (see
    _minutes)."""
    start = rng.get("fromHour", 0) * 60 + rng.get("fromMinute", 0)
    end = rng.get("toHour", 0) * 60 + rng.get("toMinute", 0)
    if start == end:
        return [(0, 1440)]
    if start < end:
        return [(start, end)]
    return [(start, 1440), (0, end)]  # over midnight


def _week(season_name: str, season: dict[str, Any],
          table: dict[str, dict[str, float]]) -> tuple[tuple[tuple[int, float], ...], ...]:
    """For each day of the week, the rate from each minute on, merged:
    ((minute, rate), ...), with periods owned as _day_owners owns them."""
    ranges = [(period, _days(rng), _intervals(rng))
              for period, rngs in season["periods"].items() for rng in rngs]
    week = []
    for weekday in range(7):
        on_day = [(period, spans) for period, days, spans in ranges if weekday in days]
        cuts = sorted({0, 1440, *(edge for _, spans in on_day for span in spans for edge in span)})
        day: list[tuple[int, float]] = []
        for first in cuts[:-1]:
            # The first range listed that covers the stretch owns it.
            owner = next((period for period, spans in on_day
                          if any(lo <= first < hi for lo, hi in spans)), None)
            rate = _period_rate(table, season_name, owner) or 0.0
            if not day or day[-1][1] != rate:
                day.append((first, rate))
        week.append(tuple(day))
    return tuple(week)


def _schedules(norm: dict[str, Any]) -> dict[str, dict[tuple[int, int, int, int], tuple[Any, ...]]]:
    """What each side charges at each minute of each day of the week, by
    season dates, with the rates as Tesla keeps them (as_tesla_stores):
    {side: {(from month, from day, to month, to day): weeks}}. Not by name,
    and without seasons that have no dates (never in force) or charge
    nothing, so only a change Tesla would act on shows."""
    tables: dict[str, dict[str, dict[str, float]]] = {"buy": {}, "sell": {}}
    for (side, season, period), rate in as_tesla_stores(norm).items():
        tables[side].setdefault(season, {})[period] = rate
    out: dict[str, dict[tuple[int, int, int, int], tuple[Any, ...]]] = {}
    for side, table in tables.items():
        seasons, _ = _side(norm, side)
        found: dict[tuple[int, int, int, int], list[Any]] = {}
        for name, season in seasons.items():
            if not season["from_month"] or not season["to_month"]:
                continue
            week = _week(name, season, table)
            if any(rate for day in week for _, rate in day):
                bounds = (season["from_month"], season["from_day"], season["to_month"], season["to_day"])
                found.setdefault(bounds, []).append(week)
        out[side] = {bounds: tuple(sorted(weeks)) for bounds, weeks in found.items()}
    return out


def tariff_key(norm: dict[str, Any]) -> tuple[Any, ...]:
    """What a write is compared by: the rates (same_rates) and when each
    applies (same_tariff)."""
    return as_tesla_stores(norm), _schedules(norm)


def same_tariff(a: dict[str, Any] | None, b: dict[str, Any] | None) -> bool:
    """Whether two normalised tariffs charge the same at every minute: the
    same rates (same_rates) in the same periods at the same times. How Tesla
    lays the times out (ranges split, joined or reordered, zero fields left
    out, seasons without dates) doesn't count; a period moved to other hours
    or days does."""
    if not a or not b:
        return False
    return tariff_key(a) == tariff_key(b)


def _more(items: list[str], what: str) -> list[str]:
    if len(items) <= MAX_WARNINGS:
        return items
    return [*items[:MAX_WARNINGS], f"... and {len(items) - MAX_WARNINGS} more {what}"]


def _hhmm(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"


def _runs(values: list[Any], bad: Callable[[Any], bool]) -> list[tuple[int, int, Any]]:
    """(start, end, value) for each run of equal consecutive values where bad(value)."""
    runs, i = [], 0
    while i < len(values):
        j = i
        while j < len(values) and values[j] == values[i]:
            j += 1
        if bad(values[i]):
            runs.append((i, j, values[i]))
        i = j
    return runs


def _day_warnings(name: str, season: dict[str, Any]) -> list[str]:
    """Hours of a day in no period, or in more than one."""
    periods = {p: ranges for p, ranges in season["periods"].items() if ranges}
    if not periods:
        return []
    gaps, overlaps = [], []
    for day in range(7):
        owners: list[tuple[str, ...]] = [()] * 1440
        for p, ranges in periods.items():
            for rng in ranges:
                if day in _days(rng):
                    covered = _minutes(rng)
                    owners = [o + (p,) if covered[m] and p not in o else o for m, o in enumerate(owners)]
        for start, end, who in _runs(owners, lambda o: len(o) != 1):
            when = f"{name}: {DAYS[day]} {_hhmm(start)}-{_hhmm(end)}"
            if who:
                overlaps.append(f"{when} is in more than one period ({', '.join(who)})")
            else:
                gaps.append(f"{when} is in no period")
    return _more(gaps, "gaps") + _more(overlaps, "overlaps")


def _year_warnings(seasons: dict[str, dict[str, Any]]) -> list[str]:
    """Days of the year in no season, or in more than one."""
    out = [f"season {n} has no months, so Tesla treats it as inactive"
           for n, s in seasons.items() if not s["from_month"] or not s["to_month"]]
    active = {n: s for n, s in seasons.items() if s["from_month"] and s["to_month"]}
    if not active:
        return out
    days = [datetime(2024, 1, 1) + timedelta(days=i) for i in range(366)]  # a leap year
    owners = [tuple(n for n, s in active.items() if _in_season(s, d)) for d in days]
    for start, end, who in _runs(owners, lambda o: len(o) != 1):
        first, last = days[start], days[end - 1]
        when = f"{first.day} {MONTHS[first.month - 1]}-{last.day} {MONTHS[last.month - 1]}"
        out.append(f"{when} is in more than one season ({', '.join(who)})" if who else f"{when} is in no season")
    return out


def _price_warnings(norm: dict[str, Any]) -> list[str]:
    """Prices without periods and periods without a buy price."""
    out = []
    for side in ("buy", "sell"):
        for s, rates in norm[side].items():
            if s == "ALL":
                continue
            if s not in norm["seasons"]:
                out.append(f"{side} prices for season {s}, which isn't in seasons")
                continue
            periods = norm["seasons"][s]["periods"]
            out += [f"{s}.{p} has a {side} price but no time periods"
                    for p in rates if p != "ALL" and not periods.get(p)]
    for s, season in norm["seasons"].items():
        rates = norm["buy"].get(s, {})
        out += [f"{s}.{p} has time periods but no buy price (Tesla uses 0)"
                for p, ranges in season["periods"].items() if ranges and p not in rates and "ALL" not in rates]
    return out


def _rate_warnings(norm: dict[str, Any]) -> list[str]:
    """What Tesla changes on its own: negative rates, sell above buy."""
    out = [f"{side} rate {s}.{p} is negative ({r}); Tesla stores 0"
           for side in ("buy", "sell") for s, rates in norm[side].items() for p, r in rates.items() if r < 0]
    for s, rates in norm["sell"].items():
        for p, r in rates.items():
            buy = _resolve(norm["buy"], s, p)
            if buy is not None and max(r, 0.0) > max(buy, 0.0):
                out.append(f"sell rate {s}.{p} ({r}) is above the buy rate ({buy}); "
                           "Tesla raises the buy rate to match")
    return out


def _demand_warnings(content: dict[str, Any]) -> list[str]:
    """demand_charges copied over from get_tariff (rates without "rates")."""
    out = []
    for name, side in (("demand_charges", content), ("sell_tariff.demand_charges", content.get("sell_tariff"))):
        demand = side.get("demand_charges") if isinstance(side, dict) else None
        if isinstance(demand, dict) and any(isinstance(v, dict) and v and not isinstance(v.get("rates"), dict)
                                            for v in demand.values()):
            out.append(f"{name} is in the format get_tariff returns; a write doesn't need it, so leave it out")
    return out


def check_write(tou_settings: dict[str, Any]) -> list[str]:
    """Warnings for a payload validate_write accepted: what Tesla would change
    or leave unpriced. They don't stop a write; a dry run lists them."""
    content = tou_settings["tariff_content_v2"]
    norm = normalize(content)
    if norm is None:  # pragma: no cover - validate_write requires content
        return []
    out = _rate_warnings(norm) + _price_warnings(norm) + _year_warnings(norm["seasons"])
    for name, season in norm["seasons"].items():
        out += _day_warnings(name, season)
    if not isinstance(content.get("sell_tariff"), dict):
        out.append("no sell_tariff, so no feed-in rates are sent")
    return out + _demand_warnings(content)


# -- schedule (for the tariff calendars) ---------------------------------

# The longest stretch schedule() lays out in one call.
MAX_SCHEDULE_DAYS = 100


def _period_rate(table: dict[str, dict[str, float]], season: str | None, period: str | None) -> float | None:
    """The rate current() gives for a season and period."""
    for s_key in (season, "ALL"):
        rates = table.get(s_key) or {}
        for p_key in (period, "ALL"):
            if p_key in rates:
                return rates[p_key]
    return 0.0 if period is not None and table else None


def _day_owners(norm: dict[str, Any], side: str, day: date) -> tuple[str | None, list[str | None]]:
    """The season of `day` and the period of each of its minutes on one side,
    the same way current() picks them."""
    seasons, table = _side(norm, side)
    season = _season_at(seasons, table, datetime(day.year, day.month, day.day))
    owners: list[str | None] = [None] * 1440
    if season in seasons:
        for period, ranges in seasons[season]["periods"].items():
            for rng in ranges:
                if day.weekday() not in _days(rng):
                    continue
                for minute, covered in enumerate(_minutes(rng)):
                    if covered and owners[minute] is None:
                        owners[minute] = period
    return season, owners


def _day_segments(norm: dict[str, Any], day: date) -> list[tuple[int, int, str | None, str | None,
                                                               str | None, str | None]]:
    """(from minute, to minute, season, period, sell season, sell period) for
    each stretch of `day` in which neither side changes period."""
    season, owners = _day_owners(norm, "buy", day)
    sell_season, sell_owners = _day_owners(norm, "sell", day)
    segments, start = [], 0
    for minute in range(1, 1441):
        if minute == 1440 or (owners[minute], sell_owners[minute]) != (owners[start], sell_owners[start]):
            segments.append((start, minute, season, owners[start], sell_season, sell_owners[start]))
            start = minute
    return segments


def schedule(norm: dict[str, Any] | None, start: datetime, end: datetime) -> list[dict[str, Any]]:
    """The tariff between `start` and `end` (local time, with their time
    zone): [{"start", "end", "season", "period", "buy_rate", "sell_season",
    "sell_period", "sell_rate"}],
    oldest first. Stretches that follow each other with the same period and
    rates are one entry, also over midnight. At most MAX_SCHEDULE_DAYS."""
    if not norm or end <= start:
        return []
    tz = start.tzinfo
    out: list[dict[str, Any]] = []
    day = start.date()
    last = min(end.date(), day + timedelta(days=MAX_SCHEDULE_DAYS))
    while day <= last:
        midnight = datetime(day.year, day.month, day.day, tzinfo=tz)
        for first, after, season, period, sell_season, sell_period in _day_segments(norm, day):
            item = {
                "start": midnight + timedelta(minutes=first),
                "end": midnight + timedelta(minutes=after),
                "season": season,
                "period": period,
                "buy_rate": _period_rate(norm["buy"], season, period),
                "sell_season": sell_season,
                "sell_period": sell_period,
                "sell_rate": _period_rate(norm["sell"], sell_season, sell_period),
            }
            previous = out[-1] if out else None
            if previous and previous["end"] == item["start"] and all(
                    previous[key] == item[key] for key in ("season", "period", "buy_rate", "sell_season",
                                                           "sell_period", "sell_rate")):
                previous["end"] = item["end"]
            else:
                out.append(item)
        day += timedelta(days=1)
    clipped = []
    for item in out:
        if item["end"] <= start or item["start"] >= end:
            continue
        clipped.append({**item, "start": max(item["start"], start), "end": min(item["end"], end)})
    return clipped

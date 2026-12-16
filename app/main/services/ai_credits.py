"""View-model builders for the AI-credits dashboard.

Turns a `ReportsSource` into plain, JSON-serialisable structures the templates
and Chart.js consume. No Flask and no Streamlit here — just data shaping — so it
stays unit-testable and backend-agnostic.

Ported from copilot-daily/ai_credits_app.py (the `load_days` / `load_per_user` /
`load_weekly_rollup` loaders + the per-tab layout maths), minus Streamlit and
minus `@st.cache_data`.
"""

from __future__ import annotations

import calendar
import random
from collections import defaultdict
from datetime import date, timedelta

from app.main.services import telemetry as tel
from app.main.services import weekly_per_user as wpu
from app.main.services.reports_source import ReportsSource

# How many of the biggest spenders the local-dev example user is drawn from.
EXAMPLE_POOL_SIZE = 10


def example_login(source: ReportsSource) -> str:
    """A random login from the top spenders — a stand-in user for local dev.

    No real login is hard-coded; one is picked at runtime from the biggest
    `EXAMPLE_POOL_SIZE` spenders so the My usage page renders with real data.
    Returns "" when there is no data.
    """
    totals: dict[str, float] = defaultdict(float)
    for r in source.user_rows():
        totals[r["user_login"]] += r["credits"]
    if not totals:
        return ""
    top = sorted(totals, key=totals.get, reverse=True)[:EXAMPLE_POOL_SIZE]
    return random.choice(top)


# Per-seat allowance maths. Credits bill at $0.01 each ($1 == 100 credits). The
# included allowance is monthly; spread across an average ISO week (month / 4.33)
# to get the weekly denominator for the "% used / remaining" view.
CREDITS_PER_USD = 100.0
WEEKS_PER_MONTH = 4.33
# Selectable monthly per-seat AI-credit budgets (USD) for the My Usage page and
# the admin weekly per-user table: how much we choose to allocate a seat out of
# the pool. The $70 tier ceased to exist in September 2026.
PLAN_TIERS_USD_PER_MONTH = {"$200 / month": 200.0, "$39 / month": 39.0}
DEFAULT_PLAN = "$200 / month"
# The pooled page sizes the pool from what GitHub actually bills per seat, which
# is $39 and does not vary — so it offers that one value only.
POOL_PLAN_TIERS_USD_PER_MONTH = {"$39 / month": 39.0}
POOL_DEFAULT_PLAN = "$39 / month"
# Seats seen in production in November 2026. Used only when the telemetry has no
# complete month to count seats from (see _seats_seen).
DEFAULT_SEATS = 786
MAX_SEATS = 2000
# The dataset has no scope column; the enterprise it covers is fixed.
ENTERPRISE = "ministryofjustice"


def _user_records(source: ReportsSource) -> list[dict]:
    """user_rows reshaped to the {day, user, credits} the week/pool maths expect."""
    return [{"day": r["day"], "user": r["user_login"], "credits": r["credits"]}
            for r in source.user_rows()]


def _seats_seen(source: ReportsSource, today: date | None = None) -> dict | None:
    """The highest monthly count of people in the telemetry, and its month.

    The current calendar month is left out because it is not finished. None when
    no earlier month has telemetry. The latest month wins a tie."""
    this_month = f"{today or date.today():%Y-%m}"
    by_month = {month: count for month, count
                in source.org_telemetry_seats_by_month().items()
                if month < this_month}
    if not by_month:
        return None
    month = max(by_month, key=lambda m: (by_month[m], m))
    return {"count": by_month[month], "month_label": wpu.format_month_label(month)}


def resolve_seats(raw, default: int = DEFAULT_SEATS) -> int:
    """Allowlist a seat-count query value to 1..MAX_SEATS, else `default`.

    Stricter than int(): only plain ASCII digit strings are accepted, so
    values like "1_000", " 12 " or non-ASCII digits fall back to the default.
    """
    if not isinstance(raw, str) or not raw.isascii() or not raw.isdigit():
        return default
    if len(raw) > len(str(MAX_SEATS)):
        return default
    seats = int(raw)
    return seats if 1 <= seats <= MAX_SEATS else default


def plan_labels(tiers: dict | None = None) -> list[str]:
    """Budget labels for a dropdown; the admin list unless `tiers` says otherwise."""
    return list(tiers if tiers is not None else PLAN_TIERS_USD_PER_MONTH)


def resolve_plan(plan: str | None, tiers: dict | None = None,
                 default: str | None = None) -> str:
    """Allowlist a ?plan= value against one budget list, else that list's default.

    Callers pass USER_PLAN_TIERS_USD_PER_MONTH / USER_DEFAULT_PLAN for the My
    Usage page, so an admin-only label arriving in the query string falls back
    rather than being honoured.
    """
    tiers = tiers if tiers is not None else PLAN_TIERS_USD_PER_MONTH
    default = default if default is not None else DEFAULT_PLAN
    return plan if plan in tiers else default


def weekly_allowance(plan: str, tiers: dict | None = None,
                     default: str | None = None) -> float:
    """Weekly per-seat credit allowance for a plan label."""
    tiers = tiers if tiers is not None else PLAN_TIERS_USD_PER_MONTH
    monthly_usd = tiers[resolve_plan(plan, tiers, default)]
    return monthly_usd * CREDITS_PER_USD / WEEKS_PER_MONTH


def plan_limits(plan: str, tiers: dict | None = None,
                default: str | None = None) -> dict:
    """Per-seat credit allowance at each timeframe, derived from the plan.

    Monthly is the headline budget ($1 = 100 credits); weekly spreads it over an
    average ISO week (month / 4.33); daily is the weekly figure / 7.
    """
    tiers = tiers if tiers is not None else PLAN_TIERS_USD_PER_MONTH
    plan = resolve_plan(plan, tiers, default)
    weekly = weekly_allowance(plan, tiers, default)
    monthly = tiers[plan] * CREDITS_PER_USD
    return {"daily": weekly / 7.0, "weekly": weekly, "monthly": monthly}


# --------------------------------------------------------------- heatmap helpers
HEATMAP_WEEKS = 9  # rolling window (~2 months) for the user usage heatmap

# Colour ramp for the heatmap: grey (no usage) -> greens (within budget) ->
# graduated reds (over budget), so a day at 108% reads lighter than one at 600%.
HEATMAP_LEVELS = [
    {"level": 0, "colour": "#ebedee", "label": "None"},
    {"level": 1, "colour": "#cce2d8", "label": "<25%"},
    {"level": 2, "colour": "#85bfa3", "label": "25–50%"},
    {"level": 3, "colour": "#00703c", "label": "50–100%"},
    {"level": 4, "colour": "#f4a18f", "label": "100–150%"},
    {"level": 5, "colour": "#d4351c", "label": "150–300%"},
    {"level": 6, "colour": "#8e1b0e", "label": "≥300%"},
]


_HEATMAP_THRESHOLDS = [(0.25, 1), (0.50, 2), (1.0, 3), (1.5, 4), (3.0, 5)]


def _heatmap_level(pct: float) -> int:
    if pct <= 0:
        return 0
    for threshold, level in _HEATMAP_THRESHOLDS:
        if pct < threshold:
            return level
    return 6


def _usage_calendar(urecs: list[dict], daily_allowance: float,  # pylint: disable=too-many-locals
                    weeks: int = HEATMAP_WEEKS) -> dict:
    """Rolling-window day grid for the user heatmap (columns=ISO weeks, rows=Mon→Sun).

    Anchored so the rightmost column is the latest record's ISO week. Days with no
    record render as level 0 (no usage). Mapping is by calendar date, not index.
    """
    if not urecs:
        return {"weeks": [], "month_labels": [], "max_credits": 0.0,
                "levels": HEATMAP_LEVELS}

    credits_by_day = {r["day"]: r["credits"] for r in urecs}
    latest = date.fromisoformat(urecs[-1]["day"])
    # Monday of the latest record's ISO week, then back (weeks-1) Mondays = grid start.
    last_monday = latest - timedelta(days=latest.weekday())
    start = last_monday - timedelta(weeks=weeks - 1)

    grid, month_labels = [], []
    seen_month = None
    for col in range(weeks):
        col_start = start + timedelta(weeks=col)
        column = []
        for row in range(7):
            d = col_start + timedelta(days=row)
            iso = d.isoformat()
            credits_val = credits_by_day.get(iso, 0.0)
            pct = (credits_val / daily_allowance) if daily_allowance else 0.0
            column.append({
                "day": iso,
                "credits": round(credits_val, 1),
                "pct": pct,
                "level": _heatmap_level(pct),
                "label": (f"{d:%-d %b %Y}: {credits_val:.1f} credits "
                          f"({pct * 100:.0f}% of daily allowance)"
                          if credits_val > 0 else f"{d:%-d %b %Y}: no usage"),
            })
        grid.append(column)
        if col_start.month != seen_month:
            month_labels.append({"col": col, "text": f"{col_start:%b}"})
            seen_month = col_start.month

    return {
        "weeks": grid,
        "month_labels": month_labels,
        "max_credits": max(credits_by_day.values()),
        "levels": HEATMAP_LEVELS,
    }


# ----------------------------------------------------------------- daily helpers
def _agg_by(rows: list[dict], field: str, total: float) -> list[dict]:
    """Sum credits by `field` over model rows, spenders only, descending."""
    agg: dict[str, float] = defaultdict(float)
    for r in rows:
        agg[r[field]] += r["credits"]
    out = [{field: k, "credits": v, "share": (v / total) if total else 0.0}
           for k, v in agg.items() if v > 0]
    out.sort(key=lambda r: r["credits"], reverse=True)
    return out


def _org_rollup(day_total: dict[str, float], day: str) -> dict:
    """Org Last-day / WTD / MTD credits, anchored to (and counting up to) `day`."""
    label = wpu.iso_week_label(day)[0]
    wtd = sum(c for d, c in day_total.items()
              if wpu.iso_week_label(d)[0] == label and d <= day)
    month = day[:7]
    mtd = sum(c for d, c in day_total.items() if d[:7] == month and d <= day)
    return {"last_day": day_total[day], "wtd": wtd, "mtd": mtd,
            "week_label": label, "month": month}


def daily_view(source: ReportsSource, day: str | None = None) -> dict:  # pylint: disable=too-many-locals
    """Everything the Daily admin page needs for one day, plus the MTD trend.

    Org-level credits only (the data has no gross/net/coverage). Adds a model-family
    split, an auto-routed-vs-chosen split, and the org Last-day/WTD/MTD rollup.
    """
    mrows = source.model_rows()
    if not mrows:
        return {"has_data": False, "days": []}

    day_total: dict[str, float] = defaultdict(float)
    for r in mrows:
        day_total[r["day"]] += r["credits"]
    days = sorted(day_total)
    day = day if day in day_total else days[-1]

    day_rows = [r for r in mrows if r["day"] == day]
    total = sum(r["credits"] for r in day_rows)
    by_model = _agg_by(day_rows, "model", total)
    by_family = _agg_by(day_rows, "model_family", total)
    routed = sum(r["credits"] for r in day_rows if r["routed"])
    chosen = total - routed

    # Month-to-date trend: every captured day in the selected day's calendar
    # month (full month shape, not truncated at the selection). `highlight` marks
    # the selected day's position so the chart can flag it. Needs 2+ in-month days.
    month = day[:7]
    month_days = [d for d in days if d[:7] == month]
    trend = None
    if len(month_days) >= 2:
        running, totals, cumulative = 0.0, [], []
        for d in month_days:
            running += day_total[d]
            totals.append(round(day_total[d], 2))
            cumulative.append(round(running, 2))
        trend = {"labels": month_days, "totals": totals, "cumulative": cumulative,
                 "highlight": month_days.index(day)}

    per_user = _per_user_day(source, day, total)

    return {
        "has_data": True,
        "days": days,
        "day": day,
        "scope": ENTERPRISE,
        "metrics": {"credits": total, "usd": total / CREDITS_PER_USD,
                    "spenders": per_user["with_spend"], "models": len(by_model)},
        "by_model": by_model,
        "model_chart": {
            "labels": [r["model"] for r in by_model],
            "credits": [round(r["credits"], 2) for r in by_model],
        },
        "family_chart": {
            "labels": [r["model_family"] for r in by_family],
            "credits": [round(r["credits"], 2) for r in by_family],
        },
        "routed_chart": {
            "labels": ["Auto-routed", "Explicitly chosen"],
            "credits": [round(routed, 2), round(chosen, 2)],
        },
        "trend": trend,
        "rollup": _org_rollup(day_total, day),
        "per_user": per_user,
    }


def _per_user_day(source: ReportsSource, day: str, day_total: float) -> dict:
    """Per-user spend for a day: spenders sorted desc + concentration of the top few."""
    rows = [r for r in source.user_rows() if r["day"] == day and r["credits"] > 0]
    spenders = [{"user": r["user_login"], "credits": r["credits"],
                 "share": (r["credits"] / day_total) if day_total else 0.0}
                for r in rows]
    spenders.sort(key=lambda r: r["credits"], reverse=True)
    top_n = min(3, len(spenders))
    return {
        "rows": spenders,
        "with_spend": len(spenders),
        "top_n": top_n,
        "concentration": sum(r["share"] for r in spenders[:top_n]),
    }


# ---------------------------------------------------------------- weekly helpers
def _resolve_label(selected: str | None, labels: list[str]) -> str:
    """Pick a period label from `labels`, matching case-insensitively.

    The govuk select macro lowercases every option `value`, so the browser
    submits e.g. 'week=2026-w23' for the option labelled '2026-W23'. Match
    ignoring case so the selection resolves to the real label; fall back to the
    most recent label when there's no match (or nothing selected).
    """
    if selected:
        for label in labels:
            if label.lower() == selected.lower():
                return label
    return labels[-1]


def _weekly_rows(source: ReportsSource) -> list[dict]:
    return wpu.rollup_weekly(_user_records(source))


def _week_labels(rows: list[dict]) -> list[str]:
    # rows already sorted by week_label asc; keep first-seen order, de-duplicated.
    return list(dict.fromkeys(r["week_label"] for r in rows))


def _week_ranges(rows: list[dict]) -> dict[str, str]:
    """Map each ISO week label to its compact 'from–to' date range."""
    return {
        r["week_label"]: wpu.format_week_range(int(r["iso_year"]), int(r["iso_week"]))
        for r in rows
    }


def _monthly_rows(source: ReportsSource) -> list[dict]:
    return wpu.rollup_monthly(_user_records(source))


def _month_labels(rows: list[dict]) -> list[str]:
    # rows already sorted by month_label asc; keep first-seen order, de-duped.
    return list(dict.fromkeys(r["month_label"] for r in rows))


def _month_ranges(rows: list[dict]) -> dict[str, str]:
    """Map each 'YYYY-MM' label to its 'Jun 2026' display form."""
    return {r["month_label"]: wpu.format_month_label(r["month_label"])
            for r in rows}


# ----------------------------------------------------------------- pooled helpers
TIER_COLOURS = {
    "Power": "#d4351c",
    "Heavy": "#f47738",
    "Typical": "#1d70b8",
    "Light": "#00703c",
    "Overage (billed extra)": "#85230c",
    "Unused pool": "#b1b4b6",
}


def _record_period_key(day: str, period: str) -> str:
    """ISO-week label or calendar-month label for a day, per the period type."""
    if period == "weekly":
        return wpu.iso_week_label(day)[0]
    return wpu.month_label(day)


def _period_text(key: str, period: str, note: str = "") -> str:
    """Selector/headline text: '2026-W23 (1–7 Jun)' or 'Jun 2026'.

    An optional `note` ('week to date') is folded into the parenthetical:
    '2026-W23 (1–7 Jun, week to date)' or 'Jun 2026 (month to date)'.
    """
    if period == "weekly":
        iso_year, iso_week = key.split("-W")
        inner = wpu.format_week_range(int(iso_year), int(iso_week))
        if note:
            inner = f"{inner}, {note}"
        return f"{key} ({inner})"
    label = wpu.format_month_label(key)
    return f"{label} ({note})" if note else label


def _prior_overlay(prior_recs: list[dict], days_in_month: int) -> dict | None:
    """Prior calendar month's cumulative curve, aligned to this month's width.

    Running-summed by day-of-month and padded to `days_in_month` (None past the
    prior month's own last day) so it overlays the current month by day index.
    Returns None when there is no prior-month data.
    """
    if not prior_recs:
        return None
    prior_month = prior_recs[0]["day"][:7]
    py, pm = (int(p) for p in prior_month.split("-"))
    p_days = calendar.monthrange(py, pm)[1]
    p_by_day: dict[str, float] = defaultdict(float)
    for r in prior_recs:
        p_by_day[r["day"]] += r["credits"]
    p_cum, p_running = [], 0.0
    for d in range(1, days_in_month + 1):
        if d <= p_days:
            p_running += p_by_day.get(f"{prior_month}-{d:02d}", 0.0)
            p_cum.append(round(p_running, 1))
        else:
            p_cum.append(None)
    return {"month": prior_month,
            "month_label": wpu.format_month_label(prior_month),
            "cumulative": p_cum}


def _pool_cumulative(month_recs: list[dict], prior_recs: list[dict],  # pylint: disable=too-many-locals
                     selected_month: str, latest_day: str, pool: float) -> dict:
    """Full-month-width (day-of-month indexed) cumulative view-model for the pool.

    `current` carries the running total forward across days with no usage; it is
    truncated to the newest captured day while `selected_month` is still in
    progress, and spans the whole month once complete, so its last non-null value
    equals the pool `gross`. `projection` (via `_month_pace`, with `pool` as the
    limit) is None until PACE_MIN_DAYS in and on completed months; `prior` is the
    previous month's overlay or None.
    """
    year, mon = (int(p) for p in selected_month.split("-"))
    days_in_month = calendar.monthrange(year, mon)[1]
    cutoff = int(latest_day[8:10]) if latest_day[:7] == selected_month else days_in_month

    by_day: dict[str, float] = defaultdict(float)
    for r in month_recs:
        by_day[r["day"]] += r["credits"]
    labels, tooltip_labels, current, running = [], [], [], 0.0
    for d in range(1, days_in_month + 1):
        day = f"{selected_month}-{d:02d}"
        running += by_day.get(day, 0.0)
        labels.append(str(d))
        tooltip_labels.append(_full_day_label(day))
        current.append(round(running, 1) if d <= cutoff else None)

    pace = _month_pace(month_recs, selected_month, latest_day, pool)
    projection = None
    if pace is not None:
        de, rate = pace["days_elapsed"], pace["mtd"] / pace["days_elapsed"]
        projection = [round(rate * d, 1) if d >= de else None
                      for d in range(1, days_in_month + 1)]

    return {
        "month": selected_month,
        "month_label": wpu.format_month_label(selected_month),
        "labels": labels,
        "tooltip_labels": tooltip_labels,
        "current": current,
        "pool": pool,
        "pace": pace,
        "projection": projection,
        "prior": _prior_overlay(prior_recs, days_in_month),
    }


def _trend_day_label(day: str, period: str) -> str:
    """Compact x-axis label: day-of-month when monthly, 'Mon 01' when weekly."""
    if period == "monthly":
        return str(int(day[8:10]))
    return date.fromisoformat(day).strftime("%a %d")


def _full_day_label(day: str) -> str:
    """Unambiguous tooltip date: 'Mon 01 Jun 2026'.

    The x-axis labels are deliberately terse so a month's worth fits across
    the chart; the tooltip has room for the whole date, so it carries one.
    """
    return date.fromisoformat(day).strftime("%a %d %b %Y")


def _period_days(key: str, period: str) -> list[str]:
    """All calendar day strings ('YYYY-MM-DD') spanning one week/month key.

    `key` is '2026-06' for a month or '2026-W23' for an ISO week (the same
    formats `_record_period_key` produces), matching the full-width padding
    `_pool_cumulative`/`_prior_overlay` already use for the cumulative chart.
    """
    if period == "monthly":
        year, mon = (int(p) for p in key.split("-"))
        days_in_month = calendar.monthrange(year, mon)[1]
        return [f"{key}-{d:02d}" for d in range(1, days_in_month + 1)]
    iso_year, iso_week = (int(p) for p in key.split("-W"))
    monday, _ = wpu.week_span(iso_year, iso_week)
    return [str(monday + timedelta(days=i)) for i in range(7)]


def _routed_trend(model_rows: list[dict], period: str, key: str,  # pylint: disable=too-many-locals
                  latest_day: str | None) -> dict | None:
    """Per-day Auto-routed vs explicitly-chosen credits for one pooled period.

    Filters `model_rows` to the selected week/month `key` (via the same
    `_record_period_key` the pool uses), then buckets each day's credits by
    the `routed` flag. The x-axis always spans the full period (every day of
    the month, or all 7 days of the week) via `_period_days`; days after the
    latest captured day are `None` in both series while the period is still
    in progress, so the lines stop where the data does instead of running
    through the rest of the period. The `heading` always names the period the
    way the cumulative chart does ('Jun 2026'), with a 'month/week to date'
    note added while it is still in progress. Returns None when no rows match
    `key`.
    """
    rows = [r for r in model_rows
            if _record_period_key(r["day"], period) == key]
    if not rows:
        return None
    routed_by_day: dict[str, float] = defaultdict(float)
    chosen_by_day: dict[str, float] = defaultdict(float)
    for r in rows:
        bucket = routed_by_day if r["routed"] else chosen_by_day
        bucket[r["day"]] += r["credits"]
    days = _period_days(key, period)

    in_progress = (latest_day is not None
                   and _record_period_key(latest_day, period) == key)
    cutoff = days.index(latest_day) if in_progress else len(days) - 1
    note = ("month to date" if period == "monthly" else "week to date") \
        if in_progress else ""
    heading = _period_text(key, period, note)

    labels, tooltip_labels, routed, chosen = [], [], [], []
    for i, d in enumerate(days):
        labels.append(_trend_day_label(d, period))
        tooltip_labels.append(_full_day_label(d))
        if i <= cutoff:
            routed.append(round(routed_by_day.get(d, 0.0), 2))
            chosen.append(round(chosen_by_day.get(d, 0.0), 2))
        else:
            routed.append(None)
            chosen.append(None)

    return {
        "labels": labels,
        "tooltip_labels": tooltip_labels,
        "routed": routed,
        "chosen": chosen,
        "heading": heading,
    }


def pooled_view(source: ReportsSource, period: str | None, key: str | None,  # pylint: disable=too-many-locals
                plan: str | None, seats) -> dict:
    """Pooled-billing treemap data for one ISO week or calendar month.

    pool = seats * per-seat allowance for the period; covered usage is split by
    user spend-tier and scaled to min(gross, pool); the remainder is an
    'Unused pool' tile (within budget) or an 'Overage' tile (over budget). All
    figures are AI credits.
    """
    period = "weekly" if period == "weekly" else "monthly"
    tiers, tier_default = POOL_PLAN_TIERS_USD_PER_MONTH, POOL_DEFAULT_PLAN
    plan = resolve_plan(plan, tiers, tier_default)
    seats_seen = _seats_seen(source)
    seats = resolve_seats(seats, seats_seen["count"] if seats_seen else DEFAULT_SEATS)
    records = _user_records(source)
    mrows = source.model_rows()
    model_latest_day = max((r["day"] for r in mrows), default=None)
    keys = sorted({_record_period_key(r["day"], period) for r in records})

    base = {
        "period": period, "plans": plan_labels(tiers), "plan": plan,
        "seats": seats, "seats_seen": seats_seen, "periods": keys,
    }
    if not keys:
        return {**base, "has_data": False, "key": None}

    key = _resolve_label(key, keys)
    user_credits: dict[str, float] = {}
    for r in records:
        if _record_period_key(r["day"], period) == key:
            user_credits[r["user"]] = user_credits.get(r["user"], 0.0) + float(r["credits"])

    allowance = plan_limits(plan, tiers, tier_default)[period]
    pool = seats * allowance
    gross = sum(user_credits.values())
    overage = max(0.0, gross - pool)
    headroom = pool - gross
    total = max(pool, gross)
    covered_scale = (min(gross, pool) / gross) if gross else 0.0

    tiers = wpu.assign_tiers(user_credits)
    tier_gross = {t: 0.0 for t in wpu.TIER_ORDER}
    tier_users = {t: 0 for t in wpu.TIER_ORDER}
    for user, credits_val in user_credits.items():
        tier_gross[tiers[user]] += credits_val
        tier_users[tiers[user]] += 1

    tiles = [
        {"label": f"{t} users", "name": t,
         "amount": round(tier_gross[t] * covered_scale, 1),
         "users": tier_users[t], "colour": TIER_COLOURS[t]}
        for t in wpu.TIER_ORDER
    ]
    if overage > 0:
        tiles.append({"label": "Overage (billed extra)", "name": "Overage",
                      "amount": round(overage, 1), "users": None,
                      "colour": TIER_COLOURS["Overage (billed extra)"]})
    elif headroom > 0:
        tiles.append({"label": "Unused pool", "name": "Unused pool",
                      "amount": round(headroom, 1), "users": None,
                      "colour": TIER_COLOURS["Unused pool"]})

    cumulative = None
    if period == "monthly":
        month_recs = [r for r in records
                      if _record_period_key(r["day"], "monthly") == key]
        y, m = int(key[:4]), int(key[5:7])
        prior_month = f"{date(y, m, 1) - timedelta(days=1):%Y-%m}"
        prior_recs = [r for r in records
                      if _record_period_key(r["day"], "monthly") == prior_month]
        latest_day = max(r["day"] for r in records)
        cumulative = _pool_cumulative(month_recs, prior_recs, key, latest_day, pool)

    return {
        **base,
        "has_data": True,
        "key": key,
        "span": _period_text(key, period),
        "period_options": [{"value": k, "text": _period_text(k, period)} for k in keys],
        "allowance": allowance,
        "active_users": len(user_credits),
        "metrics": {"pool": pool, "gross": gross, "overage": overage,
                    "total": total, "headroom": headroom},
        "cumulative": cumulative,
        "routed_trend": _routed_trend(mrows, period, key, model_latest_day),
        "tiles": tiles,
        "treemap": {"type": "treemap",
                    "root": f"Total bill {total:,.0f} credits (${total / 100:,.0f})",
                    "total": total, "tiles": tiles},
    }


def weekly_view(source: ReportsSource, plan: str | None, week: str | None) -> dict:  # pylint: disable=too-many-locals
    """Org weekly per-user allowance table for one ISO week."""
    all_rows = _weekly_rows(source)
    plan = resolve_plan(plan)
    if not all_rows:
        return {"has_data": False, "plans": plan_labels(), "plan": plan, "weeks": []}

    weeks = _week_labels(all_rows)
    week = _resolve_label(week, weeks)
    allowance = weekly_allowance(plan)

    wk = [r for r in all_rows if r["week_label"] == week]
    iso_year, iso_week = int(wk[0]["iso_year"]), int(wk[0]["iso_week"])
    mon, sun = wpu.week_span(iso_year, iso_week)
    week_ranges = _week_ranges(all_rows)

    rows = []
    for r in wk:
        credits_val = float(r["credits"])
        rows.append({
            "user": r["user"], "credits": credits_val,
            "pct": (credits_val / allowance) if allowance else 0.0,
            "remaining": allowance - credits_val,
            "day_count": int(r["day_count"]),
        })
    rows.sort(key=lambda x: x["credits"], reverse=True)
    over = sum(1 for x in rows if x["pct"] >= 1.0)

    return {
        "has_data": True,
        "plans": plan_labels(), "plan": plan, "allowance": allowance,
        "weeks": weeks, "week": week,
        "week_ranges": week_ranges,
        "span": f"{mon:%a %d %b} – {sun:%a %d %b}",
        "active_users": len(rows),
        "rows": rows, "over": over,
    }


def monthly_view(source: ReportsSource, plan: str | None, month: str | None) -> dict:  # pylint: disable=too-many-locals
    """Org monthly per-user allowance table for one calendar month.

    Twin of weekly_view, bucketed by calendar month and measured against the
    full monthly budget (plan_limits(plan)["monthly"]), not the weekly figure.
    """
    all_rows = _monthly_rows(source)
    plan = resolve_plan(plan)
    if not all_rows:
        return {"has_data": False, "plans": plan_labels(), "plan": plan,
                "months": []}

    months = _month_labels(all_rows)
    month = _resolve_label(month, months)
    allowance = plan_limits(plan)["monthly"]
    month_ranges = _month_ranges(all_rows)

    mth = [r for r in all_rows if r["month_label"] == month]
    rows = []
    for r in mth:
        credits_val = float(r["credits"])
        rows.append({
            "user": r["user"], "credits": credits_val,
            "pct": (credits_val / allowance) if allowance else 0.0,
            "remaining": allowance - credits_val,
            "day_count": int(r["day_count"]),
        })
    rows.sort(key=lambda x: x["credits"], reverse=True)
    over = sum(1 for x in rows if x["pct"] >= 1.0)

    return {
        "has_data": True,
        "plans": plan_labels(), "plan": plan, "allowance": allowance,
        "months": months, "month": month,
        "month_ranges": month_ranges,
        "span": wpu.format_month_label(month),
        "active_users": len(rows),
        "rows": rows, "over": over,
    }


def user_view(  # pylint: disable=too-many-locals
    source: ReportsSource,
    login: str | None,
    plan: str | None,
    month: str | None = None,
) -> dict:
    """One user's personal usage, led by per-week usage vs the weekly limit.

    `month` selects which calendar month is in focus (defaults to the latest the
    user has data for); it drives the per-week cost-stats table, the per-week
    bar chart, the cumulative chart and the pace projection. The month list and
    the cumulative chart are scoped to calendar days; the per-week table shows
    every ISO week with usage in the month, keeping whole-week credits, so a
    straddling week appears under both months. All figures are in AI credits.

    `telemetry` follows the same selected month and holds what the person did
    rather than what it cost. It is None where the backend serves no telemetry.
    """
    plan = resolve_plan(plan)
    allowance = weekly_allowance(plan)
    limits = plan_limits(plan)
    base = {
        "plans": plan_labels(), "plan": plan, "allowance": allowance,
        "limits": limits, "login": (login or "").strip(),
    }
    if not base["login"]:
        return {**base, "searched": False}

    login_str = base["login"]
    records = _user_records(source)
    urecs = sorted(
        (r for r in records if r["user"] == login_str), key=lambda r: r["day"]
    )
    if not urecs:
        return {**base, "searched": True, "found": False, "month": None}

    # ---- weekly history (the headline): one row per ISO week the user appears in
    all_rows = wpu.rollup_weekly(records)
    weekly_rows = []
    for r in (row for row in all_rows if row["user"] == login_str):
        credits_val = float(r["credits"])
        iso_year, iso_week = int(r["iso_year"]), int(r["iso_week"])
        mon, sun = wpu.week_span(iso_year, iso_week)
        weekly_rows.append({
            "week_label": r["week_label"], "credits": credits_val,
            "pct": (credits_val / allowance) if allowance else 0.0,
            "remaining": allowance - credits_val, "day_count": int(r["day_count"]),
            "span": f"{mon:%d %b} – {sun:%d %b}",
            "range": wpu.format_week_range(iso_year, iso_week),
        })
    weekly_rows.sort(key=lambda x: x["week_label"])
    weeks = [w["week_label"] for w in weekly_rows]
    week_ranges = _week_ranges(all_rows)
    weekly_chart = {
        "labels": [f"{w} ({week_ranges[w]})" for w in weeks],
        "credits": [round(w["credits"], 1) for w in weekly_rows],
    }

    # ---- selected month drives the per-week cost stats (table + bar), the
    # cumulative chart and the pace projection; default to the latest calendar
    # month the user has data for.
    months = sorted({r["day"][:7] for r in urecs})
    selected_month = month if month in months else months[-1]
    month_day_recs = [r for r in urecs if r["day"][:7] == selected_month]

    # Every ISO week with usage in the month, at whole-week credits (the
    # allowance is weekly), so a straddling week shows under both its months.
    month_week_labels = {wpu.iso_week_label(r["day"])[0] for r in month_day_recs}
    month_weeks = [w for w in weekly_rows if w["week_label"] in month_week_labels]
    month_weekly_chart = {
        "labels": [f"{w['week_label']} ({w['range']})" for w in month_weeks],
        "credits": [round(w["credits"], 1) for w in month_weeks],
    }
    # Cumulative credits over the month's calendar days (resets at the 1st).
    cum_labels, cum_values, running = [], [], 0.0
    for r in month_day_recs:
        running += r["credits"]
        cum_labels.append(r["day"])
        cum_values.append(round(running, 1))
    month_cumulative = {
        "month": selected_month,
        "month_label": wpu.format_month_label(selected_month),
        "total_credits": running,
        "chart": {"labels": cum_labels, "cumulative": cum_values},
    }

    # ---- Last-day / Week-to-date / Month-to-date, anchored to the latest day.
    # The plan is weekly limits, so WTD-vs-weekly-allowance is the teaching number.
    summary = _user_summary(urecs, allowance, limits)

    return {
        **base,
        "searched": True, "found": True,
        "weeks": weeks, "weekly": weekly_rows, "weekly_chart": weekly_chart,
        "week_ranges": week_ranges,
        "months": months, "month": selected_month,
        "month_label": wpu.format_month_label(selected_month),
        "month_options": [{"value": m, "text": wpu.format_month_label(m)}
                          for m in months],
        "month_weeks": month_weeks, "month_weekly_chart": month_weekly_chart,
        "month_cumulative": month_cumulative,
        "month_pace": _month_pace(month_day_recs, selected_month,
                                  max(r["day"] for r in records),
                                  limits["monthly"]),
        "summary": summary,
        "calendar": _usage_calendar(urecs, limits["daily"]),
        # What the person did, as opposed to what it cost. None when the
        # backend serves no telemetry, which is how this stays off outside
        # the development deployment.
        "telemetry": tel.telemetry_view(source, login_str, selected_month),
    }


# Projections within ±2% of the monthly allowance read as "on track" rather
# than flapping between over/under on tiny day-to-day swings.
PACE_ON_TRACK_TOLERANCE = 0.02
# Fewer elapsed days than this is too noisy to project a whole month from.
PACE_MIN_DAYS = 5


def _month_pace(month_day_recs: list[dict], selected_month: str,
                latest_day: str, monthly_limit: float) -> dict | None:
    """Full-month projection of the user's MTD spend, at the current daily pace.

    Only meaningful while the month is still being captured: `latest_day` (the
    newest day across the whole org, so an idle user's pace doesn't stall) must
    fall inside `selected_month`, at least `PACE_MIN_DAYS` in and before its
    last day. Completed or barely-started months → None.
    """
    if latest_day[:7] != selected_month:
        return None
    year, mon = (int(p) for p in selected_month.split("-"))
    days_in_month = calendar.monthrange(year, mon)[1]
    days_elapsed = int(latest_day[8:10])
    if not PACE_MIN_DAYS <= days_elapsed < days_in_month:
        return None

    mtd = sum(r["credits"] for r in month_day_recs)
    projected = mtd / days_elapsed * days_in_month
    pct = (projected / monthly_limit) if monthly_limit else 0.0
    if pct > 1.0 + PACE_ON_TRACK_TOLERANCE:
        status = "over"
    elif pct < 1.0 - PACE_ON_TRACK_TOLERANCE:
        status = "under"
    else:
        status = "on-track"
    return {
        "projected": round(projected, 1),
        "pct": pct,
        "delta": round(projected - monthly_limit, 1),
        "days_elapsed": days_elapsed,
        "days_in_month": days_in_month,
        "mtd": round(mtd, 1),
        "status": status,
    }


def _user_summary(urecs: list[dict], allowance: float, limits: dict) -> dict:
    """Last-day / WTD / MTD figures for a user, anchored to their latest day.

    `urecs` is the user's per-day records sorted ascending by day. WTD/MTD are
    running totals of the latest ISO week / calendar month (the data only runs to
    the latest day, so "to date" falls straight out of summing those records).
    """
    as_of = urecs[-1]["day"]
    last_day = sum(r["credits"] for r in urecs if r["day"] == as_of)
    wtd_label = wpu.iso_week_label(as_of)[0]
    wtd_recs = [r for r in urecs if wpu.iso_week_label(r["day"])[0] == wtd_label]
    wtd = sum(r["credits"] for r in wtd_recs)
    month = as_of[:7]
    mtd = sum(r["credits"] for r in urecs if r["day"][:7] == month)
    return {
        "as_of": as_of,
        "last_day": {"credits": last_day, "allowance": limits["daily"],
                     "pct": (last_day / limits["daily"]) if limits["daily"] else 0.0},
        "wtd": {"credits": wtd, "allowance": allowance,
                "remaining": allowance - wtd, "week_label": wtd_label,
                "days": len({r["day"] for r in wtd_recs}),
                "pct": (wtd / allowance) if allowance else 0.0},
        "mtd": {"credits": mtd, "allowance": limits["monthly"], "month": month,
                "pct": (mtd / limits["monthly"]) if limits["monthly"] else 0.0},
    }

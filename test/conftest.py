"""Shared pytest fixtures for the test suite.

Provides a single in-memory `ReportsSource` stub and a user-row factory so
individual test modules don't each redefine them (avoids duplicate-code) and
don't shadow the `credits` builtin.

The stub serves the two-method contract: `model_rows()` (org per-model) and
`user_rows()` ({day, user_login, credits}). `user_rows` is the first positional
arg because most views (pooled/weekly/my-usage) only need per-user data.
"""

import os

import pytest

from app.main.services.reports_source import ReportsSource, reset_reports_source

# Disable Auth0 for the whole test session so auth-protected routes are
# reachable without a live tenant. `app_config` reads this when create_app
# first runs (after collection), so setting it here is early enough.
os.environ.setdefault("AUTH_DISABLED", "true")


@pytest.fixture(autouse=True)
def _reset_reports_source():
    """The source is memoised for the life of the process, and reads its env vars
    once at build time. Drop it around every test so a test's REPORTS_SOURCE /
    REPORTS_CACHE_TTL monkeypatching isn't defeated by an instance an earlier test
    left behind."""
    reset_reports_source()
    yield
    reset_reports_source()


class _FakeSource(ReportsSource):
    def __init__(self, user_rows=None, model_rows=None, seats_by_month=None):
        self._user_rows = list(user_rows or [])
        self._model_rows = list(model_rows or [])
        self._seats_by_month = dict(seats_by_month or {})

    def org_telemetry_seats_by_month(self):
        return self._seats_by_month

    def model_rows(self):
        return self._model_rows

    def user_rows(self):
        return self._user_rows


@pytest.fixture
def fake_source():
    """Return a factory: (user_rows, model_rows=..., seats_by_month=...)
    -> ReportsSource."""
    return _FakeSource


class _OrgTelemetrySource(ReportsSource):
    """Serves org telemetry rows from lists, filtered by day range the way the
    real backends filter them."""

    def __init__(self, user_rows=None, activity_rows=None, available=True):
        self._user_rows = list(user_rows or [])
        self._activity_rows = list(activity_rows or [])
        self._available = available

    def model_rows(self):
        return []

    def user_rows(self):
        return []

    def telemetry_available(self):
        return self._available

    def org_telemetry_months(self):
        return sorted({r["day"][:7] for r in self._user_rows})

    def org_telemetry_user_rows(self, start_day, end_day):
        return [r for r in self._user_rows if start_day <= r["day"] <= end_day]

    def org_telemetry_activity_rows(self, start_day, end_day):
        return [r for r in self._activity_rows
                if start_day <= r["day"] <= end_day]


@pytest.fixture
def org_source():
    """Return a factory: (user_rows, activity_rows, available=True) -> ReportsSource."""
    return _OrgTelemetrySource


def _build_record(day, user, amount):
    """One per-user daily row: {day, user_login, credits}."""
    return {"day": day, "user_login": user, "credits": amount}


@pytest.fixture
def make_record():
    """Return a factory building one per-user daily row."""
    return _build_record


@pytest.fixture
def model_records():
    """Two org per-model rows for 2026-06-01: an explicitly-chosen Opus and an
    Auto-routed Haiku. Shared so model-split tests don't redefine them."""
    return [
        {"day": "2026-06-01", "model": "Opus 4.6", "model_family": "Opus",
         "routed": False, "credits": 80.0},
        {"day": "2026-06-01", "model": "Auto: Haiku", "model_family": "Haiku",
         "routed": True, "credits": 20.0},
    ]


@pytest.fixture
def mrows(model_records):  # pylint: disable=redefined-outer-name
    """The shared 2026-06-01 model rows plus a 2026-06-02 Opus row, for the
    daily-view tests that need a second day."""
    return model_records + [
        {"day": "2026-06-02", "model": "Opus 4.6", "model_family": "Opus",
         "routed": False, "credits": 40.0},
    ]


@pytest.fixture
def week_records():
    """Four user rows inside ISO week 2026-W23 / month 2026-06."""
    return [
        _build_record("2026-06-01", "a", 2000.0),
        _build_record("2026-06-02", "b", 50.0),
        _build_record("2026-06-03", "c", 30.0),
        _build_record("2026-06-04", "d", 20.0),
    ]


@pytest.fixture
def month_records():
    """User rows spanning two calendar months: heavy 'a' in 2026-06, others
    small; one row in 2026-07 so a second month bucket exists."""
    return [
        _build_record("2026-06-01", "a", 25000.0),
        _build_record("2026-06-20", "a", 1000.0),
        _build_record("2026-06-02", "b", 50.0),
        _build_record("2026-06-03", "c", 30.0),
        _build_record("2026-07-01", "d", 20.0),
    ]

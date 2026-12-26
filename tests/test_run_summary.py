"""Run-tab session haul and perk-8 tracker."""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

from gui.run_summary import build_run_summary


def _at(hour: int, minute: int = 0) -> dt.datetime:
    return dt.datetime(2026, 8, 25, hour, minute, tzinfo=dt.timezone.utc)


def test_run_summary_sums_session_sphere_sp(monkeypatch):
    start = _at(1, 34)
    monkeypatch.setattr(
        "mudae.event_log.events",
        lambda kind: [] if kind != "sphere" else [
            {"amount": 30, "recorded_at": "2026-08-25T01:35:10+00:00"},
            {"amount": 246, "recorded_at": "2026-08-25T01:40:00+00:00"},
            {"amount": 1840, "recorded_at": "2026-08-25T02:10:00+00:00"},
            {"amount": 50, "recorded_at": "2026-08-25T01:00:00+00:00"},
        ],
    )
    summary = build_run_summary(SimpleNamespace(activity_log=[]), start)
    assert summary["session"]["spheres"] == 30 + 246 + 1840
    assert summary["session"]["sphere_value"] == summary["session"]["spheres"]


def test_run_summary_caps_perk8_used_at_daily_max(monkeypatch):
    monkeypatch.setattr("mudae.event_log.events", lambda _kind: [])
    state = SimpleNamespace(
        activity_log=[],
        kakera_clicks_today=67,
        perk8_click_max=40,
        perk8_priority_mode="done",
        perk9_clicks_today=0,
        perk9_click_max=20,
    )
    summary = build_run_summary(state, session_started_at=None)
    assert summary["today"]["perk8_used"] == 40
    assert summary["today"]["perk8_max"] == 40
    assert summary["power_save"] is None


def test_run_summary_does_not_paint_40_when_mode_done_but_count_is_lower(monkeypatch):
    monkeypatch.setattr("mudae.event_log.events", lambda _kind: [])
    state = SimpleNamespace(
        activity_log=[],
        kakera_clicks_today=8,
        perk8_click_max=40,
        perk8_priority_mode="done",
        perk9_clicks_today=0,
        perk9_click_max=20,
    )
    summary = build_run_summary(state, session_started_at=None)
    assert summary["today"]["perk8_used"] == 8


def test_run_summary_includes_power_save_when_enabled(monkeypatch):
    monkeypatch.setattr("mudae.event_log.events", lambda _kind: [])
    from macro.config import KakeraReactionRules
    from macro.state import AccountState

    state = AccountState(
        activity_log=[],
        power_percent=80.0,
        power_max_percent=130.0,
        dk_stock=1,
        perk8_priority_mode="done",
        perk8_click_max=40,
        kakera_clicks_today=40,
    )
    state.rollover_kakera_budget_if_needed()
    state.kakera_clicks_today = 40
    rules = KakeraReactionRules(
        enabled=True,
        perk_8_budget_mode=True,
        perk_8_power_save=True,
    )
    summary = build_run_summary(state, session_started_at=None, kakera_rules=rules)
    assert summary["power_save"]["enabled"] is True
    assert summary["power_save"]["normal_clicks"] is True


def _row(amount, stamp):
    return {"amount": amount, "recorded_at": stamp.isoformat(), "date_key": stamp.strftime("%Y-%m-%d")}


def test_totals_only_walk_back_to_the_session_then_add_new_rows(monkeypatch):
    from gui import run_summary

    monkeypatch.setattr(run_summary, "_totals", {})
    start = _at(12)
    rows = [_row(1, start - dt.timedelta(minutes=i)) for i in range(5000, 0, -1)]
    rows += [_row(10, start), _row(20, start + dt.timedelta(minutes=1))]
    monkeypatch.setattr("mudae.event_log.events", lambda _kind: rows)
    read = []
    real = run_summary._parse_iso
    monkeypatch.setattr(run_summary, "_parse_iso", lambda v: read.append(v) or real(v))

    assert run_summary._session_total("key", start) == 30
    assert len(read) < 300  # not all 5,002
    read.clear()
    rows += [_row(5, start + dt.timedelta(minutes=2)), _row(7, start - dt.timedelta(minutes=9)), {"amount": 9}]
    assert run_summary._session_total("key", start) == 35
    assert len(read) == 3
    rows[:] = [_row(4, start)]  # reloaded from disk
    assert run_summary._session_total("key", start) == 4
    assert run_summary._session_total("key", start + dt.timedelta(hours=1)) == 0  # new session
    assert run_summary._session_total("key", None) == 0


def test_day_total_counts_that_day_only(monkeypatch):
    from gui import run_summary

    monkeypatch.setattr(run_summary, "_totals", {})
    rows = [_row(3, _at(1) - dt.timedelta(days=1)), _row(4, _at(1)), _row(5, _at(2))]
    monkeypatch.setattr("mudae.event_log.events", lambda _kind: rows)
    assert run_summary._day_total("kakera", "2026-08-25") == 9
    assert run_summary._day_total("kakera", "2026-08-24") == 3


def test_session_claims_outlive_the_activity_log_cap(monkeypatch):
    from macro.activity_log import ActivityLog
    from macro.state import AccountState

    monkeypatch.setattr("mudae.event_log.events", lambda _kind: [])
    state = AccountState()
    log = ActivityLog(state)
    log.write("Claimed Reze (me)")
    for i in range(500):
        log.write(f"Roll {i}: $wa")
    summary = build_run_summary(state, _at(1))
    assert summary["session"]["claims"] == 1 and summary["last_claim"]["character"] == "Reze"
    log.clear()  # a new session
    assert build_run_summary(state, _at(1))["session"]["claims"] == 0

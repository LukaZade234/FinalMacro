"""Mudae › checks: stored $settings / $ov against what the preset needs."""

from __future__ import annotations

import json

import pytest

from macro.config import MacroConfig
from macro.preflight import feed_lines, preflight

GOOD_OV = {"setfooter": True, "wishdm": ["n", "n", "n"], "rollsleft": "below the image", "toggleletters": False, "spheredm": True}
GOOD_SETTINGS = {"togglekakerarolls": True}


def _config(**claim) -> MacroConfig:
    return MacroConfig.from_dict(
        {
            "character_claim": {"enabled": True, "claim_on_wish_ping": True, "only_final_hour": True, **claim},
            "kakera_reaction": {"enabled": True, "perk_8_budget_mode": True},
        }
    )


def _run(ov=None, settings=None, config=None, alt=False):
    report = preflight(
        settings=GOOD_SETTINGS if settings is None else settings,
        ov={**GOOD_OV, **(ov or {})},
        config=config or _config(),
        alt=alt,
    )
    return report, {c["key"]: c for c in report["checks"]}


def test_a_good_setup_says_nothing():
    report, _ = _run()
    assert report["counts"] == {"bad": 0, "warn": 0, "unread": 0, "ok": 6}
    assert feed_lines(report) == []


@pytest.mark.parametrize(
    "ov, settings, key, used",
    [
        ({"setfooter": False}, None, "setfooter", "kakera › perk-8 budget"),
        ({"wishdm": ["y", "y", "y"]}, None, "wishdm", "claims › wish ping"),
        ({}, {"togglekakerarolls": False}, "togglekakerarolls", "claims › final hour"),
    ],
)
def test_a_setting_a_rule_needs_is_bad_and_said_at_connect(ov, settings, key, used):
    report, checks = _run(ov, settings)
    assert checks[key]["status"] == "bad" and checks[key]["used_by"] == [used]
    ((line, severity),) = feed_lines(report)
    assert severity == "error" and f"(${key})" in line


def test_the_same_setting_only_warns_when_no_rule_uses_it():
    off = MacroConfig.from_dict({"character_claim": {"enabled": False}, "kakera_reaction": {"enabled": False}})
    report, _ = _run({"setfooter": False, "wishdm": ["y", "y", "y"]}, {"togglekakerarolls": False}, off)
    assert report["counts"]["bad"] == 0 and report["counts"]["warn"] == 3
    assert feed_lines(report) == []


def test_an_alt_is_never_bad_because_the_mains_rules_are_not_its_own():
    report, checks = _run({"setfooter": False, "wishdm": ["y", "y", "y"]}, {"togglekakerarolls": False}, alt=True)
    assert report["counts"]["bad"] == 0
    assert "mistake an owned character" in checks["setfooter"]["why"]


def test_one_hidden_wish_kind_is_enough():
    _, checks = _run({"wishdm": ["n", "y", "n"]})
    assert (checks["wishdm"]["status"], checks["wishdm"]["value"]) == ("bad", "on for some")
    assert _run({"wishdm": False})[1]["wishdm"]["status"] == "ok"


def test_an_unfamiliar_rolls_left_place_is_shown_as_mudae_wrote_it():
    _, checks = _run({"rollsleft": "in the footer"})
    assert (checks["rollsleft"]["status"], checks["rollsleft"]["value"]) == ("warn", "in the footer")


def test_unread_is_never_reported_as_fine_or_broken():
    report = preflight(settings=GOOD_SETTINGS, ov={}, config=_config())
    assert report["counts"] == {"bad": 0, "warn": 0, "unread": 5, "ok": 1}
    assert report["unread_sheets"] == ["$ov"]
    ((line, severity),) = feed_lines(report)
    assert severity == "info" and "5 settings" in line and "$ov" in line
    # Sheet read, one line missing from it: say that instead.
    _, checks = _run({"rollsleft": None})
    assert checks["rollsleft"]["status"] == "unread" and "wasn't in it" in checks["rollsleft"]["why"]


# --- bridge -----------------------------------------------------------------


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    monkeypatch.setattr("gui.settings.SETTINGS_PATH", tmp_path / "settings.json")
    from gui.accounts import AccountProfile
    from gui.bridge import AppBridge

    bridge = AppBridge()
    bridge._accounts.accounts = [
        AccountProfile(id="main", name="Main", token="", type="Main"),
        AccountProfile(id="alt", name="Alt", token="", type="Alt"),
    ]
    bridge._accounts.active_account_id = "main"
    server = bridge._profiles.add_server("Key Server")
    chan = bridge._profiles.add_channel(server, "mudae-w", "1111")
    bridge._run_account_id, bridge._run_channel_profile_id = "main", chan
    bridge.chan = chan

    def store(account, kind, fields):
        bridge._profiles.apply_parsed(1111, kind=kind, fields=fields, summary="", account_id=account)

    bridge.store = store
    bridge._presets.update_preset(bridge._presets.active_preset_id, _config())
    return bridge


def test_the_page_shows_one_account_and_counts_the_others(bridge):
    bridge.store("main", "settings", GOOD_SETTINGS)
    bridge.store("main", "ov", {**GOOD_OV, "setfooter": False})
    bridge.store("alt", "ov", {**GOOD_OV, "setfooter": False})
    page = json.loads(bridge.preflightJson(bridge.chan, "main"))
    assert page["counts"]["bad"] == 1 and page["account_name"] == "Main"
    (other,) = page["others"]
    assert other["id"] == "alt" and other["counts"]["warn"] == 1 and other["counts"]["bad"] == 0
    assert json.loads(bridge.runPreflightJson())["counts"]["bad"] == 1


def test_fixing_the_setting_clears_it(bridge):
    bridge.store("main", "settings", GOOD_SETTINGS)
    bridge.store("main", "ov", {**GOOD_OV, "setfooter": False})
    bridge.store("main", "ov", GOOD_OV)
    assert json.loads(bridge.runPreflightJson())["counts"]["ok"] == 6


def test_an_unknown_scope_is_empty_not_an_error(bridge):
    assert json.loads(bridge.preflightJson("", ""))["checks"] == []


def test_connecting_says_it_once_and_never_raises(bridge, monkeypatch):
    lines = []
    monkeypatch.setattr(bridge, "_append_activity_log", lambda text, severity=None: lines.append(text))
    bridge.store("main", "settings", GOOD_SETTINGS)
    bridge.store("main", "ov", {**GOOD_OV, "setfooter": False})
    bridge._log_preflight()
    assert len(lines) == 1 and "roll footer is off" in lines[0]
    monkeypatch.setattr(bridge, "_preflight_report", lambda *a: 1 / 0)
    bridge._log_preflight()
    assert "Settings check failed" in lines[-1]


def test_the_checks_fetch_sends_only_its_two_sheets(bridge):
    import asyncio
    from types import SimpleNamespace

    seen = []

    async def fake(_actions, kinds=(), **_kw):
        seen.append(kinds)
        return []

    bridge._fetch_sheet_set = fake
    asyncio.run(
        bridge._run_scope_command(
            SimpleNamespace(drain_queue=lambda: None),
            "checks",
            SimpleNamespace(account_id="main", label="Main"),
            bridge.chan,
        )
    )
    assert seen == [("settings", "ov")]


def test_hidden_claim_spheres_only_warn():
    report, checks = _run({"spheredm": False})
    assert (checks["spheredm"]["status"], checks["spheredm"]["value"]) == ("warn", "off")
    assert feed_lines(report) == []
    # An $ov stored before Mudae added the line: unread, not off.
    assert _run({"spheredm": None})[1]["spheredm"]["status"] == "unread"

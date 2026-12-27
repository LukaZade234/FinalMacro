"""The kakera payout formula, against real payouts from the logs."""

from __future__ import annotations

from dataclasses import replace

import pytest

from macro.kakera_value import (
    COLOURS,
    KakeraBonuses,
    RollContext,
    breakdown,
    compare_clicks,
    expected_value,
    key_factor,
    rates_now,
    sheet_is_stale,
    value_rows,
)

BONUS = {
    "kakera_button_bonus_pct": 525,
    "kakera_button_starwish_bonus_pct": 240,
    "kakera_earned_bonus_pct": {"premium_slash": 15, "server_premium": 100},
    "kakera_red_rainbow_bonus": 17750,
    "kakera_chaos_bonus": 1515,
    "random_kakera": {"min": 13, "max": 14},
}
SHOP = {"perks": {"7": {"chaos_double_pct": 20}, "8": {"kakera_boost_pct": 50, "starwish_share_pct": 100}}}
MAIN = KakeraBonuses.from_sheets(BONUS, SHOP, {"setkakerabonus": 100})


def test_a_real_purple_click():
    """2026-12-26 22:05, a 400+ key starwish during the Christmas event."""
    ctx = RollContext(keys=2000, starwish=True)
    assert expected_value("kakeraP", replace(MAIN, event=1.5), ctx) == pytest.approx(25_662, abs=3)
    seen = {n: rates_now([_click("kakeraP", n)], MAIN, now=0) for n in (25_662, 17_108, 25_000)}
    assert seen == {25_662: (1.5, 0.15), 17_108: (1.0, 0.15), 25_000: None}


def test_the_steps_multiply_out_to_the_total():
    ctx = RollContext(keys=400, starwish=True, perk8=True)
    base, steps = breakdown("kakeraR", MAIN, ctx)
    assert base == 1450.5
    assert [s.key for s in steps] == ["keys", "button", "starwish", "red_rainbow", "premium", "server"]
    want = (1450.5 * 3.5 * 6.75 * 3.4 + 17_750) * 1.15 * 2
    assert steps[-1].after == pytest.approx(want) == expected_value("kakeraR", MAIN, ctx)


def test_keys_only_help_purple_red_and_rainbow():
    assert [key_factor("kakeraW", n) for n in (49, 50, 199, 200, 399, 400)] == [1, 1.75, 1.75, 2.5, 2.5, 3.5]
    assert {c for c in COLOURS if key_factor(c, 400) > 1} == {"kakeraP", "kakeraR", "kakeraW"}


def test_shop_8_only_counts_on_perk_8_buttons():
    share = RollContext(perk8=True, starwish_share=True)
    assert expected_value("kakeraO", MAIN, RollContext(starwish_share=True)) == expected_value("kakeraO", MAIN)
    basic = RollContext(perk8=True, upgraded=False)
    assert expected_value("kakeraO", MAIN, basic) == expected_value("kakeraO", MAIN)
    # A full share on a perk-8 button is worth the same as a starwish.
    assert expected_value("kakeraO", MAIN, share) == expected_value(
        "kakeraO", MAIN, RollContext(perk8=True, starwish=True)
    )
    half = replace(MAIN, starwish_share=0.5)
    assert expected_value("kakeraO", half, share) == pytest.approx(750.5 * 6.75 * 2.2 * 2.3)


def test_chaos_doubling_is_an_average_and_only_on_perk_7():
    plain = expected_value("kakeraC", MAIN)
    assert plain == pytest.approx((911 + 1515) * 6.25 * 2.3)
    assert expected_value("kakeraC", MAIN, RollContext(perk7=True)) == pytest.approx(plain * 1.2)


def test_dark_is_the_average_of_the_others():
    others = [expected_value(c, MAIN) for c in COLOURS if c != "kakeraD"]
    assert expected_value("kakeraD", MAIN) == pytest.approx(sum(others) / 10)


def test_no_sheets_means_mudaes_plain_values():
    bare = KakeraBonuses.from_sheets(None)
    assert expected_value("kakeraP", bare) == 100
    assert expected_value("kakeraL", bare) == pytest.approx(174 * 3.5)
    assert breakdown("kakeraY", bare) == (450.5, [])
    assert expected_value("kakeraX", bare) is None
    # Older sheets store the earned bonus as a plain 0.
    assert KakeraBonuses.from_sheets({"kakera_earned_bonus_pct": 0}).premium == 0


# --- logged clicks, and the Advisor page -------------------------------------


def _click(colour, amount, t=0.0, **kw):
    return {"t": t, "colour": colour, "amount": amount, **kw}


def test_a_lone_rainbow_is_compared_with_its_own_situation():
    """14 December: 400+ keys, not a starwish. It read as a fifth of 'expected'."""
    out = compare_clicks([_click("kakeraW", 192_122)], MAIN)["kakeraW"]
    assert out["clicks"] == 1 and out["odd"] == 0
    assert out["pct"] == pytest.approx(98.9, abs=0.2)


def test_an_event_is_read_from_the_nearest_purple():
    orange = round(750.5 * 6.25 * 3.4 * 2.3 * 1.5)
    rows = [_click("kakeraO", orange, t=100), _click("kakeraP", 25_662, t=5_000)]
    assert compare_clicks(rows, MAIN)["kakeraO"]["pct"] == pytest.approx(100, abs=0.1)
    assert rates_now(rows, MAIN, now=6_000) == (1.5, 0.15)
    assert rates_now(rows, MAIN, now=5_000 + 90_000) is None


WISH_8 = {"keys": 7903, "starwish": True, "perk8": True, "starwish_share": False}
# 2026-12-27 09:45, during the event and hours after Player Premium ran out.
LAPSED = [
    _click("kakeraO", n, t=50_000 + 5 * i, situation=WISH_8)
    for i, n in enumerate((52_812, 52_326, 48_399, 52_953, 50_889, 53_703, 48_336))
]


def test_premium_running_out_is_seen_and_the_sheet_called_stale():
    before = [_click("kakeraP", 25_662, t=60 * i) for i in range(20)]
    rows = before + LAPSED
    renewed_sheet, new_sheet = MAIN, replace(MAIN, premium=0.0)
    assert rates_now(rows, MAIN, now=50_100) == (1.5, 0.0)
    assert sheet_is_stale(rows, MAIN, read_at=1_000)
    assert not sheet_is_stale(before, MAIN, read_at=0)
    assert not sheet_is_stale(rows, new_sheet, read_at=49_000)
    # Fetched again since: nothing newer to disagree with it.
    assert not sheet_is_stale(rows, renewed_sheet, read_at=60_000)
    for sheet in (renewed_sheet, new_sheet):
        out = compare_clicks(rows, sheet)
        assert out["kakeraP"]["pct"] == pytest.approx(100, abs=0.1)
        assert out["kakeraO"]["pct"] == pytest.approx(99, abs=2)
        assert out["kakeraP"]["odd"] == out["kakeraO"]["odd"] == 0


def test_two_odd_clicks_do_not_call_the_sheet_stale():
    assert not sheet_is_stale(LAPSED[:2], MAIN, read_at=0)


def test_a_click_is_judged_by_the_bonuses_saved_with_it():
    old = replace(MAIN, button=2.0)
    ctx = RollContext(keys=7903, starwish=True, perk8=True)
    paid = round(expected_value("kakeraO", old, ctx))
    row = _click("kakeraO", paid, situation=WISH_8)
    assert compare_clicks([row], MAIN)["kakeraO"]["odd"] == 1
    assert "event" not in old.logged()
    good = compare_clicks([{**row, "bonuses": old.logged()}], MAIN)["kakeraO"]
    assert good["odd"] == 0 and good["pct"] == pytest.approx(100, abs=0.1)


def test_a_recorded_situation_is_believed_and_a_wrong_payout_shows():
    known = {"keys": 0, "starwish": True, "perk8": False, "starwish_share": False}
    fair = expected_value("kakeraY", MAIN, RollContext(starwish=True))
    good = compare_clicks([_click("kakeraY", round(fair), situation=known)], MAIN)["kakeraY"]
    assert (round(good["pct"]), good["odd"]) == (100, 0)
    bad = compare_clicks([_click("kakeraY", round(fair / 2), situation=known)], MAIN)["kakeraY"]
    assert (round(bad["pct"]), bad["odd"]) == (50, 1)


def test_doubled_chaos_is_halved_and_dark_is_left_out():
    paid = round(expected_value("kakeraC", MAIN))
    out = compare_clicks([_click("kakeraC", paid * 2, doubled=True), _click("kakeraD", 5)], MAIN)
    assert out["kakeraC"]["pct"] == pytest.approx(100, abs=0.1) and "kakeraD" not in out


def test_rows_price_power_with_keys_and_perk_8():
    rows = {r["colour"]: r for r in value_rows(MAIN, RollContext(keys=10, perk8=True), base_cost=30)}
    assert list(rows) == list(COLOURS)
    assert rows["kakeraP"]["per_power"] is None
    assert rows["kakeraR"]["per_power"] == pytest.approx(rows["kakeraR"]["expected"] / 7.5)
    assert rows["kakeraC"]["applies"] == ["flat"] and rows["kakeraR"]["applies"] == ["flat", "keys"]
    assert rows["kakeraD"]["steps"] == []


def test_a_click_carries_its_roll_to_the_log():
    from mudae import click_situation as cs

    cs.reset()
    roll = {"keys": [{"type": "chaos", "level": 2004}, {"type": "chaos", "level": 2006}],
            "starwish": False, "perk_8": True, "starwish_share": True}
    cs.note_click("kakeraR", roll, now=0)
    cs.note_click("kakeraR", {}, now=1)
    cs.forget_click("kakeraR")  # the second one was refused
    assert cs.take_click("kakeraO", now=2) is None
    want = {"keys": 2006, "starwish": False, "perk8": True, "starwish_share": True}
    assert cs.take_click("kakeraR", now=2) == want
    assert cs.take_click("kakeraR", now=2) is None
    cs.note_click("kakeraR", roll, now=0)
    assert cs.take_click("kakeraR", now=100) is None

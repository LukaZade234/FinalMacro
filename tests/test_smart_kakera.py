"""Smart kakera: prices, the perk-8 table, the history it learns from, wiring."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from macro.config import KakeraReactionRules, MacroConfig
from macro.kakera_history import DAY, HOUR, ButtonKind, KakeraHistory, kind_of
from macro.kakera_reactor import KakeraReactor
from macro.kakera_value import KakeraBonuses
from macro.smart_kakera import REPLAN_SEC, Offer, SmartKakera, explain, perk8_table, power_price, value_of
from macro.state import AccountState
from mudae.clock import utc_date_key

BONUSES = KakeraBonuses(button=0.6, starwish=0.5, perk8=0.1, red_rainbow=300, chaos=300, light_pieces=6)
NOON = 1_766_836_800.0 - 1_766_836_800.0 % DAY + 12 * HOUR


def roll(*colours, keys=0, chaos=False, perk8=False, starwish=False):
    return {
        "character_name": "Lucy",
        "keys": [{"type": "chaos" if chaos else "key", "level": keys}] if keys or chaos else [],
        "starwish": starwish,
        "perk_8": perk8,
        "buttons": [
            {"emoji": c, "is_kakera": True, "custom_id": f"{c}-{i}", "kind": "kakera"}
            for i, c in enumerate(colours)
        ],
    }


def state(power=100.0, max_power=150.0, clicks=0, pool=None):
    out = AccountState()
    out.power_percent, out.power_max_percent = power, max_power
    out.kakera_clicks_today, out.kakera_clicks_day = clicks, utc_date_key()
    out.perk8_click_max, out.perk8_roll_pool = 40, pool
    out.dk_stock = 0
    return out


def smart(bonuses=BONUSES, now=NOON):
    clock = [now]
    out = SmartKakera(KakeraHistory(), lambda: "a:1", lambda: bonuses, clock=lambda: clock[0])
    out.now = clock
    return out


def play_days(s, st, *rolls, days=4, per_hour=20):
    """Fill the history with ``per_hour`` of each roll, every hour."""
    end = s.now[0]
    for hour in range(days * 24):
        for fields in rolls:
            for _ in range(per_hour):
                s.history.record("a:1", fields, now=end - days * DAY + hour * HOUR + 1)
    s.now[0] = end


RULES = KakeraReactionRules(enabled=True, smart=True)


def takes(verdicts):
    return [v.kind.colour for v in verdicts if v.take]


# --- prices ---------------------------------------------------------------------


def test_price_is_zero_when_everything_fits_and_rises_when_it_does_not():
    offers = [Offer(100, 10, 1), Offer(1000, 10, 1)]
    assert power_price(offers, supply=60, days=3) == 0
    assert power_price(offers, supply=40, days=3) == 10
    assert power_price(offers, supply=20, days=3) == 100


def test_perk8_table_saves_a_click_only_while_better_buttons_are_likely():
    offers = [Offer(0, 30, 9, value8=100), Offer(0, 30, 1, value8=1000)]
    table = perk8_table(offers, rows=100, clicks=2, price=0)
    worth_saving = [table[r][1] - table[r][0] for r in (0, 1, 100)]
    assert worth_saving[0] == 0
    assert worth_saving[1] == pytest.approx(190)
    assert worth_saving[2] > 900


def test_value_follows_the_roll():
    plain = value_of(ButtonKind("kakeraO"), BONUSES)
    assert value_of(ButtonKind("kakeraR", keys=200), BONUSES) > value_of(ButtonKind("kakeraR"), BONUSES)
    assert value_of(ButtonKind("kakeraO", starwish=True), BONUSES) == pytest.approx(plain * 1.5)
    chaos = value_of(ButtonKind("kakeraC"), BONUSES)
    assert value_of(ButtonKind("kakeraC", doubled=True), BONUSES) == pytest.approx(2 * chaos)


# --- decisions --------------------------------------------------------------------


def test_busy_account_keeps_power_for_the_good_colours():
    s, st = smart(), state()
    play_days(s, st, roll("kakera"), roll("kakeraY"), roll("kakeraR"))
    verdicts = s.judge(roll("kakera", "kakeraP", "kakeraR"), st, RULES)
    assert takes(verdicts) == ["kakeraR", "kakeraP"]
    assert "left blue" in explain(verdicts)


def test_quiet_account_clicks_everything_it_can_pay_for():
    s, st = smart(), state()
    for day in range(4):
        s.history.record("a:1", roll("kakera"), now=NOON - day * DAY - HOUR)
    assert takes(s.judge(roll("kakera", "kakeraT"), st, RULES)) == ["kakeraT", "kakera"]


def test_new_account_starts_from_usual_colour_rates():
    s, st = smart(KakeraBonuses()), state(max_power=100)
    st.rolls_per_hour_net = 40
    assert s.plan(st, RULES).price > 0
    assert takes(s.judge(roll("kakera", "kakeraW"), st, RULES)) == ["kakeraW", "kakera"]
    assert s.status(st, RULES)["learning"]
    low = state(power=40, max_power=100)  # no room for a blue any more
    low.rolls_per_hour_net = 40
    assert takes(s.judge(roll("kakera", "kakeraW"), low, RULES)) == ["kakeraW"]


def test_own_rolls_take_over_within_the_first_hour():
    s, st = smart(), state()
    st.rolls_per_hour_net = 130
    before = s.plan(st, RULES).price
    for i in range(100):
        colour = "kakeraO" if i % 10 else "kakeraR"
        s.history.record("a:1", roll(colour, keys=450, chaos=True, starwish=True), now=NOON + i)
    s.now[0] = NOON + REPLAN_SEC + 1
    assert not s.status(st, RULES)["learning"]
    assert s.plan(st, RULES).price > 2 * before


def test_plan_is_remade_once_the_account_is_known():
    s, st = smart(), state()
    before = s.plan(st, RULES)
    st.rolls_per_hour_net, st.power_max_percent = 132, 480
    assert s.plan(st, RULES) is not before


def test_perk8_clicks_wait_for_better_buttons_until_the_day_runs_out():
    s, st = smart(), state(power=150, clicks=39, pool=150)
    for hour in range(4 * 24):
        for i in range(10):
            fields = roll("kakeraO" if i else "kakeraW", perk8=True)
            s.history.record("a:1", fields, perk8_open=1.0, now=NOON - 4 * DAY + hour * HOUR + 1)
    # Enough ordinary oranges that power has a price.
    play_days(s, st, roll("kakeraO"), per_hour=5)
    orange = roll("kakeraO", perk8=True)
    held = s.judge(orange, st, RULES)[0]
    assert (held.take, held.why) == (False, "perk8")
    assert takes(s.judge(roll("kakeraW", keys=450, perk8=True), st, RULES)) == ["kakeraW"]
    s.now[0] = NOON + 12 * HOUR - 60  # a minute to the reset
    assert takes(s.judge(orange, st, RULES)) == ["kakeraO"]


def test_never_colours_are_left_alone():
    s, st = smart(), state()
    rules = KakeraReactionRules(enabled=True, smart=True, smart_never=["kakeraR"])
    verdict = s.judge(roll("kakeraR"), st, rules)[0]
    assert (verdict.take, verdict.why, verdict.for_power) == (False, "never", False)


def test_a_dk_in_hand_or_a_full_bar_settles_a_button_right_at_the_price():
    s = smart()
    st = state(power=150)
    rules = KakeraReactionRules(enabled=True, smart=True, auto_use_dk=True)
    st.dk_next_minutes, st.dk_cooldown_minutes = 600, 1200
    full = s._inputs(st, rules, NOON)
    assert s._ahead(full.power, full) and not s._ahead(60, full)
    st.dk_stock = 1
    assert s._ahead(0, s._inputs(st, rules, NOON))


def test_not_ready_without_bonus():
    s = smart(bonuses=None)
    assert not s.ready
    assert s.judge(roll("kakeraR"), state(), RULES) is None
    assert s.status(state(), RULES) == {"enabled": True, "ready": False}


def test_status_lists_every_paid_colour_best_first():
    s, st = smart(), state(pool=150)
    play_days(s, st, roll("kakeraO", keys=450, chaos=True, starwish=True), roll("kakeraW", perk8=True))
    status = s.status(st, RULES)
    assert status["typical"] == {"keys": 400, "starwish": True}
    values = [c["normal"]["value"] for c in status["colours"]]
    assert len(values) == 10 and values == sorted(values, reverse=True)
    assert status["need_perk8"] is not None


def test_status_never_skips_a_colour_that_reaches_the_least_it_takes():
    s, st = smart(), state()
    play_days(s, st, roll("kakera"), roll("kakeraY"), roll("kakeraR"))
    status = s.status(st, RULES)
    for colour in status["colours"]:
        assert colour["normal"]["take"] == (colour["normal"]["value"] >= status["need"])


# --- history ------------------------------------------------------------------------


def test_history_counts_kinds_and_survives_a_restart(tmp_path):
    path = tmp_path / "h.json"
    history = KakeraHistory(path)
    fields = roll("kakeraC", "kakera", keys=250, chaos=True, perk8=True)
    fields["buttons"][0]["style"] = "primary"
    history.record("a:1", fields, perk8_open=0.5, now=NOON)
    history.flush()
    window = KakeraHistory(path).window("a:1", NOON + 1, days=4)
    assert window.rolls == 1 and window.exposure == 0.5
    assert ButtonKind("kakeraC", 200, True, False, True, False, True) in window.buttons
    assert kind_of(fields["buttons"][1], fields).code() == "kakera|200|k8"


def test_history_skips_days_without_rolls_and_covers_whole_days(tmp_path):
    history = KakeraHistory()
    for day in (0, 1, 5, 6, 7, 8):
        for hour in range(24):
            if NOON - day * DAY - 12 * HOUR + hour * HOUR <= NOON:
                history.record("a:1", roll("kakera"), now=NOON - day * DAY - 12 * HOUR + hour * HOUR)
    window = history.window("a:1", NOON, days=4)
    assert window.days == 4
    assert window.rolls == pytest.approx(4 * 24, abs=2)


def test_history_keeps_hours_another_machine_wrote(tmp_path):
    path = tmp_path / "h.json"
    here, there = KakeraHistory(path), KakeraHistory(path)
    there.record("a:1", roll("kakera"), now=NOON)
    there.flush()
    here.record("a:1", roll("kakera"), now=NOON - 5 * HOUR)
    here.flush()
    assert KakeraHistory(path).window("a:1", NOON, days=4).rolls == 2


def test_a_broken_history_file_starts_empty(tmp_path):
    path = tmp_path / "h.json"
    path.write_text('{"a:1": {"5": {"r": 1}}}')
    assert KakeraHistory(path).window("a:1", NOON, days=4).rolls == 0


# --- rules -----------------------------------------------------------------------------


def test_smart_replaces_the_lists_but_keeps_them_saved():
    rules = KakeraReactionRules(
        enabled=True, types_allowed=["kakeraW"], require_chaos_key=True, min_spheres=3, smart=True
    )
    live = rules.in_force()
    assert (live.types_allowed, live.require_chaos_key, live.min_spheres) == ([], False, None)
    assert live.perk_8_budget_mode and not live.perk8_priority_on()
    again = KakeraReactionRules.from_dict(rules.to_dict())
    assert again == rules and again.types_allowed == ["kakeraW"]
    assert KakeraReactionRules().in_force().smart is False


def test_us_rolls_keep_their_own_colour_list_and_skip():
    config = MacroConfig.from_dict({
        "kakera_reaction": {"enabled": True, "smart": True},
        "us_roll_kakera": {"override": True, "types_allowed": ["kakeraW"]},
    })
    rules = config.kakera_rules_for_roll(us_roll=True)
    assert rules.smart and "kakeraW" not in rules.smart_never and "kakeraR" in rules.smart_never
    config.us_roll_kakera.skip_kakera = True
    assert not config.kakera_rules_for_roll(us_roll=True).enabled


def test_the_us_colour_list_does_not_hold_on_perk_8():
    config = MacroConfig.from_dict({
        "kakera_reaction": {"enabled": True, "smart": True},
        "us_roll_kakera": {"override": True, "types_allowed": ["kakeraW"]},
    })
    assert config.kakera_rules_for_roll(us_roll=True, perk8=True) == config.kakera_reaction
    assert config.us_kakera_colours(perk8=True) is None
    assert config.us_kakera_colours() == {"kakeraW", "kakeraP"}
    config.us_roll_kakera.skip_kakera = True  # "no kakera on $us" still means none
    assert not config.kakera_rules_for_roll(us_roll=True, perk8=True).enabled
    assert config.us_kakera_colours(perk8=True) == set()


def test_us_rolls_only_count_the_colours_clicked_there():
    config = MacroConfig.from_dict({"us_roll_kakera": {"override": True, "types_allowed": ["kakeraW"]}})
    s, st = smart(), state(pool=100)
    s.record(roll("kakeraW", "kakeraY", perk8=True), st, colours=config.us_kakera_colours())
    window = s.history.window("a:1", NOON, days=4)
    assert [k.colour for k in window.buttons] == ["kakeraW"]
    assert (window.rolls, window.perk8_rolls) == (1, 1)
    config.us_roll_kakera.skip_kakera = True
    assert config.us_kakera_colours() == set()
    assert MacroConfig().us_kakera_colours() is None


def test_us_rolls_price_power_like_every_other_roll():
    config = MacroConfig.from_dict({
        "kakera_reaction": {"enabled": True, "smart": True},
        "us_roll_kakera": {"override": True, "types_allowed": ["kakeraW"]},
    })
    s, st = smart(), state()
    play_days(s, st, roll("kakera"), roll("kakeraY"), roll("kakeraR"))
    base = config.kakera_reaction
    us = config.kakera_rules_for_roll(us_roll=True)
    normal = s.judge(roll("kakeraW"), st, base)[0].need
    assert normal > 0
    assert s.judge(roll("kakeraW"), st, us, base=base)[0].need == normal
    assert not s.judge(roll("kakeraR"), st, us, base=base)[0].take


def test_every_kakera_rule_has_a_control():
    from dataclasses import fields
    from pathlib import Path

    folder = Path(__file__).resolve().parent.parent / "gui" / "components"
    names = ("KakeraRulesPanel", "SmartKakeraPanel", "OwnKakeraPanel")
    text = "".join((folder / f"{name}.qml").read_text(encoding="utf-8") for name in names)
    missing = [
        f.name for f in fields(KakeraReactionRules)
        if f.name != "enabled" and f'fieldChanged("{f.name}"' not in text
    ]
    assert not missing


# --- reactor -----------------------------------------------------------------------------


def reactor(s, st, rules, handed):
    clicked = []
    out = KakeraReactor(
        actions=SimpleNamespace(), config=MacroConfig(kakera_reaction=rules), state=st,
        log=lambda _t: None, smart=s, on_power_short=lambda mid, fields: handed.append(fields),
    )

    async def click(*, choice, **_kw):
        clicked.append(choice.emoji)
        return SimpleNamespace(confirmed=True, wait_timed_out=False)

    out._click_with_power_recovery = click
    out._drain_stale_kakera_outcomes = lambda: None
    return out, clicked


def test_reactor_clicks_the_worthwhile_and_hands_the_rest_to_alts():
    s, st = smart(), state()
    play_days(s, st, roll("kakera"), roll("kakeraY"), roll("kakeraR"))
    rules = KakeraReactionRules(enabled=True, smart=True, smart_never=["kakeraY"], types_allowed=["kakera"])
    handed = []
    react, clicked = reactor(s, st, rules, handed)
    asyncio.run(react.react(message_id=1, fields=roll("kakera", "kakeraY", "kakeraR")))
    assert clicked == ["kakeraR"]
    assert [b["emoji"] for b in handed[0]["buttons"]] == ["kakera"]
    assert st.kakera_clicks_today == 0  # an ordinary click is not a perk-8 one


def test_reactor_uses_the_colour_lists_until_bonus_is_read():
    react, clicked = reactor(
        smart(bonuses=None), state(),
        KakeraReactionRules(enabled=True, smart=True, types_allowed=["kakera"]), [],
    )
    asyncio.run(react.react(message_id=1, fields=roll("kakera", "kakeraR")))
    assert clicked == ["kakera"]


def test_perk8_day_is_not_marked_spent_while_clicks_remain():
    s, st = smart(), state(clicks=3)
    st.perk8_priority_mode = "active"
    react, clicked = reactor(s, st, RULES, [])
    spent = []
    react.on_perk8_exhausted = lambda: spent.append(1)
    asyncio.run(react.react(message_id=1, fields=roll("kakeraW", perk8=True)))
    assert clicked == ["kakeraW"] and st.kakera_clicks_today == 4 and not spent


def _day_of_rolls(history, day: int, rolls: int) -> None:
    fields = {"buttons": [{"emoji": "kakeraR", "is_kakera": True}]}
    for i in range(rolls):
        history.record("a:1", fields, now=NOON + day * DAY + (i % 10) * HOUR)


def test_a_short_test_day_does_not_count_as_a_normal_one():
    history = KakeraHistory()
    for day in range(-8, -4):
        _day_of_rolls(history, day, 400)
    before = history.window("a:1", NOON, days=4)
    for day in range(-4, 0):
        _day_of_rolls(history, day, 20)
    after = history.window("a:1", NOON, days=4)
    assert after.rolls / after.days == before.rolls / before.days


def test_short_days_count_once_they_are_the_usual():
    history = KakeraHistory()
    _day_of_rolls(history, -9, 400)
    for day in range(-8, 0):
        _day_of_rolls(history, day, 20)
    assert history.window("a:1", NOON, days=4).rolls <= 80

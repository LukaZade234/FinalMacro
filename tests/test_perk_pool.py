"""Perk-8/9 characters that are not wished count in Mudae's pool but hardly turn up."""

from __future__ import annotations

import datetime as dt
import random
from types import SimpleNamespace

import pytest

from macro.kakera_history import DAY, HOUR, KakeraHistory
from macro.perk9_threshold import adaptive_status, estimate_opportunities_left
from macro.perk_pool import PerkPool
from macro.state import AccountState

START = 20_000 * DAY
STARS = [f"star {i}" for i in range(69)]
WISHES = [f"wish {i}" for i in range(48)]
ROWS = [
    {"name": name, "starwish": name in STARS, "upgrades_full": True} for name in STARS + WISHES
]
POOL = 169  # 52 more upgraded, not wished


def pool_at(clock: list[float], rows=ROWS, path=None) -> PerkPool:
    return PerkPool(KakeraHistory(path), lambda: "a:1", lambda: rows, clock=lambda: clock[0])


def play(pool: PerkPool, clock: list[float], rolls: int, *, seed: int = 1) -> set[str]:
    """The owner's rolls: a starwish 1.24% each, another wish 0.21% each."""
    rng, seen = random.Random(seed), set()
    for _ in range(rolls):
        x = rng.random()
        name = rng.choice(STARS) if x < 0.82 else rng.choice(WISHES) if x < 0.92 else "nobody"
        pool.record({"character_name": name, "perk_8": name != "nobody" and name not in seen}, pool=POOL, open_=True)
        if name != "nobody":
            seen.add(name)
    return seen


def test_unwished_characters_are_not_expected():
    clock = [START + HOUR]
    pool = pool_at(clock)
    play(pool, clock, 2000)
    clock[0] = START + DAY + HOUR
    fresh = pool.outlook(9, pool=POOL, rolled=0, rolls=3000)
    assert fresh.measured and 115 <= fresh.left <= 117 and fresh.ceiling == 117


def test_forecast_matches_what_then_comes():
    clock = [START + HOUR]
    pool = pool_at(clock)
    play(pool, clock, 3000)
    clock[0] = START + DAY + HOUR
    seen = play(pool, clock, 200, seed=2)
    outlook = pool.outlook(9, pool=POOL, rolled=len(seen), rolls=300)
    came = [len(play(pool_at([START]), [START], 300, seed=s) - seen) for s in range(3, 23)]
    assert outlook.left == pytest.approx(sum(came) / len(came), abs=3)


def test_unwished_ones_that_do_turn_up_are_learned():
    """Wishes not rolled consistently: the others come back into the forecast."""
    clock = [START + HOUR]
    pool = pool_at(clock)
    others = [f"other {i}" for i in range(52)]
    rng = random.Random(4)
    for _ in range(1000):
        pool.record({"character_name": rng.choice(others + STARS + WISHES), "perk_8": True}, pool=POOL, open_=True)
    clock[0] += DAY
    assert pool.outlook(9, pool=POOL, rolled=0, rolls=3000).left >= 160


def test_before_any_rolls_only_the_wished_ones_count():
    outlook = pool_at([START]).outlook(9, pool=POOL, rolled=17, rolls=1000)
    assert (outlook.left, outlook.measured) == (100, False)


def test_characters_rolled_elsewhere_come_off():
    clock = [START + HOUR]
    pool = pool_at(clock)
    play(pool, clock, 2000)
    clock[0] += DAY
    # Mudae counted 70 that this app never saw: mostly starwishes.
    assert pool.outlook(9, pool=POOL, rolled=70, rolls=1e9).ceiling == pytest.approx(47, abs=2)


def test_only_wishes_with_the_perk_count_and_no_wishlist_changes_nothing():
    rows = [{"name": "a", "upgrades": {"8": 1}}, {"name": "b", "upgrades": {"9": 1}}, {"name": "c", "upgrades": {}}]
    assert pool_at([START], rows).outlook(8, pool=9, rolled=0, rolls=10).ceiling == 1
    assert pool_at([START], []).outlook(8, pool=9, rolled=0, rolls=10) is None
    assert pool_at([START]).outlook(8, pool=None, rolled=0, rolls=10) is None


def test_counts_survive_a_restart(tmp_path):
    path, clock = tmp_path / "history.json", [START + HOUR]
    pool = pool_at(clock, path=path)
    seen = play(pool, clock, 400)
    pool.history.flush()
    again = pool_at(clock, path=path)
    assert again.history.seen_today("a:1", clock[0]) == seen
    assert again.outlook(9, pool=POOL, rolled=len(seen), rolls=500) == pool.outlook(
        9, pool=POOL, rolled=len(seen), rolls=500
    )


def test_perk9_panel_and_clicks_use_it():
    clock = [START + HOUR]
    pool = pool_at(clock)
    play(pool, clock, 2000)
    clock[0] += DAY
    now = dt.datetime.fromtimestamp(clock[0], dt.timezone.utc)
    state = AccountState(perk_pool=pool)
    state.perk9_roll_pool, state.perk9_rolled_today = POOL, 0
    assert estimate_opportunities_left(state, rolls_per_hour=142, now=now) == 117
    rules = SimpleNamespace(budget_aware=True, expected_daily_opportunities=0)
    state.rolls_per_hour_net = 142
    assert adaptive_status(state, rules, now=now)["spawns_ceiling"] == 117
    state.perk_pool = None
    assert estimate_opportunities_left(state, now=now) == POOL


def test_app_reads_the_run_channels_wishlist(monkeypatch):
    import gui.bridge as gb

    monkeypatch.setattr(gb, "load_settings", lambda: {})
    bridge = gb.AppBridge()
    assert bridge._macro_state.perk_pool is bridge._smart_kakera.pool is not None
    channel = SimpleNamespace(id="chan", channel_id=5)
    monkeypatch.setattr(bridge, "_smart_scope", lambda: ("acc", channel))
    assert bridge._smart_wishes() == []
    from gui.mudae_wishlist_store import MudaeWishlist

    bridge._mudae_wishlists.set("acc", "chan", MudaeWishlist.from_dict({"entries": ROWS}))
    assert bridge._macro_state.perk_pool.outlook(9, pool=POOL, rolled=0, rolls=1e9).ceiling == 117

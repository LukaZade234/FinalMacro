"""Smart kakera: click what is worth its power, and its perk-8 click.

Two things are scarce. **Power** comes back slowly, so 1% of it gets a price:
the least a 1% may earn if the buttons of the next three days are to fit in the
power of the next three days. **Perk-8 clicks** are 40 a day, and a character
has perk 8 only on its first roll of the UTC day, so each button is one chance.
That is the perk-9 problem (``macro/perk9_threshold.py``) and is solved the
same way: a table over the buttons still to come and the clicks still in hand.

A button is worth what :mod:`macro.kakera_value` says it pays this account on
this roll, so nothing here knows about colours, keys or starwishes. Accounts
without perk 8 simply never use that half.

``scripts/smart_kakera_bakeoff.py`` replays this module on the logged rolls.
"""

from __future__ import annotations

import datetime as dt
import time
from bisect import bisect_left
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from typing import Any

from macro.kakera_history import (
    DAY,
    HOUR,
    ButtonKind,
    KakeraHistory,
    Window,
    button_emoji,
    iter_hours_left,
    kakera_buttons,
    kind_of,
    utc_day_left,
)
from macro.kakera_value import KakeraBonuses, RollContext, expected_value
from macro.perk8_daily import PERK8_DAILY_CLICK_BUDGET
from macro.perk8_power import snapshot_from_state
from macro.perk9_threshold import forecast_spawns
from macro.perk_pool import PerkPool
from macro.reaction_power import REGEN_INTERVAL_SEC, kakera_base_cost_from_state, reaction_power_cost

PLAN_DAYS = 3.0
HISTORY_DAYS = 4
REPLAN_SEC = 30 * 60.0
REGEN_PER_SEC = 1 / REGEN_INTERVAL_SEC
MAX_TABLE_ROWS = 600
# The free kakera a chaos kakera goes on to give, as a share of its own payout.
# 8% in both August-December and November-December 2026 (1,854 chaos).
CHAOS_FOLLOW_UP = 0.08
# Buttons this close to the price are taken or left by how full the bar is.
_AT_PRICE = 0.03
FREE_COLOUR = "kakeraP"

# Share of each colour on a character without upgrades (docs/MUDAE_STATS.md; the
# rest is purple, which is free). An account's own buttons take over as they come
# in, completely after ``_TRUST_BUTTONS``.
_STARTER_MIX = {
    "kakera": 0.5518, "kakeraT": 0.2357, "kakeraG": 0.0786, "kakeraL": 0.0298, "kakeraY": 0.0175,
    "kakeraC": 0.0147, "kakeraD": 0.0147, "kakeraO": 0.0140, "kakeraR": 0.0030, "kakeraW": 0.0005,
}
_STARTER_BUTTONS_PER_ROLL = 0.25
_STARTER_HOURS = 8
_TRUST_BUTTONS = 50


@dataclass(frozen=True)
class PlanInputs:
    power: float
    max_power: float
    dk_ready: bool
    dk_wait: float | None  # None when $dk is not used
    dk_cooldown: float


@dataclass(frozen=True)
class Offer:
    """A kind of button and how many a day to expect."""

    value: float  # on an ordinary click
    cost: float
    per_day: float
    value8: float = 0.0  # on a perk-8 click, at half the cost


@dataclass(frozen=True)
class Verdict:
    button: dict[str, Any]
    kind: ButtonKind
    take: bool
    value: float
    cost: float
    need: float  # the least it would have had to be worth
    why: str = ""  # "", "price", "perk8", "never"

    @property
    def for_power(self) -> bool:
        """Left to save power or a perk-8 click, so an alt may take it."""
        return not self.take and self.why != "never"


@dataclass
class Plan:
    made_at: float
    price: float  # kakera per 1% power
    offers8: list[Offer]
    buttons_per_perk8_roll: float
    rolls_a_day: float
    replan_at: int  # rolls recorded by when the history has grown by a quarter
    table: list[list[float]] | None = None


def value_of(kind: ButtonKind, bonuses: KakeraBonuses, *, perk8: bool | None = None) -> float:
    with_perk8 = kind.perk8 if perk8 is None else perk8
    ctx = RollContext(
        keys=kind.keys,
        starwish=kind.starwish,
        perk8=with_perk8,
        starwish_share=kind.share,
    )
    value = expected_value(kind.colour, bonuses, ctx) or 0.0
    if kind.colour == "kakeraC":
        value *= (2.0 if kind.doubled else 1.0) * (1 + CHAOS_FOLLOW_UP)
    return value


def full_cost(kind: ButtonKind, base_cost: float) -> float:
    return reaction_power_cost(
        kakera_emoji=kind.colour, has_chaos_key=kind.chaos_key, has_perk_8=False, base_cost=base_cost
    )


def power_price(offers: Iterable[Offer], supply: float, days: float) -> float:
    """Kakera per 1% at which ``days`` of offers just use up ``supply``.

    0 when there is power for everything.
    """
    spent = 0.0
    for offer in sorted(offers, key=lambda o: -o.value / o.cost):
        spent += offer.cost * offer.per_day * days
        if spent > supply:
            return offer.value / offer.cost
    return 0.0


def perk8_table(offers: list[Offer], rows: int, clicks: int, price: float) -> list[list[float]]:
    """``V[buttons to come][clicks left]``: what they are worth from here on.

    With no clicks left the same buttons can still be bought at full price, so
    that column is not zero.
    """
    total = sum(o.per_day for o in offers)
    row = [0.0] * (clicks + 1)
    table = [row]
    if total <= 0:
        return [row] * (rows + 1)
    # Same net worth, same decision: merging keeps this fast in plain Python.
    merged: dict[float, float] = {}
    fallback = 0.0
    for offer in offers:
        share = offer.per_day / total
        net = round(offer.value8 - price * offer.cost / 2)
        merged[net] = merged.get(net, 0.0) + share
        fallback += share * max(0.0, offer.value - price * offer.cost)
    nets = sorted(merged.items())
    values = [net for net, _share in nets]
    share_above, worth_above = [0.0] * (len(nets) + 1), [0.0] * (len(nets) + 1)
    for i in range(len(nets) - 1, -1, -1):
        share_above[i] = share_above[i + 1] + nets[i][1]
        worth_above[i] = worth_above[i + 1] + nets[i][1] * nets[i][0]
    for _ in range(rows):
        nxt = [row[0] + fallback]
        for c in range(1, clicks + 1):
            keep = row[c] - row[c - 1]
            i = bisect_left(values, keep)
            nxt.append(row[c] + worth_above[i] - share_above[i] * keep)
        table.append(nxt)
        row = nxt
    return table


def usable_regen_per_day(window: Window, max_power: float) -> float:
    """Regeneration that has room to land: a long break fills the bar and stops."""
    everything = DAY * REGEN_PER_SEC
    if len(window.active) < 3:
        return everything
    gained = sum(
        min(max_power, (b - a) * HOUR * REGEN_PER_SEC)
        for a, b in zip(window.active, window.active[1:])
    )
    span = (window.active[-1] - window.active[0]) * HOUR / DAY
    return min(everything, gained / max(1.0, span))


class SmartKakera:
    """One account's prices. ``bonuses`` returns ``None`` until ``$bonus`` is read."""

    def __init__(
        self,
        history: KakeraHistory,
        key: Callable[[], str],
        bonuses: Callable[[], KakeraBonuses | None],
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.history = history
        self._key = key
        self._bonuses = bonuses
        self.clock = clock
        # Which perk-8 characters can still turn up; None forecasts the whole pool.
        self.pool: PerkPool | None = None
        self._plan: Plan | None = None
        self._plan_for: tuple[Any, ...] = ()

    # --- learning --------------------------------------------------------------

    def record(self, fields: dict[str, Any], state: Any, *, colours: set[str] | None = None) -> None:
        """Count a roll. ``colours`` limits it to the buttons that may be clicked
        there ($us rolls): the others never ask for power."""
        whole = fields
        if colours is not None:
            fields = {**fields, "buttons": [b for b in kakera_buttons(fields) if button_emoji(b) in colours]}
        now = self.clock()
        clicks = self._clicks_left(state)
        pool = getattr(state, "perk8_roll_pool", None)
        left = 0.0
        if clicks > 0 and pool:
            left = max(0.0, 1 - self._perk8_seen(state, now) / int(pool))
        self.history.record(self._key(), fields, perk8_open=left, now=now)
        if self.pool is not None:
            clicks9 = int(getattr(state, "perk9_click_max", 0) or 0) - int(getattr(state, "perk9_clicks_today", 0) or 0)
            self.pool.record(
                whole, pool=pool or getattr(state, "perk9_roll_pool", None), open_=clicks > 0 or clicks9 > 0
            )

    @property
    def ready(self) -> bool:
        return self._bonuses() is not None

    # --- planning --------------------------------------------------------------

    @staticmethod
    def _clicks_left(state: Any) -> int:
        cap = getattr(state, "perk8_click_max", None)
        limit = int(cap) if cap else PERK8_DAILY_CLICK_BUDGET
        return max(0, int(state.remaining_kakera_budget(limit)))

    def _perk8_seen(self, state: Any, now: float) -> int:
        seen = self.history.perk8_rolls_today(self._key(), now)
        if getattr(state, "perk8_rolled_day", "") == time.strftime("%Y-%m-%d", time.gmtime(now)):
            seen = max(seen, int(getattr(state, "perk8_rolled_today", 0) or 0))
        return seen

    def _inputs(self, state: Any, rules: Any, now: float) -> PlanInputs:
        snap = snapshot_from_state(state, now=dt.datetime.fromtimestamp(now, dt.timezone.utc))
        known = getattr(state, "power_percent", None) is not None
        uses_dk = bool(getattr(rules, "auto_use_dk", False))
        return PlanInputs(
            power=snap.power if known else snap.max_power / 2,
            max_power=snap.max_power,
            dk_ready=uses_dk and snap.dk_stock > 0,
            dk_wait=(snap.dk_next_sec if snap.dk_next_sec is not None else snap.dk_cooldown_sec)
            if uses_dk
            else None,
            dk_cooldown=snap.dk_cooldown_sec,
        )

    def plan(self, state: Any, rules: Any) -> Plan | None:
        bonuses = self._bonuses()
        if bonuses is None:
            return None
        now = self.clock()
        base_cost = kakera_base_cost_from_state(state)
        never = frozenset(getattr(rules, "smart_never", None) or ())
        basis = (
            self._key(), bonuses, base_cost, never, int(now // DAY),
            # Known only once the account's sheets are applied to the state.
            getattr(state, "power_max_percent", None),
            getattr(state, "rolls_per_hour_net", None),
            bool(getattr(rules, "auto_use_dk", False)),
        )
        old = self._plan
        if old and self._plan_for == basis and (
            0 <= now - old.made_at < REPLAN_SEC
            and self.history.recorded[self._key()] < old.replan_at
        ):
            return old
        window = self.history.window(self._key(), now, days=HISTORY_DAYS)
        days = max(window.days, 1 / 24)
        rolls_a_day = window.rolls / max(days, 1.0)
        scale, starter = 1 / max(days, 1.0), 0.0
        if window.rolls:
            # Already a busier day than the average: the coming ones count as such
            # too, or power goes too cheaply until the average has caught up.
            rest = sum(window.by_hour.get(hour, 0.0) * part for hour, part in iter_hours_left(now))
            busier = max(1.0, (window.today + rest) / rolls_a_day)
            rolls_a_day *= busier
            scale *= busier
        if days < 1:
            # Not a full day yet: assume the rest of it goes like the start.
            hourly = max(1, int(getattr(state, "rolls_per_hour_net", None) or 10))
            rolls_a_day += hourly * _STARTER_HOURS * (1 - days)
            trust = min(1.0, sum(window.buttons.values()) / _TRUST_BUTTONS)
            scale = trust * rolls_a_day / max(1, window.rolls)
            starter = (1 - trust) * rolls_a_day * _STARTER_BUTTONS_PER_ROLL
        counted = [
            (kind, count * scale)
            for kind, count in window.buttons.items()
            if kind.colour != FREE_COLOUR and kind.colour not in never
        ]
        offers = [
            Offer(value_of(kind, bonuses), full_cost(kind, base_cost), per_day)
            for kind, per_day in counted
            if not kind.perk8
        ]
        if starter:
            offers += [
                Offer(value_of(ButtonKind(colour), bonuses), base_cost, starter * share)
                for colour, share in _STARTER_MIX.items()
                if colour not in never
            ]
        offers8 = [
            Offer(
                value_of(kind, bonuses, perk8=False),
                full_cost(kind, base_cost),
                per_day,
                value_of(kind, bonuses),
            )
            for kind, per_day in counted
            if kind.perk8
        ]
        inputs = self._inputs(state, rules, now)
        supply = inputs.power + usable_regen_per_day(window, inputs.max_power) * PLAN_DAYS
        if inputs.dk_wait is not None:
            wait = 0.0 if inputs.dk_ready else inputs.dk_wait
            refills = max(0.0, (PLAN_DAYS * DAY - wait) / inputs.dk_cooldown)
            supply += inputs.max_power * (refills + (0.5 if inputs.dk_ready else 0.0))
        # Perk-8 clicks earn twice as much per 1%, so theirs is set aside first.
        clicks8 = min(float(PERK8_DAILY_CLICK_BUDGET), sum(o.per_day for o in offers8))
        if offers8:
            mean_cost = sum(o.cost * o.per_day for o in offers8) / sum(o.per_day for o in offers8) / 2
            supply -= PLAN_DAYS * clicks8 * mean_cost
        price = power_price(offers, max(0.0, supply), PLAN_DAYS)
        self._plan = Plan(
            made_at=now,
            price=price,
            offers8=offers8,
            buttons_per_perk8_roll=(
                sum(n for kind, n in window.buttons.items() if kind.perk8 and kind.colour != FREE_COLOUR)
                / window.perk8_rolls
                if window.perk8_rolls
                else 3.0
            ),
            rolls_a_day=rolls_a_day,
            replan_at=self.history.recorded[self._key()] + max(5, window.rolls // 4),
        )
        self._plan_for = basis
        return self._plan

    def _perk8_buttons_left(self, state: Any, plan: Plan, now: float) -> int:
        """Perk-8 buttons still to come before the daily reset."""
        window = self.history.window(self._key(), now, days=HISTORY_DAYS)
        rolls = sum(window.by_hour.get(hour, 0.0) * part for hour, part in iter_hours_left(now))
        if window.days < 1:
            rolls = max(rolls, plan.rolls_a_day * utc_day_left(now) / DAY)
        rolls = max(rolls, float(getattr(state, "rolls_left", None) or 0))
        pool = getattr(state, "perk8_roll_pool", None)
        # 0.6: what the main's rolls showed; only until a few are counted.
        hazard = window.perk8_rolls / window.exposure if window.exposure >= 20 else 0.6
        outlook = self.pool and self.pool.outlook(
            8, pool=pool, rolled=self._perk8_seen(state, now), rolls=rolls
        )
        if outlook:
            left = outlook.left
        elif pool:
            left = forecast_spawns(
                pool=int(pool),
                rolled=min(int(pool), self._perk8_seen(state, now)),
                rolls_left=int(rolls),
                hazard=hazard,
            )
        else:
            left = int(rolls * window.perk8_rolls / max(1, window.rolls))
        return int(min(MAX_TABLE_ROWS, left * plan.buttons_per_perk8_roll))

    # --- deciding ----------------------------------------------------------------

    def judge(
        self, fields: dict[str, Any], state: Any, rules: Any, *, base: Any = None
    ) -> list[Verdict] | None:
        """Every kakera button of a roll, best first; ``None`` if not ready.

        ``base`` is the preset's own rules when ``rules`` are narrower ($us):
        power is worth the same on every roll, so it is priced from those.
        """
        plan, bonuses = self.plan(state, base or rules), self._bonuses()
        if plan is None or bonuses is None:
            return None
        now = self.clock()
        base_cost = kakera_base_cost_from_state(state)
        never = set(getattr(rules, "smart_never", None) or ())
        inputs = self._inputs(state, rules, now)
        perk8 = bool(fields.get("perk_8"))
        # Mudae shows perk 8 only while clicks remain, whatever our count says.
        clicks = max(1, self._clicks_left(state)) if perk8 else 0
        table: list[list[float]] = []
        rows = 0
        if perk8:
            if plan.table is None:
                plan.table = perk8_table(plan.offers8, MAX_TABLE_ROWS, PERK8_DAILY_CLICK_BUDGET, plan.price)
            table = plan.table
            clicks = min(clicks, len(table[0]) - 1)
            rows = self._perk8_buttons_left(state, plan, now)
        kinds = [(b, kind_of(b, fields)) for b in kakera_buttons(fields)]
        kinds.sort(key=lambda item: -value_of(item[1], bonuses))
        rows = min(MAX_TABLE_ROWS, rows + max(0, len(kinds) - 1))
        bar = inputs.power
        out: list[Verdict] = []
        for button, kind in kinds:
            value = value_of(kind, bonuses)
            cost = full_cost(kind, base_cost) / (2 if perk8 else 1)
            if kind.colour == FREE_COLOUR:
                out.append(Verdict(button, kind, True, value, 0.0, 0.0))
                continue
            if kind.colour in never:
                out.append(Verdict(button, kind, False, value, cost, 0.0, "never"))
                continue
            need = plan.price * cost
            if perk8:
                saved = table[rows][clicks] - table[rows][clicks - 1] if clicks else 0.0
                rows = max(0, rows - 1)
                need += max(0.0, saved)
                take, why = value >= need, "perk8"
                clicks -= int(take and clicks > 0)
            else:
                need *= 1 - _AT_PRICE if self._ahead(bar, inputs) else 1 + _AT_PRICE
                take, why = value >= need, "price"
            if take:
                bar -= cost
            out.append(Verdict(button, kind, take, value, cost, need, "" if take else why))
        return out

    @staticmethod
    def _ahead(bar: float, inputs: PlanInputs) -> bool:
        """Whether the bar is fuller than a straight line down to the next $dk."""
        if inputs.dk_wait is None:
            return bar >= inputs.max_power / 2
        if inputs.dk_ready:
            return True
        return bar >= inputs.max_power * min(1.0, inputs.dk_wait / inputs.dk_cooldown)

    # --- showing -----------------------------------------------------------------

    def status(self, state: Any, rules: Any) -> dict[str, Any]:
        """What it would click now, for the roll this account sees most."""
        plan, bonuses = self.plan(state, rules), self._bonuses()
        if plan is None or bonuses is None:
            return {"enabled": True, "ready": False}
        now = self.clock()
        window = self.history.window(self._key(), now, days=HISTORY_DAYS)
        seen: dict[tuple[int, bool, bool], int] = {}
        for kind, count in window.buttons.items():
            if not kind.perk8:
                typical = (kind.keys, kind.starwish, kind.chaos_key)
                seen[typical] = seen.get(typical, 0) + count
        keys, starwish, chaos_key = max(seen, key=lambda k: seen[k]) if seen else (0, False, False)
        has_perk8 = bool(plan.offers8)

        def verdicts(perk8: bool) -> dict[str, Verdict]:
            fields: dict[str, Any] = {
                "keys": [{"type": "chaos" if chaos_key else "key", "level": keys}],
                "starwish": starwish,
                "perk_8": perk8,
            }
            out = {}
            for colour in _STARTER_MIX:
                button = {"emoji": colour, "is_kakera": True, "custom_id": colour}
                judged = self.judge({**fields, "buttons": [button]}, state, rules) or []
                out[colour] = judged[0]
            return out

        normal, eight = verdicts(False), verdicts(True) if has_perk8 else {}
        order = sorted(normal, key=lambda c: -normal[c].value)

        def cell(v: Verdict | None) -> dict[str, Any] | None:
            return None if v is None else {"take": v.take, "value": round(v.value), "never": v.why == "never"}

        def least(rows: dict[str, Verdict]) -> int | None:
            needs = [v.need for v in rows.values() if v.why != "never"]
            return round(needs[0]) if needs else None

        inputs = self._inputs(state, rules, now)
        return {
            "enabled": True,
            "ready": True,
            "typical": {"keys": keys, "starwish": starwish},
            "colours": [
                {"colour": c, "normal": cell(normal[c]), "perk8": cell(eight.get(c))} for c in order
            ],
            "need": least(normal),
            "need_perk8": least(eight),
            "price": round(plan.price),
            "rolls_a_day": round(plan.rolls_a_day),
            # Until then the table is a guess for rolls that aren't the account's.
            "learning": sum(window.buttons.values()) < _TRUST_BUTTONS,
            "buttons_seen": sum(window.buttons.values()),
            "buttons_needed": _TRUST_BUTTONS,
            "power": round(inputs.power),
            "max_power": round(inputs.max_power),
            "clicks_left": self._clicks_left(state) if has_perk8 else None,
        }


def with_rates(bonuses: KakeraBonuses, rates: tuple[float, float] | None) -> KakeraBonuses:
    """The sheet's bonuses at the event and premium the payouts show."""
    return bonuses if rates is None else replace(bonuses, event=rates[0], premium=rates[1])


NAMES = {
    "kakera": "blue", "kakeraT": "teal", "kakeraG": "green", "kakeraY": "yellow",
    "kakeraO": "orange", "kakeraR": "red", "kakeraW": "rainbow", "kakeraL": "light",
    "kakeraC": "chaos", "kakeraD": "dark", "kakeraP": "purple",
}


def short(amount: float) -> str:
    if amount >= 1e6:
        return f"{amount / 1e6:.2f}m"
    if amount >= 10_000:
        return f"{amount / 1000:.0f}k"
    return f"{amount / 1000:.1f}k" if amount >= 1000 else f"{amount:.0f}"


def explain(verdicts: list[Verdict]) -> str:
    """One line on the paid buttons: what it takes, and why it leaves the rest."""
    def named(v: Verdict) -> str:
        return f"{NAMES.get(v.kind.colour, v.kind.colour)} {short(v.value)}" + (
            " doubled" if v.kind.doubled else ""
        )

    paid = [v for v in verdicts if v.cost > 0]
    parts = []
    taken = [named(v) for v in paid if v.take]
    if taken:
        parts.append("worth it: " + ", ".join(taken))
    for why, text in (("price", "below"), ("perk8", "saving perk-8 clicks above")):
        left = [v for v in paid if v.why == why]
        if left:
            parts.append(f"left {', '.join(named(v) for v in left)} ({text} {short(max(v.need for v in left))})")
    never = [NAMES.get(v.kind.colour, v.kind.colour) for v in paid if v.why == "never"]
    if never:
        parts.append(f"never clicks {', '.join(dict.fromkeys(never))}")
    return "smart · " + (" · ".join(parts) or "free kakera")

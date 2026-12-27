"""What one kakera button is expected to pay, by colour.

Pure arithmetic over the stored ``$bonus`` / ``$shop`` / ``$settings`` sheets.
The formula and the evidence for it are in ``docs/MUDAE_LOGIC.md`` › *What a
kakera button pays*::

    base x keys x (1 + $bk + shop 8) x (1 + starwish) [+ flat] x premium x server x event

Mudae's own ranges give most bases. Two are only known as averages of our logs
(chaos, and the pieces a light kakera breaks into), so callers can pass a
measured figure and :data:`ESTIMATED` says which answers lean on one.
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, fields as dataclass_fields, replace
from typing import Any

# Average base. Mudae picks evenly from a fixed range per colour.
BASE_RANGE: dict[str, tuple[int, int]] = {
    "kakeraP": (100, 100),
    "kakera": (101, 150),
    "kakeraT": (171, 220),
    "kakeraG": (251, 300),
    "kakeraY": (401, 500),
    "kakeraO": (701, 800),
    "kakeraR": (1401, 1500),
    "kakeraW": (3001, 3100),
}
CHAOS_BASE = 911.0  # measured, before $bonus' chaos bonus
LIGHT_PIECE_BASE = 174.0  # measured, one piece of a light kakera
ESTIMATED = frozenset({"kakeraC", "kakeraL", "kakeraD"})

COLOURS: tuple[str, ...] = (
    "kakeraP", "kakera", "kakeraT", "kakeraG", "kakeraY",
    "kakeraO", "kakeraR", "kakeraW", "kakeraL", "kakeraC", "kakeraD",
)
KEY_COLOURS = frozenset({"kakeraP", "kakeraR", "kakeraW"})
FLAT_COLOURS = frozenset({"kakeraR", "kakeraW"})
_KEY_STEPS = ((400, 3.5), (200, 2.5), (50, 1.75))

# Whole-server events seen so far; no sheet reports one.
EVENT_RATES = (1.0, 1.5, 2.0)
PLAYER_PREMIUM = 0.15  # $bonus prints it while the subscription runs


def key_factor(colour: str, keys: int) -> float:
    if colour in KEY_COLOURS:
        for level, factor in _KEY_STEPS:
            if keys >= level:
                return factor
    return 1.0


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class KakeraBonuses:
    """The account's own multipliers, as fractions (``5.25`` = +525%)."""

    button: float = 0.0  # $bk
    starwish: float = 0.0
    premium: float = 0.0
    server: float = 0.0
    perk8: float = 0.0  # shop 8, added to $bk on perk-8 buttons
    starwish_share: float = 0.0  # shop 8, second line
    chaos_double: float = 0.0  # shop 7, chance on perk-7 chaos kakera
    red_rainbow: float = 0.0  # flat
    chaos: float = 0.0  # flat, part of the base
    light_pieces: float = 3.5
    event: float = 1.0
    chaos_base: float = CHAOS_BASE
    light_piece: float = LIGHT_PIECE_BASE

    @classmethod
    def from_sheets(
        cls,
        bonus: dict[str, Any] | None,
        shop: dict[str, Any] | None = None,
        settings: dict[str, Any] | None = None,
        *,
        event: float = 1.0,
    ) -> KakeraBonuses:
        bonus, shop, settings = bonus or {}, shop or {}, settings or {}
        earned = bonus.get("kakera_earned_bonus_pct")
        earned = earned if isinstance(earned, dict) else {"premium_slash": earned}
        pieces = bonus.get("random_kakera")
        pieces = pieces if isinstance(pieces, dict) else {}
        perks = shop.get("perks") if isinstance(shop.get("perks"), dict) else {}
        eight, seven = perks.get("8") or {}, perks.get("7") or {}
        return cls(
            button=_num(bonus.get("kakera_button_bonus_pct")) / 100,
            starwish=_num(bonus.get("kakera_button_starwish_bonus_pct")) / 100,
            premium=_num(earned.get("premium_slash")) / 100,
            # Both sheets print the server's bonus; it counts once.
            server=max(_num(earned.get("server_premium")), _num(settings.get("setkakerabonus"))) / 100,
            perk8=_num(eight.get("kakera_boost_pct")) / 100,
            starwish_share=_num(eight.get("starwish_share_pct")) / 100,
            chaos_double=_num(seven.get("chaos_double_pct")) / 100,
            red_rainbow=_num(bonus.get("kakera_red_rainbow_bonus")),
            chaos=_num(bonus.get("kakera_chaos_bonus")),
            light_pieces=(_num(pieces.get("min"), 3) + _num(pieces.get("max"), 4)) / 2,
            event=event,
        )


    def logged(self) -> dict[str, float]:
        """What to save with a click, so a later sheet can't misjudge it."""
        return {key: getattr(self, key) for key in _LOGGED}


# The event isn't known at click time, and the measured averages aren't bonuses.
_LOGGED = tuple(
    f.name for f in dataclass_fields(KakeraBonuses) if f.name not in ("event", "chaos_base", "light_piece")
)


@dataclass(frozen=True)
class RollContext:
    """What about the roll changes the payout."""

    keys: int = 0
    starwish: bool = False
    perk8: bool = False
    upgraded: bool = True  # every perk maxed; shop 8 pays nothing without it
    starwish_share: bool = False  # the :wlslot: mark
    perk7: bool = False  # a chaos kakera spawned by perk 7


@dataclass(frozen=True)
class Step:
    """One bonus: what it does to the running amount, and the amount after it."""

    key: str
    factor: float | None  # None for a flat amount
    flat: float
    after: float


def base_value(colour: str, b: KakeraBonuses) -> float:
    if colour == "kakeraL":
        return b.light_piece * b.light_pieces
    if colour == "kakeraC":
        return b.chaos_base
    low, high = BASE_RANGE[colour]
    return (low + high) / 2


def breakdown(colour: str, b: KakeraBonuses, ctx: RollContext = RollContext()) -> tuple[float, list[Step]]:
    """``(base, steps)`` for one non-dark colour; the last step holds the total."""
    base = total = base_value(colour, b)
    steps: list[Step] = []

    def times(key: str, factor: float) -> None:
        nonlocal total
        if factor != 1.0:
            total *= factor
            steps.append(Step(key, factor, 0.0, total))

    def plus(key: str, amount: float) -> None:
        nonlocal total
        if amount:
            total += amount
            steps.append(Step(key, None, amount, total))

    if colour == "kakeraC":
        plus("chaos", b.chaos)
    times("keys", key_factor(colour, ctx.keys))
    times("button", 1 + b.button + (b.perk8 if ctx.perk8 and ctx.upgraded else 0.0))
    if ctx.starwish:
        times("starwish", 1 + b.starwish)
    elif ctx.perk8 and ctx.starwish_share:
        times("starwish_share", 1 + b.starwish * b.starwish_share)
    if colour in FLAT_COLOURS:
        plus("red_rainbow", b.red_rainbow)
    times("premium", 1 + b.premium)
    times("server", 1 + b.server)
    times("event", b.event)
    if colour == "kakeraC" and ctx.perk7:
        times("chaos_double", 1 + b.chaos_double)
    return base, steps


def expected_value(colour: str, b: KakeraBonuses, ctx: RollContext = RollContext()) -> float | None:
    """Average payout of one click; ``None`` for a colour we don't know."""
    if colour == "kakeraD":
        # Turns into any other colour, about equally often.
        others = [c for c in COLOURS if c != "kakeraD"]
        return sum(expected_value(c, b, ctx) or 0.0 for c in others) / len(others)
    if colour not in COLOURS:
        return None
    base, steps = breakdown(colour, b, ctx)
    return steps[-1].after if steps else base


# --- the Advisor page --------------------------------------------------------

_SITUATIONS: tuple[RollContext, ...] = tuple(
    RollContext(keys, starwish=starwish, perk8=perk8, starwish_share=share)
    for keys in (400, 200, 50, 0)
    for starwish, perk8, share in (
        (True, False, False), (True, True, False),
        (False, False, False), (False, True, False), (False, True, True),
    )
)
# A chaos base varies, and one light piece can be a chaos or red worth more than
# the rest together, so payouts this far from the average are still ordinary.
_LOOSE = {"kakeraL": (0.5, 3.0), "kakeraC": (0.7, 1.3)}
_EVENT_WINDOW_SEC = 24 * 3600.0


def _bounds(colour: str, b: KakeraBonuses, ctx: RollContext) -> tuple[float, float]:
    """Lowest and highest ordinary payout, with room for Mudae's rounding."""
    mid = expected_value(colour, b, ctx) or 0.0
    if colour in _LOOSE:
        least, most = _LOOSE[colour]
        return mid * least, mid * most
    low, high = BASE_RANGE[colour]
    _base, steps = breakdown(colour, b, ctx)
    scale = 1.0
    for step in steps:
        scale *= step.factor or 1.0
    half = (high - low) / 2 * scale
    slack = max(2.0, mid * 0.0005)
    return mid - half - slack, mid + half + slack


def _contexts(row: dict[str, Any]) -> tuple[RollContext, ...]:
    known = row.get("situation")
    if not known:
        return _SITUATIONS
    fields = ("keys", "starwish", "perk8", "starwish_share")
    return (RollContext(**{k: known[k] for k in fields if k in known}),)


def _row_bonuses(row: dict[str, Any], b: KakeraBonuses) -> KakeraBonuses:
    """The bonuses saved with the click, else today's."""
    saved = {k: float(v) for k, v in (row.get("bonuses") or {}).items() if k in _LOGGED}
    return replace(b, **saved) if saved else b


class _Rates:
    """The event and Player Premium behind each payout, read off the payouts.

    No sheet reports an event, and premium can run out between two fetches. A
    purple's base never varies and a click logged with its roll leaves one
    unknown, so those two pin the pair; nearer clicks count for more.
    """

    def __init__(self, rows: list[dict[str, Any]], b: KakeraBonuses, *, own: bool = True) -> None:
        self._own = own
        self._b = b
        self._cache: dict[Any, tuple[tuple[float, float], ...]] = {}
        voters = [
            (r["t"], pairs)
            for r in rows
            if (r["colour"] == "kakeraP" or r.get("situation")) and (pairs := self._pairs(r)) is not None
        ]
        self.voters = sorted(voters, key=lambda v: v[0])
        self._times = [v[0] for v in self.voters]

    def _pairs(self, row: dict[str, Any]) -> tuple[tuple[float, float], ...] | None:
        """Every (event, premium) that explains the payout; ``None`` if it can't tell."""
        colour, amount = row["colour"], float(row["amount"])
        if colour not in BASE_RANGE or amount <= 0:
            return None
        b, contexts = _row_bonuses(row, self._b) if self._own else self._b, _contexts(row)
        key = (colour, amount, contexts, b)
        if key not in self._cache:
            found = []
            for event in EVENT_RATES:
                for premium in dict.fromkeys((b.premium, PLAYER_PREMIUM, 0.0)):
                    at = replace(b, event=event, premium=premium)
                    if any(low <= amount <= high for low, high in (_bounds(colour, at, c) for c in contexts)):
                        found.append((event, premium))
            # An amount that fits without an event is never read as one.
            if colour == "kakeraP" and found:
                found = found[:1]
            self._cache[key] = tuple(found)
        return self._cache[key]

    def at(self, t: float) -> tuple[float, float] | None:
        """``(event, premium)`` around ``t``, or ``None`` with nothing within a day."""
        i = bisect_left(self._times, t)
        near = sorted(self.voters[max(0, i - 7) : i + 7], key=lambda v: abs(v[0] - t))[:7]
        score: dict[tuple[float, float], float] = {}
        for stamp, pairs in near:
            gap = abs(stamp - t)
            if gap <= _EVENT_WINDOW_SEC:
                for pair in pairs:
                    score[pair] = score.get(pair, 0.0) + 1 / (1 + gap / 3600)
        if not score:
            return None
        return max(score, key=lambda p: (round(score[p], 6), p[1] == self._b.premium, -p[0]))


def rates_now(rows: list[dict[str, Any]], b: KakeraBonuses, now: float) -> tuple[float, float] | None:
    """The ``(event, premium)`` the last day's payouts show, or ``None``."""
    return _Rates(rows, b).at(now)


def sheet_is_stale(rows: list[dict[str, Any]], b: KakeraBonuses, read_at: float) -> bool:
    """Whether the latest payouts since ``read_at`` disagree with the sheet.

    Takes at least three, and most of the last six, so one odd click is not
    enough. An event is not a disagreement.
    """
    last = _Rates([r for r in rows if r["t"] > read_at], b, own=False).voters[-6:]
    agree = sum(any(premium == b.premium for _event, premium in pairs) for _t, pairs in last)
    return len(last) >= 3 and agree * 2 < len(last)


def compare_clicks(rows: list[dict[str, Any]], b: KakeraBonuses) -> dict[str, dict[str, Any]]:
    """Logged clicks against what each one's own situation should have paid.

    ``rows`` carry ``t``, ``colour``, ``amount``, ``doubled``, ``situation`` and
    ``bonuses``. A click logged without its situation is matched to the closest
    one that explains the amount; ``odd`` counts the clicks nothing explains.
    """
    rates = _Rates(rows, b)
    options_for: dict[Any, list[tuple[float, float, float]]] = {}
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        colour, amount = row["colour"], float(row["amount"])
        # Dark pays as whatever it turned into, so a single one says nothing.
        if colour not in COLOURS or colour == "kakeraD" or amount <= 0:
            continue
        own, contexts = _row_bonuses(row, b), _contexts(row)
        event, premium = rates.at(row["t"]) or (1.0, own.premium)
        at = replace(own, event=event, premium=premium)
        key = (colour, at, contexts)
        if key not in options_for:
            options_for[key] = [
                (*_bounds(colour, at, ctx), expected_value(colour, at, ctx) or 0.0) for ctx in contexts
            ]
        options = options_for[key]
        paid = amount / 2 if row.get("doubled") else amount
        # Doubled chaos payouts weren't marked before the situation was.
        if colour == "kakeraC" and not row.get("situation") and not row.get("doubled"):
            if paid > max(o[1] for o in options):
                paid /= 2
        best = None
        for low, high, want in options:
            fits = low <= paid <= high
            rank = (not fits, abs(paid / want - 1) if want else 9.9)
            if best is None or rank < best[0]:
                best = (rank, want)
        tally = out.setdefault(colour, {"clicks": 0, "paid": 0.0, "expected": 0.0, "odd": 0})
        tally["clicks"] += 1
        tally["paid"] += paid
        tally["expected"] += best[1]
        tally["odd"] += int(best[0][0])
    for tally in out.values():
        tally["pct"] = 100 * tally["paid"] / tally["expected"] if tally["expected"] else None
    return out


def power_cost(colour: str, ctx: RollContext, base_cost: float) -> float:
    from macro.reaction_power import reaction_power_cost

    return reaction_power_cost(
        kakera_emoji=colour, has_chaos_key=ctx.keys >= 10, has_perk_8=ctx.perk8, base_cost=base_cost
    )


def value_rows(
    b: KakeraBonuses,
    ctx: RollContext,
    *,
    base_cost: float,
    clicks: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """One row per colour for Advisor › Kakera."""
    rows = []
    for colour in COLOURS:
        value = expected_value(colour, b, ctx) or 0.0
        cost = power_cost(colour, ctx, base_cost)
        if colour == "kakeraD":
            others = [c for c in COLOURS if c != "kakeraD"]
            base, steps = sum(base_value(c, b) for c in others) / len(others), []
        else:
            base, steps = breakdown(colour, b, ctx)
        rows.append(
            {
                "colour": colour,
                "base": base,
                "steps": [
                    {"key": s.key, "factor": s.factor, "flat": s.flat, "after": s.after} for s in steps
                ],
                "applies": sorted(
                    ({"keys"} if colour in KEY_COLOURS else set())
                    | ({"flat"} if colour in FLAT_COLOURS | {"kakeraC"} else set())
                ),
                "expected": value,
                "per_power": value / cost if cost > 0 else None,
                "estimated": colour in ESTIMATED,
                "clicks": (clicks or {}).get(colour),
            }
        )
    return rows

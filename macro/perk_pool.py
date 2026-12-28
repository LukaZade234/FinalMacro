"""How many perk-8 / perk-9 characters can still turn up today.

``$ohu8`` and ``$ohu9`` count every character with the perk. An account that
rolls its wishes hardly ever sees the ones it does not wish: with 169 upgraded
and 117 wished, the other 52 showed up 0-4 times a day in total, even on days of
7,000 rolls (November 2026). So the pool is forecast in three groups:
starwishes, other wishes, and characters not wished. Each has its own chance per
roll, counted from the account's own rolls, so a changed wishlist or somebody
who does not roll wishes corrects itself.

Needs the saved wishlist (Advisor). Without one, ``outlook`` is ``None`` and the
callers forecast from the whole pool as before.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from math import exp
from typing import Any, NamedTuple

from macro.kakera_history import KakeraHistory, button_emoji
from macro.wishlist import normalize_wishlist_name
from mudae.constants import SPHERE_ROLL_FREE_EMOJIS

STAR, WISH, OTHER = "star", "wish", "other"
GROUPS = (STAR, WISH, OTHER)
RATE_DAYS = 4
# Fewer rolls than this say too little about a group.
MIN_ROLLS = 200


class Outlook(NamedTuple):
    left: int  # expected before the reset
    ceiling: int  # not rolled yet, among those that do turn up
    measured: bool  # False until the account's own rolls are counted


def _has_perk(row: dict[str, Any], perk: int) -> bool:
    if row.get("upgrades_full"):
        return True
    upgrades = row.get("upgrades") or {}
    try:
        return int(upgrades.get(str(perk), upgrades.get(perk, 0)) or 0) > 0
    except (TypeError, ValueError, AttributeError):
        return False


def shows_perk(fields: dict[str, Any]) -> bool:
    """The roll carries perk 8, or a sphere button that spends a perk-9 click."""
    return bool(fields.get("perk_8")) or any(
        isinstance(b, dict) and b.get("is_sphere") and button_emoji(b) not in SPHERE_ROLL_FREE_EMOJIS
        for b in fields.get("buttons") or []
    )


def _expected(left: dict[str, float], rates: dict[str, float], rolls: float) -> dict[str, float]:
    return {g: left[g] * (1 - exp(-rates[g] * rolls)) for g in GROUPS}


def _take_unseen(left: dict[str, float], rates: dict[str, float], missing: float) -> dict[str, float]:
    """Remove ``missing`` characters Mudae counted but this app did not see
    (rolled on another machine, say), likeliest groups first."""
    reach = sum(n for g, n in left.items() if rates[g] > 0)
    if missing <= 0 or reach <= 0:
        return left
    if missing >= reach:
        return {g: 0.0 if rates[g] > 0 else n for g, n in left.items()}
    low, high = 0.0, 1.0
    while sum(_expected(left, rates, high).values()) < missing and high < 1e9:
        high *= 2
    for _ in range(40):
        middle = (low + high) / 2
        if sum(_expected(left, rates, middle).values()) < missing:
            low = middle
        else:
            high = middle
    gone = _expected(left, rates, high)
    return {g: left[g] - gone[g] for g in GROUPS}


class PerkPool:
    """One account's view. ``wishes`` returns the saved ``$wl`` rows."""

    def __init__(
        self,
        history: KakeraHistory,
        key: Callable[[], str],
        wishes: Callable[[], Iterable[dict[str, Any]]],
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.history = history
        self._key = key
        self._wishes = wishes
        self.clock = clock

    def _groups(self, perk: int | None = None) -> dict[str, set[str]]:
        """Wished names by group; ``perk`` keeps those with that perk."""
        groups: dict[str, set[str]] = {STAR: set(), WISH: set()}
        for row in self._wishes() or ():
            if perk is None and not (_has_perk(row, 8) or _has_perk(row, 9)):
                continue
            if perk is not None and not _has_perk(row, perk):
                continue
            groups[STAR if row.get("starwish") else WISH].add(normalize_wishlist_name(row.get("name") or ""))
        return groups

    def record(self, fields: dict[str, Any], *, pool: int | None, open_: bool) -> None:
        """Count a roll. ``open_``: perk 8 or 9 clicks are left, so an unwished
        character with the perk would be recognised."""
        groups = self._groups()
        wished = len(groups[STAR]) + len(groups[WISH])
        if not wished:
            return
        now = self.clock()
        name = normalize_wishlist_name(fields.get("character_name") or "")
        group = next((g for g in (STAR, WISH) if name in groups[g]), None)
        others = max(0, int(pool or 0) - wished)
        if group is None and name and others and open_ and shows_perk(fields):
            group = OTHER
        seen_others = len(self.history.seen_today(self._key(), now) - groups[STAR] - groups[WISH])
        self.history.record_pool(
            self._key(),
            name if group else "",
            hits={group: 1 / (others if group == OTHER else len(groups[group]))} if group else {},
            other_open=max(0.0, 1 - seen_others / others) if others and open_ else 0.0,
            now=now,
        )

    def outlook(self, perk: int, *, pool: int | None, rolled: int | None, rolls: float) -> Outlook | None:
        """What ``rolls`` more rolls should still bring; ``None`` if unknown."""
        if not pool:
            return None
        groups = self._groups(perk)
        wished = len(groups[STAR]) + len(groups[WISH])
        if not wished:
            return None
        now, key = self.clock(), self._key()
        seen = self.history.seen_today(key, now)
        left = {g: float(len(groups[g] - seen)) for g in (STAR, WISH)}
        # With another perk's pool a wished name can be an "other" one here.
        known = self._groups()
        seen_others = len(seen - known[STAR] - known[WISH])
        left[OTHER] = float(max(0, int(pool) - wished - seen_others))
        counted, open_rolls, hits = self.history.pool_totals(key, now, days=RATE_DAYS)
        if counted < MIN_ROLLS:
            # Not counted yet: the wished ones, at the pace the caller knows.
            remaining = max(0, wished - max(int(rolled or 0), wished - round(left[STAR] + left[WISH])))
            return Outlook(remaining, remaining, False)
        rates = {g: hits.get(g, 0.0) / counted for g in (STAR, WISH)}
        rates[OTHER] = hits.get(OTHER, 0.0) / max(open_rolls, MIN_ROLLS / 4)
        in_pool = max(0, wished - round(left[STAR] + left[WISH])) + seen_others
        left = _take_unseen(left, rates, float(rolled or 0) - in_pool)
        expected = sum(_expected(left, rates, max(0.0, rolls)).values())
        likely_other = _expected(left, rates, max(0.0, rolls))[OTHER]
        ceiling = round(left[STAR] + left[WISH] + likely_other)
        return Outlook(min(round(expected), ceiling), ceiling, True)

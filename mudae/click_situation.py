"""The roll behind a kakera click, held until its payout is logged.

Mudae's payout message names the colour and the amount but not the character's
keys, starwish or perk 8, and those decide what it should have paid. The
reactor notes them when it clicks; the bridge takes them when it logs the
earning. Nothing here is saved.
"""

from __future__ import annotations

import time
from collections import deque
from typing import Any

# A payout lands within seconds; anything older belongs to a lost click.
_TTL_SEC = 60.0
_pending: deque[tuple[float, str, dict[str, Any]]] = deque(maxlen=20)


def situation_from_roll(fields: dict[str, Any]) -> dict[str, Any]:
    """What :class:`macro.kakera_value.RollContext` needs, from a parsed roll."""
    levels = [
        int(k.get("level") or 0)
        for k in fields.get("keys") or []
        if isinstance(k, dict)
    ]
    return {
        "keys": max(levels, default=0),
        "starwish": bool(fields.get("starwish")),
        "perk8": bool(fields.get("perk_8")),
        "starwish_share": bool(fields.get("starwish_share")),
    }


def note_click(colour: str, fields: dict[str, Any], *, now: float | None = None) -> None:
    stamp = time.monotonic() if now is None else now
    _pending.append((stamp, colour, situation_from_roll(fields)))


def forget_click(colour: str) -> None:
    """The newest click of this colour did not go through."""
    for item in reversed(list(_pending)):
        if item[1] == colour:
            _pending.remove(item)
            return


def take_click(colour: str, *, now: float | None = None) -> dict[str, Any] | None:
    """The oldest fresh click of this colour, once."""
    stamp = time.monotonic() if now is None else now
    for item in list(_pending):
        if stamp - item[0] > _TTL_SEC:
            _pending.remove(item)
        elif item[1] == colour:
            _pending.remove(item)
            return item[2]
    return None


def reset() -> None:
    _pending.clear()

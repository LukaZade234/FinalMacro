"""Parse the three replies the kakera investor plans from.

``$k`` lists the balance and the seven badges, ``$kt`` the tower and ``$lk``
the kakera loots. All three are embeds with no plain content, and none was
recognised before: ``$k`` even read as a character claim, because it is full of
bold names.

Prices are kept as Mudae prints them. A server can change them (``$badgevalue``,
``$towervalue``), so the planner works from these rather than from a table.
"""

from __future__ import annotations

import re
from typing import Any

from mudae.types import MessageKind, ParseResult

BADGES = ("bronze", "silver", "gold", "sapphire", "ruby", "emerald", "diamond")
_ROMAN = {"0": 0, "I": 1, "II": 2, "III": 3, "IV": 4}
_KAKERA = r"\*\*([\d,]+)\*\*\s*<a?:kakera:\d+>"

_BALANCE_RE = re.compile(r"You have\s*" + _KAKERA, re.IGNORECASE)
_BADGE_RE = re.compile(
    r"\*\*(" + "|".join(BADGES) + r")(?:\s+(IV|I{1,3}|0))?\*\*(?:[^\n]*?Next level:\s*\*\*([\d,]+)\*\*)?",
    re.IGNORECASE,
)
_LEVEL_RE = re.compile(r"Your current level is\s*(?:<a?:tow(\d+):\d+>|\*\*\s*(\d+)\s*\*\*)", re.IGNORECASE)
_TOWERS_RE = re.compile(r"\(\+\s*\*\*([\d,]+)\*\*\s*towers?\)", re.IGNORECASE)
_NEXT_FLOOR_RE = re.compile(r"next level costs\s*" + _KAKERA, re.IGNORECASE)
_PERK_RE = re.compile(r"^(.*?)\[\*\*(\d+)\*\*\]\s*(.*)$", re.MULTILINE)
_LOOT_BALANCE_RE = re.compile(r"^\s*" + _KAKERA + r"\s*$", re.MULTILINE)

# Reward lines on ``$lk``: a reward not won yet has no line at all.
_LOOT_LINES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("rolls_stacked", re.compile(r"Rolls stacked:\s*\*\*([\d,.]+)\*\*", re.IGNORECASE)),
    ("limroul_animanga", re.compile(r"\$limroul limits:\s*\*\*(-?[\d,]+)\*\*", re.IGNORECASE)),
    ("limroul_game", re.compile(r"\$limroul limits:[^\n]*?\$ha,?\s*\*\*(-?[\d,]+)\*\*", re.IGNORECASE)),
    ("protected_wish_odds", re.compile(r"Protected wish:[^\n]*?1/([\d,]+)", re.IGNORECASE)),
    ("mudapins", re.compile(r"Mudapins:\s*\*\*([\d,]+)\*\*", re.IGNORECASE)),
    ("wish_slots", re.compile(r"Wishlist:\s*\*\*\+?([\d,]+)\*\*\s*slots?", re.IGNORECASE)),
    ("rt_hours", re.compile(r"\$rt:\s*\*\*(-?[\d,.]+)h\*\*", re.IGNORECASE)),
    ("permanent_rolls", re.compile(r"\*\*\+?([\d,]+)\*\*\s*permanent rolls?", re.IGNORECASE)),
    ("bku_reset_pct", re.compile(r"\*\*\+?([\d,]+)%\*\*\s*bku reset", re.IGNORECASE)),
    ("star_branches", re.compile(r"\*\*\+?([\d,]+)\*\*\s*star branch", re.IGNORECASE)),
    ("star_wishes", re.compile(r"star branch[^\n]*?\(\*\*\+?([\d,]+)\*\*\s*\$sw", re.IGNORECASE)),
    ("quantity", re.compile(r"Quantity LVL\s*\*\*([\d,]+)\*\*", re.IGNORECASE)),
    ("quality", re.compile(r"Quality LVL\s*\*\*([\d,]+)\*\*", re.IGNORECASE)),
    ("loots_opened", re.compile(r"\$kl usage:\s*\*\*([\d,]+)\*\*", re.IGNORECASE)),
)


def _number(text: str) -> int | float:
    value = float(text.replace(",", ""))
    return int(value) if value.is_integer() else value


def _first(pattern: re.Pattern[str], text: str) -> int | float | None:
    match = pattern.search(text)
    return _number(match.group(1)) if match else None


def invest_kind(text: str) -> MessageKind | None:
    """Which of the three sheets this visible text is, if any."""
    lowered = (text or "").lower()
    if "melt your kakera into power badges" in lowered:
        return MessageKind.KAKERA_BADGES
    if "your current level is" in lowered and "floors of the tower" in lowered:
        return MessageKind.KAKERA_TOWER
    if "$kl usage:" in lowered and "quantity lvl" in lowered:
        return MessageKind.LOOT_PROFILE
    return None


def parse_invest(text: str) -> ParseResult:
    kind = invest_kind(text)
    if kind == MessageKind.KAKERA_BADGES:
        return _parse_badges(text)
    if kind == MessageKind.KAKERA_TOWER:
        return _parse_tower(text)
    return _parse_loots(text)


def _parse_badges(text: str) -> ParseResult:
    levels: dict[str, int] = {}
    prices: dict[str, int | float] = {}
    for name, roman, price in _BADGE_RE.findall(text):
        key = name.lower()
        if key in levels:
            continue
        levels[key] = _ROMAN[roman.upper() or "0"]
        if price:
            prices[key] = _number(price)
    fields: dict[str, Any] = {
        "balance": _first(_BALANCE_RE, text),
        "badges": levels,
        "badge_prices": prices,
    }
    warnings = [f"No {name} badge line" for name in BADGES if name not in levels]
    maxed = sum(level == 4 for level in levels.values())
    return ParseResult(
        kind=MessageKind.KAKERA_BADGES,
        summary=f"$k · {fields['balance'] or 0:,} kakera, {maxed} of {len(BADGES)} badges maxed",
        fields=fields,
        warnings=warnings,
    )


def _parse_tower(text: str) -> ParseResult:
    level = _LEVEL_RE.search(text)
    towers = _first(_TOWERS_RE, text) or 0
    built, gives = [], {}
    for before, perk, given in _PERK_RE.findall(text):
        number = int(perk)
        gives[str(number)] = given.replace("\u200b", "").replace("*", "").strip()
        if "\u2611" in before or "\u2705" in before:
            built.append(number)
    floors = int(level.group(1) or level.group(2)) if level else len(built)
    warnings = []
    if level is None:
        warnings.append("No tower level line")
    elif floors != len(built):
        warnings.append(f"Level says {floors} floors but {len(built)} are ticked")
    fields: dict[str, Any] = {
        "balance": _first(_BALANCE_RE, text),
        "towers": int(towers),
        "built": sorted(built),
        "next_price": _first(_NEXT_FLOOR_RE, text),
        "gives": gives,
    }
    return ParseResult(
        kind=MessageKind.KAKERA_TOWER,
        summary=f"$kt · {fields['towers']} full towers, {len(built)} of 12 floors",
        fields=fields,
        warnings=warnings,
    )


def _parse_loots(text: str) -> ParseResult:
    fields: dict[str, Any] = {"balance": _first(_LOOT_BALANCE_RE, text)}
    for key, pattern in _LOOT_LINES:
        value = _first(pattern, text)
        if value is not None:
            fields[key] = value
    return ParseResult(
        kind=MessageKind.LOOT_PROFILE,
        summary=(
            f"$lk · {fields.get('loots_opened', 0):,} loots, "
            f"quantity {fields.get('quantity', 0)}, quality {fields.get('quality', 0)}"
        ),
        fields=fields,
        warnings=[],
    )

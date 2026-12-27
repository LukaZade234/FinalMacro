"""Can the macro read what it needs? Compares stored sheets with the preset.

Mudae's display settings decide whether a parser can see its input at all.
With one set wrong nothing errors: a field comes back empty and the rule that
needed it quietly stops firing (``docs/PARSED_FIELDS.md`` §A). This turns
that into something the Mudae page and Run can show.

Read-only: it looks at ``$settings`` and ``$ov`` as last fetched and never
sends a command. Statuses:

``bad``     a rule switched on in the preset cannot work
``warn``    differs from what the macro expects, but nothing in use breaks
``unread``  the sheet (or that line of it) has not been read
``ok``
"""

from __future__ import annotations

from typing import Any

from macro.config import MacroConfig

BAD, WARN, UNREAD, OK = "bad", "warn", "unread", "ok"

# The only $rollsleft value the roll parser has been seen working with.
ROLLS_LEFT_ON_ROLL = "below the image"


def _on_off(value: bool) -> str:
    return "on" if value else "off"


def _footer(value: Any, config: MacroConfig, alt: bool) -> tuple[str, str, str, list[str]]:
    if value:
        return OK, "on", "Perk 8 and sphere values are read from it.", []
    if alt:
        return WARN, "off", (
            "The macro reads a character's owner from the footer, so this alt could "
            "mistake an owned character for an unclaimed one on its own rolls."
        ), []
    rules = config.kakera_reaction.in_force()
    why = "Perk-8 characters look like normal ones and sphere values can't be read."
    used = []
    if rules.enabled:
        if rules.perk_8_budget_mode:
            used.append("kakera › smart kakera" if rules.smart else "kakera › perk-8 budget")
            why = "Perk-8 characters look like normal ones, so " + (
                "smart kakera pays full price on them." if rules.smart
                else "the perk-8 budget and power save do nothing."
            )
        if rules.require_perk_8:
            used.append("kakera › only perk 8")
        if rules.min_spheres is not None:
            used.append("kakera › minimum spheres")
    return (BAD if used else WARN), "off", why, used


def _kakera_value(value: Any, config: MacroConfig, alt: bool) -> tuple[str, str, str, list[str]]:
    if value:
        return OK, "shown", "Used by minimum kakera and to pick the best claim.", []
    if alt:
        return WARN, "hidden", "Spare claims are ranked by value, so this alt can't tell which is best.", []
    rules = config.character_claim
    used = []
    if rules.enabled:
        used.append("claims › final hour" if rules.only_final_hour else "claims › best of the rolls")
        if rules.min_kakera is not None:
            used.append("claims › minimum kakera")
    why = "No roll has a value: minimum kakera never triggers, and the macro can't tell which claim is best."
    return (BAD if used else WARN), "hidden", why, used


def _private_wishes(value: Any, config: MacroConfig, alt: bool) -> tuple[str, str, str, list[str]]:
    # One flag per wish kind ("n n n"); a lone yes/no is read as a bool.
    flags = [str(v).lower() for v in value] if isinstance(value, (list, tuple)) else [value]
    hidden = [f for f in flags if f not in ("n", "no", False)]
    if not hidden:
        return OK, "off", "Wish pings show in the channel.", []
    shown = "on" if len(hidden) == len(flags) else "on for some"
    if alt:
        return WARN, shown, "This alt's wishes aren't pinged in the channel. Nothing uses them yet.", []
    rules = config.character_claim
    used = ["claims › wish ping"] if rules.enabled and rules.claim_on_wish_ping else []
    why = "Your wishes aren't pinged in the channel, so the macro never sees one to claim."
    if shown != "on":
        why = "Some of your wishes aren't pinged in the channel, so the macro never sees those to claim."
    return (BAD if used else WARN), shown, why, used


def _rolls_left(value: Any, _config: MacroConfig, _alt: bool) -> tuple[str, str, str, list[str]]:
    if str(value).strip().lower() == ROLLS_LEFT_ON_ROLL:
        return OK, ROLLS_LEFT_ON_ROLL, "The last-rolls warning is read from the roll.", []
    shown = _on_off(value) if isinstance(value, bool) else str(value)
    return WARN, shown, "The last-rolls warning may not be on the roll. The macro still counts rolls itself.", []


def _letters(value: Any, _config: MacroConfig, _alt: bool) -> tuple[str, str, str, list[str]]:
    if not value:
        return OK, "off", "Buttons look the way the macro expects.", []
    return WARN, "on", "The macro has never been tested with letters on. Clicks may still work.", []


def _claim_spheres(value: Any, _config: MacroConfig, _alt: bool) -> tuple[str, str, str, list[str]]:
    if value:
        return OK, "on", "Spheres earned from claims are counted.", []
    return WARN, "off", "Claim messages hide the spheres they earn, so Statistics misses them.", []


# (field, label, sheet, needs a Mudae admin, check)
CHECKS = (
    ("setfooter", "Roll footer", "ov", False, _footer),
    ("togglekakerarolls", "Kakera value on rolls", "settings", True, _kakera_value),
    ("wishdm", "Private wishes", "ov", False, _private_wishes),
    ("rollsleft", "Rolls-left message", "ov", False, _rolls_left),
    ("toggleletters", "Letters on buttons", "ov", False, _letters),
    ("spheredm", "Spheres on claims", "ov", False, _claim_spheres),
)


def preflight(
    *,
    settings: dict[str, Any] | None,
    ov: dict[str, Any] | None,
    config: MacroConfig,
    alt: bool = False,
) -> dict[str, Any]:
    """Every check with its status, plus counts and the sheets still unread."""
    sheets = {"settings": settings or {}, "ov": ov or {}}
    checks: list[dict[str, Any]] = []
    for key, label, sheet, admin, check in CHECKS:
        value = sheets[sheet].get(key)
        if value is None or value == "" or value == []:
            status, shown, used = UNREAD, "not read", []
            why = (
                f"${sheet} was read, but this line wasn't in it. Fetch it again."
                if sheets[sheet]
                else f"Fetch ${sheet} to check this."
            )
        else:
            status, shown, why, used = check(value, config, alt)
        checks.append(
            {
                "key": key,
                "label": label,
                "command": f"${key}",
                "sheet": f"${sheet}",
                "status": status,
                "value": shown,
                "why": why,
                "used_by": used,
                "admin": admin,
            }
        )
    counts = {s: sum(c["status"] == s for c in checks) for s in (BAD, WARN, UNREAD, OK)}
    unread = [s for s in ("$settings", "$ov") if any(c["status"] == UNREAD and c["sheet"] == s for c in checks)]
    return {"checks": checks, "counts": counts, "unread_sheets": unread}


def feed_lines(report: dict[str, Any]) -> list[tuple[str, str]]:
    """(text, severity) for the Run feed at connect; empty when nothing is wrong."""
    lines = [
        (f"Check: {c['label'].lower()} is {c['value']} ({c['command']}). {c['why']}", "error")
        for c in report["checks"]
        if c["status"] == BAD
    ]
    unread = report["counts"][UNREAD]
    if unread:
        sheets = " and ".join(report["unread_sheets"])
        many = "s" if unread != 1 else ""
        lines.append(
            (f"Check: {unread} setting{many} can't be checked — fetch {sheets} on the Mudae page", "info")
        )
    return lines

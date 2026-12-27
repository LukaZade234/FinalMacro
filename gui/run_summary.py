"""Run-page summary: session haul, daily perk tallies and the last claim.

The Run designs show a "this session" panel (kakera / spheres / keys / claims)
plus perk 8 and perk 9 progress. Nothing tracked exactly that shape before, so
this assembles it from what the app already records:

* kakera / sphere / key totals come from the earning logs, filtered to entries
  recorded since the session started;
* claims come from the state's ``claim_lines``, the claim lines of the activity
  log kept for the whole session — there is no dedicated claim log;
* perk 8 lives on the macro state (clicks used against the daily cap);
* perk 9 counts sphere-button clicks today (excluding megasphere), also on
  macro state — bootstrapped from ``sphere_click`` log entries on connect.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any

from mudae import event_log

# macro/post_roll.py logs claims as "Claimed {character} ({winner})".
_CLAIM_LINE = re.compile(r"^claimed\s+(.+?)(?:\s*\(([^)]*)\))?\s*$", re.IGNORECASE)


def _parse_iso(value: Any) -> dt.datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed


# Older rows in a row before the backward walk stops: rows are appended in time
# order, and this covers a few that landed slightly out of it.
_OLDER_ROWS_TO_STOP = 200


def _amount(entry: dict[str, Any]) -> int:
    try:
        return int(entry.get("amount") or 0)
    except (TypeError, ValueError):
        return 0


class _RunningTotal:
    """Sum of ``amount`` over the rows of one log that ``position`` puts in a window.

    The Run page asks every second while the log holds months of rows. The
    first ask walks back from the newest row and stops once it is past the
    window; later asks add only the rows appended since.

    ``position(row)`` is -1 for a row before the window, 0 for one in it, and
    ``None`` for one to ignore.
    """

    def __init__(self) -> None:
        self._window: Any = None
        self._count = 0
        self._last: Any = None
        self._total = 0

    def total(self, rows: list[dict[str, Any]], window: Any, position: Any) -> int:
        try:
            return self._update(rows, window, position)
        except IndexError:
            # The log was reloaded shorter mid-walk: start over next time.
            self.__init__()
            return 0

    def _update(self, rows: list[dict[str, Any]], window: Any, position: Any) -> int:
        count = len(rows)  # rows may be appended from another thread
        same = (
            window == self._window
            and 0 < self._count <= count
            # A reload or replace swaps in new row objects.
            and rows[self._count - 1] is self._last
        )
        if same:
            self._total += sum(_amount(row) for row in rows[self._count : count] if position(row) == 0)
        else:
            self._window, self._total = window, 0
            older = 0
            for index in range(count - 1, -1, -1):
                where = position(rows[index])
                if where == 0:
                    self._total += _amount(rows[index])
                    older = 0
                elif where is not None:
                    older += 1
                    if older >= _OLDER_ROWS_TO_STOP:
                        break
        self._count = count
        self._last = rows[count - 1] if count else None
        return self._total


_totals: dict[str, _RunningTotal] = {}


def _session_total(kind: str, since: dt.datetime | None) -> int:
    """Amount logged since the session started (0 when none has)."""
    if since is None:
        return 0

    def position(row: dict[str, Any]) -> int | None:
        # A row with an unreadable timestamp is ignored rather than counted, so
        # it cannot inflate the session total.
        stamp = _parse_iso(row.get("recorded_at"))
        return None if stamp is None else (0 if stamp >= since else -1)

    return _totals.setdefault(f"session:{kind}", _RunningTotal()).total(
        event_log.events(kind), since, position
    )


def _day_total(kind: str, day: str) -> int:
    def position(row: dict[str, Any]) -> int | None:
        key = str(row.get("date_key") or "")
        return 0 if key == day else (-1 if key and key < day else None)

    return _totals.setdefault(f"day:{kind}", _RunningTotal()).total(
        event_log.events(kind), day, position
    )


def _claims_from_activity(activity_log: list[Any]) -> tuple[int, dict[str, str] | None]:
    """Count claims in the activity log and describe the most recent one."""
    count = 0
    last: dict[str, str] | None = None
    for entry in activity_log:
        to_dict = getattr(entry, "to_dict", None)
        data = to_dict() if callable(to_dict) else dict(entry)
        if data.get("severity") != "claim":
            continue
        match = _CLAIM_LINE.match(str(data.get("text") or "").strip())
        if not match:
            continue
        count += 1
        stamp = _parse_iso(data.get("ts"))
        last = {
            "character": match.group(1).strip(),
            "detail": (match.group(2) or "").strip(),
            "time": stamp.astimezone().strftime("%H:%M:%S") if stamp else "",
        }
    return count, last


def build_run_summary(
    state: Any,
    session_started_at: dt.datetime | None,
    *,
    kakera_rules: Any = None,
    sphere_rules: Any = None,
    force_divorce: dict[str, Any] | None = None,
    smart_kakera: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from macro.perk8_power import power_save_status
    from macro.perk9_threshold import adaptive_status

    now = dt.datetime.now(dt.timezone.utc)
    today_key = now.strftime("%Y-%m-%d")

    claims, last_claim = _claims_from_activity(
        getattr(state, "claim_lines", None) or getattr(state, "activity_log", None) or []
    )

    perk8_max = getattr(state, "perk8_click_max", None)
    perk8_cap = int(perk8_max) if perk8_max else None
    perk8_used = int(getattr(state, "kakera_clicks_today", 0) or 0)
    if perk8_cap is not None and perk8_cap > 0:
        perk8_used = min(perk8_used, perk8_cap)
    elapsed = int((now - session_started_at).total_seconds()) if session_started_at else 0
    sphere_sp = _session_total("sphere", session_started_at)

    return {
        "session": {
            "started_at": session_started_at.isoformat() if session_started_at else None,
            "elapsed_seconds": max(0, elapsed),
            "kakera": _session_total("kakera", session_started_at),
            # Same unit as kakera / keys: sum of logged SP, not the drop count.
            "spheres": sphere_sp,
            "sphere_value": sphere_sp,
            "keys": _session_total("key", session_started_at),
            "claims": claims,
        },
        "today": {
            "kakera": _day_total("kakera", today_key),
            "perk8_used": perk8_used,
            "perk8_max": perk8_cap,
            "perk8_mode": str(getattr(state, "perk8_priority_mode", "") or ""),
            "perk9_used": int(getattr(state, "perk9_clicks_today", 0) or 0),
            "perk9_max": int(getattr(state, "perk9_click_max", 0) or 0) or None,
            # Legacy key — kept so older QML bindings do not break mid-session.
            "perk9_spheres": int(getattr(state, "perk9_clicks_today", 0) or 0),
        },
        "last_claim": last_claim,
        "power_save": power_save_status(state, kakera_rules),
        # Takes the smart saver's place on Run while the preset uses it.
        "smart_kakera": smart_kakera,
        "perk9_adaptive": adaptive_status(state, sphere_rules),
        # The farm's own progress. Its kakera deliberately does *not* get a
        # line of its own in the session haul — a claim is logged as an
        # ordinary kakera event, so it is already inside ``session.kakera``.
        "force_divorce": force_divorce or {"enabled": False},
    }

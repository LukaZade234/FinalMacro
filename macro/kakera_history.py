"""What kakera buttons this account's rolls have shown lately, by hour.

The smart kakera claimer prices power by what is likely to come next, and that
is read off the last days' rolls. One small record per hour is kept (how many
rolls, how many of each button), not one per roll: a heavy day is thousands.
"""

from __future__ import annotations

import datetime as dt
import json
import threading
import time
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

HOUR = 3600
DAY = 86400
KEEP_DAYS = 15
_SAVE_EVERY_SEC = 60.0
DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "kakera_history.json"
_KEY_BANDS = (400, 200, 50, 0)


class ButtonKind(NamedTuple):
    """Everything about a button that changes its worth or its price."""

    colour: str
    keys: int = 0  # highest band reached: 0, 50, 200 or 400
    chaos_key: bool = False
    starwish: bool = False
    perk8: bool = False
    share: bool = False  # shop perk 8's starwish share
    doubled: bool = False  # chaos doubled by shop perk 7

    def code(self) -> str:
        flags = "".join(
            letter
            for letter, on in (
                ("k", self.chaos_key), ("s", self.starwish), ("8", self.perk8),
                ("w", self.share), ("d", self.doubled),
            )
            if on
        )
        return f"{self.colour}|{self.keys}|{flags}"

    @classmethod
    def parse(cls, code: str) -> ButtonKind | None:
        try:
            colour, keys, flags = code.split("|")
            return cls(colour, int(keys), *(letter in flags for letter in "ks8wd"))
        except ValueError:
            return None


def button_emoji(button: dict[str, Any]) -> str:
    emoji = button.get("emoji") or ""
    return str(emoji.get("name") or "") if isinstance(emoji, dict) else str(emoji)


def kind_of(button: dict[str, Any], fields: dict[str, Any]) -> ButtonKind:
    from mudae.buttons import is_doubled_chaos_button

    keys = [k for k in fields.get("keys") or [] if isinstance(k, dict)]
    level = max((int(k.get("level") or 0) for k in keys), default=0)
    colour = button_emoji(button)
    return ButtonKind(
        colour=colour,
        keys=next(band for band in _KEY_BANDS if level >= band),
        chaos_key=any(k.get("type") == "chaos" for k in keys),
        starwish=bool(fields.get("starwish")),
        perk8=bool(fields.get("perk_8")),
        share=bool(fields.get("starwish_share")),
        doubled=is_doubled_chaos_button({"emoji": colour, "style": button.get("style")}),
    )


def kakera_buttons(fields: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        b
        for b in fields.get("buttons") or []
        if isinstance(b, dict) and b.get("is_kakera") and not b.get("disabled")
    ]


@dataclass(frozen=True)
class Window:
    """The last few days, ready to scale: ``count / days`` is a daily rate."""

    days: float
    rolls: int
    buttons: dict[ButtonKind, int]
    perk8_rolls: int  # characters that still had perk 8
    exposure: float  # rolls that could have shown one, weighted by the pool left
    by_hour: dict[int, float]  # hour of the UTC day -> average rolls
    active: tuple[int, ...]  # hours (epoch / 3600) with rolls, oldest first


class KakeraHistory:
    """Hourly counts per ``account:channel``, saved to one small file."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._saved_at = 0.0
        self._dirty = False
        self._data = self._read()
        self.recorded: Counter[str] = Counter()  # rolls since the app started

    def _read(self) -> dict[str, dict[int, dict[str, Any]]]:
        if self._path is None or not self._path.exists():
            return {}
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            return {
                str(key): {
                    int(hour): {"r": int(row["r"]), "s": int(row["s"]), "x": float(row["x"]), "b": dict(row["b"])}
                    for hour, row in hours.items()
                }
                for key, hours in raw.items()
            }
        except (OSError, ValueError, AttributeError, TypeError, KeyError):
            return {}  # only a forecast: it fills again as rolls come in

    def record(
        self,
        key: str,
        fields: dict[str, Any],
        *,
        perk8_open: float = 0.0,
        now: float | None = None,
    ) -> None:
        """Count one roll. ``perk8_open`` is the share of the perk-8 pool not
        rolled yet today, or 0 once the daily clicks are used."""
        stamp = time.time() if now is None else now
        hour = int(stamp // HOUR)
        with self._lock:
            hours = self._data.setdefault(key, {})
            row = hours.setdefault(hour, {"r": 0, "s": 0, "x": 0.0, "b": {}})
            self.recorded[key] += 1
            row["r"] += 1
            row["s"] += int(bool(fields.get("perk_8")))
            row["x"] = round(row["x"] + max(0.0, perk8_open), 3)
            for button in kakera_buttons(fields):
                code = kind_of(button, fields).code()
                row["b"][code] = row["b"].get(code, 0) + 1
            self._dirty = True
        if stamp - self._saved_at >= _SAVE_EVERY_SEC:
            self._saved_at = stamp
            self.flush()

    def flush(self) -> None:
        if self._path is None or not self._dirty:
            return
        # data/ is synced between machines: keep the hours another one rolled.
        disk = self._read()
        with self._lock:
            for key, hours in disk.items():
                mine = self._data.setdefault(key, {})
                for hour, row in hours.items():
                    if hour not in mine or row["r"] > mine[hour]["r"]:
                        mine[hour] = row
            newest = max((h for hours in self._data.values() for h in hours), default=0)
            for hours in self._data.values():
                for old in [h for h in hours if h < newest - KEEP_DAYS * 24]:
                    del hours[old]
            text = json.dumps(self._data, separators=(",", ":"))
            self._dirty = False
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(self._path)
        except OSError:
            self._dirty = True

    def perk8_rolls_today(self, key: str, now: float) -> int:
        start = int(now // DAY) * 24
        with self._lock:
            return sum(int(row["s"]) for hour, row in self._data.get(key, {}).items() if hour >= start)

    def window(self, key: str, now: float, *, days: int) -> Window:
        """The last ``days`` days that had any rolls.

        Days without rolls are skipped, so coming back after a week away still
        plans from how the account normally plays.
        """
        with self._lock:
            hours = {h: r for h, r in self._data.get(key, {}).items() if h * HOUR <= now}
        today = int(now // DAY)
        dates = sorted({h // 24 for h in hours if h // 24 != today}, reverse=True)[:days]
        # The hours before today's elapsed part count on the oldest day, so the
        # window is a whole number of days however late it is now.
        part = (now % DAY) / DAY
        chosen = {h: r for h, r in hours.items() if h // 24 in dates or h // 24 == today}
        length = float(len(dates)) + part
        if len(dates) == days:
            oldest = dates[-1]
            cut = now % DAY // HOUR
            chosen = {h: r for h, r in chosen.items() if h // 24 != oldest or h % 24 >= cut}
            length = float(days)
        elif not dates and hours:
            length = max(1 / 24, (now - min(hours) * HOUR) / DAY)
        buttons: Counter[ButtonKind] = Counter()
        by_hour: Counter[int] = Counter()
        for hour, row in chosen.items():
            by_hour[hour % 24] += row["r"]
            for code, count in row["b"].items():
                kind = ButtonKind.parse(code)
                if kind is not None:
                    buttons[kind] += count
        return Window(
            days=length,
            rolls=sum(by_hour.values()),
            buttons=dict(buttons),
            perk8_rolls=sum(int(r["s"]) for r in chosen.values()),
            exposure=sum(float(r["x"]) for r in chosen.values()),
            by_hour={h: n / max(1.0, length) for h, n in by_hour.items()},
            active=tuple(sorted(chosen)),
        )


def utc_day_left(now: float) -> float:
    """Seconds until the daily reset at UTC midnight."""
    return DAY - now % DAY


def iter_hours_left(now: float) -> Iterable[tuple[int, float]]:
    """``(hour of day, share of it left)`` until the daily reset."""
    stamp = dt.datetime.fromtimestamp(now, dt.timezone.utc)
    yield stamp.hour, 1 - (stamp.minute * 60 + stamp.second) / HOUR
    for hour in range(stamp.hour + 1, 24):
        yield hour, 1.0

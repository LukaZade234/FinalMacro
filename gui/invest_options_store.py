"""Advisor › Invest's settings, per ``(account, channel)``.

How much kakera to keep, the server's loot price (no reply prints it), the split
between tower and loots, and a floor order of the user's own. Also where the
tower and loots stood when the split was set, which is what "spent since" is
measured from.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from gui.wishlist_store import scope_key
from macro.invest import Options, parse_order

MAX_KAKERA = 10**12


def _whole(value: Any, low: int, high: int, default: int | None) -> int | None:
    try:
        return max(low, min(high, int(float(value))))
    except (TypeError, ValueError, OverflowError):
        return default


@dataclass
class InvestOptions:
    keep: int = 0
    loot_price: int = 500
    # None: 50% to the tower, 0% once a floor costs ten times as much.
    split: int | None = None
    order: str = ""
    base_floors: int | None = None
    base_loots: int | None = None

    @classmethod
    def from_dict(cls, data: Any) -> InvestOptions:
        data = data if isinstance(data, dict) else {}
        return cls(
            keep=_whole(data.get("keep"), 0, MAX_KAKERA, 0),
            loot_price=_whole(data.get("loot_price"), 1, MAX_KAKERA, 500),
            split=_whole(data.get("split"), 0, 100, None),
            order=" ".join(map(str, parse_order(data.get("order") or ""))),
            base_floors=_whole(data.get("base_floors"), 0, MAX_KAKERA, None),
            base_loots=_whole(data.get("base_loots"), 0, MAX_KAKERA, None),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def for_planner(self) -> Options:
        return Options(
            keep=self.keep,
            loot_price=self.loot_price,
            split=self.split,
            order=tuple(parse_order(self.order)),
            base_floors=self.base_floors,
            base_loots=self.base_loots,
        )


class InvestOptionsStore:
    """Every scope's settings, as one ``settings.json`` key."""

    KEY = "invest_options"

    def __init__(self) -> None:
        self.by_scope: dict[str, InvestOptions] = {}

    def load_from_settings(self, saved: dict[str, Any]) -> None:
        raw = saved.get(self.KEY)
        self.by_scope = {
            str(key): InvestOptions.from_dict(value)
            for key, value in (raw.items() if isinstance(raw, dict) else ())
            if str(key).strip()
        }

    def to_settings_fragment(self) -> dict[str, Any]:
        return {self.KEY: {key: value.to_dict() for key, value in sorted(self.by_scope.items())}}

    def get(self, account_id: str, channel_profile_id: str) -> InvestOptions:
        return self.by_scope.get(scope_key(account_id, channel_profile_id) or "", InvestOptions())

    def set(self, account_id: str, channel_profile_id: str, options: InvestOptions) -> None:
        key = scope_key(account_id, channel_profile_id)
        if key:
            self.by_scope[key] = options

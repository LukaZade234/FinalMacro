"""Macro configuration persisted with GUI settings."""

from __future__ import annotations

import random
from dataclasses import asdict, dataclass, field, replace
from typing import Any

from mudae.constants import KAKERA_EMOJIS


# Kakera button identifiers in value order (purple is free → chaos most valuable).
KAKERA_TYPES: tuple[str, ...] = (
    "kakeraP",  # purple — free reaction
    "kakera",   # blue — default cheap
    "kakeraT",  # teal
    "kakeraG",  # green
    "kakeraY",  # yellow
    "kakeraO",  # orange
    "kakeraR",  # red
    "kakeraW",  # rainbow
    "kakeraL",  # light
    "kakeraD",  # dark
    "kakeraC",  # chaos
)

# Sphere identifiers in value order (no chaos sphere).
SPHERE_COLORS: tuple[str, ...] = (
    "spM",  # megasphere — free roll bonus
    "spP",  # purple — free in $oh
    "spB",  # blue
    "spT",  # teal
    "spG",  # green
    "spY",  # yellow
    "spD",  # dark
    "spL",  # light
    "spO",  # orange
    "spR",  # red (also matches bare ``:sp:`` roll buttons)
    "spW",  # rainbow
)


def _coerce_int_or_none(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n


def _coerce_str_list(value: Any) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    if isinstance(value, list):
        return [str(item) for item in value if str(item).strip()]
    return []


def _coerce_hhmm(value: Any, default: str) -> str:
    from macro.us_schedule import normalize_hhmm

    return normalize_hhmm(value, default)


def _coerce_float_map(value: Any) -> dict[str, float]:
    if not isinstance(value, dict):
        return {}
    out: dict[str, float] = {}
    for key, raw in value.items():
        try:
            number = float(raw)
        except (TypeError, ValueError):
            continue
        if number >= 0:
            out[str(key)] = number
    return out


def _coerce_power_window_hours(value: Any) -> float:
    from macro.perk8_power import clamp_power_window_hours

    if value is None or value == "":
        return 4.0
    return clamp_power_window_hours(value)


@dataclass
class CharacterClaimRules:
    """When to claim a character on a roll.

    Chaos-key / sphere-count requirements are intentionally absent here — those
    are properties of kakera and sphere reactions, not character claims.
    """

    enabled: bool = True
    claim_on_wish_ping: bool = True
    only_final_hour: bool = True
    auto_use_rt: bool = False
    persist_tu_state: bool = False
    min_kakera: int | None = None
    max_claim_rank: int | None = None  # instant claim when claim rank ≤ this value

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> CharacterClaimRules:
        if not data:
            return cls()
        return cls(
            enabled=bool(data.get("enabled", True)),
            claim_on_wish_ping=bool(data.get("claim_on_wish_ping", True)),
            only_final_hour=bool(data.get("only_final_hour", True)),
            auto_use_rt=bool(data.get("auto_use_rt", False)),
            persist_tu_state=bool(data.get("persist_tu_state", False)),
            min_kakera=_coerce_int_or_none(data.get("min_kakera")),
            max_claim_rank=_coerce_int_or_none(data.get("max_claim_rank")),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class LowPowerOverride:
    """When power drops below ``below_percent``, restrict kakera click filter."""

    below_percent: int = 30
    types_allowed: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> LowPowerOverride:
        if not data:
            return cls()
        return cls(
            below_percent=int(data.get("below_percent", 30)),
            types_allowed=_coerce_str_list(data.get("types_allowed")),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class KakeraReactionRules:
    """When to click kakera buttons on rolled characters."""

    enabled: bool = False
    types_allowed: list[str] = field(default_factory=list)
    require_chaos_key: bool = False
    # Kakera types that ignore the chaos-key requirement (purple is free by default).
    require_chaos_key_bypass_types: list[str] = field(default_factory=lambda: ["kakeraP"])
    require_perk_8: bool = False
    min_spheres: int | None = None
    low_power: LowPowerOverride | None = None
    perk_8_budget_mode: bool = False
    # When budget mode is on: True = hold normal kakera for perk-8 (current
    # default). False = perk-8 still uses perk-8 colours, but other rolls
    # click as they appear.
    perk_8_priority: bool = True
    # Colours still clicked on *non*-perk-8 rolls while saving the daily 40.
    # They do not count toward the quota on those rolls (purple is free power
    # as well). The same colours on a perk-8 character always count.
    perk_8_budget_bypass_types: list[str] = field(default_factory=lambda: ["kakeraP"])
    # Color filter for perk-8 characters while budget mode is on (empty = any).
    perk_8_types_allowed: list[str] = field(default_factory=list)
    auto_use_dk: bool = False
    # Optional reserve: bar + $dk so remaining perk-8 clicks could be paid in N hours.
    # Off = old click / $dk rules. On = today-first (unused perk-8 expires at midnight).
    perk_8_power_save: bool = True
    perk_8_power_window_hours: float = 4.0
    # Judge every button by its worth (macro/smart_kakera.py) instead of the
    # lists and reserves above. They stay saved, for when this is turned off.
    smart: bool = False
    smart_never: list[str] = field(default_factory=list)

    def in_force(self) -> KakeraReactionRules:
        """These rules without what smart kakera replaces.

        Budget mode stays on because it is also what tracks the daily perk-8
        clicks; nothing is held back for them here.
        """
        if not self.smart:
            return self
        return KakeraReactionRules(
            enabled=self.enabled,
            perk_8_budget_mode=True,
            perk_8_priority=False,
            # Only perk-8 rolls use the daily clicks.
            perk_8_budget_bypass_types=list(KAKERA_EMOJIS),
            auto_use_dk=self.auto_use_dk,
            perk_8_power_save=False,
            smart=True,
            smart_never=list(self.smart_never),
        )

    def perk8_priority_on(self) -> bool:
        """True when perk-8 colours are on *and* normal kakera should be held back."""
        return bool(self.perk_8_budget_mode) and bool(self.perk_8_priority)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> KakeraReactionRules:
        if not data:
            return cls()
        lp_raw = data.get("low_power")
        low_power: LowPowerOverride | None = None
        if isinstance(lp_raw, dict):
            low_power = LowPowerOverride.from_dict(lp_raw)
        return cls(
            enabled=bool(data.get("enabled", False)),
            types_allowed=_coerce_str_list(data.get("types_allowed")),
            require_chaos_key=bool(data.get("require_chaos_key", False)),
            require_chaos_key_bypass_types=_coerce_str_list(
                data.get("require_chaos_key_bypass_types", ["kakeraP"])
            ),
            require_perk_8=bool(data.get("require_perk_8", False)),
            min_spheres=_coerce_int_or_none(data.get("min_spheres")),
            low_power=low_power,
            perk_8_budget_mode=bool(data.get("perk_8_budget_mode", False)),
            perk_8_priority=bool(data.get("perk_8_priority", True)),
            perk_8_budget_bypass_types=_coerce_str_list(
                data.get("perk_8_budget_bypass_types", ["kakeraP"])
            ),
            perk_8_types_allowed=_coerce_str_list(data.get("perk_8_types_allowed")),
            auto_use_dk=bool(data.get("auto_use_dk", False)),
            perk_8_power_save=bool(data.get("perk_8_power_save", True)),
            perk_8_power_window_hours=_coerce_power_window_hours(
                data.get("perk_8_power_window_hours")
            ),
            smart=bool(data.get("smart", False)),
            smart_never=_coerce_str_list(data.get("smart_never")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "types_allowed": list(self.types_allowed),
            "require_chaos_key": self.require_chaos_key,
            "require_chaos_key_bypass_types": list(self.require_chaos_key_bypass_types),
            "require_perk_8": self.require_perk_8,
            "min_spheres": self.min_spheres,
            "low_power": self.low_power.to_dict() if self.low_power else None,
            "perk_8_budget_mode": self.perk_8_budget_mode,
            "perk_8_priority": self.perk_8_priority,
            "perk_8_budget_bypass_types": list(self.perk_8_budget_bypass_types),
            "perk_8_types_allowed": list(self.perk_8_types_allowed),
            "auto_use_dk": self.auto_use_dk,
            "perk_8_power_save": self.perk_8_power_save,
            "perk_8_power_window_hours": self.perk_8_power_window_hours,
            "smart": self.smart,
            "smart_never": list(self.smart_never),
        }


@dataclass
class UsRollKakeraRules:
    """Kakera clicking policy for rolls added via ``$us`` (not normal hourly rolls)."""

    # When False, ``$us`` rolls use the same kakera rules as normal hourly rolls.
    override: bool = False
    # When override is True, skip all kakera on ``$us`` rolls.
    skip_kakera: bool = False
    types_allowed: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> UsRollKakeraRules:
        if not data:
            return cls()
        if "override" in data or "skip_kakera" in data:
            return cls(
                override=bool(data.get("override", False)),
                skip_kakera=bool(data.get("skip_kakera", False)),
                types_allowed=_coerce_str_list(data.get("types_allowed")),
            )
        # Legacy ``mode`` field migration.
        mode = str(data.get("mode", "normal")).strip().lower()
        if mode == "none":
            return cls(override=True, skip_kakera=True)
        if mode == "selected":
            return cls(
                override=True,
                types_allowed=_coerce_str_list(data.get("types_allowed")),
            )
        return cls()

    def to_dict(self) -> dict[str, Any]:
        return {
            "override": self.override,
            "skip_kakera": self.skip_kakera,
            "types_allowed": list(self.types_allowed),
        }


@dataclass
class ForceDivorceRules:
    """Settings for the force-divorce farm (started from the Run page).

    Deliberately one field. The target is read from ``$mmk=`` once a day and is
    always the harem's most valuable character, so the only thing worth
    configuring is a name to fall back on when that read fails or when a
    different character should be farmed.
    """

    # Blank means "whatever tops $mmk=", which is the normal case.
    target_override: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> ForceDivorceRules:
        if not data:
            return cls()
        return cls(target_override=str(data.get("target_override") or "").strip())

    def to_dict(self) -> dict[str, Any]:
        return {"target_override": self.target_override}


# Mudae's own ceiling on one ``$kl`` command.
KL_MAX_BATCH = 12_000

# "$us N": N can be 20 plus 1% of the stack, and never adds more than 100 (a
# bigger N is accepted, but only 100 are added).
US_BASE_REQUEST = 20
US_MAX_REQUEST = 100


def us_request_cap(stack: float) -> int:
    """The most rolls Mudae adds for one ``$us N`` with this many stacked."""
    return min(US_MAX_REQUEST, US_BASE_REQUEST + int(max(0.0, float(stack)) // 100))


# When automatic ``$kl`` runs (see `macro/roll_cycle.py` › auto kakera loot).
KL_AUTO_DAILY = "daily"    # once per UTC day, after that day's minigames and first rolls
KL_AUTO_HOURLY = "hourly"  # after every hourly roll session
KL_AUTO_MODES = (KL_AUTO_DAILY, KL_AUTO_HOURLY)


@dataclass
class KakeraLootRules:
    """``$kl`` settings — the Run page's button, and the automatic run.

    ``loot_value`` is the kakera one loot costs (500 unless Mudae's loot value
    has been changed); ``batch`` is how many loots each ``$kl`` command buys.
    A run stops once the balance cannot pay for a whole batch.

    ``auto`` spends kakera on ``$kl`` without a click, from the hourly roll
    loop (normal and force-divorce, never ``$us`` mode), at the end of an hour's
    rolling: ``auto_mode`` ``daily`` once per UTC day, ``hourly`` every hour.
    """

    loot_value: int = 500
    batch: int = KL_MAX_BATCH
    auto: bool = False
    auto_mode: str = KL_AUTO_DAILY

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> KakeraLootRules:
        if not data:
            return cls()
        value = _coerce_int_or_none(data.get("loot_value"))
        batch = _coerce_int_or_none(data.get("batch"))
        mode = str(data.get("auto_mode") or KL_AUTO_DAILY).strip().lower()
        return cls(
            loot_value=max(1, value) if value is not None else 500,
            batch=max(1, min(KL_MAX_BATCH, batch)) if batch is not None else KL_MAX_BATCH,
            auto=bool(data.get("auto", False)),
            auto_mode=mode if mode in KL_AUTO_MODES else KL_AUTO_DAILY,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def batch_cost(self) -> int:
        return self.loot_value * self.batch


@dataclass
class SphereReactionRules:
    """When to click sphere buttons (perk 9).

    Chaos keys only affect kakera reaction power — not sphere clicks.
    """

    enabled: bool = False
    types_allowed: list[str] = field(default_factory=list)
    # Budget-aware mode spends the daily perk-9 clicks by expected value instead
    # of a fixed colour list. Empty maps mean "use the shipped defaults" so the
    # user only stores colours they have actually re-measured.
    budget_aware: bool = False
    sphere_frequency: dict[str, float] = field(default_factory=dict)
    sphere_values: dict[str, float] = field(default_factory=dict)
    expected_daily_opportunities: int = 0

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> SphereReactionRules:
        if not data:
            return cls()
        return cls(
            enabled=bool(data.get("enabled", False)),
            types_allowed=_coerce_str_list(data.get("types_allowed")),
            budget_aware=bool(data.get("budget_aware", False)),
            sphere_frequency=_coerce_float_map(data.get("sphere_frequency")),
            sphere_values=_coerce_float_map(data.get("sphere_values")),
            expected_daily_opportunities=max(
                0, _coerce_int_or_none(data.get("expected_daily_opportunities")) or 0
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MacroConfig:
    roll_command: str = "wa"
    prefix: str = "$"
    roll_delay_sec: float = 0.6
    humanize_roll_delay: bool = False
    roll_delay_jitter_sec: float = 0.4
    claim_expire_sec: int = 45
    # $us mass-roll mode: the most rolls to ask for per "$us N" (Mudae's own cap
    # grows with the stack, see us_request_cap),
    # and how close to the hourly rolls reset (minutes) we refuse to add more
    # $us rolls since a reset would clear them. us_add_delay_sec is how long to
    # wait after sending "$us N" before re-checking $tu, so Mudae has time to
    # register the command (sending follow-ups too fast makes it ignore them).
    us_batch_size: int = US_MAX_REQUEST
    us_reset_margin_minutes: int = 2
    # Seconds to wait after a bare "$us" stack read before sending "$us N".
    us_read_before_add_delay_sec: float = 2.0
    # Seconds to wait for Mudae's tick reaction after "$us N" before falling back
    # to $tu. Also used as the slow-path pause after an unacknowledged add.
    us_add_delay_sec: float = 5.0
    # Seconds to wait after a roll timeout before resuming $us mode.
    us_roll_timeout_retry_sec: float = 5.0
    # Keep draining: pause on power (when that stop is on) and already on
    # reset margin instead of quitting, then resume when kakera is payable.
    # A session roll cap and a local schedule window end are hard stops.
    us_keep_draining: bool = False
    us_stop_on_power_exhausted: bool = False
    # Mudae grants no more keys past 2,200/hour, so $us rolls after that spend
    # the stack for nothing. Only $us gets near it, which is why the toggle
    # lives here and not in the hourly roll rules. Named for the ``us_stop_on_*``
    # family, but the halt is a *pause*: the cap lifts at the hourly reset, so
    # the loop waits it out and resumes rather than stranding the stack.
    us_stop_on_key_limit: bool = False
    us_stop_after_rolls_enabled: bool = False
    us_stop_after_rolls: int = 100
    us_schedule_enabled: bool = False
    us_schedule_start: str = "04:00"
    us_schedule_end: str = "06:00"
    # When enabled, the hourly macro disconnects between roll sessions so mobile
    # Discord notifications are not suppressed. Does not affect $us or minigames.
    notification_mode: bool = False
    us_roll_kakera: UsRollKakeraRules = field(default_factory=UsRollKakeraRules)
    force_divorce: ForceDivorceRules = field(default_factory=ForceDivorceRules)
    kakera_loot: KakeraLootRules = field(default_factory=KakeraLootRules)
    character_claim: CharacterClaimRules = field(default_factory=CharacterClaimRules)
    kakera_reaction: KakeraReactionRules = field(default_factory=KakeraReactionRules)
    sphere_reaction: SphereReactionRules = field(default_factory=SphereReactionRules)

    def normalized_roll_command(self) -> str:
        return self.roll_command.strip().lstrip("$").lower() or "wa"

    def us_batch(self, stack: float) -> int:
        """Rolls to ask for in one ``$us N`` with ``stack`` rolls stacked."""
        return max(1, min(us_request_cap(stack), int(self.us_batch_size), int(stack)))

    def us_add_delay(self) -> float:
        return max(2.0, float(self.us_add_delay_sec))

    def us_read_before_add_delay(self) -> float:
        return max(2.0, float(self.us_read_before_add_delay_sec))

    def us_roll_timeout_retry_delay(self) -> float:
        return max(2.0, float(self.us_roll_timeout_retry_sec))

    def us_kakera_colours(self, *, perk8: bool = False) -> set[str] | None:
        """Colours that may be clicked on ``$us`` rolls; ``None`` for no limit."""
        policy = self.us_roll_kakera
        if not policy.override:
            return None
        if policy.skip_kakera:
            return set()
        if perk8 and self.kakera_reaction.smart:
            return None
        return {*policy.types_allowed, "kakeraP"} if policy.types_allowed else None

    def kakera_rules_for_roll(self, *, us_roll: bool, perk8: bool = False) -> KakeraReactionRules:
        """Effective kakera rules for a roll (normal hourly vs ``$us``-added).

        A character has perk 8 only on its first roll of the day, so with smart
        kakera the ``$us`` colour list doesn't hold there: what it blocks is
        gone for the day (2026-12-29: a light and a chaos lost to it).
        """
        base = self.kakera_reaction
        if not us_roll:
            return base
        policy = self.us_roll_kakera
        if not policy.override:
            return base
        if policy.skip_kakera:
            return KakeraReactionRules(enabled=False)
        us_types = list(policy.types_allowed)
        if base.smart and perk8:
            return base
        if base.smart:
            # The $us list still decides which colours may be clicked there.
            never = set(base.smart_never)
            if us_types:
                never |= set(KAKERA_EMOJIS) - set(us_types)
            return replace(base, smart_never=sorted(never - {"kakeraP"}))
        if us_types:
            # $us colors restrict non–perk-8 rolls; perk-8 characters still use the
            # Reactions-tab perk-8 color list (see ``passes_kakera_reaction``).
            return KakeraReactionRules(
                enabled=base.enabled,
                types_allowed=us_types,
                require_chaos_key=base.require_chaos_key,
                require_chaos_key_bypass_types=list(base.require_chaos_key_bypass_types),
                require_perk_8=base.require_perk_8,
                min_spheres=base.min_spheres,
                low_power=None,
                perk_8_budget_mode=base.perk_8_budget_mode,
                perk_8_priority=base.perk_8_priority,
                perk_8_budget_bypass_types=list(base.perk_8_budget_bypass_types),
                perk_8_types_allowed=list(base.perk_8_types_allowed),
                auto_use_dk=base.auto_use_dk,
                perk_8_power_save=base.perk_8_power_save,
                perk_8_power_window_hours=base.perk_8_power_window_hours,
            )
        return KakeraReactionRules(
            enabled=base.enabled,
            types_allowed=[],
            require_chaos_key=base.require_chaos_key,
            require_chaos_key_bypass_types=list(base.require_chaos_key_bypass_types),
            require_perk_8=base.require_perk_8,
            min_spheres=base.min_spheres,
            low_power=base.low_power,
            perk_8_budget_mode=base.perk_8_budget_mode,
            perk_8_priority=base.perk_8_priority,
            perk_8_budget_bypass_types=list(base.perk_8_budget_bypass_types),
            perk_8_types_allowed=list(base.perk_8_types_allowed),
            auto_use_dk=base.auto_use_dk,
            perk_8_power_save=base.perk_8_power_save,
            perk_8_power_window_hours=base.perk_8_power_window_hours,
        )

    def roll_delay(self) -> float:
        base = max(float(self.roll_delay_sec), 0.6)
        if not self.humanize_roll_delay:
            return base
        jitter = max(0.0, float(self.roll_delay_jitter_sec))
        if jitter <= 0:
            return base
        return base + random.uniform(0.0, jitter)

    # --- legacy shims (read-only access for older callers) ---
    @property
    def auto_claim_wish(self) -> bool:
        return self.character_claim.claim_on_wish_ping

    @property
    def claim_best_at_claim_reset(self) -> bool:
        return self.character_claim.enabled

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> MacroConfig:
        if not data:
            return cls()

        character_raw = data.get("character_claim")
        kakera_raw = data.get("kakera_reaction")
        sphere_raw = data.get("sphere_reaction")
        us_kakera_raw = data.get("us_roll_kakera")

        character_claim = CharacterClaimRules.from_dict(
            character_raw if isinstance(character_raw, dict) else None
        )
        kakera_reaction = KakeraReactionRules.from_dict(
            kakera_raw if isinstance(kakera_raw, dict) else None
        )
        sphere_reaction = SphereReactionRules.from_dict(
            sphere_raw if isinstance(sphere_raw, dict) else None
        )
        us_roll_kakera = UsRollKakeraRules.from_dict(
            us_kakera_raw if isinstance(us_kakera_raw, dict) else None
        )

        # Legacy migration: flat booleans → CharacterClaimRules.
        if not isinstance(character_raw, dict):
            legacy_auto_claim = data.get("auto_claim")
            wish = data.get("auto_claim_wish")
            best_at_reset = data.get("claim_best_at_claim_reset")
            if best_at_reset is None and legacy_auto_claim is not None:
                best_at_reset = legacy_auto_claim
            if wish is not None:
                character_claim.claim_on_wish_ping = bool(wish)
            if best_at_reset is not None:
                character_claim.enabled = bool(best_at_reset)
            character_claim.only_final_hour = True

        return cls(
            roll_command=str(data.get("roll_command", "wa")),
            prefix=str(data.get("prefix", "$")),
            roll_delay_sec=float(data.get("roll_delay_sec", 0.6)),
            humanize_roll_delay=bool(data.get("humanize_roll_delay", False)),
            roll_delay_jitter_sec=float(data.get("roll_delay_jitter_sec", 0.4)),
            claim_expire_sec=int(data.get("claim_expire_sec", 45)),
            us_batch_size=int(data.get("us_batch_size", US_MAX_REQUEST)),
            us_reset_margin_minutes=int(data.get("us_reset_margin_minutes", 2)),
            us_read_before_add_delay_sec=float(data.get("us_read_before_add_delay_sec", 2.0)),
            us_add_delay_sec=float(data.get("us_add_delay_sec", 5.0)),
            us_roll_timeout_retry_sec=float(data.get("us_roll_timeout_retry_sec", 5.0)),
            us_keep_draining=bool(data.get("us_keep_draining", False)),
            us_stop_on_power_exhausted=bool(data.get("us_stop_on_power_exhausted", False)),
            us_stop_on_key_limit=bool(data.get("us_stop_on_key_limit", False)),
            us_stop_after_rolls_enabled=bool(
                data.get("us_stop_after_rolls_enabled", False)
            ),
            us_stop_after_rolls=max(1, int(data.get("us_stop_after_rolls", 100) or 100)),
            us_schedule_enabled=bool(data.get("us_schedule_enabled", False)),
            us_schedule_start=_coerce_hhmm(data.get("us_schedule_start"), "04:00"),
            us_schedule_end=_coerce_hhmm(data.get("us_schedule_end"), "06:00"),
            notification_mode=bool(data.get("notification_mode", False)),
            us_roll_kakera=us_roll_kakera,
            force_divorce=ForceDivorceRules.from_dict(data.get("force_divorce")),
            kakera_loot=KakeraLootRules.from_dict(data.get("kakera_loot")),
            character_claim=character_claim,
            kakera_reaction=kakera_reaction,
            sphere_reaction=sphere_reaction,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "roll_command": self.roll_command,
            "prefix": self.prefix,
            "roll_delay_sec": self.roll_delay_sec,
            "humanize_roll_delay": self.humanize_roll_delay,
            "roll_delay_jitter_sec": self.roll_delay_jitter_sec,
            "claim_expire_sec": self.claim_expire_sec,
            "us_batch_size": self.us_batch_size,
            "us_reset_margin_minutes": self.us_reset_margin_minutes,
            "us_read_before_add_delay_sec": self.us_read_before_add_delay_sec,
            "us_add_delay_sec": self.us_add_delay_sec,
            "us_roll_timeout_retry_sec": self.us_roll_timeout_retry_sec,
            "us_keep_draining": self.us_keep_draining,
            "us_stop_on_power_exhausted": self.us_stop_on_power_exhausted,
            "us_stop_on_key_limit": self.us_stop_on_key_limit,
            "us_stop_after_rolls_enabled": self.us_stop_after_rolls_enabled,
            "us_stop_after_rolls": max(1, int(self.us_stop_after_rolls)),
            "us_schedule_enabled": self.us_schedule_enabled,
            "us_schedule_start": _coerce_hhmm(self.us_schedule_start, "04:00"),
            "us_schedule_end": _coerce_hhmm(self.us_schedule_end, "06:00"),
            "notification_mode": self.notification_mode,
            "us_roll_kakera": self.us_roll_kakera.to_dict(),
            "force_divorce": self.force_divorce.to_dict(),
            "kakera_loot": self.kakera_loot.to_dict(),
            "character_claim": self.character_claim.to_dict(),
            "kakera_reaction": self.kakera_reaction.to_dict(),
            "sphere_reaction": self.sphere_reaction.to_dict(),
        }

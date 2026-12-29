"""Roll-cycle macro engine: $tu, roll until stop, then claim best character."""

from __future__ import annotations

import asyncio
import copy
import datetime as dt
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from macro.actions import (
    DiscordActions,
    is_perk6_spawn_parse_result,
    is_roll_parse_result,
    prompt_guard,
)
from macro.activity_log import ActivityLog, ActivitySeverity
from macro.connection_recovery import ConnectionRecovery
from macro.roll_context import RollContext
from macro.roll_scheduler import (
    earliest_wake_seconds,
    seconds_until_rolls_reset,
    seconds_until_rolls_reset_estimate,
    sleep_interruptible,
    wait_for_scheduled_wake,
)
from macro.session_log import SessionLogRecorder
from macro.claim_window import is_final_roll_session_before_claim_reset
from macro import force_divorce
from macro.force_divorce import (
    ForceDivorceRecord,
    ForceDivorceSession,
    harem_holds,
    load_force_divorce_record,
    save_force_divorce_record,
    target_from_harem,
)
from macro.wishlist import normalize_wishlist_name
from macro.config import US_BASE_REQUEST, MacroConfig
from macro.runtime_store import (
    RuntimeRestoreResult,
    apply_to_state,
    can_skip_initial_tu,
    load_runtime_record,
    save_runtime_record,
    snapshot_from_state,
)
from macro.live_clock import remaining_minutes
from macro.maintenance import MaintenanceWatch, format_maintenance_wait
from macro.us_schedule import (
    in_local_window,
    seconds_until_window_end,
    seconds_until_window_start,
)
from macro.us_stop import (
    UsModeStopOptions,
    us_kakera_power_exhausted,
    us_stop_can_pause,
    us_stop_is_key_limit,
    us_stop_from_config,
    us_stop_reason,
    _minimum_kakera_cost,
)
from mudae.discord_errors import is_fatal_runtime_error
from mudae.account_context import username_matches_own
from mudae.clock import utc_now
from mudae.macro_activity import enter_macro_activity, exit_macro_activity
from macro.perk8_daily import Perk8DailyRecord, Perk8PriorityMode, mudae_daily_date
from macro.kakera_reactor import KakeraReactor
from macro.chaos_followup import chaos_extra_rolls, merge_tu_hourly_rolls
from macro.perk8_runtime import Perk8Runtime
from macro.perk9_runtime import Perk9Runtime
from macro.post_roll import PostRollHandler, RollRecord
from macro.roll_interrupts import RollInterruptContext, evaluate_claim_trigger
from macro.roll_stop import ROLLS_LEFT_STOP, RollStopTracker
from macro.rt_manager import should_stop_after_wish_claim
from macro.reaction_power import sync_reaction_power_fields
from macro.dk_manager import sync_dk_fields_from_tu
from macro.sphere_reactor import SphereReactor
from macro.state import AccountState, MacroPhase
from mudae.parsers.us import is_us_stack_response, parse_us_stacked
from mudae.parsers.pipeline import parse_mudae_message
from mudae.live_feed import format_roll_line
from mudae.types import MessageKind
from mudae.buttons import is_kakera_button, is_sphere_button

# Stop $us mode after this many consecutive "$us N" sends fail to register
# (Mudae ignores rapid follow-ups, so the usable roll count never rises).
_MAX_FAILED_US_ADDS = 3
# Stop $us mode after this many consecutive roll timeouts (no embed arrived).
_MAX_ROLL_TIMEOUT_RETRIES = 5
# After this many consecutive roll timeouts, force a Discord reconnect.
_ROLL_TIMEOUT_RECONNECT_AFTER = 2

# Timing knobs shared by the roll loops (seconds).
_COMMAND_SETTLE_SEC = 2.5  # pause after $tu before polling for the reply
_RESPONSE_TIMEOUT_SEC = 12.0  # max wait for a $tu / $ohu8 / $us text reply
# Progressive waits for a missed roll embed; resend the roll command between stages.
_ROLL_EMBED_TIMEOUTS_SEC = (5.0, 10.0, 25.0)
# Notification-mode reconnect after an hourly wait. One failure used to end
# the farm; try again before stopping.
_NOTIFY_RECONNECT_ATTEMPTS = 3
_NOTIFY_RECONNECT_BACKOFF_SEC = (15.0, 45.0)
_ROLL_EMBED_TIMEOUT_SEC = _ROLL_EMBED_TIMEOUTS_SEC[-1]  # used in timeout log text
_RESET_POLL_SEC = 30.0  # $tu poll interval while paused for the rolls reset ($us mode)
_PERK6_SPAWN_WAIT_SEC = 0.5  # brief poll; queue drain catches late spawns
_PERK6_SPAWN_POLL_SEC = 0.25
_PERK6_POST_SETTLE_SEC = 1.2  # pause after spawn reactions before next roll
_US_ADD_SETTLE_SEC = 1.0  # pause after $us N before the first $wa
# Rolls still unspent at the rolls reset are wiped, so an add bigger than the
# old 20 must be rollable before it. $us rolls run at about 2.1 s each (3 s for
# the slow ones); 4 s leaves room for kakera clicks.
_US_SEC_PER_ROLL = 4.0
# The farm's hunt is cut at the reset anyway, and a few wiped rolls cost less
# than leaving the character out: it plans at close to the real pace. With less
# than this left, adding rolls (the send, the tick, a pause) isn't worth it.
_HUNT_SEC_PER_ROLL = 2.5
_HUNT_MIN_WINDOW_SEC = 10.0
# $forcedivorce is a two-step exchange: the command, then a plain "y".
_FORCE_DIVORCE_PROMPT_TIMEOUT_SEC = 12.0
_FORCE_DIVORCE_RESULT_TIMEOUT_SEC = 12.0
# Mudae answers badly when two actions land in the same instant, so every join
# in the farm's handshake -- $mmk= reply -> $forcedivorce -> y -> first roll --
# gets a beat. A live run sent $forcedivorce in the same second as the $mmk=
# reply and never got a confirmation prompt at all.
_FORCE_DIVORCE_STEP_PAUSE_SEC = 1.0
# A batch still rolling when the hour's rolls reset stops just short of it:
# the old pool's leftovers vanish at the reset anyway, and every roll after it
# is the *new* hour's, spent on a stale count and before the reset's own
# steps ($tu, the force-divorce step, the alts' $tu). In the final roll hour it
# stops earlier, so the end-of-batch claims (the main's, then the alts') land
# before the claim slot resets with them.
_RESET_CUT_SEC = 3.0
_RESET_CUT_FINAL_SEC = 20.0
# After the cut, ask $tu this long past the estimated reset.
_RESET_CUT_TU_PAD_SEC = 3.0
# Automatic $kl stops this long before the next rolls reset, so the next
# hour's session starts on time; it does not start with less than the minimum
# window left (a $ku plus one 20 s-cooldown batch and its reply).
_AUTO_KL_RESET_MARGIN_SEC = 90.0
_AUTO_KL_MIN_WINDOW_SEC = 60.0
# The daily run at the top of a cycle goes before this hour's rolls, so it
# leaves them this long before the next reset.
_AUTO_KL_ROLL_RESERVE_SEC = 600.0
# Key in the account's daily-resets blob for the daily mode's "done today".
_AUTO_KL_DAILY_KEY = "kakera_loot"
# A bare $us that Mudae ignores looks exactly like an empty stack, so the
# farm asks more than once before believing it has nothing to hunt with.
_US_STACK_READ_ATTEMPTS = 3
_US_STACK_RETRY_PAUSE_SEC = 1.0
_HAREM_TIMEOUT_SEC = 12.0

# How long the hourly loop yields to a manually started minigame before giving
# up on the pass. A full $oh/$oc/$oq board is well under a minute, so anything
# past this is a stuck game, not a slow one — and the rolls reset only every
# hour, so waiting a little costs nothing.
MINIGAME_OVERLAP_MAX_SEC = 180.0
# Notification mode keeps the gateway up when the rolls reset is this close:
# a disconnect only to reconnect seconds later for the roll session saves
# nothing and costs a fresh login.
NOTIFICATION_STAY_CONNECTED_SEC = 120.0
MINIGAME_OVERLAP_POLL_SEC = 1.0


def _is_unclaimed_roll(fields: dict[str, Any]) -> bool:
    """A character nobody owns: no kakera or sphere buttons, no perk-6 spawn.

    Checked against 4,289 unclaimed rolls in the session logs (2026-12-26).
    """
    return bool(fields.get("can_claim")) and not fields.get("claimed")


@dataclass
class _RollOutcome:
    """Result of a single roll performed by :meth:`RollCycleEngine._perform_roll`."""

    ok: bool  # roll embed received and processed
    rolls_left: int | None = None
    claimed: bool = False  # a claim was made on this roll via the interrupt path
    stop: bool = False  # caller should stop the *normal* roll loop (interrupt claim)
    roll_limit: bool = False  # Mudae hourly roll limit (no embed)
    embed_timeout: bool = False  # no character embed after the resend ladder


class RollCycleEngine:
    def __init__(
        self,
        actions: DiscordActions,
        config: MacroConfig,
        state: AccountState,
        monitor: Any,
        *,
        on_state: Callable[[], None] | None = None,
        on_keys: Callable[[], None] | None = None,
        on_persist: Callable[[], None] | None = None,
        daily_resets_get: Callable[[], dict[str, Any]] | None = None,
        daily_resets_save: Callable[[dict[str, Any]], None] | None = None,
        notification_disconnect: Callable[[], Any] | None = None,
        notification_reconnect: Callable[[], Any] | None = None,
        account_id: str = "",
        on_priority_pause: Callable[[], Any] | None = None,
        priority_wake_hint: Callable[[], float | None] | None = None,
        play_daily_minigames: Callable[[], Awaitable[dict[str, Any] | None]] | None = None,
        notification_connection_held: Callable[[], bool] | None = None,
        minigames_busy: Callable[[], bool] | None = None,
        wishlist_get: Callable[[], tuple[list[str], list[str]]] | None = None,
        run_kakera_loot: Callable[[Callable[[], float | None]], Awaitable[dict[str, Any] | None]]
        | None = None,
    ) -> None:
        self._actions = actions
        # Multi-account: who to tell when the main leaves kakera for lack of
        # power (``AltKakera.main_power_short``). Set by the bridge while
        # alts run; None leaves the solo path unchanged.
        self.kakera_power_short: Any = None
        # Prices this account's kakera (macro/smart_kakera.py). Set by the
        # bridge; it counts rolls whether or not the preset uses it.
        self.smart_kakera: Any = None
        # Multi-account: awaited once per hourly session, after the main's own
        # $tu and before its first roll, so each alt's $tu (power, claim) is
        # fresh for the batch. Set by the bridge while alts run.
        self.before_roll_batch: Callable[[], Awaitable[None]] | None = None
        # Multi-account claims (macro/alt_claims.py): a roll the main would
        # claim now but has no claim for; and the batch end, after the main's
        # own claim (alts take the best rolls left, then give to the main).
        self.alt_spare_claim: Callable[[RollRecord, str], None] | None = None
        self.alt_batch_end: Callable[[list[RollRecord], bool], Awaitable[None]] | None = None
        # Force-divorce alt cycle (macro/alt_claims.py, bridge): whether an alt
        # can claim the target now; have one claim it (returns who and the
        # payout, or None); and its $give back to the main (True when given).
        self.alt_fd_ready: Callable[[], bool] | None = None
        # A short wait for alts still coming up with the main, before the farm
        # asks what they can do.
        self.alt_fd_settle: Callable[[], Awaitable[None]] | None = None
        # The alts have had their session (own rolls and gives) for the hour
        # that ends then (epoch), so an hour that ends on a claim doesn't give
        # them a second one.
        self._alts_served_until = 0.0
        # They are rolling in an hour the main has no rolls for.
        self._alts_only_hour = False
        self.alt_fd_claim: Callable[[RollRecord], Awaitable[dict[str, Any] | None]] | None = None
        self.alt_fd_return: Callable[[str, str], Awaitable[bool]] | None = None
        # Which alt account a Discord username is (None: not ours), and which
        # alt's harem holds a character (reads their $mmk=; None: none).
        self.alt_account_for: Callable[[str], str | None] | None = None
        self.alt_fd_find: Callable[[str], Awaitable[str | None]] | None = None
        # Alt account id → its Discord user id: the owner a force-divorce
        # prompt names when the main divorces the target from that alt.
        self.alt_user_id: Callable[[str], int | None] | None = None
        self._fd_held_note = ""
        self._config = config
        self._state = state
        self._monitor = monitor
        self._on_state = on_state
        self._on_keys = on_keys
        self._on_persist = on_persist
        self._on_priority_pause = on_priority_pause
        self._priority_wake_hint = priority_wake_hint
        self._play_daily_minigames = play_daily_minigames
        # The Mudae day auto-play has already covered. ``None`` until the first
        # attempt, which is what makes macro start one of the two firing points.
        self._minigames_played_for_day: dt.date | None = None
        # Automatic $kl: the bridge's runner, and why it was switched off for
        # this run (a wrong loot value would otherwise fail every hour).
        self._run_kakera_loot = run_kakera_loot
        self._auto_kl_disabled = ""
        # Set while the force-divorce farm is running. It owns the claim policy
        # for the whole session: nothing but its own target may be claimed.
        self._force_divorce: ForceDivorceSession | None = None
        self._force_divorce_last_skip = ""
        self._notification_connection_held = notification_connection_held
        self._minigames_busy = minigames_busy
        # Live lookup rather than a snapshot, so edits to the wishlist page
        # take effect on the next roll of an already-running session.
        self._wishlist_get = wishlist_get
        self._daily_get = daily_resets_get
        self._daily_save = daily_resets_save
        self._channel_settings: dict[str, Any] = {}
        # ``DiscordActions`` owns the real watch so every command on the account
        # shares one backoff ladder. This stands in when the engine is driven by
        # something else that has no watch of its own.
        self._maintenance_fallback = MaintenanceWatch()
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        # Roll message ids already handled, so a history lookup cannot replay them.
        self._seen_roll_message_ids: set[int] = set()
        self._roll_stop = RollStopTracker()
        self._us_stop = UsModeStopOptions()
        self._us_rolls_done = 0
        self._us_schedule_entered = False
        self._us_schedule_wait_logged = False
        self._us_halt_reason: str | None = None
        self._waiting_for_hourly_refill = False
        # Set when the last hourly batch stopped at the rolls reset.
        self._batch_cut_at_reset = False
        self._activity = ActivityLog(self._state, on_update=self._notify)
        self._session: SessionLogRecorder | None = None
        self._final_roll_session = False
        self._ctx = RollContext(
            actions=actions,
            config=config,
            state=state,
            monitor=monitor,
            stop=self._stop,
            account_id=account_id,
            log=self._log,
            log_debug=self._log_debug,
            notify=self._notify,
            sleep=self._sleep,
        )
        self._recovery = ConnectionRecovery(
            self._ctx,
            notification_disconnect=notification_disconnect,
            notification_reconnect=notification_reconnect,
        )
        self._perk8 = Perk8Runtime(
            self._ctx,
            daily_get=daily_resets_get,
            daily_save=daily_resets_save,
            on_busy=lambda: self._set_phase(MacroPhase.CHECKING_TU),
            on_idle=lambda: self._set_phase(MacroPhase.IDLE),
            response_timeout_sec=_RESPONSE_TIMEOUT_SEC,
        )
        self._perk9 = Perk9Runtime(
            self._ctx,
            daily_get=daily_resets_get,
            daily_save=daily_resets_save,
            on_busy=lambda: self._set_phase(MacroPhase.CHECKING_TU),
            on_idle=lambda: self._set_phase(MacroPhase.IDLE),
            response_timeout_sec=_RESPONSE_TIMEOUT_SEC,
        )

    def _set_phase(self, phase: MacroPhase) -> None:
        self._state.phase = phase

    @property
    def _pending_perk8_refresh(self) -> bool:
        return self._perk8.pending

    @_pending_perk8_refresh.setter
    def _pending_perk8_refresh(self, value: bool) -> None:
        if value:
            self._perk8.mark_pending()
        else:
            self._perk8.clear_pending()

    async def _sleep(self, seconds: float) -> None:
        # Routed through this module so tests patching ``macro.roll_cycle.asyncio``
        # still intercept waits taken inside extracted subsystems.
        await asyncio.sleep(seconds)

    def _notify(self) -> None:
        if not self._on_state:
            return
        try:
            self._on_state()
        except RuntimeError:
            # GUI may already be torn down while a macro task finishes.
            pass

    def _notify_keys(self) -> None:
        if self._on_keys:
            self._on_keys()

    def _persist(self) -> None:
        if self._on_persist:
            self._on_persist()

    def _persist_tu_state_enabled(self) -> bool:
        return bool(self._config.character_claim.persist_tu_state)

    def _save_runtime_state(self) -> None:
        if not self._daily_get or not self._daily_save:
            return
        daily = self._daily_get()
        record = snapshot_from_state(
            self._state,
            settings=self._channel_settings,
        )
        self._daily_save(save_runtime_record(daily, record))
        self._persist()

    def _restore_runtime_state(self) -> RuntimeRestoreResult:
        if not self._persist_tu_state_enabled() or not self._daily_get:
            return RuntimeRestoreResult(False, True, "persist disabled")
        record = load_runtime_record(self._daily_get())
        result = apply_to_state(
            self._state,
            record,
            settings=self._channel_settings,
        )
        if result.applied:
            self._sync_claim_window_from_tu()
        return result

    def _rolls_reset_is_near(self) -> bool:
        """The hourly rolls reset is too close to be worth disconnecting for."""
        if self._state.rolls_reset_minutes is None:
            return False
        return self._seconds_until_rolls_reset() <= NOTIFICATION_STAY_CONNECTED_SEC

    async def _release_connection_for_notifications(self) -> bool:
        return await self._recovery.release_for_notifications()

    async def _restore_connection_for_notifications(self) -> bool:
        return await self._recovery.restore_for_notifications()

    async def _restore_connection_or_retry(self, *, where: str) -> bool:
        """Reconnect for the next roll session, backing off before giving up.

        A single failed reconnect after the hourly wait used to end the farm.
        Scheduled work already defers; this is the same idea on the path that
        was stopping.
        """
        for attempt in range(1, _NOTIFY_RECONNECT_ATTEMPTS + 1):
            if self._stop.is_set():
                return False
            if await self._restore_connection_for_notifications():
                if attempt > 1:
                    self._log(f"Notification mode: reconnected ({where})")
                return True
            if self._stop.is_set():
                return False  # stopped meanwhile: a refused token isn't retried
            if attempt >= _NOTIFY_RECONNECT_ATTEMPTS:
                self._log("Notification mode: reconnect failed — stopping")
                return False
            pause = _NOTIFY_RECONNECT_BACKOFF_SEC[attempt - 1]
            self._log(
                f"Notification mode: reconnect failed — retrying in {pause:g}s "
                f"({attempt}/{_NOTIFY_RECONNECT_ATTEMPTS}, {where})"
            )
            if not await self._sleep_interruptible(pause):
                return False
        return False

    def _log(self, text: str) -> None:
        self._activity.write(text)

    def write_activity(
        self,
        text: str,
        *,
        severity: ActivitySeverity | None = None,
    ) -> None:
        self._activity.write(text, severity=severity)

    def _log_debug(self, text: str) -> None:
        self._activity.debug(text)

    @property
    def _maintenance(self) -> MaintenanceWatch:
        return getattr(self._actions, "maintenance", None) or self._maintenance_fallback

    async def _maintenance_halt(self, label: str) -> str:
        """Wait out a Mudae reboot after a command came back "under maintenance".

        Returns ``""`` when no outage was seen (the caller's own failure
        handling applies), ``"retry"`` after pausing so the caller can try the
        step again, or ``"stop"`` when the backoff ladder is spent — or the
        user stopped the macro during the pause.

        Every command shares one ladder, so an outage first noticed on ``$ohu``
        and then on a roll keeps counting up instead of restarting at five
        minutes.
        """
        watch = self._maintenance
        if not watch.pending:
            return ""
        watch.clear()
        note = ""
        if watch.minutes is not None:
            note = f" (Mudae says ~{watch.minutes} min"
            note += f", {watch.reason})" if watch.reason else ")"
        wait = watch.next_wait_seconds()
        if wait is None:
            self._log(
                f"{label}: Mudae still under maintenance after "
                f"{watch.attempts} retries — stopping"
            )
            return "stop"
        self._log(
            f"{label}: Mudae is under maintenance{note} — waiting "
            f"{format_maintenance_wait(wait)} before retry {watch.attempts}"
        )
        self._state.phase = MacroPhase.IDLE
        self._notify()
        return "retry" if await self._sleep_interruptible(wait) else "stop"

    async def _force_discord_reconnect(self) -> bool:
        return await self._recovery.force_reconnect()

    async def _recover_transient_connection(
        self,
        exc: BaseException,
        *,
        label: str,
        recoveries: int,
    ) -> int | None:
        return await self._recovery.recover_transient(
            exc,
            label=label,
            recoveries=recoveries,
        )

    async def _send_command_with_reconnect(
        self,
        command: str,
        *,
        label: str,
    ) -> int | None:
        return await self._recovery.send_command_with_reconnect(command, label=label)

    def begin_session(self, mode: str, meta: dict[str, Any]) -> None:
        if self._session and self._session.active:
            self._finish_session("replaced")
        self._session = SessionLogRecorder()
        self._session.start(mode=mode, **meta)
        self._activity.set_session(self._session)
        self._activity.clear()
        channel = meta.get("channel") or "?"
        preset = meta.get("preset") or "?"
        account = meta.get("account") or "?"
        self._log(
            f"Session started · {mode} · {account} · {preset} · {channel}"
        )

    def _finish_session(self, reason: str) -> None:
        from mudae.chaos_capture import close_open_window

        close_open_window("session_end")
        if not self._session or not self._session.active:
            return
        self._activity.write(f"Session ending ({reason})")
        path = self._session.finish(reason)
        self._activity.set_session(None)
        self._session = None
        if path is not None:
            self._log(f"Session log saved: {path.name}")
            self._log_debug(f"session file: {path}")
            self._log_debug(f"session text: {path.with_suffix('.log')}")

    def end_session(self, reason: str) -> None:
        self._finish_session(reason)

    def _sync_roll_stop_config(self) -> None:
        self._roll_stop.threshold = ROLLS_LEFT_STOP
        self._roll_stop.tail_count = ROLLS_LEFT_STOP

    def _load_force_divorce_record(self) -> ForceDivorceRecord:
        try:
            return load_force_divorce_record(self._get_daily_resets())
        except Exception:
            return ForceDivorceRecord()

    @property
    def force_divorce_active(self) -> bool:
        return self._force_divorce is not None and self._force_divorce.active

    def _main_fd_slot(self) -> bool:
        """The main can claim the farm's target itself: a claim, or its ``$rt``."""
        if self._state.claim_available is True:
            return True
        return bool(self._config.character_claim.auto_use_rt) and self._state.rt_available is True

    def _alt_fd_ready(self) -> bool:
        if self.alt_fd_ready is None:
            return False
        try:
            return bool(self.alt_fd_ready())
        except Exception:  # noqa: BLE001 - alts must not stop the farm
            return False

    def _save_force_divorce_record(self, target: str, *, owned: bool, held_by: str = "") -> None:
        """Remember whether the farm's character is currently ours.

        Written at both edges of the exposure window — the moment a divorce
        lands, and the moment the claim comes back — so a restart in between
        can tell that the character is still out there.
        """
        try:
            record = ForceDivorceRecord(
                target=str(target or ""),
                owned=bool(owned),
                held_by="" if owned else str(held_by or ""),
                updated_at=utc_now().isoformat(),
            )
            self._save_daily_resets(
                save_force_divorce_record(self._get_daily_resets(), record)
            )
        except Exception as exc:  # never lose a claim over bookkeeping
            self._log_debug(f"$forcedivorce: could not save state ({exc})")

    async def _refresh_force_divorce_target(self) -> bool:
        """Read ``$mmk=`` and take the top row as the farm's target.

        ``$mmk=`` sorts the harem by kakera value, so the answer is row 0 of
        page 1 and no paging is needed. Once a day is enough — the ordering
        does not move while the farm is the only thing claiming.
        """
        session = self._force_divorce
        if session is None:
            return False
        self._log("$forcedivorce: reading $mmk= for the most valuable character")
        message_id = await self._send_command_with_reconnect("mmk=", label="$mmk")
        if message_id is None:
            self._log("$forcedivorce: could not send $mmk= — no target")
            return False
        parsed = await self._actions.wait_for_harem(timeout=_HAREM_TIMEOUT_SEC)
        if parsed is None:
            self._log(
                f"$forcedivorce: no $mmk= reply within {_HAREM_TIMEOUT_SEC:g}s — no target"
            )
            return False
        owner = parsed.fields.get("owner")
        if owner and not username_matches_own(str(owner), self._state.own_usernames):
            # Somebody else's harem answered first. Farming from it would
            # divorce a character we do not own.
            self._log(f"$forcedivorce: that harem belongs to {owner}, not us — ignored")
            return False
        # A character this macro divorced and never claimed back is not in the
        # harem, so ``$mmk=`` now tops out at somebody *else*. Taking that name
        # would divorce a second character and leave two of the account's most
        # valuable sitting unowned. The saved record is what catches it.
        record = self._load_force_divorce_record()
        if record.held and not harem_holds(parsed.fields, record.target):
            # An alt claimed it on an alt cycle and the app stopped before the
            # $give back. Not exposed — but not the main's, so nothing may be
            # divorced until it is given back.
            session.set_target(record.target, day=str(mudae_daily_date(utc_now())))
            session.note_held(record.held_by)
            session.alt_cycles -= 1  # not a new cycle, one carried over
            self._log(
                f"$forcedivorce: {record.target} is still with an alt from an earlier "
                "run — divorcing it from the alt, or giving it back, before a new cycle"
            )
            self._notify()
            return True
        if record.held:
            # The main holds it after all (the give landed, reply lost).
            self._save_force_divorce_record(record.target, owned=True)
        if record.outstanding and not harem_holds(parsed.fields, record.target):
            session.set_target(record.target, day=str(mudae_daily_date(utc_now())))
            holder = await self._find_alt_holder(record.target)
            if holder:
                # Not out there: an alt claimed it and the claim was not
                # recognised (or the app stopped first). Give it back.
                self._adopt_alt_holder(holder, counted=False)
                self._notify()
                return True
            session.note_divorced()
            self._log(
                f"$forcedivorce: {record.target} is still divorced from an earlier "
                "run — claiming it back before starting a new cycle"
            )
            self._notify()
            return True

        picked = target_from_harem(parsed.fields)
        if picked is None:
            self._log("$forcedivorce: $mmk= listed no characters — no target")
            return False
        name, kakera = picked
        session.set_target(name, kakera, day=str(mudae_daily_date(utc_now())))
        self._log(f"$forcedivorce: target is {name} ({kakera:,} ka)")
        self._notify()
        return True

    async def _force_divorce_exchange(self) -> bool:
        """Send ``$forcedivorce <target>``, check the prompt, confirm with ``y``."""
        # No other y/n question (an alt's $give to the main) may be open while
        # this one waits for its "y".
        async with prompt_guard(self._actions):
            return await self._force_divorce_exchange_locked()

    async def _force_divorce_exchange_locked(self) -> bool:
        session = self._force_divorce
        if session is None or session.target is None:
            return False
        target = session.target
        session.begin_divorce()

        self._log(f"$forcedivorce: divorcing {target.name}")
        message_id = await self._send_command_with_reconnect(
            f"forcedivorce {target.name}", label="$forcedivorce"
        )
        if message_id is None:
            session.note_divorce_failed()
            self._log("$forcedivorce: send failed — nothing divorced")
            return False

        prompt = await self._actions.wait_for_force_divorce_prompt(
            timeout=_FORCE_DIVORCE_PROMPT_TIMEOUT_SEC
        )
        if prompt is None:
            # No prompt means no confirmation was sent, so nothing was
            # divorced and nothing is exposed. Try again next cycle.
            session.note_divorce_failed()
            self._log(
                "$forcedivorce: no confirmation prompt within "
                f"{_FORCE_DIVORCE_PROMPT_TIMEOUT_SEC:g}s — nothing divorced"
            )
            return False

        # The gate. ``$forcedivorce`` works on other players' characters too, so
        # a blind "y" would divorce whatever Mudae happened to match.
        named = str(prompt.fields.get("character") or "")
        if not session.is_target(named):
            session.stop(f"prompt named {named or 'nobody'}, not {target.name}")
            self._log(
                f"$forcedivorce: Mudae asked about {named or 'an unnamed character'}, "
                f"not {target.name} — not confirming, stopping the farm"
            )
            self._stop.set()
            return False
        owner_id = prompt.fields.get("owner_id")
        if session.divorcing_from_alt:
            # Divorced straight from the alt that claimed it: the prompt must
            # name that alt as the owner, nobody else.
            alt_id = self._alt_user_id(session.held_by)
            own_ids = {str(alt_id)} if alt_id is not None else {"?"}
        else:
            own_ids = {str(uid) for uid in (self._state.own_user_ids or [])}
        if own_ids and str(owner_id or "") not in own_ids:
            session.stop(f"{target.name} belongs to someone else")
            self._log(
                f"$forcedivorce: {target.name} belongs to another account "
                "— not confirming, stopping the farm"
            )
            self._stop.set()
            return False

        await self._sleep(_FORCE_DIVORCE_STEP_PAUSE_SEC)
        if await self._actions.send_text("y") is None:
            # The prompt expires on its own, so an unanswered one divorces
            # nothing.
            session.note_divorce_failed()
            self._log("$forcedivorce: could not send the confirmation — nothing divorced")
            return False

        result = await self._actions.wait_for_force_divorce_result(
            timeout=_FORCE_DIVORCE_RESULT_TIMEOUT_SEC
        )
        if result is None:
            return await self._confirm_force_divorce_with_harem(target.name)

        outcome = str(result.fields.get("outcome") or "")
        if outcome == "success":
            from_alt = session.divorcing_from_alt
            session.note_divorced()
            self._save_force_divorce_record(target.name, owned=False)
            self._log(
                f"$forcedivorce: {target.name} divorced"
                + (" from the alt (no $give needed)" if from_alt else "")
                + " — hunting for it now"
            )
            self._notify()
            return True
        if outcome == "cancelled":
            session.note_divorce_failed()
            self._log("$forcedivorce: Mudae cancelled the divorce — nothing divorced")
            return False
        if outcome == "refused":
            # The whole method needs admin; a refusal will not fix itself.
            session.stop("Mudae refused the command")
            self._log("$forcedivorce: refused by Mudae — stopping the farm")
            self._stop.set()
            return False
        return await self._confirm_force_divorce_with_harem(target.name)

    async def _confirm_force_divorce_with_harem(self, name: str) -> bool:
        """Ask ``$mmk=`` whether the divorce landed after an unreadable reply.

        The confirmation was sent, so the character may well be divorced and
        sitting unowned. Guessing either way is worse than asking: a wrong
        "it failed" leaves it exposed with the farm idle, and a wrong "it
        worked" hunts for a character that is still ours.
        """
        session = self._force_divorce
        if session is None:
            return False
        if session.divorcing_from_alt:
            # The alt's harem is the one it would still be in.
            self._log("$forcedivorce: reply unreadable — asking the alt's $mmk= whether it landed")
            if await self._find_alt_holder(name):
                session.note_divorce_failed()
                self._log(f"$forcedivorce: {name} is still with the alt — nothing divorced")
                return False
            session.note_divorced()
            self._save_force_divorce_record(name, owned=False)
            self._log(f"$forcedivorce: {name} is gone from the alt's harem — it landed")
            self._notify()
            return True
        self._log("$forcedivorce: reply unreadable — re-reading $mmk= to see if it landed")
        if await self._send_command_with_reconnect("mmk=", label="$mmk") is None:
            session.note_divorce_failed()
            return False
        parsed = await self._actions.wait_for_harem(timeout=_HAREM_TIMEOUT_SEC)
        if parsed is None:
            session.note_divorce_failed()
            self._log("$forcedivorce: no $mmk= reply — assuming nothing was divorced")
            return False
        names = {
            normalize_wishlist_name(str(entry.get("name") or ""))
            for entry in (parsed.fields.get("entries") or [])
        }
        if normalize_wishlist_name(name) in names:
            session.note_divorce_failed()
            self._log(f"$forcedivorce: {name} is still in the harem — nothing divorced")
            return False
        session.note_divorced()
        self._save_force_divorce_record(name, owned=False)
        self._log(f"$forcedivorce: {name} is gone from the harem — it landed")
        self._notify()
        return True

    async def _run_force_divorce_step(self) -> bool:
        """The farm's per-cycle work: pick a target, then divorce it.

        Returns True when a divorce actually landed, so the caller knows to let
        Mudae settle before it starts rolling.
        """
        session = self._force_divorce
        if session is None or not session.active or self._stop.is_set():
            return False
        if self.alt_fd_settle is not None:
            try:
                await self.alt_fd_settle()
            except Exception as exc:  # noqa: BLE001 - alts must not stop the farm
                self._log(f"Alts: could not read their claims ({exc})")
        session.ready_for_next_cycle()
        if session.needs_target(str(mudae_daily_date(utc_now()))):
            override = str(
                getattr(self._config.force_divorce, "target_override", "") or ""
            ).strip()
            if override:
                session.set_target(override, day=str(mudae_daily_date(utc_now())))
                self._log(f"$forcedivorce: target is {override} (set on the preset)")
            else:
                await self._refresh_force_divorce_target()
        if session.phase in {force_divorce.IDLE, force_divorce.CLAIMED} and session.target is not None:
            # A target set on the preset skips $mmk=, so check the saved record
            # here too: never divorce while an alt still holds the character.
            record = self._load_force_divorce_record()
            if record.held and session.is_target(record.target):
                session.note_held(record.held_by)
                session.alt_cycles -= 1
        allow_rt = bool(self._config.character_claim.auto_use_rt)
        if session.phase == force_divorce.HELD:
            # With a slot for another cycle, the main divorces it straight
            # from the alt — no $give round trip. Without one (or when the
            # alt's user id is unknown, so its prompt can't be checked), the
            # alt gives it back and the reset ends with the main holding it.
            ok, _why = session.can_divorce(
                self._state, allow_rt=allow_rt, alt_slot=self._alt_fd_ready()
            )
            if not ok or self._alt_user_id(session.held_by) is None:
                if not await self._force_divorce_return():
                    return False
                session.ready_for_next_cycle()
        ok, why = session.can_divorce(
            self._state, allow_rt=allow_rt, alt_slot=self._alt_fd_ready()
        )
        if not ok:
            if why and why != self._force_divorce_last_skip:
                self._force_divorce_last_skip = why
                self._log(f"$forcedivorce: not divorcing — {why}")
            return False
        self._force_divorce_last_skip = ""
        # Let the $mmk= reply settle before the next command.
        await self._sleep(_FORCE_DIVORCE_STEP_PAUSE_SEC)
        return await self._force_divorce_exchange()

    async def _add_us_batch(self, request: int) -> int:
        """Move ``request`` rolls off the ``$us`` stack into the usable pool.

        Returns the rolls now usable, or 0 when the add did not land.

        The same handshake ``$us`` mode uses, including its fallback: a missing
        tick is *not* a missing add. Mudae often applies ``$us`` and reacts late
        or not at all, so ``$tu`` is asked before giving up. A live hunt gave up
        on the first unacknowledged ``$us 20`` and left the divorced character
        unowned with 20,534 rolls still stacked — which is exactly the outcome
        the hunt exists to prevent.
        """
        message_id = await self._send_command_with_reconnect(
            f"us {request}", label="$forcedivorce hunt"
        )
        if message_id is None:
            return 0
        ticked = await self._actions.wait_for_mudae_tick(
            message_id, timeout=self._config.us_add_delay()
        )
        if ticked:
            self._state.rolls_us_bonus = request
            await self._sleep(_US_ADD_SETTLE_SEC)
            return request

        self._log(
            f"$forcedivorce: no tick on {self._config.prefix}us {request} "
            "— checking $tu"
        )
        if not await self.run_tu():
            return 0
        confirmed = int(self._state.rolls_us_bonus or 0)
        if confirmed > 0:
            self._log(
                f"$forcedivorce: {self._config.prefix}us landed after all "
                f"— {confirmed} roll(s) usable"
            )
            await self._sleep(_US_ADD_SETTLE_SEC)
            return confirmed
        self._log(
            f"$forcedivorce: {self._config.prefix}us {request} did not register"
        )
        return 0

    async def _force_divorce_us_hunt(
        self,
        session_records: list[RollRecord],
        roll_index: int,
    ) -> bool:
        """Spend the ``$us`` stack hunting a target that is already out there.

        This was originally gated on the final hour, on the reasoning that the
        claim slot dies at the reset anyway so the last hour is the only one
        where stacked rolls are clearly worth burning. A live run showed why
        that is the wrong clock: at ``claim reset 60m · rolls reset 55m`` the
        hour is not the final one, so 39 rolls failed to find the divorced
        character and the macro then waited **53 minutes** — with the account's
        most valuable character sitting unowned the whole time, in a channel
        anyone can roll.

        The exposure is the cost, not the claim slot. So the hunt runs whenever
        a divorce has already happened and the hour's own rolls did not close
        it. That cannot burn the stack casually: it is only ever reached after
        a divorce this mode chose to make, which it only makes with a claim
        slot in hand. Returns True when the target was claimed at least once.

        A claim starts the next cycle on the spot, so a batch can end with the
        character claimed *and* divorced again, and the hunt then goes on.
        Stopping at the first claim left Lucy unowned for the rest of the hour
        with an ``$rt`` still in hand (2026-12-29).

        Rolls already moved off the stack are spent before any are added, since
        the usable bonus expires at the rolls reset either way.
        """
        session = self._force_divorce
        if session is None or not session.active or self._stop.is_set():
            return False
        if session.phase != force_divorce.HUNTING:
            return False
        if not self._main_fd_slot() and not self._alt_fd_ready():
            self._log("$forcedivorce: no claim slot left — not spending $us this hour")
            return False

        target = session.target.name if session.target else "the target"
        cmd = self._config.normalized_roll_command()
        claimed_any = False

        # Rolls already moved off the stack come first. Mudae spends the ``$us``
        # bonus before anything else, and the bonus is wiped at the rolls reset
        # whether or not it is used -- so topping the stack up ahead of it both
        # strands rolls that are already paid for and delays the hunt. A live
        # ``$tu`` read ``0 (+9 $us) rolls`` and the hunt went straight to the
        # stack, leaving those nine to expire unspent.
        usable_now = int(self._state.rolls_us_bonus or 0)
        if usable_now > 0:
            self._log(
                f"$forcedivorce: {target} is still out there · {usable_now} "
                f"{self._config.prefix}us roll(s) already usable — spending "
                "those before touching the stack"
            )
            done, claimed, halt = await self._roll_us_batch(
                cmd,
                usable_now,
                session_records,
                roll_index,
                us_roll=True,
                cut_at_reset=True,
            )
            roll_index += done
            claimed_any = claimed
            if self._batch_cut_at_reset:
                return claimed_any
            if session.phase != force_divorce.HUNTING:
                return claimed_any
            if halt:
                self._log_us_halt(halt)
                return claimed_any
            if self._stop.is_set():
                return claimed_any
            if done < usable_now and not await self.run_tu():
                # A short batch is often just a stale count; $tu puts it right,
                # and the stack below is still there to hunt with.
                return claimed_any

        # The farm reaches the stack read straight off the back of another
        # command -- usually the $mmk= that decided the target. Mudae ignores a
        # bare $us that lands on top of it, and a silent $us reads as an empty
        # stack, so the hunt gets a beat and a retry rather than being written
        # off.
        await self._sleep(_FORCE_DIVORCE_STEP_PAUSE_SEC)
        stack = await self._read_us_stack(attempts=_US_STACK_READ_ATTEMPTS)
        if stack is None:
            self._log(
                f"$forcedivorce: no answer to {self._config.prefix}us after "
                f"{_US_STACK_READ_ATTEMPTS} tries — cannot hunt this hour"
            )
            return claimed_any
        if stack < 1:
            self._log("$forcedivorce: nothing on the $us stack to hunt with")
            return claimed_any

        if usable_now <= 0:
            self._log(
                f"$forcedivorce: {target} is still out there · {stack:g} $us stacked "
                "— hunting rather than leaving it unowned"
            )
        self._state.us_stacked = stack
        # Mudae ignores a ``$us N`` sent right on top of its reply to the bare
        # ``$us`` (2026-12-29, and most hunts before it): the same wait as $us mode.
        await self._sleep(self._config.us_read_before_add_delay())

        failed_adds = 0
        short_batches = 0
        leftover = 0  # added rolls still unspent after a batch broke off
        while session.phase == force_divorce.HUNTING and (stack >= 1 or leftover > 0):
            if self._stop.is_set():
                break
            if not self._main_fd_slot() and not self._alt_fd_ready():
                self._log("$forcedivorce: no claim slot left — stopping the hunt")
                break
            # On the live clock: the minutes from the last $tu never move, and
            # a hunt that trusted them rolled on past the reset with $us 20s
            # instead of the new hour's own rolls (2026-12-29).
            left = seconds_until_rolls_reset_estimate(self._state.rolls_reset_at)
            if left is not None and left <= _HUNT_MIN_WINDOW_SEC:
                self._batch_cut_at_reset = True
                self._log("$forcedivorce: rolls reset is due — the hunt goes on with the new hour's rolls")
                break
            # A claim mid-batch starts the next cycle on the spot (see
            # ``_force_divorce_roll_check``), so the rest of the batch hunts for
            # it; after the last cycle the rest is simply rolled out.
            request = 0 if leftover else self._us_request(stack, hunting=True)
            usable = leftover or await self._add_us_batch(request)
            leftover = 0
            if usable <= 0:
                # Retry rather than abandon the hunt on one dropped command:
                # the character stays exposed for as long as the hunt is off,
                # and the stack is not the scarce thing here.
                failed_adds += 1
                if failed_adds >= _MAX_FAILED_US_ADDS:
                    self._log(
                        f"$forcedivorce: {self._config.prefix}us not registering "
                        f"after {failed_adds} attempts — stopping the hunt"
                    )
                    break
                await self._sleep(self._config.us_add_delay())
                continue
            failed_adds = 0
            stack -= request
            self._state.us_stacked = stack
            done, claimed, halt = await self._roll_us_batch(
                cmd,
                usable,
                session_records,
                roll_index,
                us_roll=True,
                cut_at_reset=True,
            )
            roll_index += done
            claimed_any = claimed_any or claimed
            if self._batch_cut_at_reset:
                break
            if session.phase != force_divorce.HUNTING:
                break
            if halt:
                self._log_us_halt(halt)
                break
            if done >= usable:
                short_batches = 0
                continue
            # A roll went unanswered. Up to 100 added rolls would be wiped at
            # the reset, so ask $tu what is left and carry on with those.
            short_batches += 1
            if (
                self._stop.is_set()
                or short_batches >= _MAX_FAILED_US_ADDS
                or not await self.run_tu()
            ):
                break
            leftover = int(self._state.rolls_us_bonus or 0)
        if session.phase == force_divorce.HUNTING and not self._batch_cut_at_reset:
            if stack < 1:
                self._log(
                    f"$forcedivorce: {target} did not spawn before the stack ran out"
                )
            else:
                # The reason the hunt ended is already logged above; what
                # matters here is that the character is still exposed.
                self._log(
                    f"$forcedivorce: hunt ended with {stack:g} $us still stacked "
                    f"— {target} is still unowned"
                )
        return claimed_any

    async def _force_divorce_roll_check(
        self,
        record: RollRecord,
        fields: dict[str, Any],
        rolls_left: Any,
    ) -> _RollOutcome | None:
        """Handle a rolled card while the force-divorce farm is running.

        Returns an outcome when this roll is the farm's own business — the
        target spawned, or it turned up owned by somebody else — and ``None``
        when the roll should fall through to the ordinary claim rules (which
        the claim gate will then refuse anyway; falling through keeps the log
        honest about *why* a roll was passed over).
        """
        session = self._force_divorce
        if session is None or not session.active:
            return None
        if not session.is_target(fields.get("character_name")):
            return None

        name = fields.get("character_name") or "?"
        owner = fields.get("owner")
        if fields.get("claimed"):
            if username_matches_own(str(owner or ""), self._state.own_usernames):
                # Ours already — nothing to do until the next divorce.
                return None
            holder = self._alt_owner(owner)
            if holder:
                # One of our alts has it — an alt cycle whose claim was missed,
                # or a restart since. Not a loss: have it given back.
                if session.phase != force_divorce.HELD:
                    self._adopt_alt_holder(holder, counted=session.phase == force_divorce.HUNTING)
                if await self._force_divorce_return():
                    session.ready_for_next_cycle()
                    if await self._run_force_divorce_step():
                        await self._sleep(_FORCE_DIVORCE_STEP_PAUSE_SEC)
                return _RollOutcome(ok=True, rolls_left=rolls_left, claimed=False, stop=False)
            # The whole method rests on being the one who re-claims it. Somebody
            # else holding it is not something to roll through.
            session.stop(f"{name} was claimed by {owner or 'another player'}")
            self._log(
                f"$forcedivorce: {name} is now owned by {owner or 'another player'} "
                "— stopping the farm"
            )
            self._stop.set()
            return None

        if not fields.get("can_claim"):
            return None

        self._state.phase = MacroPhase.POST_ROLL
        self._notify()
        # The main first, with its claim or its $rt: its bonuses pay more than
        # an alt's, and nobody knows how often the character will roll.
        claimed = False
        if self._main_fd_slot() or fields.get("free_claim") or not self._alt_fd_ready():
            self._log(f"$forcedivorce: {name} rolled — claiming")
            # ``allow_rt`` on purpose: a reset in hand is exactly the slot this
            # cycle was started on, and the preset's own claim rules (min kakera,
            # final hour, even ``enabled``) have no say over the farm's target.
            claimed = await self._make_post_roll_handler().claim_record(
                record,
                reason="$forcedivorce target",
                allow_rt=True,
            )
            if (
                session.phase == force_divorce.HUNTING
                and record.fields.get("claimed")
                and username_matches_own(
                    str(record.fields.get("owner") or ""), self._state.own_usernames
                )
            ):
                # Claimed, only Mudae's message was lost: the payout is unknown.
                self._note_claim_payout(name, {})
        if (
            session.phase == force_divorce.HUNTING
            and not record.fields.get("claimed")
            and self._alt_fd_ready()
        ):
            outcome = await self._force_divorce_alt_cycle(record, rolls_left)
            if outcome is not None:
                return outcome
        if session.phase == force_divorce.HUNTING and record.fields.get("claimed"):
            # Claimed under the main's nose. If it was one of our alts (an
            # alt claim whose reply was missed), it is held, not lost.
            holder = await self._find_alt_holder(name)
            if holder:
                self._adopt_alt_holder(holder, counted=True)
                if await self._force_divorce_return():
                    session.ready_for_next_cycle()
                    if await self._run_force_divorce_step():
                        await self._sleep(_FORCE_DIVORCE_STEP_PAUSE_SEC)
                return _RollOutcome(ok=True, rolls_left=rolls_left, claimed=True, stop=False)
        if claimed:
            # Start the next cycle here rather than at the top of the next
            # hour. The rolls left in *this* hour are what the new cycle has to
            # hunt with, so waiting until they are spent throws away the very
            # chance an unspent $rt is worth having.
            if await self._run_force_divorce_step():
                await self._sleep(_FORCE_DIVORCE_STEP_PAUSE_SEC)
        return _RollOutcome(
            ok=True,
            rolls_left=rolls_left,
            claimed=claimed,
            # Never stop the batch: the remaining normal rolls are still worth
            # rolling for kakera and spheres.
            stop=False,
        )

    async def _force_divorce_alt_cycle(
        self, record: RollRecord, rolls_left: Any
    ) -> _RollOutcome | None:
        """An alt claims the target, and the next cycle starts.

        Each alt with a claim gets one cycle per reset, in turn order, once the
        main's claim and ``$rt`` are spent. With no slot left the alt gives it
        back, so the reset still ends with the main holding it. ``None`` when
        no alt got it.
        """
        session = self._force_divorce
        if session is None or session.target is None or self.alt_fd_claim is None:
            return None
        name = record.character_name or session.target.name
        self._log(f"$forcedivorce: {name} rolled — an alt claims it (alt cycle)")
        try:
            got = await self.alt_fd_claim(record)
        except Exception as exc:  # noqa: BLE001 - the hunt goes on
            self._log(f"$forcedivorce: alt claim failed ({exc})")
            got = None
        if not got:
            return None
        session.note_claimed(kakera=got.get("kakera") or 0, spheres=got.get("spheres") or 0)
        session.note_held(str(got.get("account_id") or ""))
        self._save_force_divorce_record(
            session.target.name, owned=False, held_by=session.held_by
        )
        self._log(
            f"$forcedivorce: {got.get('name') or 'an alt'} claimed {name} for "
            f"{int(got.get('kakera') or 0):,} ka"
        )
        self._notify()
        # Next cycle: divorced straight from the alt when a slot is left,
        # otherwise given back to the main (``_run_force_divorce_step``).
        if await self._run_force_divorce_step():
            await self._sleep(_FORCE_DIVORCE_STEP_PAUSE_SEC)
        return _RollOutcome(ok=True, rolls_left=rolls_left, claimed=True, stop=False)

    def _alt_user_id(self, account_id: str) -> int | None:
        if self.alt_user_id is None or not account_id:
            return None
        try:
            return self.alt_user_id(str(account_id))
        except Exception:  # noqa: BLE001
            return None

    def _alt_owner(self, username: Any) -> str | None:
        if self.alt_account_for is None or not username:
            return None
        try:
            return self.alt_account_for(str(username)) or None
        except Exception:  # noqa: BLE001
            return None

    async def _find_alt_holder(self, name: str) -> str | None:
        """Which alt's ``$mmk=`` lists ``name`` (None when no alt has it)."""
        if self.alt_fd_find is None:
            return None
        try:
            return await self.alt_fd_find(name) or None
        except Exception as exc:  # noqa: BLE001 - treated as "not found"
            self._log(f"$forcedivorce: could not check the alts' harems ({exc})")
            return None

    def _adopt_alt_holder(self, account_id: str, *, counted: bool) -> None:
        """Record that an alt holds the target (found, not seen claiming it)."""
        session = self._force_divorce
        if session is None or session.target is None:
            return
        session.note_held(account_id)
        if not counted:
            session.alt_cycles -= 1
        self._save_force_divorce_record(session.target.name, owned=False, held_by=account_id)
        self._log(
            f"$forcedivorce: {session.target.name} is with an alt, not out there — giving it back"
        )

    async def _force_divorce_return(self) -> bool:
        """The holding alt ``$give``s the target back; True once the main owns it.

        When the exchange does not confirm, the main's ``$mmk=`` decides: a
        ``y`` may have landed with its reply lost, and a second ``$give`` of a
        character the alt no longer has would only fail. Until it is back,
        nothing is divorced (``can_divorce`` refuses while held).
        """
        session = self._force_divorce
        if session is None or session.target is None or session.phase != force_divorce.HELD:
            return True
        name = session.target.name
        holder = session.held_by
        if self.alt_fd_return is None:
            note = f"$forcedivorce: {name} is with an alt — turn Alts on to give it back"
            if note != self._fd_held_note:
                self._fd_held_note = note
                self._log(note)
            return False
        self._fd_held_note = ""
        await self._sleep(_FORCE_DIVORCE_STEP_PAUSE_SEC)
        try:
            given = await self.alt_fd_return(holder, name)
        except Exception as exc:  # noqa: BLE001 - verified below either way
            self._log(f"$forcedivorce: giving {name} back failed ({exc})")
            given = False
        if not given:
            given = await self._main_holds(name)
        if not given:
            self._log(f"$forcedivorce: {name} is still with the alt — will try again")
            return False
        session.note_returned()
        self._save_force_divorce_record(name, owned=True)
        self._log(f"$forcedivorce: {name} is back with the main")
        self._notify()
        return True

    async def _main_holds(self, name: str) -> bool:
        """Whether the main's ``$mmk=`` page 1 lists ``name`` (it is the top)."""
        await self._sleep(_FORCE_DIVORCE_STEP_PAUSE_SEC)
        if await self._send_command_with_reconnect("mmk=", label="$mmk") is None:
            return False
        parsed = await self._actions.wait_for_harem(timeout=_HAREM_TIMEOUT_SEC)
        if parsed is None:
            return False
        owner = parsed.fields.get("owner")
        if owner and not username_matches_own(str(owner), self._state.own_usernames):
            return False
        return harem_holds(parsed.fields, name)

    def _claim_gate(self) -> Callable[[str], bool] | None:
        """The active claim policy, or ``None`` when the preset rules decide."""
        session = self._force_divorce
        if session is None or not session.active:
            return None
        return session.allows_claim

    def _note_claim_payout(self, character: str, fields: dict[str, Any]) -> None:
        """Bank what a claim actually paid, when it was the farm's own target.

        Emerald IV pays the character's kakera value, which is the entire point
        of the farm — and the figure is printed on the claim message, so it is
        read rather than estimated.
        """
        session = self._force_divorce
        if session is None:
            return
        from mudae.parsers.claim import strip_free_claim_marker

        character = strip_free_claim_marker(character) or character
        if not session.is_target(character):
            return
        session.note_claimed(
            kakera=fields.get("kakera") or 0,
            spheres=fields.get("spheres") or 0,
        )
        self._save_force_divorce_record(character, owned=True)
        banked = f"{session.kakera_banked:,}"
        self._log(
            f"$forcedivorce: {character} claimed for "
            f"{int(fields.get('kakera') or 0):,} ka — {banked} ka banked this session"
        )
        self._notify()

    def _offer_spare_claim(self, record: RollRecord, ctx: RollInterruptContext) -> None:
        """Main on cooldown, roll worth claiming now: one alt claims it.

        Judged by the main's own rules as if it had a claim; the alt claims
        without blocking the roll loop (``AltClaims.offer``).
        """
        if self.alt_spare_claim is None or self._state.claim_available is not False:
            return
        if record.fields.get("claimed") or not record.fields.get("can_claim"):
            return
        unblocked = copy.copy(self._state)
        unblocked.claim_available = True
        trigger = evaluate_claim_trigger(
            ctx,
            self._config.character_claim,
            unblocked,
            final_hour=self._final_roll_session,
        )
        if trigger is None:
            return
        try:
            self.alt_spare_claim(record, trigger.reason)
        except Exception as exc:  # noqa: BLE001 - alts must not stop the main
            self._log(f"Alts: claim hand-off failed ({exc})")

    def _make_post_roll_handler(self) -> PostRollHandler:
        return PostRollHandler(
            self._actions,
            self._config,
            self._state,
            log=self._log,
            claim_gate=self._claim_gate(),
            on_claim=self._note_claim_payout,
        )

    def _make_kakera_reactor(self) -> KakeraReactor:
        on_exhausted = None
        on_progress = None
        on_timeout = None
        if self._config.kakera_reaction.in_force().perk_8_budget_mode:
            on_exhausted = self._mark_perk8_exhausted
            on_progress = self._persist_perk8_click_progress
            on_timeout = self._resync_perk8_after_kakera_timeout
        return KakeraReactor(
            actions=self._actions,
            config=self._config,
            state=self._state,
            log=self._log,
            debug_log=self._log_debug,
            on_perk8_exhausted=on_exhausted,
            on_click_progress=on_progress,
            on_click_timeout=on_timeout,
            on_state=self._notify,
            on_keys=self._notify_keys,
            claim_gate=self._claim_gate(),
            on_power_short=self.kakera_power_short,
            smart=self.smart_kakera,
        )

    def _get_daily_resets(self) -> dict[str, Any]:
        return self._perk8.load_daily()

    def _save_daily_resets(self, daily: dict[str, Any]) -> None:
        self._perk8.save_daily(daily)

    def _discord_commands_blocked(self) -> bool:
        return self._ctx.commands_blocked

    def _apply_perk8_mode(self, mode: Perk8PriorityMode, record: Perk8DailyRecord) -> None:
        self._perk8.apply_mode(mode, record)

    def _mark_perk8_exhausted(self) -> None:
        self._perk8.mark_exhausted()

    def _persist_perk8_click_progress(self) -> None:
        self._perk8.persist_click_progress()

    async def _resync_perk8_after_kakera_timeout(self) -> None:
        await self._perk8.resync_after_uncertain_click()

    def _sync_perk8_refill_from_tu(self, fields: dict[str, Any]) -> None:
        self._perk8.sync_refill_from_tu(fields)

    async def _refresh_perk8_status(self, *, at_startup: bool = False) -> None:
        await self._perk8.refresh(at_startup=at_startup)
        await self._perk9.refresh(at_startup=at_startup)

    def _note_perk9_spawn(self, count: int = 1) -> None:
        self._perk9.note_spawn(count)

    def _note_perk9_roll(self, us_roll: bool = False) -> None:
        self._perk9.note_roll(us_roll)

    def _persist_perk9_click_progress(self) -> None:
        self._perk9.persist_click_progress()

    async def _resync_perk9_after_sphere_timeout(self) -> None:
        await self._perk9.resync_after_uncertain_click()

    async def _confirm_perk9_exhausted(self) -> None:
        await self._perk9.confirm_exhausted()

    async def _run_priority_pause(self) -> None:
        """Run account-global ``$p`` / ``$daily`` before rolls when they are due."""
        cb = self._on_priority_pause
        if cb is None:
            return
        result = cb()
        if asyncio.iscoroutine(result):
            await result

    async def _wait_for_minigame_to_finish(self, label: str) -> bool:
        """Block while a manually started minigame is mid-board.

        The GUI lets the user play ``$oh`` / ``$oc`` / ``$oq`` by hand while the
        hourly loop sits in its refill wait, so the loop must not come out of
        that wait straight into a ``$tu`` — the minigame is clicking buttons and
        waiting on grid edits, and an interleaved command corrupts both sides.

        Returns False when Stop was requested or the minigame outlasted
        ``MINIGAME_OVERLAP_MAX_SEC``; the caller then abandons this pass rather
        than sending into the collision.
        """
        cb = self._minigames_busy
        if cb is None or not cb():
            return True
        self._log(f"{label}: minigame in progress — waiting for it to finish")
        waited = 0.0
        while cb():
            if self._stop.is_set():
                return False
            if waited >= MINIGAME_OVERLAP_MAX_SEC:
                self._log(
                    f"{label}: minigame still running after "
                    f"{int(MINIGAME_OVERLAP_MAX_SEC)}s — skipping this pass"
                )
                return False
            await self._ctx.sleep(MINIGAME_OVERLAP_POLL_SEC)
            waited += MINIGAME_OVERLAP_POLL_SEC
        return not self._stop.is_set()

    async def _on_scheduled_wake(self) -> None:
        """Run $p/$daily, perk-8, and daily minigames when a wait is interrupted.

        Notification mode drops the gateway during the hourly wait, so reconnect
        first. After the work, disconnect again if we are still waiting for rolls.
        """
        if not await self._wait_for_minigame_to_finish("Scheduled work"):
            return
        if not await self._restore_connection_for_notifications():
            self._log("Notification mode: reconnect failed — deferring scheduled work")
            return
        try:
            await self._run_priority_pause()
            await self._maybe_refresh_perk8_status()
            await self._maybe_play_daily_minigames()
            # The reset wake is where the day's other once-a-day steps run
            # while waiting for rolls, so the daily $kl goes here too.
            await self._maybe_auto_kakera_loot(at="day_start")
        finally:
            held = False
            cb = self._notification_connection_held
            if cb is not None:
                held = bool(cb())
            if self._waiting_for_hourly_refill and not held and not self._rolls_reset_is_near():
                await self._release_connection_for_notifications()

    async def _maybe_refresh_perk8_status(self) -> None:
        await self._perk8.maybe_refresh()
        await self._perk9.maybe_refresh()

    async def _maybe_play_daily_minigames(self) -> None:
        """Spend the day's minigames at macro start and at the UTC reset only.

        Those are the only two moments minigames may start on their own; every
        other play is the user's to trigger from the Run page. This method is
        reached from the top of every hourly cycle *and* from every scheduled
        wake, so without the day gate below it fires whenever a use happens to
        be visible — which is how a ``$oc`` earned from a chaos capture at
        20:01 got played three seconds before midnight instead of waiting for
        the reset batch.

        Uses accrue through the day (chaos grants ``$oc``, perk 10 grants
        ``$oq`` / ``$ot``), so there is nearly always something spendable; that
        is a reason to leave them alone, not an invitation to spend them.
        """
        cb = self._play_daily_minigames
        if cb is None or self._stop.is_set():
            return
        if self._discord_commands_blocked():
            return
        today = mudae_daily_date(dt.datetime.now(dt.timezone.utc))
        if self._minigames_played_for_day == today:
            return
        result = await cb()
        if result is None:
            # Never got as far as a decision (not connected, a game already
            # running, or it raised). Leave the day open so the next cycle
            # retries rather than losing the whole day's uses to one blip.
            return
        if result.get("reason") == "ohu failed":
            return
        self._minigames_played_for_day = today

    async def _maybe_auto_kakera_loot(self, *, at: str) -> None:
        """Spend kakera on ``$kl`` automatically, if the preset says so.

        Two modes (``kakera_loot.auto_mode``), each with its own moment:

        * ``daily`` — ``at="day_start"``: once per UTC day, as one of the
          start-of-day steps, right after the day's minigames and **before any
          of that day's rolling** — at the top of the cycle, or in the reset
          wake when the day turns over during the wait for rolls. Marked done in
          the account's daily record, so a restart does not spend twice; a run
          cut short carries on at the next start-of-cycle.
        * ``hourly`` — ``at="hour_end"``: after every hour's roll session, just
          before the wait for the next reset, which spends only what came in
          since the last run.

        Only the hourly loop (normal and force-divorce modes) gets here —
        never ``$us`` mode; the reset wake is shared with ``$us`` waits, so it
        checks. Every run stops before the next rolls reset: 90 s before it
        when no rolls are waiting, and with :data:`_AUTO_KL_ROLL_RESERVE_SEC`
        to spare when this hour's rolls are still to come.
        """
        rules = self._config.kakera_loot
        cb = self._run_kakera_loot
        if not rules.auto or cb is None or self._stop.is_set():
            return
        if self._auto_kl_disabled or self._discord_commands_blocked():
            return
        if self.running_mode == "us":
            return
        daily = rules.auto_mode == "daily"
        if at != ("day_start" if daily else "hour_end"):
            return
        today = str(mudae_daily_date(dt.datetime.now(dt.timezone.utc)))
        if daily and self._auto_kl_done_today() == today:
            return
        # At the top of a cycle this hour's rolls are still to come; in a wait
        # (hour end, or the reset wake) rolling resumes only after the reset.
        rolls_waiting = at == "day_start" and not self._waiting_for_hourly_refill
        reserve = _AUTO_KL_ROLL_RESERVE_SEC if rolls_waiting else _AUTO_KL_RESET_MARGIN_SEC
        loop = asyncio.get_running_loop()
        stop_at = loop.time() + self._seconds_until_rolls_reset() - reserve
        if stop_at - loop.time() < _AUTO_KL_MIN_WINDOW_SEC:
            self._log("Auto $kl: not enough time before the rolls reset — next hour")
            return
        if not await self._wait_for_minigame_to_finish("Auto $kl"):
            return
        self._log(f"Auto $kl ({'start of the day' if daily else 'end of the hour'})")
        result = await cb(lambda: stop_at - loop.time())
        if result is None:
            return  # never started (busy, disconnected) — try again next time
        reason = result.get("reason")
        if reason == "wrong cost":
            self._auto_kl_disabled = reason
            self._log("Auto $kl: off for this run — the loot value in the preset is wrong")
            return
        if daily and reason in {"insufficient", "stopped"}:
            # Spent down to less than one batch (or stopped by hand): done for
            # the day. "deadline" and failures leave the day open.
            self._mark_auto_kl_done(today)

    def _auto_kl_done_today(self) -> str:
        try:
            daily = self._get_daily_resets() or {}
        except Exception:  # noqa: BLE001 - no record yet
            return ""
        entry = daily.get(_AUTO_KL_DAILY_KEY) or {}
        return str(entry.get("done_for") or "") if isinstance(entry, dict) else ""

    def _mark_auto_kl_done(self, day: str) -> None:
        try:
            daily = dict(self._get_daily_resets() or {})
            daily[_AUTO_KL_DAILY_KEY] = {"done_for": day}
            self._save_daily_resets(daily)
        except Exception:  # noqa: BLE001 - the gate is a convenience, not state the run needs
            pass

    async def _roll_hourly_normal_segment(
        self,
        cmd: str,
        session_records: list[RollRecord],
        roll_index: int,
        *,
        normal_rolls: int,
    ) -> tuple[int, bool, int]:
        """Roll the full hourly pool with standard stop/claim rules."""
        self._reset_roll_stop_tracker()
        self._log(f"{normal_rolls} hourly roll(s) — standard macro rules")
        segment_start = len(session_records)
        self._batch_cut_at_reset = False
        done, claimed, _ = await self._run_normal_roll_segment(
            cmd,
            session_records,
            roll_index,
            max_rolls=normal_rolls,
            cut_at_reset=True,
        )
        roll_index += done
        await self._claim_best_at_session_end(
            session_records[segment_start:],
            claimed,
        )
        return done, claimed, roll_index

    def _make_sphere_reactor(self) -> SphereReactor:
        budget = self._config.sphere_reaction.budget_aware
        return SphereReactor(
            actions=self._actions,
            config=self._config,
            state=self._state,
            log=self._log,
            debug_log=self._log_debug,
            on_spawn=self._note_perk9_spawn if budget else None,
            on_roll=self._note_perk9_roll if budget else None,
            on_click_progress=self._persist_perk9_click_progress if budget else None,
            on_click_timeout=(
                self._resync_perk9_after_sphere_timeout if budget else None
            ),
            on_exhausted=self._confirm_perk9_exhausted if budget else None,
        )

    def _sync_claim_window_from_tu(self) -> None:
        self._final_roll_session = is_final_roll_session_before_claim_reset(
            self._state.next_claim_reset_minutes,
            self._state.rolls_reset_minutes,
        )

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def running_mode(self) -> str | None:
        """``hourly``, ``us``, ``forcedivorce``, or ``None`` when idle.

        The force-divorce farm runs the *hourly* loop — same refill waits,
        notification disconnect, minigames and perk budgets — with only the
        claim policy replaced, so it is named separately here purely so the GUI
        can say which button is lit.
        """
        if not self.is_running or self._task is None:
            return None
        name = self._task.get_name()
        if name == "us-roll-cycle":
            return "us"
        if name == "forcedivorce-roll-cycle":
            return "forcedivorce"
        if name == "roll-cycle":
            return "hourly"
        return None

    @property
    def force_divorce_status(self) -> dict[str, Any]:
        """Live farm state for the Run page, empty when the farm is not running."""
        session = self._force_divorce
        if session is None:
            return {"enabled": False}
        status = session.status()
        status["enabled"] = True
        return status

    @property
    def waiting_for_hourly_refill(self) -> bool:
        return bool(self._waiting_for_hourly_refill)

    def update_config(self, config: MacroConfig) -> None:
        # Copy so live preset edits always replace the running snapshot.
        self._config = MacroConfig.from_dict(config.to_dict())
        self._ctx.config = self._config

    def update_run_target(
        self,
        *,
        account_id: str,
        daily_resets_get: Callable[[], dict[str, Any]] | None = None,
        daily_resets_save: Callable[[dict[str, Any]], None] | None = None,
        channel_settings: dict[str, Any] | None = None,
    ) -> None:
        """Rebind per-channel persistence after a live server/channel switch."""
        self._ctx.account_id = account_id
        self._perk8.update_daily_store(
            daily_get=daily_resets_get,
            daily_save=daily_resets_save,
        )
        self._perk9.update_daily_store(
            daily_get=daily_resets_get,
            daily_save=daily_resets_save,
        )
        self._daily_get = daily_resets_get
        self._daily_save = daily_resets_save
        if channel_settings is not None:
            self._channel_settings = dict(channel_settings)
        self._reset_roll_stop_tracker()

    def stop(self) -> None:
        self._stop.set()
        self._state.phase = MacroPhase.STOPPING
        self._notify()
        if self._task and not self._task.done():
            self._task.cancel()

    def save_runtime_state(self) -> None:
        self._save_runtime_state()

    @property
    def stop_requested(self) -> bool:
        return self._stop.is_set()

    async def run_tu(self) -> bool:
        """Send $tu and update account state. Returns False on timeout."""
        self._actions.drain_queue()
        self._state.phase = MacroPhase.CHECKING_TU
        self._log("Sent $tu")
        self._notify()
        await self._actions.send_command("tu", prefix=self._config.prefix)
        await asyncio.sleep(_COMMAND_SETTLE_SEC)
        parsed = await self._actions.wait_for_tu(timeout=_RESPONSE_TIMEOUT_SEC)
        if parsed is None:
            self._log("$tu timeout")
            self._state.phase = MacroPhase.IDLE
            self._notify()
            return False
        # Mudae answered, so any outage is over: start the backoff ladder from
        # the bottom again if it goes down later.
        self._maintenance.reset()
        self._apply_tu_fields(parsed.fields)
        self._sync_perk8_refill_from_tu(parsed.fields)
        self._sync_claim_window_from_tu()
        claim_reset = self._state.next_claim_reset_minutes
        rolls_reset = self._state.rolls_reset_minutes
        expire = self._state.claim_expire_sec or self._config.claim_expire_sec
        window_note = ""
        if claim_reset is not None and rolls_reset is not None:
            window_note = (
                f" · claim reset {claim_reset}m · rolls reset {rolls_reset}m"
            )
            if self._final_roll_session:
                window_note += f" · final roll hour (claim ≤{expire}s)"
            else:
                window_note += " · roll only (save claim for final hour)"
        rolls_txt = "?" if self._state.rolls_left is None else str(self._state.rolls_left)
        if self._state.rolls_us_bonus:
            rolls_txt += f" (+{self._state.rolls_us_bonus} $us)"
        self._log(
            f"$tu OK · {rolls_txt} rolls · "
            f"{self._state.claim_label()}{window_note}"
        )
        self._state.phase = MacroPhase.IDLE
        self._notify()
        self._save_runtime_state()
        return True

    async def run_us_check(self) -> bool:
        """Send bare ``$us`` and report stacked rolls. Returns False on timeout."""
        if self.is_running:
            return False
        self._actions.drain_queue()
        self._log("Sent $us")
        self._notify()
        stacked = await self._read_us_stack()
        if stacked is None:
            self._log("$us timeout")
            self._notify()
            return False
        self._state.us_stacked = stacked
        self._log(f"$us OK · {stacked:g} stacked")
        self._notify()
        return True

    def _minigame_start_blocked(self, label: str) -> bool:
        """Refuse to start a roll session on top of a running minigame.

        The GUI checks this too, but it checks on the Qt thread and then hands
        the start to the event loop — so a Start clicked in the same instant as
        a Play button passes both checks. This is the one place that sees the
        final answer, immediately before the task is created.
        """
        cb = self._minigames_busy
        if cb is None or not cb():
            return False
        self._log(f"{label}: not starting — a minigame is still running")
        return True

    def start(self, *, session_meta: dict[str, Any] | None = None) -> None:
        if self.is_running:
            return
        if self._minigame_start_blocked("hourly macro"):
            return
        if session_meta:
            self.begin_session("hourly", session_meta)
        self._force_divorce = None
        self._stop.clear()
        self._task = asyncio.create_task(self._run_cycle(), name="roll-cycle")

    def start_force_divorce_mode(
        self,
        *,
        session_meta: dict[str, Any] | None = None,
    ) -> None:
        """Roll the hourly loop, but claim only the harem's most valuable character.

        Deliberately the *same* loop as :meth:`start`: the farm is hourly
        rolling with a different claim policy and two extra steps, and every
        behaviour the user asked to keep — refill waits, minigames, perk 8/9,
        the notification disconnect — is already there.
        """
        if self.is_running:
            return
        if self._minigame_start_blocked("$forcedivorce mode"):
            return
        if session_meta:
            self.begin_session("forcedivorce", session_meta)
        self._force_divorce = ForceDivorceSession()
        # Limits left over from an earlier $us run must not halt the hunt.
        self._us_stop = UsModeStopOptions()
        self._us_rolls_done = 0
        self._stop.clear()
        self._task = asyncio.create_task(
            self._run_cycle(), name="forcedivorce-roll-cycle"
        )

    def start_us_mode(
        self,
        *,
        session_meta: dict[str, Any] | None = None,
        us_stop: UsModeStopOptions | None = None,
    ) -> None:
        if self.is_running:
            return
        if self._minigame_start_blocked("$us mode"):
            return
        if session_meta:
            self.begin_session("us", session_meta)
        self._us_stop = us_stop or us_stop_from_config(self._config)
        self._us_rolls_done = 0
        self._us_schedule_entered = False
        self._us_schedule_wait_logged = False
        self._us_halt_reason = None
        self._stop.clear()
        self._task = asyncio.create_task(self._run_us_cycle(), name="us-roll-cycle")

    async def _run_cycle(self) -> None:
        session_reason = "finished"
        try:
            enter_macro_activity(self._monitor)
            self._actions.drain_queue()
            self._reset_roll_stop_tracker()

            if not await self._restore_connection_or_retry(where="startup"):
                return

            await self._refresh_perk8_status(at_startup=True)
            await self._run_priority_pause()

            cmd = self._config.normalized_roll_command()
            roll_index = 0
            tu_fresh = False
            if self._persist_tu_state_enabled():
                restore = self._restore_runtime_state()
                if can_skip_initial_tu(restore):
                    tu_fresh = True
                    self._log("Using saved $tu state — skipping initial $tu")
                elif restore.message and restore.message != "persist disabled":
                    self._log(
                        f"Saved $tu state unavailable ({restore.message}) — running $tu"
                    )

            self._log("Macro starting (continuous hourly mode)")

            transient_recoveries = 0
            while not self._stop.is_set():
                try:
                    if not await self._restore_connection_or_retry(where="hourly loop"):
                        break

                    await self._run_priority_pause()

                    if not tu_fresh:
                        if not await self.run_tu():
                            halt = await self._maintenance_halt("Macro")
                            if halt == "stop":
                                break
                            if halt == "retry":
                                tu_fresh = False
                                continue
                            self._log("$tu failed — stopping")
                            break
                    tu_fresh = False

                    await self._maybe_refresh_perk8_status()
                    await self._maybe_play_daily_minigames()
                    # Once-a-day $kl, with the day's other start-of-day steps
                    # and before any of today's rolling.
                    await self._maybe_auto_kakera_loot(at="day_start")

                    # The farm's own step: pick a target once a day, and
                    # divorce it whenever a claim slot is in hand. It runs
                    # before the batch so the character is already in the pool
                    # for this hour's rolls.
                    if await self._run_force_divorce_step():
                        # A divorce just landed. Give Mudae a beat to finish
                        # with it before the roll stream starts.
                        await self._sleep(_FORCE_DIVORCE_STEP_PAUSE_SEC)
                    if self._stop.is_set():
                        break

                    pool = int(self._state.rolls_left or 0)
                    if pool > 0 and self.before_roll_batch is not None:
                        try:
                            await self.before_roll_batch()
                        except Exception as exc:  # noqa: BLE001 - alts must not stop the main
                            self._log(f"Alts: $tu before the batch failed ({exc})")
                        if self._stop.is_set():
                            break
                    if pool <= 0:
                        # No hourly rolls, but the farm's target may still be
                        # out there — on a restart mid-exposure it always is.
                        # The $us stack is then the only thing that can close
                        # the exposure before the refill, so hunt before
                        # settling in to wait an hour with the account's most
                        # valuable character sitting unowned.
                        hunted = await self._force_divorce_us_hunt([], roll_index)
                        if self._batch_cut_at_reset:
                            self._batch_cut_at_reset = False
                            if self._stop.is_set() or not await self._wait_past_reset_after_cut():
                                break
                            tu_fresh = False
                            continue
                        # Hourly rolls again: a $tu inside the hunt saw the reset.
                        if hunted or int(self._state.rolls_left or 0) > 0:
                            tu_fresh = False
                            continue
                        await self._alts_only_session()
                        if self._stop.is_set():
                            break
                        await self._maybe_auto_kakera_loot(at="hour_end")
                        if not await self._wait_for_hourly_refill():
                            break
                        tu_fresh = True
                        continue

                    # Fresh record list per hourly batch: claim-best runs inside the
                    # segment, and keeping every hour's records would grow forever
                    # on multi-day runs.
                    # A slot bought by ``$rt`` is reserved only within the
                    # batch it was bought in; a later session's end-of-batch
                    # claim is free to spend an ordinary open slot.
                    self._state.rt_claim_slot_for = ""
                    session_records: list[RollRecord] = []
                    done, claimed, roll_index = (
                        await self._roll_hourly_normal_segment(
                            cmd,
                            session_records,
                            roll_index,
                            normal_rolls=pool,
                        )
                    )
                    if self._batch_cut_at_reset:
                        # The reset ends this hour: its leftovers are gone and
                        # the new hour starts over from $tu — the farm's step,
                        # the alts' $tu, a fresh count — as any hour does.
                        self._batch_cut_at_reset = False
                        if self._stop.is_set() or not await self._wait_past_reset_after_cut():
                            break
                        tu_fresh = False
                        continue
                    if await self._force_divorce_us_hunt(session_records, roll_index):
                        claimed = True
                    if self._batch_cut_at_reset:
                        self._batch_cut_at_reset = False
                        if self._stop.is_set() or not await self._wait_past_reset_after_cut():
                            break
                        tu_fresh = False
                        continue
                    remaining = int(self._state.rolls_left or 0)
                    if done == 0 and not claimed and remaining <= 0:
                        await self._maybe_auto_kakera_loot(at="hour_end")
                        if not await self._wait_for_hourly_refill():
                            break
                        tu_fresh = True
                        continue
                    if done == 0 and not claimed:
                        halt = await self._maintenance_halt("Macro")
                        if halt == "stop":
                            break
                        if halt == "retry":
                            tu_fresh = False
                            continue
                        self._log("Roll failed — stopping")
                        break
                    if claimed:
                        if self._stop.is_set():
                            break
                        if remaining:
                            self._log(
                                f"{remaining} roll(s) left this hour — "
                                "continuing after claim"
                            )
                        tu_fresh = True
                        continue
                    if remaining > 0:
                        # A missed footer left rolls in the pool after this pass
                        # (chaos +N is spent inside the batch now). Keep rolling
                        # straight away: a $tu here can omit the extras, and it
                        # would put those rolls after the end-of-batch claim.
                        tu_fresh = True
                        continue

                    await self._maybe_auto_kakera_loot(at="hour_end")
                    if not await self._wait_for_hourly_refill():
                        break
                    tu_fresh = True
                except Exception as exc:
                    recovered = await self._recover_transient_connection(
                        exc,
                        label="Macro",
                        recoveries=transient_recoveries,
                    )
                    if recovered is None:
                        raise
                    transient_recoveries = recovered
                    tu_fresh = False

            self._log("Macro finished")
        except asyncio.CancelledError:
            session_reason = "stopped"
            self._log("Macro stopped")
        except Exception as exc:  # noqa: BLE001 - surface to the activity log
            session_reason = "stopped" if is_fatal_runtime_error(exc) else "error"
            self._log(f"Macro error: {exc}")
        finally:
            if self._stop.is_set() and session_reason == "finished":
                session_reason = "stopped"
            self._save_runtime_state()
            self._finish_session(session_reason)
            exit_macro_activity(self._monitor)
            self._state.phase = MacroPhase.IDLE
            self._notify()
            self._task = None

    async def _lookup_late_roll(
        self,
        cmd: str,
        command_id: int | None,
    ) -> tuple[Any, Any] | None:
        """A roll embed that arrived after the wait gave up."""
        finder = getattr(self._actions, "find_recent_roll", None)
        if finder is None:
            return None
        try:
            return await finder(
                roll_command=cmd,
                after_id=command_id,
                ignore_ids=self._seen_roll_message_ids,
            )
        except Exception:
            return None

    def _should_continue_after_embed_timeout(
        self,
        outcome: _RollOutcome,
        embed_timeouts: int,
    ) -> bool:
        """Keep the hourly batch going when $tu still has rolls to spend."""
        if not outcome.embed_timeout:
            return False
        if embed_timeouts + 1 >= _MAX_ROLL_TIMEOUT_RETRIES:
            return False
        return int(self._state.rolls_left or 0) > 0

    async def _perform_roll(
        self,
        cmd: str,
        roll_index: int,
        session_records: list[RollRecord],
        *,
        us_roll: bool = False,
        stop_on_interrupt: bool = True,
    ) -> _RollOutcome:
        """Send one roll, log it, react, and optionally claim on an interrupt trigger."""
        await self._drain_pending_perk6_spawns(
            roll_index,
            session_records,
            us_roll=us_roll,
            stop_on_interrupt=stop_on_interrupt,
        )

        self._state.phase = MacroPhase.ROLLING
        self._notify()

        qsize = getattr(self._actions, "queue_size", lambda: 0)()
        self._log(f"Roll {roll_index}: ${cmd}")
        self._log_debug(f"roll {roll_index}: sending ${cmd} · queue={qsize}")
        command_id = await self._send_command_with_reconnect(
            cmd, label=f"Roll {roll_index}"
        )
        result = None
        waited = 0.0
        for stage, timeout in enumerate(_ROLL_EMBED_TIMEOUTS_SEC, start=1):
            result = await self._actions.wait_for_roll(
                roll_command=cmd,
                timeout=timeout,
            )
            if result is not None:
                break
            waited += timeout
            if stage < len(_ROLL_EMBED_TIMEOUTS_SEC):
                late = await self._lookup_late_roll(cmd, command_id)
                if late is not None:
                    self._log(
                        f"Roll {roll_index}: embed was already in the channel "
                        f"— not resending ${cmd}"
                    )
                    result = late
                    break
                self._log(
                    f"Roll {roll_index}: no embed after {timeout:g}s — "
                    f"resending ${cmd}"
                )
                self._log_debug(
                    f"roll {roll_index}: no embed after {waited:g}s — "
                    f"resending ${cmd} before {_ROLL_EMBED_TIMEOUTS_SEC[stage]:g}s wait"
                )
                resent_id = await self._send_command_with_reconnect(
                    cmd,
                    label=f"Roll {roll_index} retry",
                )
                if resent_id is not None:
                    command_id = resent_id
        if result is None:
            self._log("Roll embed timeout")
            self._log_debug(
                f"roll {roll_index}: embed timeout after {waited:g}s · "
                f"queue={getattr(self._actions, 'queue_size', lambda: 0)()}"
            )
            return _RollOutcome(ok=False, embed_timeout=True)

        snapshot, parsed = result
        self._seen_roll_message_ids.add(snapshot.message_id)
        if parsed.kind == MessageKind.ROLL_LIMIT:
            fields = parsed.fields
            self._state.rolls_left = 0
            self._state.chaos_rolls_left = 0
            if fields.get("rolls_reset_minutes") is not None:
                self._state.set_rolls_reset(int(fields["rolls_reset_minutes"]))
            self._notify()
            self._log(parsed.summary or "Hourly roll limit reached")
            return _RollOutcome(ok=False, rolls_left=0, roll_limit=True)

        outcome = await self._process_roll_embed(
            snapshot,
            parsed,
            roll_index,
            session_records,
            us_roll=us_roll,
            stop_on_interrupt=stop_on_interrupt,
        )
        if not outcome.ok or _is_unclaimed_roll(parsed.fields):
            # Only an owned character can carry perk 6, so there is no spawn to
            # wait for. On a new account that is most rolls, and the claim
            # buttons of the first ones are already running out.
            return outcome

        spawn_outcome = await self._handle_perk6_spawn_followup(
            parent_name=parsed.fields.get("character_name"),
            roll_index=roll_index,
            session_records=session_records,
            us_roll=us_roll,
            stop_on_interrupt=stop_on_interrupt,
            rolls_left=outcome.rolls_left,
        )
        if spawn_outcome is None:
            return outcome
        if spawn_outcome.stop:
            return spawn_outcome
        if spawn_outcome.claimed:
            outcome = _RollOutcome(
                ok=True,
                rolls_left=outcome.rolls_left,
                claimed=True,
                stop=False,
            )
        return outcome

    async def _process_roll_embed(
        self,
        snapshot: Any,
        parsed: Any,
        roll_index: int,
        session_records: list[RollRecord],
        *,
        us_roll: bool,
        stop_on_interrupt: bool,
        log_prefix: str = "",
    ) -> _RollOutcome:
        """Run claim / kakera / sphere checks for one character embed."""
        # The re-fetch only looks for late kakera / sphere buttons, which an
        # unclaimed character never has.
        if not _is_unclaimed_roll(parsed.fields):
            snapshot, parsed = await self._refresh_roll_snapshot(snapshot, parsed)
        fields = dict(parsed.fields)
        name = fields.get("character_name") or "?"
        ka = fields.get("total_kakera")
        ka_text = f" · {ka} ka" if ka is not None else ""
        wished = fields.get("wished_by")
        if wished:
            ka_text += f" · wish×{len(wished)}"
        spawn_note = ""
        if fields.get("perk_6"):
            spawner = fields.get("spawned_by") or "?"
            spawn_note = f" · perk 6 spawn by {spawner}"
        self._log_debug(f"{log_prefix}→ {name}{ka_text}{spawn_note}")
        self._log(format_roll_line(fields))

        if self._state.note_key_limit(fields.get("key_limit")):
            self._log(
                f"Hourly key limit reached ({int(self._state.key_limit_hit):,} "
                "keys/h) — rolls still count but grant no keys"
            )

        rl = fields.get("rolls_left")
        if not fields.get("perk_6"):
            # Perk-6 spawns are free, so they never come off a pool.
            if rl is not None:
                self._apply_roll_footer_pool_count(int(rl), us_roll=us_roll)
            else:
                self._consume_roll(us_roll=us_roll)
        self._notify()

        record = RollRecord(
            message_id=snapshot.message_id,
            character_name=fields.get("character_name"),
            fields=fields,
            rolled_at=time.monotonic(),
        )
        session_records.append(record)
        if self.smart_kakera is not None:
            self.smart_kakera.record(
                fields,
                self._state,
                colours=self._config.us_kakera_colours(perk8=bool(fields.get("perk_8"))) if us_roll else None,
            )

        if fields.get("keys") or fields.get("omega_keys"):
            from mudae.key_log import record_roll_key_events

            if record_roll_key_events(snapshot, fields, from_macro=True):
                self._notify_keys()

        farm_outcome = await self._force_divorce_roll_check(record, fields, rl)
        if farm_outcome is not None:
            return farm_outcome

        wishlist_characters, wishlist_series = (
            self._wishlist_get() if self._wishlist_get else ([], [])
        )
        claim_ctx = RollInterruptContext(
            fields=fields,
            own_user_ids=self._state.own_user_ids,
            wishlist_characters=wishlist_characters,
            wishlist_series=wishlist_series,
        )
        interrupt = evaluate_claim_trigger(
            claim_ctx,
            self._config.character_claim,
            self._state,
            final_hour=self._final_roll_session,
        )
        if interrupt is None:
            self._offer_spare_claim(record, claim_ctx)
        if interrupt is not None:
            if stop_on_interrupt:
                self._log(f"{interrupt.reason} — stop rolling, claim now")
            else:
                self._log(f"{interrupt.reason} — claim now (continuing $us rolls)")
            self._state.phase = MacroPhase.POST_ROLL
            self._notify()
            claimed = await self._make_post_roll_handler().claim_record(
                record,
                reason=interrupt.reason,
                allow_rt=interrupt.code == "wish_ping",
            )
            if not claimed:
                self._offer_spare_claim(record, claim_ctx)
            if (
                not us_roll
                # The farm claims a character that is very likely wished, and
                # stopping there would end the day's rolling at the first
                # successful cycle — the opposite of what the mode is for.
                and self._force_divorce is None
                and interrupt.code == "wish_ping"
                and claimed
                and should_stop_after_wish_claim(self._state)
            ):
                self._log("Wish claimed — no claim or $rt left, stopping macro")
                self._stop.set()
            return _RollOutcome(
                ok=True,
                rolls_left=rl,
                claimed=claimed,
                stop=stop_on_interrupt,
            )

        kakera_rules = self._config.kakera_rules_for_roll(
            us_roll=us_roll, perk8=bool(fields.get("perk_8"))
        )
        extras_before = chaos_extra_rolls(self._state)
        await self._make_kakera_reactor().react(
            message_id=snapshot.message_id,
            fields=fields,
            roll_index=roll_index,
            rules=kakera_rules,
        )
        if chaos_extra_rolls(self._state) > extras_before:
            # Pool just grew — abandon a stop-at-2 tail so the new rolls are spent.
            self._reset_roll_stop_tracker()
        await self._make_sphere_reactor().react(
            message_id=snapshot.message_id,
            fields=fields,
            roll_index=roll_index,
            us_roll=us_roll,
        )
        return _RollOutcome(ok=True, rolls_left=rl)

    async def _handle_perk6_spawn_followup(
        self,
        *,
        parent_name: str | None,
        roll_index: int,
        session_records: list[RollRecord],
        us_roll: bool,
        stop_on_interrupt: bool,
        rolls_left: int | None,
    ) -> _RollOutcome | None:
        """Wait for and process a perk-6 spawn triggered by the roll just handled."""
        if not parent_name:
            return None

        result = await self._wait_for_matching_perk6_spawn(parent_name)
        if result is None:
            return None

        snapshot, parsed = result
        spawn_outcome = await self._process_perk6_spawn(
            snapshot,
            parsed,
            roll_index=roll_index,
            session_records=session_records,
            us_roll=us_roll,
            stop_on_interrupt=stop_on_interrupt,
            rolls_left=rolls_left,
        )
        self._log(
            f"perk 6: settled — waiting {_PERK6_POST_SETTLE_SEC:g}s "
            "before next roll"
        )
        await asyncio.sleep(_PERK6_POST_SETTLE_SEC)
        return spawn_outcome

    async def _wait_for_matching_perk6_spawn(
        self,
        parent_name: str,
    ) -> tuple[Any, Any] | None:
        """Poll for a perk-6 spawn tied to ``parent_name``, then scan the queue."""
        collect = getattr(self._actions, "collect_queued", None)
        if collect is not None:
            queued = collect(
                lambda snapshot, parsed: (
                    not snapshot.edited
                    and is_perk6_spawn_parse_result(
                        parsed,
                        parent_character=parent_name,
                    )
                )
            )
            if queued:
                return queued[0]

        deadline = time.monotonic() + _PERK6_SPAWN_WAIT_SEC
        while time.monotonic() < deadline:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            result = await self._actions.wait_for_perk6_spawn(
                parent_character=parent_name,
                timeout=min(_PERK6_SPAWN_POLL_SEC, remaining),
            )
            if result is not None:
                return result

        if collect is not None:
            queued = collect(
                lambda snapshot, parsed: (
                    not snapshot.edited
                    and is_perk6_spawn_parse_result(
                        parsed,
                        parent_character=parent_name,
                    )
                )
            )
            if queued:
                return queued[0]
        return None

    async def _process_perk6_spawn(
        self,
        snapshot: Any,
        parsed: Any,
        *,
        roll_index: int,
        session_records: list[RollRecord],
        us_roll: bool,
        stop_on_interrupt: bool,
        rolls_left: int | None,
    ) -> _RollOutcome:
        spawn_name = parsed.fields.get("character_name") or "?"
        spawner = parsed.fields.get("spawned_by") or "?"
        self._log(
            f"perk 6: {spawn_name} spawned by {spawner} "
            f"(roll {roll_index}) — reacting before next roll"
        )
        self._notify()

        spawn_outcome = await self._process_roll_embed(
            snapshot,
            parsed,
            roll_index,
            session_records,
            us_roll=us_roll,
            stop_on_interrupt=stop_on_interrupt,
            log_prefix="perk 6 · ",
        )
        if spawn_outcome.rolls_left is None:
            spawn_outcome = _RollOutcome(
                ok=spawn_outcome.ok,
                rolls_left=rolls_left,
                claimed=spawn_outcome.claimed,
                stop=spawn_outcome.stop,
            )
        return spawn_outcome

    async def _drain_pending_perk6_spawns(
        self,
        roll_index: int,
        session_records: list[RollRecord],
        *,
        us_roll: bool,
        stop_on_interrupt: bool,
    ) -> None:
        """Service perk-6 spawns already sitting in the queue (prevents falling behind)."""
        collect = getattr(self._actions, "collect_queued", None)
        if collect is None:
            return
        pending = collect(
            lambda snapshot, parsed: (
                not snapshot.edited
                and bool(parsed.fields.get("perk_6") or parsed.fields.get("is_perk_6_spawn"))
            )
        )
        for snapshot, parsed in pending:
            spawn_name = parsed.fields.get("character_name") or "?"
            spawner = parsed.fields.get("spawned_by") or "?"
            self._log(
                f"perk 6: queued spawn {spawn_name} (by {spawner}) — "
                "processing before next roll"
            )
            await self._process_perk6_spawn(
                snapshot,
                parsed,
                roll_index=roll_index,
                session_records=session_records,
                us_roll=us_roll,
                stop_on_interrupt=stop_on_interrupt,
                rolls_left=self._state.rolls_left,
            )
            self._log(
                f"perk 6: settled — waiting {_PERK6_POST_SETTLE_SEC:g}s "
                "before next roll"
            )
            await asyncio.sleep(_PERK6_POST_SETTLE_SEC)

    def _roll_has_react_buttons(self, fields: dict[str, Any], snapshot: Any) -> bool:
        buttons = list(fields.get("buttons") or getattr(snapshot, "buttons", []) or [])
        return any(
            isinstance(btn, dict)
            and (is_kakera_button(btn) or is_sphere_button(btn))
            and not btn.get("disabled")
            for btn in buttons
        )

    async def _refresh_roll_snapshot(
        self,
        snapshot: Any,
        parsed: Any,
    ) -> tuple[Any, Any]:
        """Re-fetch slow embeds so kakera/sphere buttons are present before reacting."""
        if self._roll_has_react_buttons(parsed.fields, snapshot):
            return snapshot, parsed
        fetch = getattr(self._monitor, "fetch_message_snapshot", None)
        if fetch is None:
            return snapshot, parsed
        try:
            fresh = await fetch(snapshot.message_id)
        except Exception:
            return snapshot, parsed
        if fresh is None:
            return snapshot, parsed
        fresh_parsed = parse_mudae_message(fresh)
        if self._roll_has_react_buttons(fresh_parsed.fields, fresh):
            return fresh, fresh_parsed
        return snapshot, parsed

    async def _claim_best_at_session_end(
        self,
        session_records: list[RollRecord],
        claimed_via_interrupt: bool,
    ) -> None:
        if (
            session_records
            and not self._stop.is_set()
            and not claimed_via_interrupt
            and self._final_roll_session
        ):
            self._state.phase = MacroPhase.POST_ROLL
            self._notify()
            await self._make_post_roll_handler().claim_best(
                session_records,
                context="final roll hour before claim reset",
                final_hour=True,
            )
        elif session_records and not claimed_via_interrupt and not self._final_roll_session:
            rules = self._config.character_claim
            if rules.enabled and not rules.only_final_hour:
                self._state.phase = MacroPhase.POST_ROLL
                self._notify()
                await self._make_post_roll_handler().claim_best(
                    session_records,
                    context="batch end (any hour)",
                    final_hour=False,
                )
            else:
                self._log(
                    f"Rolled {len(session_records)} this hour — "
                    "claim best skipped (not final hour; buttons expire)"
                )
        await self._alts_at_batch_end(session_records)

    # Too little of the hour left for the alts to start rolling in.
    _ALTS_ONLY_MIN_SEC = 60.0

    async def _alts_only_session(self) -> None:
        """The main has no rolls this hour: the alts still use theirs.

        Their usual session, start and end, with nothing of the main's between.
        Once an hour, and never past the refill the main is about to wait for.
        """
        if self.before_roll_batch is None or self.alt_batch_end is None:
            return
        if time.time() < self._alts_served_until:
            return
        if (
            self._state.rolls_reset_minutes is None
            or self._seconds_until_rolls_reset() < self._ALTS_ONLY_MIN_SEC
        ):
            return
        self._log("No rolls for the main this hour — the alts take their turn")
        self._alts_only_hour = True
        try:
            await self.before_roll_batch()
            await self._alts_at_batch_end([])
        except Exception as exc:  # noqa: BLE001 - alts must not stop the main
            self._log(f"Alts: their session failed ({exc})")
        finally:
            self._alts_only_hour = False
            self._mark_alts_served()

    def _mark_alts_served(self) -> None:
        self._alts_served_until = time.time() + max(0.0, self._seconds_until_rolls_reset())

    @property
    def alts_out_of_time(self) -> bool:
        """The refill the main waits for is here: the alts stop rolling."""
        return self._alts_only_hour and self._seconds_until_rolls_reset() <= 0

    async def _alts_at_batch_end(self, session_records: list[RollRecord]) -> None:
        """After the main's own claim: alts take the best rolls left (2nd,
        3rd … in turn order), then give what they claimed to the main.

        Same hours as the main's batch-end pick: the final roll session, or
        any hour when the preset claims at the end of every batch.
        """
        if self.alt_batch_end is None or self._stop.is_set():
            return
        from macro.alt_claims import rank_for_alts

        rules = self._config.character_claim
        final = bool(self._final_roll_session)
        ranked: list[RollRecord] = []
        if session_records and rules.enabled and (final or not rules.only_final_hour):
            ranked = rank_for_alts(
                session_records,
                rules,
                self._state,
                final_hour=final,
                expire_sec=self._make_post_roll_handler()._claim_expire_sec(),
            )
        try:
            await self.alt_batch_end(ranked)
            if int(self._state.rolls_left or 0) <= 0:
                self._mark_alts_served()
        except Exception as exc:  # noqa: BLE001 - alts must not stop the main
            self._log(f"Alts: batch end failed ({exc})")

    def _consume_roll(self, *, us_roll: bool) -> None:
        """Count one roll off the pool this roll was spending.

        Mudae only prints "N rolls left" in a roll footer near the end of the
        pool, so without a local decrement the status bar would sit on the last
        ``$tu`` figure for a whole batch. The next ``$tu`` is authoritative and
        overwrites this, so a wrong guess here is cosmetic and short-lived.

        ``$us`` rolls come off the stacked bonus first — that is why leftover
        normal rolls survive a full ``$us`` cycle and have to be spent explicitly.
        """
        if us_roll:
            bonus = self._state.rolls_us_bonus
            if bonus is not None and bonus > 0:
                self._state.rolls_us_bonus = bonus - 1
                return
        extras = chaos_extra_rolls(self._state)
        if extras > 0:
            self._state.chaos_rolls_left = extras - 1
        left = self._state.rolls_left
        if left is not None and left > 0:
            self._state.rolls_left = left - 1
        if self._persist_tu_state_enabled():
            self._save_runtime_state()

    def _reset_roll_stop_tracker(self) -> None:
        self._sync_roll_stop_config()
        self._roll_stop = RollStopTracker(
            threshold=self._roll_stop.threshold,
            tail_count=self._roll_stop.tail_count,
        )

    def _should_roll_normal_in_us_mode(self) -> bool:
        """True while normal hourly rolls still need the standard macro pass."""
        rl = self._state.rolls_left
        if rl is None or int(rl) <= 0:
            return False
        self._sync_roll_stop_config()
        if self._roll_stop.tail_remaining is not None and self._roll_stop.tail_remaining > 0:
            return True
        if self._roll_stop.saw_warning:
            return False
        return True

    def _apply_roll_footer_pool_count(self, count: int, *, us_roll: bool) -> None:
        """Map Mudae's low-roll footer to the pool it actually refers to.

        During ``$us`` rolls the footer tracks the ``$us`` usable pool, not hourly
        rolls. Chaos ``+N rolls this hour`` are ordinary hourly rolls and are
        already in this footer when Mudae prints it.
        """
        if us_roll and (self._state.rolls_us_bonus or 0) > 0:
            self._state.rolls_us_bonus = count
            return
        if us_roll:
            return
        extras = chaos_extra_rolls(self._state)
        self._state.rolls_left = count
        if extras > 0:
            self._state.chaos_rolls_left = min(extras, count)

    def _clear_phantom_bonus_normal_rolls(self, *, attempted: int | None = None) -> None:
        """Drop a bogus ``rolls_left`` count after Mudae rejects a normal roll."""
        self._state.rolls_left = 0
        self._state.chaos_rolls_left = 0
        self._notify()
        if attempted is not None:
            self._log(
                f"$us mode: {attempted} bonus normal roll(s) unavailable "
                "(hourly limit) — continuing $us rolls"
            )
        else:
            self._log(
                "$us mode: bonus normal rolls unavailable (hourly limit) — "
                "continuing $us rolls"
            )

    def _leftover_normal_rolls(self) -> int | None:
        """Bonus normal rolls to spend explicitly, or ``None`` for the stop-at-2 tail.

        Mudae announces "N rolls left" in a footer only on the way down past the
        threshold, so a pool that *starts* at or below it never triggers the tail
        and the standard pass would roll nothing. That is how one-off bonus rolls
        (chaos kakera and similar random rewards, often 1–15+) get stranded:
        ``$us`` rolls cycle and refill around them forever while the extras sit
        unused. Spend exactly what ``$tu`` reports, then resume ``$us``.
        """
        self._sync_roll_stop_config()
        rl = self._state.rolls_left
        if rl is None or int(rl) <= 0:
            return None
        if self._roll_stop.tail_remaining is not None and self._roll_stop.tail_remaining > 0:
            return None
        if int(rl) <= self._roll_stop.threshold:
            return int(rl)
        return None

    def _check_us_stop(self) -> str | None:
        rules = self._config.kakera_rules_for_roll(us_roll=True)
        return us_stop_reason(
            options=self._us_stop,
            state=self._state,
            rules=rules,
            us_rolls_done=self._us_rolls_done,
        )

    def _us_in_schedule_window(self) -> bool:
        if not self._us_stop.schedule_enabled:
            return True
        return in_local_window(
            self._us_stop.schedule_start,
            self._us_stop.schedule_end,
        )

    def _us_schedule_phase(self) -> str | None:
        """``None`` to spend ``$us``, ``wait`` until the window, or ``stop``."""
        if not self._us_stop.schedule_enabled:
            return None
        if self._us_in_schedule_window():
            self._us_schedule_entered = True
            return None
        if self._us_schedule_entered:
            return "stop"
        return "wait"

    def _us_halt_kind(self) -> str | None:
        """``None``, ``"pause"``, or ``"stop"`` for the current ``$us`` limits."""
        if self._us_schedule_phase() == "stop":
            self._us_halt_reason = "schedule window ended"
            return "stop"
        reason = self._check_us_stop()
        self._us_halt_reason = reason
        if not reason:
            return None
        # The key cap always waits: it lifts at the hourly reset, so quitting
        # would only strand the stack for the rest of the session.
        if us_stop_is_key_limit(reason):
            return "pause"
        if self._us_stop.keep_draining and us_stop_can_pause(reason):
            return "pause"
        return "stop"

    def _log_us_halt(self, kind: str) -> None:
        reason = self._us_halt_reason or self._check_us_stop() or "limit"
        if kind == "pause":
            self._log(f"$us mode: pausing — {reason}")
        else:
            self._log(f"$us mode: stopping — {reason}")

    async def _apply_us_halt(self, halt: str | None) -> str:
        """Turn a halt into ``""``, ``"break"``, or ``"continue"`` for the ``$us`` loop."""
        if halt == "pause":
            if us_stop_is_key_limit(self._us_halt_reason):
                if not await self._wait_for_key_limit_reset():
                    return "break"
                return "continue"
            if not await self._wait_for_us_power():
                return "break"
            return "continue"
        if halt == "stop":
            return "break"
        return ""

    async def _run_normal_roll_segment(
        self,
        cmd: str,
        session_records: list[RollRecord],
        start_index: int,
        *,
        respect_roll_stop: bool = True,
        max_rolls: int | None = None,
        cut_at_reset: bool = False,
    ) -> tuple[int, bool, bool]:
        """Roll normal hourly rolls with standard stop/interrupt rules.

        Returns ``(rolls_done, claimed_via_interrupt, roll_limit_hit)``.

        ``max_rolls`` is the pool as it stood when the batch started, but a chaos
        kakera clicked *during* the batch grants ``+N rolls this hour`` on the
        spot. Those are ordinary hourly rolls, so the budget grows to match and
        they are spent here — before ``_claim_best_at_session_end`` picks from
        the batch — rather than being left for a second pass that would roll
        them after the claim.
        """
        if respect_roll_stop:
            self._sync_roll_stop_config()

        claimed_via_interrupt = False
        done = 0
        embed_timeouts = 0
        stop_rolling = False
        roll_limit_hit = False
        granted_before = int(getattr(self._state, "chaos_rolls_granted", 0) or 0)
        budget = max_rolls

        while not self._stop.is_set() and not stop_rolling:
            if budget is not None and done >= budget:
                break
            if cut_at_reset and self._rolls_reset_due():
                self._batch_cut_at_reset = True
                self._log(
                    f"Rolls reset is due — stopping the batch after {done} roll(s)"
                    + (" to claim before the claim reset" if self._final_roll_session else "")
                )
                break
            if respect_roll_stop and self._roll_stop.should_stop_before_roll(
                self._state.rolls_left
            ):
                break

            await self._run_priority_pause()

            outcome = await self._perform_roll(
                cmd,
                start_index + done + 1,
                session_records,
                us_roll=False,
                # The farm's claim is not a reason to stop the batch: the user
                # wants the rest of the hour's rolls spent as usual once the
                # target is banked.
                stop_on_interrupt=self._force_divorce is None,
            )
            if not outcome.ok:
                if self._should_continue_after_embed_timeout(outcome, embed_timeouts):
                    embed_timeouts += 1
                    left = int(self._state.rolls_left or 0)
                    self._log(
                        f"Roll embed missing — skipping this attempt "
                        f"({embed_timeouts}/{_MAX_ROLL_TIMEOUT_RETRIES}, "
                        f"{left} roll(s) left)"
                    )
                    continue
                roll_limit_hit = outcome.roll_limit
                break
            embed_timeouts = 0
            done += 1
            if outcome.stop:
                claimed_via_interrupt = outcome.claimed
                break

            granted = int(getattr(self._state, "chaos_rolls_granted", 0) or 0)
            if granted > granted_before:
                extra = granted - granted_before
                granted_before = granted
                if budget is not None:
                    budget += extra
                self._log(
                    f"chaos: +{extra} roll(s) added to this batch — "
                    "rolling them before the end-of-batch claim"
                )
                # Mudae's "N rolls left" countdown was for the old pool. Re-arm
                # the tracker so the tail waits for a fresh footer instead of
                # stopping the batch with the new rolls unspent.
                if respect_roll_stop and self._roll_stop.tail_remaining is not None:
                    self._roll_stop.tail_remaining = None
                    self._roll_stop.saw_warning = False

            if respect_roll_stop:
                rl = outcome.rolls_left
                if (
                    rl is not None
                    and int(rl) == self._roll_stop.threshold
                    and not self._roll_stop.saw_warning
                ):
                    self._log(
                        f"Parsed {rl} rolls left — "
                        f"{self._roll_stop.tail_count} more roll(s) then stop"
                    )
                if self._roll_stop.on_roll_parsed(
                    int(rl) if rl is not None else None
                ):
                    self._log("Finished rolls after warning")
                    stop_rolling = True

            await asyncio.sleep(self._config.roll_delay())

        return done, claimed_via_interrupt, roll_limit_hit

    async def _run_us_cycle(self) -> None:
        """Roll out the usable pool, top it up from the ``$us`` stack, repeat.

        Mudae's ``$us`` stack holds a pool of rolls; ``$us <n>`` moves that
        many into the usable count until the next rolls reset, where they (and
        any unused ``$us`` rolls) are wiped. So this loop:

        * always rolls out the *usable* rolls first (already-added ``$us`` rolls,
          then leftover normal ones) so nothing is skipped. That order is
          Mudae's, not a preference: a roll comes off the ``$us`` bonus while any
          is left, so the hourly pool cannot be touched before the bonus is
          spent;
        * tops up with ``$us <n>`` only when the usable pool hits zero;
        * reads the authoritative stacked total via a bare ``$us`` to decide how
          many to request and to know when the stack is exhausted (< 1 left);
        * refuses to add when the hourly rolls reset is within
          ``us_reset_margin_minutes`` — fresh ``$us`` rolls would be wiped;
          pauses until the reset passes, then resumes (rolls normal rolls first).
        """
        session_reason = "finished"
        try:
            enter_macro_activity(self._monitor)
            self._actions.drain_queue()
            self._reset_roll_stop_tracker()
            cmd = self._config.normalized_roll_command()
            margin = max(0, self._config.us_reset_margin_minutes)
            add_delay = self._config.us_add_delay()
            read_before_add_delay = self._config.us_read_before_add_delay()
            # A slot bought by ``$rt`` is reserved only within the batch it
            # was bought in; a later session's end-of-batch claim is free.
            self._state.rt_claim_slot_for = ""
            session_records: list[RollRecord] = []
            claimed_any = False
            roll_index = 0
            self._us_rolls_done = 0
            self._us_schedule_wait_logged = False

            # Track the stack locally so steady state can be "$us N -> roll" once the
            # pool size is known, using Mudae's tick reaction to skip extra $tu polls.
            us_stack: float | None = None
            last_request = 0
            failed_adds = 0
            roll_timeouts = 0
            skip_tu = False
            if self._persist_tu_state_enabled():
                restore = self._restore_runtime_state()
                if can_skip_initial_tu(restore):
                    skip_tu = True
                    self._log("Using saved $tu state — skipping initial $tu")

            stop_bits: list[str] = []
            if self._us_stop.keep_draining:
                stop_bits.append("keep draining (pause on power / reset)")
            if self._us_stop.stop_on_power_exhausted:
                rules = self._config.kakera_rules_for_roll(us_roll=True)
                if rules.enabled:
                    min_cost = _minimum_kakera_cost(self._state, rules)
                    verb = "pause" if self._us_stop.keep_draining else "stop"
                    if min_cost > 0:
                        stop_bits.append(f"{verb} when power < {min_cost:g}%")
                    else:
                        stop_bits.append(f"{verb} on power (paid kakera only)")
            if self._us_stop.stop_on_key_limit:
                stop_bits.append("pause at the hourly key limit")
            if self._us_stop.stop_after_rolls_enabled:
                stop_bits.append(f"stop after {self._us_stop.stop_after_rolls} rolls")
            if self._us_stop.schedule_enabled:
                stop_bits.append(
                    f"local window {self._us_stop.schedule_start}–"
                    f"{self._us_stop.schedule_end}"
                )
            if stop_bits:
                self._log(f"$us mode: {' · '.join(stop_bits)}")
            self._log("$us mode: starting")

            await self._refresh_perk8_status(at_startup=True)
            await self._run_priority_pause()

            transient_recoveries = 0
            while not self._stop.is_set():
                try:
                    await self._run_priority_pause()
                    if not skip_tu:
                        if not await self.run_tu():
                            halt = await self._maintenance_halt("$us mode")
                            if halt == "stop":
                                break
                            if halt == "retry":
                                continue
                            self._log("$us mode: $tu failed — stopping")
                            break

                        await self._maybe_refresh_perk8_status()
                    else:
                        skip_tu = False

                    hourly_left = int(self._state.rolls_left or 0)
                    us_bonus = self._state.rolls_us_bonus or 0
                    reset_m = self._state.rolls_reset_minutes

                    if reset_m is not None and reset_m <= margin:
                        if hourly_left > 0 or us_bonus > 0:
                            self._log(
                                f"$us mode: rolls reset in {reset_m}m — rolling out "
                                f"{hourly_left + us_bonus} usable roll(s) "
                                "before they reset"
                            )
                            # Same order as the steady-state path below, and for
                            # the same reason: Mudae spends the ``$us`` bonus
                            # before the hourly pool, so the bonus rolls are the
                            # ones that go out first and they must carry the
                            # ``$us`` kakera rules.
                            if us_bonus > 0:
                                done, claimed, halt = await self._roll_us_batch(
                                    cmd,
                                    us_bonus,
                                    session_records,
                                    roll_index,
                                    us_roll=True,
                                    respect_us_stop=False,
                                )
                                roll_index += done
                                claimed_any = claimed_any or claimed
                                if halt == "stop":
                                    break
                                keep, roll_timeouts = await self._handle_us_roll_timeout(
                                    done, us_bonus, roll_timeouts
                                )
                                if not keep:
                                    break
                                if done < us_bonus:
                                    continue
                            if hourly_left > 0:
                                self._reset_roll_stop_tracker()
                                segment_start = len(session_records)
                                done, claimed, roll_limit_hit = (
                                    await self._run_normal_roll_segment(
                                        cmd,
                                        session_records,
                                        roll_index,
                                        respect_roll_stop=False,
                                        max_rolls=hourly_left,
                                    )
                                )
                                roll_index += done
                                claimed_any = claimed_any or claimed
                                await self._claim_best_at_session_end(
                                    session_records[segment_start:],
                                    claimed,
                                )
                                if roll_limit_hit and done == 0 and not claimed:
                                    self._clear_phantom_bonus_normal_rolls(
                                        attempted=hourly_left,
                                    )
                                elif done == 0 and not claimed:
                                    keep, roll_timeouts = (
                                        await self._handle_us_roll_timeout(
                                            done, hourly_left, roll_timeouts
                                        )
                                    )
                                    if not keep:
                                        break
                                elif done < hourly_left:
                                    keep, roll_timeouts = (
                                        await self._handle_us_roll_timeout(
                                            done, hourly_left, roll_timeouts
                                        )
                                    )
                                    if not keep:
                                        break
                                    continue
                        if not await self._wait_for_rolls_reset(margin):
                            break
                        us_stack = None
                        last_request = 0
                        failed_adds = 0
                        self._reset_roll_stop_tracker()
                        continue

                    # Bonus first, always. Mudae spends already-added ``$us``
                    # rolls before the hourly pool, so while ``us_bonus > 0``
                    # every roll -- however this loop labels it -- comes off the
                    # bonus and ``rolls_left`` does not move. Running the
                    # leftover-normal branch here rolled once, saw the same
                    # ``rolls_left`` on the next ``$tu``, and rolled once again:
                    # one ``$tu`` per roll until the bonus drained. It also gave
                    # those rolls the hourly kakera rules instead of the ``$us``
                    # ones. Leftover normal rolls are only reachable once the
                    # bonus is spent, which is where this branch now runs.
                    if us_bonus <= 0 and self._should_roll_normal_in_us_mode():
                        leftover = self._leftover_normal_rolls()
                        hourly_left = int(self._state.rolls_left or 0)
                        max_rolls = leftover
                        if leftover is not None:
                            self._log(
                                f"$us mode: {leftover} bonus normal roll(s) — "
                                "using before $us (chaos kakera / random reward)"
                            )
                        else:
                            self._log(
                                f"$us mode: {hourly_left} normal roll(s) — "
                                "standard macro rules"
                            )
                        segment_start = len(session_records)
                        done, claimed, roll_limit_hit = (
                            await self._run_normal_roll_segment(
                                cmd,
                                session_records,
                                roll_index,
                                respect_roll_stop=leftover is None,
                                max_rolls=max_rolls,
                            )
                        )
                        roll_index += done
                        claimed_any = claimed_any or claimed
                        if roll_limit_hit and done == 0 and not claimed:
                            self._clear_phantom_bonus_normal_rolls(
                                attempted=leftover,
                            )
                            await self._claim_best_at_session_end(
                                session_records[segment_start:],
                                claimed,
                            )
                            continue
                        if done == 0 and not claimed:
                            halt = await self._maintenance_halt("$us mode")
                            if halt == "stop":
                                break
                            if halt == "retry":
                                skip_tu = False
                                continue
                            self._log("$us mode: normal roll failed — stopping")
                            break
                        await self._claim_best_at_session_end(
                            session_records[segment_start:],
                            claimed,
                        )
                        continue

                    if us_bonus > 0:
                        schedule_phase = self._us_schedule_phase()
                        if schedule_phase == "stop":
                            self._log(
                                "$us mode: stopping — schedule window ended "
                                "(leftover $us left on the stack)"
                            )
                            break
                        if schedule_phase == "wait":
                            if not await self._wait_for_us_schedule_window():
                                break
                            skip_tu = False
                            continue
                        if last_request > 0 and us_stack is not None:
                            us_stack -= last_request
                        last_request = 0
                        failed_adds = 0

                        done, claimed, halt = await self._roll_us_batch(
                            cmd,
                            us_bonus,
                            session_records,
                            roll_index,
                            us_roll=True,
                        )
                        roll_index += done
                        claimed_any = claimed_any or claimed
                        if halt:
                            self._log_us_halt(halt)
                            action = await self._apply_us_halt(halt)
                            if action == "break":
                                break
                            skip_tu = False
                            continue
                        keep, roll_timeouts = await self._handle_us_roll_timeout(
                            done, us_bonus, roll_timeouts
                        )
                        if not keep:
                            break
                        if done < us_bonus:
                            continue
                        if done >= us_bonus:
                            self._state.rolls_us_bonus = 0
                            self._notify()
                        if us_stack is not None and us_stack < 1:
                            break
                        if (
                            us_stack is not None
                            and us_stack >= 1
                            and failed_adds == 0
                        ):
                            skip_tu = True
                        continue

                    # Usable pool is empty — add more from the $us stack.
                    schedule_phase = self._us_schedule_phase()
                    if schedule_phase == "stop":
                        self._log(
                            "$us mode: stopping — schedule window ended "
                            "(leftover $us left on the stack)"
                        )
                        break
                    if schedule_phase == "wait":
                        if not await self._wait_for_us_schedule_window():
                            break
                        skip_tu = False
                        continue
                    halt = self._us_halt_kind()
                    if halt:
                        self._log_us_halt(halt)
                        action = await self._apply_us_halt(halt)
                        if action == "break":
                            break
                        skip_tu = False
                        continue
                    if (
                        us_stack is not None
                        and us_stack >= 1
                        and failed_adds == 0
                    ):
                        request = self._us_request(us_stack)
                        self._log(
                            f"$us mode: {us_stack:g} stacked — adding "
                            f"{self._config.prefix}us {request}"
                        )
                        message_id = await self._send_command_with_reconnect(
                            f"us {request}",
                            label="$us mode",
                        )
                        last_request = request
                        ticked = bool(
                            message_id
                            and await self._actions.wait_for_mudae_tick(
                                message_id,
                                timeout=add_delay,
                            )
                        )
                        if ticked:
                            us_stack -= request
                            self._state.rolls_us_bonus = request
                            failed_adds = 0
                            last_request = 0
                            self._log(
                                f"$us mode: {self._config.prefix}us {request} "
                                "acknowledged — rolling"
                            )
                            self._notify()
                            await asyncio.sleep(_US_ADD_SETTLE_SEC)
                            skip_tu = True
                            continue

                        self._log(
                            f"$us mode: no Mudae tick on "
                            f"${self._config.prefix}us {request} — checking $tu"
                        )
                        if not await self.run_tu():
                            halt = await self._maintenance_halt("$us mode")
                            if halt == "stop":
                                break
                            if halt == "retry":
                                skip_tu = False
                                continue
                            self._log("$us mode: $tu failed — stopping")
                            break
                        await self._maybe_refresh_perk8_status()
                        confirmed = self._state.rolls_us_bonus or 0
                        if confirmed > 0:
                            us_stack -= request
                            failed_adds = 0
                            last_request = 0
                            skip_tu = True
                            continue

                        failed_adds += 1
                        if failed_adds >= _MAX_FAILED_US_ADDS:
                            self._log(
                                f"$us mode: {self._config.prefix}us {request} "
                                f"not registering after {failed_adds} attempts — "
                                "stopping (Mudae ignored it)"
                            )
                            break
                        us_stack = None
                        last_request = 0
                        await asyncio.sleep(add_delay)
                        continue

                    # Slow path: read the stack (if needed), pause, add, then $tu.
                    just_read_stack = False
                    if us_stack is None or failed_adds > 0:
                        fresh = await self._read_us_stack()
                        if fresh is None:
                            self._log("$us mode: could not read $us stack — stopping")
                            break
                        us_stack = fresh
                        just_read_stack = True

                    if us_stack < 1:
                        self._log("$us mode: no $us rolls left in the stack — stopping")
                        break

                    request = self._us_request(us_stack)
                    if just_read_stack:
                        self._log(
                            f"$us mode: waiting {read_before_add_delay:g}s after "
                            f"$us read before adding rolls"
                        )
                        await asyncio.sleep(read_before_add_delay)
                    self._log(
                        f"$us mode: {us_stack:g} stacked — adding "
                        f"{self._config.prefix}us {request}"
                    )
                    await self._actions.send_command(
                        f"us {request}", prefix=self._config.prefix
                    )
                    last_request = request
                    failed_adds += 1
                    if failed_adds >= _MAX_FAILED_US_ADDS:
                        self._log(
                            f"$us mode: ${self._config.prefix}us {request} not registering "
                            f"after {failed_adds} attempts — stopping (Mudae ignored it)"
                        )
                        break
                    await asyncio.sleep(add_delay)
                except Exception as exc:
                    recovered = await self._recover_transient_connection(
                        exc,
                        label="$us mode",
                        recoveries=transient_recoveries,
                    )
                    if recovered is None:
                        raise
                    transient_recoveries = recovered
                    us_stack = None
                    last_request = 0
                    continue

            await self._claim_best_at_session_end(session_records, claimed_any)
            self._log(f"$us mode: finished ({roll_index} roll(s))")
        except asyncio.CancelledError:
            session_reason = "stopped"
            self._log("$us mode stopped")
        except Exception as exc:  # noqa: BLE001 - surface to the activity log
            session_reason = "stopped" if is_fatal_runtime_error(exc) else "error"
            self._log(f"$us mode error: {exc}")
        finally:
            if self._stop.is_set() and session_reason == "finished":
                session_reason = "stopped"
            self._save_runtime_state()
            self._finish_session(session_reason)
            exit_macro_activity(self._monitor)
            self._state.phase = MacroPhase.IDLE
            self._notify()
            self._task = None

    async def _handle_us_roll_timeout(
        self,
        done: int,
        planned: int,
        roll_timeouts: int,
    ) -> tuple[bool, int]:
        """On a partial batch (roll embed timeout), wait and resume $us mode.

        Returns ``(keep_running, roll_timeouts)``. Resets the counter when the
        full planned batch completes.
        """
        if done >= planned:
            return True, 0
        roll_timeouts += 1
        if roll_timeouts >= _MAX_ROLL_TIMEOUT_RETRIES:
            self._log(
                f"$us mode: roll timeout after {done}/{planned} roll(s) — "
                f"no Mudae character embed after progressive wait; "
                f"stopped after {roll_timeouts} retries"
            )
            return False, roll_timeouts
        if roll_timeouts >= _ROLL_TIMEOUT_RECONNECT_AFTER:
            self._log(
                f"$us mode: {roll_timeouts} consecutive roll timeouts — "
                "forcing Discord reconnect"
            )
            if not await self._force_discord_reconnect():
                self._log("$us mode: reconnect after roll timeout failed — stopping")
                return False, roll_timeouts
            self._actions.drain_queue()
        delay = self._config.us_roll_timeout_retry_delay()
        stages = "/".join(f"{t:g}s" for t in _ROLL_EMBED_TIMEOUTS_SEC)
        self._log(
            f"$us mode: roll timeout after {done}/{planned} roll(s) — "
            f"no character embed ({stages}); "
            f"waiting {delay:g}s then resuming "
            f"({roll_timeouts}/{_MAX_ROLL_TIMEOUT_RETRIES})"
        )
        await asyncio.sleep(delay)
        return True, roll_timeouts

    def _rolls_reset_due(self) -> bool:
        """True once the hour's rolls reset is close enough to stop a batch."""
        left = seconds_until_rolls_reset_estimate(self._state.rolls_reset_at)
        if left is None:
            return False
        cut = _RESET_CUT_FINAL_SEC if self._final_roll_session else _RESET_CUT_SEC
        return left <= cut

    async def _wait_past_reset_after_cut(self) -> bool:
        """Sleep until just past the estimated reset; False when stopped."""
        left = seconds_until_rolls_reset_estimate(self._state.rolls_reset_at)
        wait = max(0.0, (left or 0.0) + _RESET_CUT_TU_PAD_SEC)
        if wait > 0:
            self._log(f"Waiting {wait:.0f}s for the rolls reset, then $tu")
            return await self._sleep_interruptible(wait)
        return not self._stop.is_set()

    def _seconds_until_rolls_reset(self) -> float:
        return seconds_until_rolls_reset(
            self._state.rolls_reset_minutes,
            reset_at=self._state.rolls_reset_at,
        )

    def _seconds_until_perk8_refresh(self) -> float | None:
        return self._perk8.seconds_until_refill()

    def _seconds_until_minigame_refill(self) -> float | None:
        from macro.minigame_daily import load_minigame_record, seconds_until_minigame_refill

        if not self._daily_get:
            return None
        return seconds_until_minigame_refill(load_minigame_record(self._daily_get()))

    async def _sleep_interruptible(self, seconds: float) -> bool:
        return await sleep_interruptible(seconds, ctx=self._ctx)

    async def _wait_for_scheduled_wake(self, seconds: float) -> bool:
        """Sleep until a deadline, waking early for $p/$daily, perk-8, or minigames.

        Notification mode reconnects inside ``_on_scheduled_wake`` so those
        commands are not sent with the gateway down.
        """
        return await wait_for_scheduled_wake(
            seconds,
            ctx=self._ctx,
            wake_hint=earliest_wake_seconds(
                self._perk8.seconds_until_refill,
                self._priority_wake_hint,
                self._seconds_until_minigame_refill,
            ),
            on_wake=self._on_scheduled_wake,
        )

    async def _wait_for_rolls_reset(self, margin: int) -> bool:
        """Pause until the hourly rolls reset is no longer imminent.

        Returns False if the user stops the macro or ``$tu`` fails repeatedly.
        """
        poll_sec = _RESET_POLL_SEC
        self._log(
            "$us mode: pausing until rolls reset "
            "(won't add $us rolls that would be wiped at reset)"
        )
        while not self._stop.is_set():
            if not await self._wait_for_scheduled_wake(poll_sec):
                return False
            await self._maybe_refresh_perk8_status()
            if not await self.run_tu():
                self._log("$us mode: $tu failed while waiting for rolls reset")
                return False
            reset_m = self._state.rolls_reset_minutes
            if reset_m is None or reset_m > margin:
                note = f"next reset in {reset_m}m" if reset_m is not None else "reset passed"
                self._log(f"$us mode: rolls reset complete ({note}) — resuming")
                # The key cap is hourly like the roll pool, so the same
                # rollover puts keys back on the table.
                self._state.clear_key_limit()
                return True
        return False

    async def _wait_for_key_limit_reset(self) -> bool:
        """Pause until the hourly key window turns over, then resume rolling.

        Past the cap a roll still spends a ``$us`` roll and grants no keys, so
        the stack is better left alone for the rest of the hour. The key window
        shares the roll pool's hourly boundary, so the tell is ``$tu``'s reset
        countdown jumping back *up* — that only happens once the hour has
        turned, whereas the raw number says nothing on its own.

        Returns False if the user stops the macro, ``$tu`` fails, or a local
        schedule window ends while waiting.
        """
        limit = self._state.key_limit_hit
        label = f"{int(limit):,} keys/h" if limit is not None else "hourly cap"
        self._log(
            f"$us mode: pausing until the key window resets ({label}) — "
            "leftover $us stays on the stack"
        )
        last_reset_m = self._state.rolls_reset_minutes
        while not self._stop.is_set():
            if (
                self._us_stop.schedule_enabled
                and self._us_schedule_entered
                and not self._us_in_schedule_window()
            ):
                self._log(
                    "$us mode: schedule window ended while waiting for the key window"
                )
                return False

            # The reset deadline is already known, so sleep through the bulk of
            # the countdown in one go rather than polling $tu at it; stop a
            # minute short so the turn is not missed. An unknown deadline falls
            # back to the ordinary poll.
            slice_sec = _RESET_POLL_SEC
            left_m = remaining_minutes(self._state.rolls_reset_at)
            if left_m is not None and left_m > 1:
                slice_sec = max(slice_sec, (left_m - 1) * 60.0)
            if self._us_stop.schedule_enabled:
                until_end = seconds_until_window_end(
                    self._us_stop.schedule_start,
                    self._us_stop.schedule_end,
                )
                if until_end is not None:
                    slice_sec = min(slice_sec, max(1.0, until_end))

            if not await self._wait_for_scheduled_wake(slice_sec):
                return False
            await self._maybe_refresh_perk8_status()
            if not await self.run_tu():
                self._log("$us mode: $tu failed while waiting for the key window")
                return False

            reset_m = self._state.rolls_reset_minutes
            if (
                reset_m is not None
                and last_reset_m is not None
                and reset_m > last_reset_m
            ):
                self._state.clear_key_limit()
                self._log("$us mode: hourly key window reset — resuming")
                return True
            if reset_m is not None:
                last_reset_m = reset_m
        return False

    async def _wait_for_us_power(self) -> bool:
        """Pause until paid kakera is affordable again (regen or usable ``$dk``).

        Returns False if the user stops the macro or ``$tu`` fails repeatedly.
        Daily minigames / perk-8 refresh still run through ``_wait_for_scheduled_wake``.
        """
        rules = self._config.kakera_rules_for_roll(us_roll=True)
        if not us_kakera_power_exhausted(self._state, rules):
            return True
        poll_sec = _RESET_POLL_SEC
        tu_every = 3
        polls = 0
        self._log("$us mode: waiting for reaction power or usable $dk")
        while not self._stop.is_set():
            if (
                self._us_stop.schedule_enabled
                and self._us_schedule_entered
                and not self._us_in_schedule_window()
            ):
                self._log("$us mode: schedule window ended while waiting for power")
                return False
            slice_sec = poll_sec
            until_end = None
            if self._us_stop.schedule_enabled:
                until_end = seconds_until_window_end(
                    self._us_stop.schedule_start,
                    self._us_stop.schedule_end,
                )
                if until_end is not None:
                    slice_sec = min(slice_sec, max(1.0, until_end))
            if not await self._wait_for_scheduled_wake(slice_sec):
                return False
            await self._maybe_refresh_perk8_status()
            polls += 1
            if polls % tu_every == 0:
                if not await self.run_tu():
                    self._log("$us mode: $tu failed while waiting for power")
                    return False
            if not us_kakera_power_exhausted(self._state, rules):
                self._log("$us mode: reaction power recovered — resuming")
                return True
        return False

    async def _wait_for_us_schedule_window(self) -> bool:
        """Pause until the local ``$us`` window. Hourly rolls still get a turn.

        Returns False if the user stops or ``$tu`` fails. Returns True when the
        window is open *or* leftover hourly rolls / an imminent reset should
        run first (the caller continues the main loop).
        """
        start = self._us_stop.schedule_start
        end = self._us_stop.schedule_end
        if not self._us_schedule_wait_logged:
            self._log(
                f"$us mode: waiting until {start} local (window ends {end}) — "
                "hourly rolls still run"
            )
            self._us_schedule_wait_logged = True
        while not self._stop.is_set():
            if self._us_in_schedule_window():
                self._us_schedule_entered = True
                self._log(f"$us mode: {start}–{end} local — starting $us")
                return True
            if (self._state.rolls_left or 0) > 0:
                return True
            margin = max(0, self._config.us_reset_margin_minutes)
            reset_m = self._state.rolls_reset_minutes
            if reset_m is not None and reset_m <= margin:
                return True
            wait_for = seconds_until_window_start(start, end)
            if reset_m is not None:
                until_reset = seconds_until_rolls_reset(
                    reset_m,
                    reset_at=self._state.rolls_reset_at,
                )
                if until_reset > 0:
                    wait_for = min(wait_for, until_reset)
            wait_for = max(1.0, wait_for)
            if not await self._wait_for_scheduled_wake(wait_for):
                return False
            await self._maybe_refresh_perk8_status()
            if not await self.run_tu():
                self._log("$us mode: $tu failed while waiting for schedule")
                return False
        return False

    async def _wait_for_hourly_refill(self) -> bool:
        """Wait until the parsed rolls-reset time, then confirm with ``$tu``."""
        if self._state.rolls_reset_minutes is None:
            self._log("No rolls reset time from $tu — stopping")
            return False

        while not self._stop.is_set():
            reset_m = self._state.rolls_reset_minutes
            if reset_m is None:
                self._log("No rolls reset time from $tu — stopping")
                return False

            if not self._rolls_reset_is_near() and not await self._release_connection_for_notifications():
                self._log("Notification mode: disconnect failed — stopping")
                return False

            until = self._seconds_until_rolls_reset()
            wait_m = int(until // 60)
            self._log(
                f"No rolls remaining — waiting {wait_m}m until hourly refill"
            )
            self._waiting_for_hourly_refill = True
            try:
                woke = await self._wait_for_scheduled_wake(until)
            finally:
                self._waiting_for_hourly_refill = False
            if not woke:
                return False

            if not await self._wait_for_minigame_to_finish("Hourly refill"):
                return False

            if not await self._restore_connection_or_retry(where="hourly refill"):
                return False

            await self._maybe_refresh_perk8_status()
            if not await self.run_tu():
                self._log("$tu failed while waiting for hourly rolls")
                return False

            if (self._state.rolls_left or 0) > 0:
                self._log(
                    f"Hourly rolls available "
                    f"({self._state.rolls_left} roll(s))"
                )
                return True

            new_reset = self._state.rolls_reset_minutes
            if new_reset is not None:
                self._log(f"Reset passed but no rolls yet — waiting {new_reset}m")
                continue

            return False

        return False

    async def _read_us_stack(self, *, attempts: int = 1) -> float | None:
        """Send a bare ``$us`` and return the stacked-roll pool size.

        ``attempts`` above 1 re-sends after a silent Mudae. A bare ``$us`` that
        lands too soon after another command is simply ignored — no reply, no
        error — so one timeout is not evidence that the stack is empty. The
        default stays 1 for the GUI's ``$us`` button, which the user is waiting
        on and can press again.
        """
        tries = max(1, int(attempts))
        for attempt in range(1, tries + 1):
            if self._stop.is_set():
                return None
            self._actions.drain_queue()
            await self._actions.send_command("us", prefix=self._config.prefix)
            result = await self._actions.wait_for(
                lambda snapshot, _parsed: is_us_stack_response(
                    getattr(snapshot, "content", "") or ""
                ),
                timeout=_RESPONSE_TIMEOUT_SEC,
            )
            if result is not None:
                return parse_us_stacked(result[0].content or "")
            if attempt < tries:
                self._log(
                    f"{self._config.prefix}us: no reply "
                    f"(attempt {attempt}/{tries}) — retrying"
                )
                await self._sleep(_US_STACK_RETRY_PAUSE_SEC)
        return None

    def _us_request(self, stack: float, *, hunting: bool = False) -> int:
        """Rolls for the next ``$us N``: Mudae's cap and the preset's, but no
        more than the session cap still allows or the time left can spend."""
        request = self._config.us_batch(stack)
        if self._us_stop.stop_after_rolls_enabled:
            left = int(self._us_stop.stop_after_rolls) - self._us_rolls_done
            request = min(request, max(1, left))
        if hunting:
            seconds = seconds_until_rolls_reset_estimate(self._state.rolls_reset_at)
            if seconds is not None:
                request = min(request, max(1, int(seconds // _HUNT_SEC_PER_ROLL)))
        elif request > US_BASE_REQUEST:
            seconds = seconds_until_rolls_reset_estimate(self._state.rolls_reset_at)
            fits = int((seconds or 0) // _US_SEC_PER_ROLL)
            request = min(request, max(US_BASE_REQUEST, fits))
        return request

    async def _roll_us_batch(
        self,
        cmd: str,
        count: int,
        session_records: list[RollRecord],
        start_index: int,
        *,
        us_roll: bool = True,
        respect_us_stop: bool = True,
        cut_at_reset: bool = False,
    ) -> tuple[int, bool, str | None]:
        """Roll ``count`` times. Returns ``(rolls_done, claimed_any, halt)``.

        ``halt`` is ``None``, ``"stop"``, or ``"pause"``. Unlike the normal
        cycle, an interrupt claim does not end the run — the claim is consumed
        but mass rolling continues so the whole ``$us`` pool is used unless a
        user stop limit triggers. Reset-imminent leftover rolls pass
        ``respect_us_stop=False`` so a power pause cannot sit through the wipe.
        ``cut_at_reset`` (the farm's hunt) stops just short of the rolls reset
        and sets ``_batch_cut_at_reset``: the new hour starts from ``$tu``.
        """
        claimed_any = False
        done = 0
        if respect_us_stop and us_roll and count > 0:
            halt = self._us_halt_kind()
            if halt:
                return 0, False, halt
        for _ in range(count):
            if self._stop.is_set():
                break
            await self._run_priority_pause()
            if cut_at_reset:
                left = seconds_until_rolls_reset_estimate(self._state.rolls_reset_at)
                if left is not None and left <= _RESET_CUT_SEC:
                    self._batch_cut_at_reset = True
                    self._log(
                        f"$forcedivorce: rolls reset is due — stopping the {self._config.prefix}us "
                        f"batch after {done} roll(s)"
                    )
                    break
            outcome = await self._perform_roll(
                cmd,
                start_index + done + 1,
                session_records,
                us_roll=us_roll,
                stop_on_interrupt=False,
            )
            if not outcome.ok:
                break
            done += 1
            if us_roll:
                self._us_rolls_done += 1
                if respect_us_stop:
                    halt = self._us_halt_kind()
                    if halt:
                        return done, claimed_any, halt
            if outcome.claimed:
                claimed_any = True
            await asyncio.sleep(self._config.roll_delay())
        return done, claimed_any, None

    def apply_settings_fields(self, fields: dict[str, Any]) -> None:
        """Update claim timer from parsed $settings (``settimer``)."""
        timer = fields.get("settimer")
        if timer is not None:
            self._state.claim_expire_sec = int(timer)

    def _apply_tu_fields(self, fields: dict[str, Any]) -> None:
        from macro.tu_apply import apply_tu_fields

        apply_tu_fields(self._state, fields)

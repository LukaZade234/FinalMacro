"""Qt bridge between QML UI and Discord channel monitor."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    QObject,
    Property,
    Q_ARG,
    QFileSystemWatcher,
    QMetaObject,
    Qt,
    QTimer,
    QUrl,
    Signal,
    Slot,
)
from PySide6.QtGui import QFont, QGuiApplication

from gui.accounts import AccountStore
from gui.bw_options_store import BwOptions, BwOptionsStore
from gui.invest_options_store import InvestOptions, InvestOptionsStore
from gui.mudae_settings_presets import MudaeSettingsPresetStore
from gui.presets import PresetStore
from gui.run_summary import build_run_summary
from gui.run_target import preset_id_for, resolve_run_target, resolve_scope_target
from gui.scope_fetch import (
    ROUTE_HOP,
    ROUTE_TEMPORARY,
    SCOPE_FETCH_TIMEOUT,
    ScopeFetchPlan,
    plan_scope_fetch,
)
from gui.server_profiles import ServerProfileStore
from gui.settings import SETTINGS_PATH, load_settings, read_settings, save_app_settings
from gui.targets import ResolvedRunTarget, TargetStore
from gui.update_check import MAX_COMMIT_SUMMARY, UpdateStatus, check_for_updates, pull_update
from gui.mudae_wishlist_store import MudaeWishlist, MudaeWishlistStore
from gui.mudae_lists_store import KINDS as MUDAE_LIST_KINDS, MudaeListsStore
from gui.alts_store import AltsStore
from gui.wishlist_store import Wishlist, scope_key
from macro.actions import DiscordActions
from macro.activity_log import ActivityLog, ActivitySeverity, activity_log_text
from macro.config import MacroConfig
from macro.roll_cycle import RollCycleEngine
from macro.settings_apply import SettingsApplyRunner
from macro.wishlist import parse_wishlist_input
from macro.us_stop import (
    UsModeStopOptions,
    overlay_legacy_us_options,
    us_stop_from_config,
)
from macro.sphere_game import OhSphereGame
from macro.oc_game import OcSphereGame
from macro.oq_game import OqSphereGame
from macro.ot_game import OtSphereGame
from macro.minigames import PlayAllMinigames
from macro.kakera_loot import KakeraLootRunner
from macro.state import AccountState, MacroPhase
from mudae.discord_reader import ChannelMonitor
from mudae.parsers.bonus import bonus_sheet_ends
from mudae.parsers.bonus_catalog import fields_to_bonus_display_dict
from mudae.parsers.settings import SETTINGS_FIELD_KEYS
from mudae.parsers.limroul_catalog import (
    LIMROUL_FIELD_KEYS,
    fields_to_limroul_display_dict,
)
from mudae.parsers.ov_catalog import OV_FIELD_KEYS, fields_to_ov_display_dict
from mudae.parsers.shop_catalog import fields_to_shop_display_dict
from mudae.parsers.settings_normalize import normalize_settings_fields
from mudae.settings_commands import (
    ESSENTIAL_APPLY_FIELDS,
    FIELD_GROUPS,
    compliance_status,
    diff_settings,
)
from mudae.settings_catalog import (
    CATALOG_BY_FIELD,
    catalog_to_client_dict,
    coerce_editor_value,
    fields_to_display_dict,
    merge_preset_fields,
)
from mudae.list_formatter import extract_character_names, format_mudae_character_list
from mudae.live_feed import format_live_feed
from mudae.types import MessageKind, MudaeMessageSnapshot, ParseResult

_UPDATE_CHECK_INTERVAL_MS = 30 * 60 * 1000
_UPDATE_STARTUP_DELAY_MS = 4000
_SETTINGS_RELOAD_DEBOUNCE_MS = 400
_STATS_RELOAD_DEBOUNCE_MS = 800
_RUN_SUMMARY_THROTTLE_MS = 1000
# How long smart kakera keeps the event and premium it read off the payouts.
_SMART_RATES_SEC = 600.0
# Between two different Mudae commands in one fetch (MUDAE_LOGIC.md › Spacing commands).
_LIST_COMMAND_GAP_SEC = 1.0

_DEFAULT_UI_LAYOUT = "classic"
_DEFAULT_UI_PALETTE = "tokyonight"
# Must stay in step with `order` in gui/skins.js — Settings lists the designs
# from the QML side while this decides which one may be *stored*, so a design
# missing here is offered and then silently refused. `tests/test_appearance.py`
# reads both files and fails when they drift.
_UI_LAYOUTS = frozenset({"classic", "haul", "console", "boxed", "quiet"})
_UI_PALETTES = frozenset({
    "kakera", "tokyonight", "ember", "phosphor", "ice", "bone", "mono",
})
# Each design was drawn against one palette; picking a design swaps the colours
# to match unless the user has already chosen a palette of their own.
_LAYOUT_PALETTE = {
    "classic": "tokyonight",
    "haul": "kakera",
    "console": "kakera",
    "boxed": "kakera",
    "quiet": "kakera",
}

_PROFILE_META_KEYS = frozenset({
    "command",
    "response_label",
    "part",
    "parts",
    "parser_command",
    "detected_command",
    "command_alias",
    "line_count",
    "cached_settings",
})


def profile_kind_from_parse(parsed: ParseResult) -> str | None:
    """Map parse results to server-profile updates (includes fetch command replies)."""
    if parsed.kind == MessageKind.SETTINGS:
        return "settings"
    if parsed.kind == MessageKind.BONUS:
        return "bonus"
    if parsed.kind == MessageKind.SHOP:
        return "shop"
    if parsed.kind == MessageKind.OV:
        return "ov"
    if parsed.kind == MessageKind.LIMROUL:
        return "limroul"
    if parsed.kind in (MessageKind.KAKERA_BADGES, MessageKind.KAKERA_TOWER, MessageKind.LOOT_PROFILE):
        return parsed.kind.value
    if parsed.kind != MessageKind.COMMAND_RESPONSE:
        return None
    # ``parser_command`` is only stamped when it differs from what was typed, so
    # a reply to a command that is already its own parser id (``$ov``) carries
    # only ``command``. Both are exact ids, so both are safe to match on.
    for key in ("parser_command", "command"):
        candidate = str(parsed.fields.get(key) or "").lower().lstrip("$")
        if candidate in {"settings", "bonus", "shop", "ov", "limroul"}:
            return candidate
    label = str(parsed.fields.get("response_label") or "").lower()
    # No substring test for ``ov``: two letters match far too much. It is
    # recognised by its MessageKind and its exact parser id above.
    if "settings" in label:
        return "settings"
    if "bonus" in label:
        return "bonus"
    if "shop" in label:
        return "shop"
    if parsed.fields.get("setrolls") is not None and parsed.fields.get("gamemode") is not None:
        return "settings"
    return None


def _deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge ``patch`` into a copy of ``base``.

    Lists and scalars from ``patch`` replace those in ``base``. ``None`` in
    ``patch`` clears the key.
    """
    result = dict(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def profile_fields_from_parse(parsed: ParseResult, kind: str) -> dict[str, Any]:
    if kind == "settings":
        allowed = set(SETTINGS_FIELD_KEYS)
        return {key: value for key, value in parsed.fields.items() if key in allowed}
    if kind == "ov":
        allowed = set(OV_FIELD_KEYS)
        return {key: value for key, value in parsed.fields.items() if key in allowed}
    if kind == "limroul":
        allowed = set(LIMROUL_FIELD_KEYS)
        return {key: value for key, value in parsed.fields.items() if key in allowed}
    return {
        key: value
        for key, value in parsed.fields.items()
        if key not in _PROFILE_META_KEYS
    }


class AppBridge(QObject):
    entryReceived = Signal(dict)
    statusChanged = Signal(str)
    connectedChanged = Signal(bool)
    connectingChanged = Signal()
    disconnectingChanged = Signal()
    notificationStandbyChanged = Signal()
    sessionActiveChanged = Signal()
    runActionPendingChanged = Signal()
    usModeOptionsChanged = Signal()
    minimizeToTrayChanged = Signal()
    allowMudaeDmsChanged = Signal()
    appearanceChanged = Signal()
    runSummaryChanged = Signal()
    updateStatusChanged = Signal()
    updateCheckingChanged = Signal()
    updatePullingChanged = Signal()
    autoUpdateCheckChanged = Signal()
    macroPhaseChanged = Signal(str)
    macroStateChanged = Signal()
    macroLogChanged = Signal()
    serversChanged = Signal()
    configChanged = Signal()
    soulmatesChanged = Signal()
    kakeraChanged = Signal()
    spheresChanged = Signal()
    minigamesChanged = Signal()
    keysChanged = Signal()
    mudaeSettingsPresetsChanged = Signal()
    settingsApplyChanged = Signal()
    wishlistChanged = Signal()
    mudaeWishlistChanged = Signal()
    mudaeListsChanged = Signal()
    altsChanged = Signal()
    altsLiveChanged = Signal()
    refusedTokenChanged = Signal()
    listSendChanged = Signal()
    scopeFetchChanged = Signal()
    bwOptionsChanged = Signal()
    investChanged = Signal()

    def __init__(self) -> None:
        super().__init__()
        app = QGuiApplication.instance()
        self._system_font = QFont(app.font()) if app is not None else QFont()
        self._ui_system_fonts = False
        saved = load_settings()
        self._profiles = ServerProfileStore()
        self._accounts = AccountStore()
        self._presets = PresetStore()
        self._mudae_settings_presets = MudaeSettingsPresetStore()
        self._targets = TargetStore()
        self._wishlist = Wishlist()
        self._mudae_wishlists = MudaeWishlistStore()
        self._mudae_lists = MudaeListsStore()
        # Multi-account: each alt's parts and the turn order (Alts page), the
        # Run page's "Alts: on" switch, and while a run has alts up, the
        # channel's turn coordinator and the alts' connections.
        self._alts = AltsStore()
        self._alts_on = False
        self._alt_pool: Any = None
        # Tokens Discord turned away since the last Connect, and the run account
        # that was stopped by it ({} when none).
        self._refused_tokens: set[str] = set()
        self._refused_run: dict[str, str] = {}
        self._switching_token = ""
        self._alt_kakera: Any = None
        self._alt_claims: Any = None
        self._alt_rolls: Any = None
        from macro.alt_ledger import AltLedger

        # Alts › Ledger: daily totals, transfers and pending gives, on disk.
        self._alt_ledger = AltLedger()
        # The alt a temporary-connection sheet fetch is for (Alts › Sheets).
        self._scope_fetch_alt = ""
        from macro.kakera_history import DEFAULT_PATH as KAKERA_HISTORY_PATH
        from macro.kakera_history import KakeraHistory
        from macro.smart_kakera import SmartKakera

        self._kakera_history = KakeraHistory(KAKERA_HISTORY_PATH)
        self._smart_bonuses_cache: tuple[Any, float, Any] | None = None
        # One prices the macro's rolls, the other the preset being looked at.
        self._smart_kakera, self._smart_kakera_preview = (
            SmartKakera(self._kakera_history, self._smart_key, self._smart_bonuses)
            for _ in range(2)
        )
        from macro.perk_pool import PerkPool

        # Which perk-8/9 characters can still turn up, for the Run account.
        self._perk_pool = PerkPool(self._kakera_history, self._smart_key, self._smart_wishes)
        self._smart_kakera.pool = self._smart_kakera_preview.pool = self._perk_pool
        self._smart_status: tuple[float, dict[str, Any]] | None = None
        # The account and channel profile ``_macro_state`` was filled for.
        self._state_scope: tuple[str, str] = ("", "")
        # Alts › Ledger › Pass to main: what each alt is busy with, and the
        # last outcome line, keyed by account id.
        self._alt_pass_busy: dict[str, str] = {}
        self._alt_pass_note: dict[str, str] = {}
        self._coordinator: Any = None
        # Advisor › Lists › Send: the request in flight and what the page shows.
        self._list_send_request: dict[str, Any] = {}
        self._list_send_state: dict[str, Any] = {"running": False}
        self._bw_options = BwOptionsStore()
        self._invest_options = InvestOptionsStore()
        # A scope fetch borrows the connection; while it holds it, sheets that
        # arrive belong to *its* account rather than the Run target's.
        self._scope_fetch_command: str = ""
        self._scope_fetch_account_id: str = ""
        from macro.sheet_attribution import SheetAskers

        # Who last typed $bonus / $shop / $ov … in the channel: those replies
        # do not name their player (macro/sheet_attribution.py).
        self._sheet_askers = SheetAskers()
        self._scope_fetch_thread: threading.Thread | None = None
        self._apply_saved_settings(saved, initial=True)
        self._macro_state = AccountState(perk_pool=self._perk_pool)
        self._status = "Disconnected"
        self._connected = False
        self._connecting = False
        self._disconnecting = False
        self._run_action_pending = ""
        self._tu_pending_active = False
        self._action_timer = QTimer(self)
        self._action_timer.setSingleShot(True)
        self._action_timer.timeout.connect(self._on_run_action_timeout)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._monitor: ChannelMonitor | None = None
        self._actions: DiscordActions | None = None
        self._engine: RollCycleEngine | None = None
        self._stop_event: asyncio.Event | None = None
        self._parse_lab_entries: list[dict[str, Any]] = []
        self._oh_running = False
        self._oc_running = False
        self._oq_running = False
        self._ot_running = False
        self._minigames_running = False
        self._kl_runner: KakeraLootRunner | None = None
        self._minigame_availability: dict[str, int] = {}
        self._settings_apply_running = False
        self._settings_apply_log: list[str] = []
        self._settings_apply_groups: frozenset[str] | None = None
        self._notification_standby = False
        self._servers_emit_pending = False
        self._config_emit_pending = False
        self._run_guild_id: int | None = None
        self._run_guild_name: str | None = None
        self._run_channel_name: str | None = None
        self._run_account_name: str = ""
        self._run_preset_id: str = ""
        self._run_account_id: str = ""
        self._run_channel_profile_id: str = ""
        self._run_token: str = ""
        self._account_daily_lock: asyncio.Lock | None = None
        self._account_daily_runtime: Any = None
        self._us_schedule_session_active = False
        self._us_schedule_skip_hourly_resume = False
        self._session_started_at: datetime | None = None
        # Rebuilding the run summary walks the whole earning log, and the macro
        # notifies on every activity line, so the change signal is coalesced.
        self._run_summary_timer = QTimer(self)
        self._run_summary_timer.setSingleShot(True)
        self._run_summary_timer.setInterval(_RUN_SUMMARY_THROTTLE_MS)
        self._run_summary_timer.timeout.connect(self.runSummaryChanged.emit)
        self._settings_file_mtime: float | None = None
        self._record_settings_file_mtime()
        self._settings_reload_timer = QTimer(self)
        self._settings_reload_timer.setSingleShot(True)
        self._settings_reload_timer.setInterval(_SETTINGS_RELOAD_DEBOUNCE_MS)
        self._settings_reload_timer.timeout.connect(self._reload_settings_from_disk)
        self._settings_watcher = QFileSystemWatcher(self)
        self._settings_watcher.fileChanged.connect(self._on_settings_file_changed)
        self._settings_watcher.directoryChanged.connect(self._on_settings_directory_changed)
        self._ensure_settings_watch()
        self._stats_reload_timer = QTimer(self)
        self._stats_reload_timer.setSingleShot(True)
        self._stats_reload_timer.setInterval(_STATS_RELOAD_DEBOUNCE_MS)
        self._stats_reload_timer.timeout.connect(self._reload_stats_from_disk)
        self._stats_watcher = QFileSystemWatcher(self)
        self._stats_watcher.fileChanged.connect(self._on_stats_file_changed)
        self._stats_watcher.directoryChanged.connect(self._on_stats_directory_changed)
        self._ensure_stats_watch()
        self._tray_available = False
        self._tray: Any = None

        self._update_status: UpdateStatus | None = None
        self._update_checking = False
        self._update_pulling = False
        self._update_pull_message = ""
        self._update_pull_ok = False
        self._update_timer = QTimer(self)
        self._update_timer.timeout.connect(self.checkForUpdates)
        if self._update_auto_check:
            self._update_timer.start(_UPDATE_CHECK_INTERVAL_MS)
            QTimer.singleShot(_UPDATE_STARTUP_DELAY_MS, self.checkForUpdates)

    @Property(str, constant=False, notify=statusChanged)
    def statusText(self) -> str:
        return self._status

    @Property(bool, constant=False, notify=connectedChanged)
    def connected(self) -> bool:
        return self._connected

    @Property(bool, constant=False, notify=connectingChanged)
    def connecting(self) -> bool:
        return self._connecting

    @Property(bool, constant=False, notify=disconnectingChanged)
    def disconnecting(self) -> bool:
        return self._disconnecting

    @Property(bool, constant=False, notify=notificationStandbyChanged)
    def notificationStandby(self) -> bool:
        return self._notification_standby

    @Property(bool, constant=False, notify=sessionActiveChanged)
    def sessionActive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    @Property(bool, constant=False, notify=macroStateChanged)
    def macroEngineRunning(self) -> bool:
        return bool(self._engine and self._engine.is_running)

    @Property(str, constant=False, notify=runActionPendingChanged)
    def runActionPending(self) -> str:
        return self._run_action_pending

    @Property(str, constant=False, notify=macroPhaseChanged)
    def macroPhase(self) -> str:
        return self._macro_state.phase.value

    @Property(str, constant=False, notify=macroStateChanged)
    def macroStateJson(self) -> str:
        return json.dumps(self._macro_state.to_dict())

    @Property(str, constant=False, notify=macroLogChanged)
    def macroActivityLog(self) -> str:
        return activity_log_text(self._macro_state.activity_log)

    @Property(str, constant=False, notify=macroLogChanged)
    def macroActivityLogJson(self) -> str:
        return json.dumps([entry.to_dict() for entry in self._macro_state.activity_log])

    @Property(int, constant=False, notify=macroStateChanged)
    def macroRollsLeft(self) -> int:
        return self._macro_state.rolls_left if self._macro_state.rolls_left is not None else -1

    @Property(int, constant=False, notify=macroStateChanged)
    def macroRollsMax(self) -> int:
        """Hourly roll pool from ``$bonus`` net, else ``$setrolls``, or -1.

        ``$tu`` remaining is often far above ``$setrolls`` (the server base)
        because ``$bonus`` adds extra rolls. The gauge scale has to match that.
        """
        from macro.sheet_caps import rolls_max_from_sheets

        channel = None
        if self._run_channel_profile_id:
            found = self._profiles.find_channel_by_profile_id(
                self._run_channel_profile_id
            )
            if found:
                channel = found[1]
        if channel is None:
            channel = self._profiles.active_channel()
        if channel is None:
            return -1
        # Through `account_sheet`, not `channel.bonus`: that attribute is the
        # **pre-split** blob, and `apply_parsed` clears it the moment a sheet is
        # filed per account. Reading it directly meant an account that had
        # fetched `$bonus` still fell through to `$settings.setrolls` — the Run
        # gauge showed the server's 21 against a real pool of 83.
        bonus = self._profiles.account_sheet(
            channel,
            "bonus",
            account_id=self._run_account_id or self._profiles.main_account_id,
        ).fields
        value = rolls_max_from_sheets(bonus, getattr(channel, "settings", None))
        return int(value) if value else -1

    @Property(str, constant=False, notify=macroStateChanged)
    def macroClaimStatus(self) -> str:
        return self._macro_state.claim_label()

    @Property(int, constant=False, notify=macroStateChanged)
    def macroPowerPercent(self) -> int:
        from macro.live_clock import live_power_percent
        from macro.reaction_power import display_reaction_power

        return display_reaction_power(live_power_percent(self._macro_state))

    @Property(int, constant=False, notify=macroStateChanged)
    def macroDkStock(self) -> int:
        stock = self._macro_state.dk_stock
        return int(stock) if stock is not None else -1

    @Property(bool, constant=False, notify=usModeOptionsChanged)
    def usKeepDraining(self) -> bool:
        return bool(self._macro_config.us_keep_draining)

    @Property(bool, constant=False, notify=usModeOptionsChanged)
    def usStopOnPowerExhausted(self) -> bool:
        return bool(self._macro_config.us_stop_on_power_exhausted)

    @Property(bool, constant=False, notify=usModeOptionsChanged)
    def usStopOnKeyLimit(self) -> bool:
        return bool(self._macro_config.us_stop_on_key_limit)

    @Property(bool, constant=False, notify=usModeOptionsChanged)
    def usStopAfterRollsEnabled(self) -> bool:
        return bool(self._macro_config.us_stop_after_rolls_enabled)

    @Property(int, constant=False, notify=usModeOptionsChanged)
    def usStopAfterRolls(self) -> int:
        return max(1, int(self._macro_config.us_stop_after_rolls))

    @Property(bool, constant=False, notify=minimizeToTrayChanged)
    def minimizeToTray(self) -> bool:
        return self._minimize_to_tray

    @Property(bool, constant=False, notify=minimizeToTrayChanged)
    def trayAvailable(self) -> bool:
        return self._tray_available

    @Property(bool, constant=False, notify=allowMudaeDmsChanged)
    def allowMudaeDms(self) -> bool:
        return self._allow_mudae_dms

    @Property(bool, constant=False, notify=updateCheckingChanged)
    def updateChecking(self) -> bool:
        return self._update_checking

    @Property(bool, constant=False, notify=updatePullingChanged)
    def updatePulling(self) -> bool:
        return self._update_pulling

    @Property(bool, constant=False, notify=autoUpdateCheckChanged)
    def autoUpdateCheckEnabled(self) -> bool:
        return self._update_auto_check

    @Property(bool, constant=False, notify=updateStatusChanged)
    def updatePending(self) -> bool:
        """True when the remote is ahead, regardless of banner dismiss state."""
        status = self._update_status
        return bool(status and status.available)

    @Property(bool, constant=False, notify=updateStatusChanged)
    def updateAvailable(self) -> bool:
        """True when an update exists and the compact notice has not been dismissed."""
        status = self._update_status
        if not status or not status.available:
            return False
        return status.remote_sha != self._update_dismissed_sha

    @Property(bool, constant=False, notify=updateStatusChanged)
    def updateCanPull(self) -> bool:
        return bool(self._update_status and self._update_status.can_pull)

    @Property(int, constant=False, notify=updateStatusChanged)
    def updateBehindCount(self) -> int:
        return self._update_status.behind if self._update_status else 0

    @Property(str, constant=False, notify=updateStatusChanged)
    def updateCommitsJson(self) -> str:
        commits = self._update_status.commits if self._update_status else []
        return json.dumps(commits[:MAX_COMMIT_SUMMARY])

    @Property(str, constant=False, notify=updateStatusChanged)
    def updateBranch(self) -> str:
        return (self._update_status.branch or "") if self._update_status else ""

    @Property(str, constant=False, notify=updateStatusChanged)
    def updateError(self) -> str:
        return (self._update_status.error or "") if self._update_status else ""

    @Property(float, constant=False, notify=updateStatusChanged)
    def updateLastCheckedEpoch(self) -> float:
        return self._update_status.checked_at if self._update_status else 0.0

    @Property(str, constant=False, notify=updateStatusChanged)
    def updatePullMessage(self) -> str:
        return self._update_pull_message

    @Property(bool, constant=False, notify=updateStatusChanged)
    def updatePullOk(self) -> bool:
        return self._update_pull_ok

    @Property(str, constant=False, notify=serversChanged)
    def serversJson(self) -> str:
        return json.dumps(self._profiles.to_client_dict())

    @Property(str, constant=False, notify=serversChanged)
    def activeChannelLabel(self) -> str:
        return self._profiles.active_label()

    @Property(str, constant=False, notify=configChanged)
    def accountsJson(self) -> str:
        return json.dumps(self._accounts.to_client_dict())

    @Property(str, constant=False, notify=configChanged)
    def presetsJson(self) -> str:
        return json.dumps(self._presets.to_client_dict())

    @Property(str, constant=False, notify=mudaeSettingsPresetsChanged)
    def mudaeSettingsPresetsJson(self) -> str:
        return json.dumps(self._mudae_settings_presets.to_client_dict())

    @Property(str, constant=False, notify=settingsApplyChanged)
    def settingsApplyLogText(self) -> str:
        return "\n".join(self._settings_apply_log)

    @Property(bool, constant=False, notify=settingsApplyChanged)
    def settingsApplyRunning(self) -> bool:
        return self._settings_apply_running

    @Property(str, constant=True)
    def mudaeSettingsCatalogJson(self) -> str:
        return json.dumps(catalog_to_client_dict())

    @Property(str, constant=False, notify=settingsApplyChanged)
    def mudaeSettingsFieldGroupsJson(self) -> str:
        groups: dict[str, list[str]] = {}
        for field, group in FIELD_GROUPS.items():
            if field in ESSENTIAL_APPLY_FIELDS:
                groups.setdefault(group, []).append(field)
        return json.dumps(groups)

    @Property(str, constant=False, notify=configChanged)
    def runTargetLabel(self) -> str:
        resolved = resolve_run_target(
            self._accounts, self._profiles, self._presets, self._targets
        )
        return resolved.label if resolved else ""

    @Property(str, constant=False, notify=soulmatesChanged)
    def soulmatesJson(self) -> str:
        from mudae.soulmate_log import client_payload

        return json.dumps(client_payload(self._accounts))

    @Property(str, constant=False, notify=kakeraChanged)
    def kakeraJson(self) -> str:
        from mudae.kakera_log import client_payload

        return json.dumps(client_payload(self._accounts))

    @Property(str, constant=False, notify=spheresChanged)
    def spheresJson(self) -> str:
        from mudae.sphere_log import client_payload

        return json.dumps(client_payload(self._accounts))

    @Property(str, constant=False, notify=minigamesChanged)
    def minigamesJson(self) -> str:
        from mudae.minigame_log import client_payload

        return json.dumps(client_payload(self._accounts))

    @Property(str, constant=True)
    def minigameLogPath(self) -> str:
        from mudae.minigame_log import log_path

        return str(log_path())

    @Property(str, constant=False, notify=keysChanged)
    def keysJson(self) -> str:
        from mudae.key_log import client_payload

        return json.dumps(client_payload(self._accounts))

    @Slot(str, str, str, str, str, int, int, result=str)
    def statsQuery(
        self,
        kind: str,
        account: str,
        server: str,
        method: str,
        extra: str,
        offset: int,
        limit: int,
    ) -> str:
        """Filtered Statistics summary + one page of events (newest first)."""
        from mudae.stats_index import PAGE_SIZE, payload

        return json.dumps(
            payload(
                str(kind or ""),
                self._accounts,
                account=account,
                server=server,
                method=method,
                type_id=extra,
                offset=int(offset or 0),
                limit=int(limit or PAGE_SIZE),
            )
        )

    @Slot(str, str, str, result=str)
    def dailyReportJson(self, date_key: str, account: str, server: str) -> str:
        """One UTC day rolled up across every kind, plus today's daily budgets."""
        from mudae.clock import utc_date_key
        from mudae.stats_index import daily_report

        report = daily_report(
            self._accounts,
            date_key=str(date_key or ""),
            account=str(account or "all"),
            server=str(server or "all"),
        )
        report["budgets"] = self._daily_budget_status(
            str(report.get("date") or ""),
            account=str(account or "all"),
            server=str(server or "all"),
        )
        report["today"] = utc_date_key()
        self._attach_perk9_cap(report, str(account or "all"), str(server or "all"))
        return json.dumps(report)

    def _attach_perk9_cap(self, report: dict, account: str, server: str) -> None:
        """Fill the perk-9 tape's cap so unspent slots can be drawn.

        The cap is ``10 + OP9 extra`` from ``$shop``, so it belongs to one
        (account, channel) pair. Only a report scoped to one account on one
        server names that pair, and only when the server has a single channel;
        anywhere else the cap stays ``None`` and the page draws the clicks that
        happened rather than inventing a budget to measure them against.

        The scope is what resolves the channel here, not the Run target: the
        point of the picker is to read one account's day while another account
        is the one connected.
        """
        tape = (report.get("tapes") or {}).get("perk9")
        if not isinstance(tape, dict) or not tape.get("scoped"):
            return
        channels = [
            channel
            for profile, channel in self._profiles.all_channels()
            if str(getattr(profile, "name", "")) == server
        ]
        if len(channels) != 1:
            return
        sheet = self._profiles.account_sheet(channels[0], "shop", account_id=account)
        if not sheet.fields:
            return
        from macro.sheet_caps import perk9_max_from_shop

        tape["cap"] = perk9_max_from_shop(dict(sheet.fields))

    @Slot(str, str, result=str)
    def sphereEconomyJson(self, channel_profile_id: str, account_id: str) -> str:
        """Sphere stock, the ouroperk ladder, and what the next level is worth."""
        from macro.perk9_daily import load_perk9_record
        from macro.sphere_upgrades import next_upgrades

        found = self._profiles.find_channel_by_profile_id(channel_profile_id)
        wanted = (
            str(account_id or "").strip()
            or self._run_account_id
            or self._profiles.main_account_id
        )
        if found is None:
            return json.dumps({"available": False, "account_id": wanted})

        channel = found[1]
        sheet = self._profiles.account_sheet(channel, "shop", account_id=wanted)
        shop = dict(sheet.fields)

        daily = self._get_daily_resets_for(wanted, channel.id) if wanted else {}
        perk9 = load_perk9_record(daily)

        rules = getattr(self._macro_config, "sphere_reaction", None)
        payload = {
            "available": bool(shop),
            "account_id": wanted,
            "read_at": sheet.read_at,
            "inferred": sheet.inferred,
            "stock": {
                # $ohu's stock line and $shop's balance are the same pool read
                # by two commands, so a single resolved figure is published
                # alongside the raw readings; $ohu is preferred because it is
                # re-read far more often than the shop sheet.
                "ohu_stock": perk9.stock,
                "shop_spheres": shop.get("spheres"),
                "spheres": (
                    perk9.stock if perk9.stock is not None else shop.get("spheres")
                ),
                "spheres_source": (
                    "$ohu"
                    if perk9.stock is not None
                    else ("$shop" if shop.get("spheres") is not None else "")
                ),
            },
            "shop": {
                "level_cost_step": shop.get("level_cost_step"),
                "max_level": shop.get("max_level"),
                "perks": shop.get("perks") or {},
            },
            "upgrades": next_upgrades(
                shop,
                perk9_sp_per_day=self._perk9_sp_per_day(wanted),
                spawns_per_day=perk9.rolled_today,
                double_chance_pct=float(
                    getattr(self._macro_state, "sphere_double_chance_pct", 0) or 0
                ),
                additional_spheres=float(
                    getattr(self._macro_state, "additional_spheres", 0) or 0
                ),
                freq_by_emoji=dict(getattr(rules, "sphere_frequency", None) or {}),
                base_values=dict(getattr(rules, "sphere_values", None) or {}) or None,
            ),
        }
        return json.dumps(payload)

    @Slot(str, str, result=str)
    def advisorJson(self, channel_profile_id: str, account_id: str) -> str:
        """`$bw` trade and key rates/values for one account on one channel.

        Reads every sheet the `$bw` sweep can use. Each is fetched
        independently, so any of them can be missing; the payload says which,
        and the page offers a fetch for it rather than going blank.
        """
        from macro.advisor import bw_advisory, key_advisory

        wanted = (
            str(account_id or "").strip()
            or self._run_account_id
            or self._profiles.main_account_id
        )
        found = self._profiles.find_channel_by_profile_id(channel_profile_id)
        sheets: dict[str, dict[str, Any]] = {
            "bonus": {},
            "shop": {},
            "ov": {},
            "limroul": {},
        }
        settings: dict[str, Any] = {}
        sheet_meta: dict[str, Any] = {}
        if found:
            channel = found[1]
            for kind in ("bonus", "shop", "ov", "limroul"):
                read = self._profiles.account_sheet(channel, kind, account_id=wanted)
                sheet_meta[kind] = {
                    "read_at": read.read_at,
                    "inferred": read.inferred,
                }
                sheets[kind] = read.fields
            settings = dict(channel.settings or {})
        bonus = sheets["bonus"]
        shop = sheets["shop"]
        ov = sheets["ov"]
        limroul = sheets["limroul"]

        listing = self._mudae_wishlists.get(wanted, channel_profile_id)
        sheet_meta["wishlist"] = {"read_at": listing.fetched_at, "inferred": False}
        wishlist = listing.to_dict()
        options = self._bw_options.get(wanted, channel_profile_id).to_dict()

        kakera_per_click = self._mean_kakera_per_click(wanted)
        return json.dumps(
            {
                "account_id": wanted,
                "scoped_ready": bool(scope_key(wanted, channel_profile_id)),
                # No kakera-per-roll figure is passed: see _kakera_per_roll.
                "bw": bw_advisory(
                    bonus,
                    settings=settings,
                    shop=shop,
                    wishlist=wishlist,
                    ov=ov,
                    limroul=limroul,
                    options=options,
                    sheet_meta=sheet_meta,
                ),
                "keys": key_advisory(
                    rates_by_type=self._key_rates_per_day(wanted),
                    kakera_per_click=kakera_per_click,
                    kakera_base_cost=getattr(
                        self._macro_state, "kakera_base_cost", None
                    ),
                    wishlist=wishlist,
                    extra_key_pct=bonus.get("extra_key_wish_chance_pct"),
                ),
            }
        )

    @Slot(str, str, str)
    def setBwOptions(
        self, channel_profile_id: str, account_id: str, options_json: str
    ) -> None:
        """Store this pair's `$bw` inputs — base pool, `$persrare`, focus.

        Per pair, never merged: base pool belongs to the server and the wishlist
        it is weighed against belongs to the account, so one pair's answer is
        meaningless on another.
        """
        wanted = (
            str(account_id or "").strip()
            or self._run_account_id
            or self._profiles.main_account_id
        )
        if not scope_key(wanted, channel_profile_id):
            return
        try:
            payload = json.loads(options_json or "{}")
        except (TypeError, ValueError):
            return
        if not isinstance(payload, dict):
            return
        current = self._bw_options.get(wanted, channel_profile_id).to_dict()
        current.update(payload)
        self._bw_options.set(
            wanted, channel_profile_id, BwOptions.from_dict(current)
        )
        self._persist()
        self.bwOptionsChanged.emit()

    @Slot(str, str, str, result=str)
    def kakeraValuesJson(self, channel_profile_id: str, account_id: str, situation: str) -> str:
        """Advisor › Kakera: what each colour should pay in one situation.

        ``situation`` is JSON: ``keys``, ``kind`` (``starwish`` / ``wish`` /
        ``other``), ``perk8`` and ``event`` (0 = use the detected rate).
        """
        import datetime as dt
        from dataclasses import replace

        from macro.kakera_value import (
            KakeraBonuses,
            RollContext,
            compare_clicks,
            rates_now,
            sheet_is_stale,
            value_rows,
        )
        from macro.perk8_power import kakera_base_cost_from_bonus

        found = self._profiles.find_channel_by_profile_id(channel_profile_id)
        if not found or not account_id:
            return json.dumps({"rows": [], "missing": [], "stale_shop": False})
        channel = found[1]
        settings = dict(channel.settings or {})

        def sheet(acc: str, kind: str) -> dict[str, Any]:
            return self._profiles.account_sheet(channel, kind, account_id=acc).fields or {}

        bonus, shop = sheet(account_id, "bonus"), sheet(account_id, "shop")
        base = KakeraBonuses.from_sheets(bonus, shop, settings)
        own = self._kakera_click_rows(channel, account_id)
        # An event covers everybody, so the main's clicks speak for the alts.
        event = None
        now = dt.datetime.now(dt.timezone.utc).timestamp()
        for acc in dict.fromkeys((account_id, self._profiles.main_account_id)):
            if not acc:
                continue
            mine = acc == account_id
            rates = base if mine else KakeraBonuses.from_sheets(
                sheet(acc, "bonus"), sheet(acc, "shop"), settings
            )
            seen = own if mine else self._kakera_click_rows(channel, acc)
            found_rates = rates_now(seen, rates, now)
            if found_rates is not None:
                event = found_rates[0]
                break
        try:
            read_at = dt.datetime.fromisoformat(
                self._profiles.account_sheet(channel, "bonus", account_id=account_id).read_at
            ).timestamp()
        except ValueError:
            read_at = 0.0
        try:
            pick = json.loads(situation or "{}")
        except ValueError:
            pick = {}
        kind = str(pick.get("kind") or "starwish")
        perk8 = bool(pick.get("perk8"))
        ctx = RollContext(
            keys=int(pick.get("keys") or 0),
            starwish=kind == "starwish",
            perk8=perk8,
            upgraded=kind != "other",
            starwish_share=perk8 and kind == "wish",
        )
        chosen = float(pick.get("event") or 0) or event or 1.0
        eight = (shop.get("perks") or {}).get("8") or {}
        return json.dumps(
            {
                "rows": value_rows(
                    replace(base, event=chosen),
                    ctx,
                    base_cost=kakera_base_cost_from_bonus(bonus.get("power_cost_per_kakera_button")),
                    clicks=compare_clicks(own, base),
                ),
                "event": event,
                "used_event": chosen,
                "bonuses": {
                    "button": base.button,
                    "perk8": base.perk8,
                    "starwish": base.starwish,
                    "starwish_share": base.starwish_share,
                    "premium": base.premium,
                    "server": base.server,
                    "light_pieces": base.light_pieces,
                },
                "missing": [
                    f"${name}"
                    for name, fields in (("bonus", bonus), ("shop", shop), ("settings", settings))
                    if not fields
                ],
                # Payouts since the last fetch no longer match the sheet.
                "stale_bonus": bool(bonus) and sheet_is_stale(own, base, read_at),
                # Read before Mudae added perk 8's second line.
                "stale_shop": bool(int(eight.get("level") or 0)) and "starwish_share_pct" not in eight,
            }
        )

    def _kakera_click_rows(self, channel: Any, account_id: str, days: int = 30) -> list[dict[str, Any]]:
        """This account's logged kakera clicks on a channel, for kakera_value."""
        import datetime as dt

        rows = []
        for row in self._event_days("kakera", account_id, days=days)[0]:
            if str(row.get("earn_method") or row.get("source") or "") != "kakera_click":
                continue
            if str(row.get("channel_id") or "") != str(channel.channel_id):
                continue
            try:
                stamp = dt.datetime.fromisoformat(str(row["recorded_at"])).timestamp()
                amount = int(row.get("amount") or 0)
            except (KeyError, TypeError, ValueError):
                continue
            rows.append(
                {
                    "t": stamp,
                    "colour": str(row.get("kakera_type") or ""),
                    "amount": amount,
                    "doubled": bool(row.get("chaos_doubled")),
                    "situation": row.get("situation"),
                    "bonuses": row.get("bonuses"),
                }
            )
        return rows

    # --- kakera investor (macro/invest.py) -------------------------------------

    def _invest_situation(self, channel: Any, account_id: str) -> tuple[Any, dict[str, Any], list[str], str]:
        """This pair's situation, its ``$lk`` fields, unread sheets and read time."""
        from macro.invest import Situation

        reads = {
            kind: self._profiles.account_sheet(channel, kind, account_id=account_id)
            for kind in ("k", "kt", "lk")
        }
        missing = [f"${kind}" for kind, read in reads.items() if not read.present]
        # Every reply prints the balance; the newest one is the truth.
        latest = max(
            (r for r in reads.values() if r.present and r.fields.get("balance") is not None),
            key=lambda r: r.read_at,
            default=None,
        )
        balance = int(latest.fields["balance"]) if latest else 0
        now = Situation.from_sheets(*(reads[kind].fields for kind in ("k", "kt", "lk")), balance)
        # The oldest reading is how old the plan is.
        read_at = min((r.read_at for r in reads.values() if r.present), default="")
        return now, reads["lk"].fields, missing, read_at

    def _note_invest_reading(self, discord_channel_id: int, account_id: str) -> None:
        """Start measuring the split from the first reading that reaches it."""
        from macro.invest import plan

        found = self._profiles.find_channel_by_discord_id(discord_channel_id)
        if not found or not account_id:
            return
        options = self._invest_options.get(account_id, found[1].id)
        now, _, missing, _ = self._invest_situation(found[1], account_id)
        if missing:
            return
        # A tower torn down since the split was set makes the old start useless.
        torn_down = options.base_floors is not None and now.floors < options.base_floors
        if (options.base_floors is None or torn_down) and plan(now, options.for_planner())["stage"] == 3:
            options.base_floors, options.base_loots = now.floors, now.loots
            self._invest_options.set(account_id, found[1].id, options)

    @Slot(str, str, result=str)
    def investJson(self, channel_profile_id: str, account_id: str) -> str:
        """Advisor › Invest: what to buy now, for one account on one server."""
        from macro import invest

        found = self._profiles.find_channel_by_profile_id(channel_profile_id)
        if not found or not account_id:
            return json.dumps({"missing": [], "ready": False})
        options = self._invest_options.get(account_id, channel_profile_id)
        now, lk, missing, read_at = self._invest_situation(found[1], account_id)
        if missing:
            return json.dumps({"missing": missing, "ready": False})
        chosen = options.for_planner()
        return json.dumps(
            {
                "ready": True,
                "missing": [],
                "read_at": read_at,
                "balance": now.balance,
                "plan": invest.plan(now, chosen),
                "stages": invest.STAGES,
                "badges": invest.badge_rows(now),
                "towers": now.towers,
                "floors": len(now.built),
                "tower": invest.tower_rows(now, chosen.order),
                "notes": [] if chosen.order else invest.order_notes(now.towers + 1),
                "loots": now.loots,
                "loot_rows": invest.loot_rows(lk),
                "options": {
                    "keep": options.keep,
                    "loot_price": options.loot_price,
                    "split": chosen.split_for(now.towers),
                    "order": options.order,
                    "dear_floors": now.floors >= invest.DEAR_FLOOR,
                },
            }
        )

    @Slot(str, str, str)
    def setInvestOptions(self, channel_profile_id: str, account_id: str, options_json: str) -> None:
        """Change this pair's settings; a new split starts counting from now."""
        found = self._profiles.find_channel_by_profile_id(channel_profile_id)
        try:
            patch = json.loads(options_json or "{}")
        except ValueError:
            return
        if not found or not account_id or not isinstance(patch, dict):
            return
        before = self._invest_options.get(account_id, channel_profile_id)
        allowed = {key: patch[key] for key in ("keep", "loot_price", "split", "order") if key in patch}
        options = InvestOptions.from_dict({**before.to_dict(), **allowed})
        if options.split != before.split:
            now, _, missing, _ = self._invest_situation(found[1], account_id)
            options.base_floors = None if missing else now.floors
            options.base_loots = None if missing else now.loots
        self._invest_options.set(account_id, channel_profile_id, options)
        self._persist()
        self.investChanged.emit()

    # --- smart kakera (macro/smart_kakera.py) ----------------------------------

    def _smart_scope(self) -> tuple[str, Any]:
        """The Run account and channel, also while nothing is running."""
        if self._run_account_id and self._run_channel_profile_id:
            found = self._profiles.find_channel_by_profile_id(self._run_channel_profile_id)
            return self._run_account_id, found[1] if found else None
        account = self._accounts.active_account()
        return account.id if account else "", self._profiles.active_channel()

    def _smart_key(self) -> str:
        account_id, channel = self._smart_scope()
        return f"{account_id}:{channel.channel_id if channel else ''}"

    def _smart_state(self) -> AccountState:
        """The Run account's state. Before a connect the live one is blank, so
        what is on disk is used: caps, ``$dk`` timer and perk-8 count."""
        account_id, channel = self._smart_scope()
        if channel is None or self._state_scope == (account_id, channel.id):
            return self._macro_state
        from macro.perk8_daily import apply_record_to_state, load_perk8_record
        from macro.runtime_store import apply_timers_to_state, load_runtime_record
        from macro.sheet_caps import apply_sheet_caps

        state = AccountState()
        daily = self._get_daily_resets_for(account_id, channel.id)
        apply_record_to_state(state, load_perk8_record(daily))
        bonus, shop = (
            self._profiles.account_sheet(channel, kind, account_id=account_id).fields
            for kind in ("bonus", "shop")
        )
        apply_sheet_caps(state, bonus=bonus, shop=shop)
        apply_timers_to_state(state, load_runtime_record(daily), settings=channel.settings)
        return state

    def _smart_wishes(self) -> list[dict[str, Any]]:
        """The Run account's saved ``$wl`` for the Run channel ([] if never fetched)."""
        account_id, channel = self._smart_scope()
        if not account_id or channel is None:
            return []
        return self._mudae_wishlists.get(account_id, channel.id).entries

    def _smart_bonuses(self) -> Any:
        """The Run account's bonuses at today's event and premium, or ``None``."""
        from macro.kakera_value import KakeraBonuses, rates_now
        from macro.smart_kakera import with_rates

        account_id, channel = self._smart_scope()
        if not account_id or channel is None:
            return None
        bonus = self._profiles.account_sheet(channel, "bonus", account_id=account_id)
        if not bonus.fields:
            return None
        shop = self._profiles.account_sheet(channel, "shop", account_id=account_id)
        scope = (account_id, str(channel.channel_id), bonus.read_at, shop.read_at)
        now = time.time()
        cached = self._smart_bonuses_cache
        if cached is not None and cached[0] == scope and 0 <= now - cached[1] < _SMART_RATES_SEC:
            return cached[2]
        base = KakeraBonuses.from_sheets(bonus.fields, shop.fields, channel.settings)
        rows = self._kakera_click_rows(channel, account_id, days=2)
        found = with_rates(base, rates_now(rows, base, now))
        self._smart_bonuses_cache = (scope, now, found)
        return found

    def _smart_kakera_status(self) -> dict[str, Any] | None:
        rules = getattr(self._macro_config, "kakera_reaction", None) if self._macro_config else None
        if rules is None or not (rules.enabled and rules.smart):
            self._smart_status = None
            return None
        now = time.monotonic()
        if self._smart_status is None or now - self._smart_status[0] > 5.0:
            self._smart_status = (now, self._smart_kakera.status(self._smart_state(), rules))
        return self._smart_status[1]

    @Slot(str, result=str)
    def smartKakeraPreview(self, preset_id: str) -> str:
        """Presets › Kakera: what smart kakera would click for the Run account."""
        preset = self._presets.find_preset(preset_id)
        if not preset or not preset.kakera_reaction.smart:
            return "{}"
        return json.dumps(
            self._smart_kakera_preview.status(self._smart_state(), preset.kakera_reaction)
        )

    def _event_days(self, kind: str, account_id: str, days: int = 14):
        """Rows of ``kind`` from the trailing window, with the days they span."""
        import datetime as dt

        from mudae import event_log
        from mudae.clock import utc_now

        event_log.ensure_loaded()
        cutoff = (utc_now() - dt.timedelta(days=days)).date().isoformat()
        rows = []
        seen: set[str] = set()
        for entry in event_log.events(kind):
            day = str(entry.get("date_key") or "")[:10]
            if not day or day < cutoff:
                continue
            if account_id and str(entry.get("account_id") or "") != account_id:
                continue
            rows.append(entry)
            seen.add(day)
        return rows, seen

    def _mean_kakera_per_click(self, account_id: str) -> float | None:
        rows, _days = self._event_days("kakera", account_id)
        clicks = [
            int(r.get("amount") or 0)
            for r in rows
            if str(r.get("earn_method") or r.get("source") or "") == "kakera_click"
        ]
        if not clicks:
            return None
        return sum(clicks) / len(clicks)

    def _key_rates_per_day(self, account_id: str) -> dict[str, float]:
        rows, days = self._event_days("key", account_id)
        if not days:
            return {}
        counts: dict[str, int] = {}
        for entry in rows:
            key_type = str(entry.get("key_type") or "").strip().lower()
            if key_type:
                counts[key_type] = counts.get(key_type, 0) + 1
        return {k: v / len(days) for k, v in counts.items()}

    # Deliberately absent: kakera-per-roll.
    #
    # Converting "rolls lost to $bw" into kakera needs the *marginal* kakera a
    # roll yields, and the log cannot give it. Rolls are not events, so the only
    # denominator available is the rolls the day theoretically allowed
    # (rolls/hour x 24), which assumes the macro rolls around the clock; and the
    # numerator mixes income that is not roll-proportional at all ($daily, $p,
    # claims) with income that is. On this account that produced 499 kakera per
    # roll, a figure with no defensible meaning. The page shows rolls lost and
    # says why it stops there.

    def _perk9_sp_per_day(self, account_id: str, days: int = 14) -> float | None:
        """Observed SP/day from perk-9 roll-button clicks, over a trailing window.

        Measured, not modelled — this is what the account actually collected, and
        it is what makes the sphere-value upgrade term honest.
        """
        import datetime as dt

        from mudae import event_log
        from mudae.clock import utc_now

        event_log.ensure_loaded()
        cutoff = (utc_now() - dt.timedelta(days=days)).date().isoformat()
        total = 0
        seen: set[str] = set()
        for entry in event_log.events("sphere"):
            if str(entry.get("source") or "") != "sphere_click":
                continue
            day = str(entry.get("date_key") or "")[:10]
            if not day or day < cutoff:
                continue
            if account_id and str(entry.get("account_id") or "") != account_id:
                continue
            total += int(entry.get("amount") or 0)
            seen.add(day)
        if not seen:
            return None
        return total / len(seen)

    def _daily_budget_status(
        self,
        date_key: str,
        *,
        account: str = "all",
        server: str = "all",
    ) -> dict[str, Any]:
        """Perk 8 / perk 9 / minigame completion for one account on one server.

        Only answerable for **today**: these records are the live daily state and
        are cleared at the UTC reset, so a past day's spend is not recoverable.
        The report says so rather than drawing an empty bar as if it were a zero.

        And only answerable for a single pairing: every (account, channel) pair
        holds its own record, so a report covering several has no one budget to
        report on.
        """
        from mudae.clock import utc_date_key

        if not date_key or date_key != utc_date_key():
            return {"available": False, "reason": "Daily budgets are only kept for today."}
        if account == "all" or server == "all":
            from mudae.stats_index import TAPE_SCOPE_NOTE

            return {"available": False, "reason": TAPE_SCOPE_NOTE}
        channels = [
            channel
            for profile, channel in self._profiles.all_channels()
            if str(getattr(profile, "name", "")) == server
        ]
        if len(channels) != 1:
            return {
                "available": False,
                "reason": "This server has no single channel to read a budget from.",
            }

        from macro.minigame_daily import MINIGAME_IDS, load_minigame_record
        from macro.perk8_daily import load_perk8_record
        from macro.perk9_daily import load_perk9_record

        daily = self._get_daily_resets_for(account, channels[0].id)
        perk8 = load_perk8_record(daily)
        perk9 = load_perk9_record(daily)
        minigames = load_minigame_record(daily)
        left = sum(
            int(minigames.entry(game).left or 0) + int(minigames.entry(game).stored or 0)
            for game in MINIGAME_IDS
        )
        return {
            "available": True,
            "rows": [
                {
                    "label": "Perk 8 · kakera clicks",
                    "used": int(perk8.last_clicked or 0),
                    "max": int(perk8.last_click_max or 0),
                    "exhausted": bool(perk8.clicks_exhausted),
                },
                {
                    "label": "Perk 9 · sphere clicks",
                    "used": int(perk9.last_clicked or 0),
                    "max": int(perk9.last_click_max or 0),
                    "exhausted": bool(perk9.clicks_exhausted),
                },
                {
                    "label": "Minigame uses left",
                    "used": left,
                    "max": left,
                    "exhausted": left == 0,
                    "inverted": True,
                },
            ],
        }

    def _sync_initial_target(self) -> None:
        account = self._accounts.active_account()
        channel = self._profiles.active_channel()
        if account and channel and not self._targets.find_target(account.id, channel.id):
            self._targets.ensure_target(
                account.id,
                channel.id,
                self._presets.active_preset_id,
            )

    def _wishlist_snapshot(self) -> tuple[list[str], list[str]]:
        """Live read for the roll engine — reflects edits without a restart.

        Resolved against the **run target**, not the Wishlist page's scope bar:
        the page can be pointed at another pair while this one rolls.
        """
        return self._wishlist.match_lists_for(
            self._run_account_id, self._run_channel_profile_id
        )

    def _apply_saved_settings(self, saved: dict[str, Any], *, initial: bool = False) -> None:
        """Load persisted stores and UI prefs from a settings dict."""
        self._profiles.load_from_settings(saved)
        self._accounts.load_from_settings(saved)
        self._presets.load_from_settings(saved)
        self._mudae_settings_presets.load_from_settings(saved)
        self._targets.load_from_settings(saved)
        self._wishlist = Wishlist.from_dict(saved.get("wishlist"))
        self._mudae_wishlists.load_from_settings(saved)
        self._mudae_lists.load_from_settings(saved)
        self._alts.load_from_settings(saved)
        self._alts.sync(self._accounts.accounts)
        self._bw_options.load_from_settings(saved)
        self._invest_options.load_from_settings(saved)
        if not initial:
            self.wishlistChanged.emit()
        self._sync_sheet_main_account()
        self._sync_initial_target()
        self._macro_config = self._presets.active_preset()

        us_opts_raw = saved.get("us_mode_options")
        legacy_us = UsModeStopOptions.from_dict(
            us_opts_raw if isinstance(us_opts_raw, dict) else None
        )
        raw_presets = saved.get("presets")
        if not isinstance(raw_presets, dict):
            raw_presets = {}
        legacy_macro = saved.get("macro")
        if not isinstance(legacy_macro, dict):
            legacy_macro = {}
        for preset_id, cfg in list(self._presets.presets.items()):
            stored = raw_presets.get(preset_id)
            if not isinstance(stored, dict):
                stored = legacy_macro if preset_id == "default" else {}
            merged = overlay_legacy_us_options(stored, legacy_us)
            if merged is not stored:
                data = cfg.to_dict()
                data["us_keep_draining"] = bool(merged.get("us_keep_draining", False))
                data["us_stop_on_power_exhausted"] = bool(
                    merged.get("us_stop_on_power_exhausted", False)
                )
                data["us_stop_after_rolls_enabled"] = bool(
                    merged.get("us_stop_after_rolls_enabled", False)
                )
                data["us_stop_after_rolls"] = max(
                    1, int(merged.get("us_stop_after_rolls", 100) or 100)
                )
                self._presets.presets[preset_id] = MacroConfig.from_dict(data)
        self._macro_config = self._presets.active_preset()
        # NOTE: save_app_settings() flattens every fragment into the top-level
        # dict (the kwarg name is just a label), so these are read from ``saved``
        # directly rather than a nested "run_ui" key.
        self._minimize_to_tray = bool(saved.get("minimize_to_tray", False))
        self._allow_mudae_dms = bool(saved.get("allow_mudae_dms", False))
        self._alts_on = bool(saved.get("alts_on", False))

        layout = str(saved.get("ui_layout") or _DEFAULT_UI_LAYOUT)
        palette = str(saved.get("ui_palette") or _DEFAULT_UI_PALETTE)
        self._ui_layout = layout if layout in _UI_LAYOUTS else _DEFAULT_UI_LAYOUT
        self._ui_palette = palette if palette in _UI_PALETTES else _DEFAULT_UI_PALETTE
        # Set once the user picks a palette explicitly; until then switching
        # design is free to move the palette with it.
        self._ui_palette_pinned = bool(saved.get("ui_palette_pinned", False))
        self._ui_system_fonts = bool(saved.get("ui_system_fonts", False))
        if not initial:
            self.appearanceChanged.emit()

        self._update_dismissed_sha = str(saved.get("update_dismissed_sha") or "")
        self._update_notified_sha = str(saved.get("update_notified_sha") or "")
        auto_check = bool(saved.get("update_auto_check_enabled", True))
        if initial:
            self._update_auto_check = auto_check
        elif auto_check != self._update_auto_check:
            self._update_auto_check = auto_check
            self.autoUpdateCheckChanged.emit()
            if auto_check:
                self._update_timer.start(_UPDATE_CHECK_INTERVAL_MS)
            else:
                self._update_timer.stop()

        if not initial:
            self._sync_engine_config()
            self.configChanged.emit()
            self.serversChanged.emit()
            self.mudaeSettingsPresetsChanged.emit()
            self.usModeOptionsChanged.emit()
            self.minimizeToTrayChanged.emit()
            self.allowMudaeDmsChanged.emit()
            self.mudaeWishlistChanged.emit()
            self.mudaeListsChanged.emit()
            self.updateStatusChanged.emit()

    def _record_settings_file_mtime(self) -> None:
        try:
            self._settings_file_mtime = SETTINGS_PATH.stat().st_mtime
        except OSError:
            self._settings_file_mtime = None

    def _ensure_settings_watch(self) -> None:
        settings_path = str(SETTINGS_PATH)
        if SETTINGS_PATH.is_file():
            if settings_path not in self._settings_watcher.files():
                self._settings_watcher.addPath(settings_path)
            return
        directory = str(SETTINGS_PATH.parent)
        if SETTINGS_PATH.parent.is_dir() and directory not in self._settings_watcher.directories():
            self._settings_watcher.addPath(directory)

    def _schedule_settings_reload(self) -> None:
        self._ensure_settings_watch()
        self._settings_reload_timer.start()

    def _on_settings_file_changed(self, _path: str) -> None:
        # Some platforms drop the watch after a change; re-register it.
        self._ensure_settings_watch()
        self._schedule_settings_reload()

    def _on_settings_directory_changed(self, _path: str) -> None:
        self._ensure_settings_watch()
        if SETTINGS_PATH.is_file():
            self._schedule_settings_reload()

    def _reload_settings_from_disk(self) -> None:
        if not SETTINGS_PATH.is_file():
            return
        try:
            mtime = SETTINGS_PATH.stat().st_mtime
        except OSError:
            return
        if self._settings_file_mtime is not None and mtime == self._settings_file_mtime:
            return
        saved = read_settings()
        if saved is None:
            # Keep what is in memory: applying nothing would empty the accounts.
            self._set_status("Settings file on disk can't be read — kept the current settings")
            return
        self._apply_saved_settings(saved)
        self._settings_file_mtime = mtime
        self._set_status("Reloaded settings from disk")

    @Slot()
    def reloadSettingsFromDisk(self) -> None:
        """Force-reload ``data/settings.json`` (also used by the file watcher)."""
        self._settings_file_mtime = None
        self._reload_settings_from_disk()

    def _stats_watch_paths(self) -> list[Path]:
        from mudae.event_log import jsonl_path
        from mudae.minigame_log import log_path

        return [jsonl_path(), log_path()]

    def _ensure_stats_watch(self) -> None:
        paths = self._stats_watch_paths()
        for path in paths:
            text = str(path)
            if path.is_file() and text not in self._stats_watcher.files():
                self._stats_watcher.addPath(text)
            directory = str(path.parent)
            if path.parent.is_dir() and directory not in self._stats_watcher.directories():
                self._stats_watcher.addPath(directory)

    def _schedule_stats_reload(self) -> None:
        self._ensure_stats_watch()
        self._stats_reload_timer.start()

    def _on_stats_file_changed(self, _path: str) -> None:
        self._ensure_stats_watch()
        self._schedule_stats_reload()

    def _on_stats_directory_changed(self, _path: str) -> None:
        self._schedule_stats_reload()

    def _reload_stats_from_disk(self) -> None:
        from mudae import event_log
        from mudae import minigame_log

        self._ensure_stats_watch()
        events_changed = event_log.refresh_from_disk()
        minigames_changed = minigame_log.refresh_from_disk()
        if events_changed:
            self.kakeraChanged.emit()
            self.spheresChanged.emit()
            self.keysChanged.emit()
            self.soulmatesChanged.emit()
            self._notify_run_summary()
        if minigames_changed:
            self.minigamesChanged.emit()

    def _notify_servers(self) -> None:
        # Defer to the next event-loop tick so a value-returning Slot (e.g.
        # addChannel/addServer) fully returns to QML before the QML
        # Connections handlers re-enter the engine. Synchronous re-entry while
        # a slot is still on the call stack can hang the UI thread.
        if self._servers_emit_pending:
            return
        self._servers_emit_pending = True
        QTimer.singleShot(0, self._emit_servers_changed)

    def _emit_servers_changed(self) -> None:
        self._servers_emit_pending = False
        self.serversChanged.emit()

    def _notify_config(self) -> None:
        if self._config_emit_pending:
            return
        self._config_emit_pending = True
        QTimer.singleShot(0, self._emit_config_changed)

    def _emit_config_changed(self) -> None:
        self._config_emit_pending = False
        # Adding, removing or re-activating an account can change which one a
        # pre-split sheet is credited to, so keep the profile store in step.
        self._sync_sheet_main_account()
        self._sync_alts()
        self.configChanged.emit()
        self.serversChanged.emit()
        self.usModeOptionsChanged.emit()

    def _sync_engine_config(self) -> None:
        """Reload the active run-target preset and push it to a live engine."""
        resolved = resolve_run_target(
            self._accounts,
            self._profiles,
            self._presets,
            self._targets,
        )
        if resolved:
            self._macro_config = resolved.macro_config
            self._run_preset_id = resolved.preset_id
        else:
            self._macro_config = self._presets.active_preset()
        if self._engine:
            self._engine.update_config(self._macro_config)
        self._sync_alts()

    def _apply_active_preset_to_engine(self) -> None:
        self._sync_engine_config()

    def _ensure_target_for_active(self) -> None:
        account = self._accounts.active_account()
        channel = self._profiles.active_channel()
        if account and channel:
            self._targets.ensure_target(
                account.id,
                channel.id,
                self._presets.active_preset_id,
            )

    def _set_status(self, text: str) -> None:
        self._status = text
        self.statusChanged.emit(text)

    def _set_connected(self, value: bool) -> None:
        if self._connected != value:
            self._connected = value
            self.connectedChanged.emit(value)
        self._set_connecting(False)
        self._set_disconnecting(False)

    def _set_connecting(self, value: bool) -> None:
        if self._connecting == value:
            return
        self._connecting = value
        self.connectingChanged.emit()

    def _set_disconnecting(self, value: bool) -> None:
        if self._disconnecting == value:
            return
        self._disconnecting = value
        self.disconnectingChanged.emit()

    def _set_notification_standby(self, value: bool) -> None:
        if self._notification_standby == value:
            return
        self._notification_standby = value
        self.notificationStandbyChanged.emit()
        if value:
            self._set_status(
                "Disconnected for notifications — macro waiting for next rolls"
            )
        elif self._connected:
            self._set_status("Connected")
        elif not self._thread or not self._thread.is_alive():
            self._set_status("Disconnected")

    def _on_notification_standby(self, value: bool) -> None:
        QMetaObject.invokeMethod(
            self,
            "_deliver_notification_standby",
            Qt.ConnectionType.QueuedConnection,
            Q_ARG(bool, value),
        )

    @Slot(bool)
    def _deliver_notification_standby(self, value: bool) -> None:
        self._set_notification_standby(value)

    @Slot()
    def _emit_session_active(self) -> None:
        self.sessionActiveChanged.emit()

    def _set_run_action_pending(self, action: str) -> None:
        action = str(action or "").strip()
        if self._run_action_pending == action:
            return
        self._run_action_pending = action
        self.runActionPendingChanged.emit()
        self._action_timer.stop()
        if action:
            self._action_timer.start(20_000)
        else:
            self._tu_pending_active = False

    def _on_run_action_timeout(self) -> None:
        # A $kl run lasts as many 20 s cooldowns as the balance allows; its
        # own ``finally`` clears the pending action.
        if self._run_action_pending == "kl" and self._kl_runner is not None:
            return
        if self._run_action_pending:
            self._set_run_action_pending("")

    def _sync_run_action_pending(self) -> None:
        pending = self._run_action_pending
        if not pending:
            return
        phase = self._macro_state.phase
        running = bool(self._engine and self._engine.is_running)

        if pending in {"start", "us", "forcedivorce"}:
            if running or phase != MacroPhase.IDLE:
                self._set_run_action_pending("")
        elif pending == "stop":
            if not running and phase == MacroPhase.IDLE:
                self._set_run_action_pending("")
        elif pending == "tu":
            if phase == MacroPhase.CHECKING_TU:
                self._tu_pending_active = True
            elif phase == MacroPhase.IDLE and self._tu_pending_active:
                self._set_run_action_pending("")
        elif pending == "oh" and not self._oh_running and not self._minigames_running:
            self._set_run_action_pending("")
        elif pending == "oc" and not self._oc_running and not self._minigames_running:
            self._set_run_action_pending("")
        elif pending == "oq" and not self._oq_running and not self._minigames_running:
            self._set_run_action_pending("")
        elif pending == "ot" and not self._ot_running:
            self._set_run_action_pending("")
        elif pending == "minigames" and not self._minigames_running:
            self._set_run_action_pending("")
        elif pending == "kl" and self._kl_runner is None:
            self._set_run_action_pending("")

    def _notify_macro(self) -> None:
        self._sync_run_action_pending()
        self.macroPhaseChanged.emit(self._macro_state.phase.value)
        self.macroStateChanged.emit()
        self.macroLogChanged.emit()
        self._notify_run_summary()

    @Slot(str)
    def setToken(self, value: str) -> None:
        account = self._accounts.active_account()
        if account:
            account.token = value.strip()
            self._notify_config()
            self._persist()

    @Slot(result=str)
    def getToken(self) -> str:
        return self._accounts.active_token()

    @Slot(result=str)
    def getChannelId(self) -> str:
        return self._profiles.active_discord_channel_id()

    @Slot(str, str)
    def setActiveServerChannel(self, server_id: str, channel_profile_id: str) -> None:
        self._profiles.set_active(server_id, channel_profile_id)
        preset_id = self._targets.preset_for(
            self._accounts.active_account_id,
            channel_profile_id,
            self._presets.active_preset_id,
        )
        if preset_id in self._presets.presets:
            self._presets.set_active(preset_id)
        self._apply_active_preset_to_engine()
        self._notify_config()
        self._persist()
        self._schedule_run_target_switch()

    @Slot(str)
    def setActiveAccount(self, account_id: str) -> None:
        self._accounts.set_active(account_id)
        channel = self._profiles.active_channel()
        if channel:
            preset_id = self._targets.preset_for(
                account_id,
                channel.id,
                self._presets.active_preset_id,
            )
            if preset_id in self._presets.presets:
                self._presets.set_active(preset_id)
        self._apply_active_preset_to_engine()
        self._notify_config()
        self._persist()
        self._schedule_run_target_switch()

    @Slot(str)
    def setActivePreset(self, preset_id: str) -> None:
        if preset_id not in self._presets.presets:
            return
        self._presets.set_active(preset_id)
        self._ensure_target_for_active()
        self._apply_active_preset_to_engine()
        self._notify_config()
        self._persist()

    @Slot(str, str, str, str)
    def setRunTarget(
        self,
        account_id: str,
        server_id: str,
        channel_profile_id: str,
        preset_id: str,
    ) -> None:
        self._accounts.set_active(account_id)
        self._profiles.set_active(server_id, channel_profile_id)
        if preset_id in self._presets.presets:
            self._presets.set_active(preset_id)
        self._ensure_target_for_active()
        self._apply_active_preset_to_engine()
        self._notify_config()
        self._persist()
        self._schedule_run_target_switch()

    @Slot(str, str, result=str)
    def addAccount(self, name: str, account_type: str) -> str:
        account_id = self._accounts.add_account(name, account_type=account_type or "Main")
        self._notify_config()
        self._persist()
        return account_id

    @Slot(str)
    def removeAccount(self, account_id: str) -> None:
        self._targets.remove_targets_for_account(account_id)
        self._accounts.remove_account(account_id)
        self._notify_config()
        self._persist()

    @Slot(str, str, str, str)
    def updateAccount(
        self,
        account_id: str,
        name: str,
        token: str,
        account_type: str,
    ) -> None:
        self._accounts.update_account(
            account_id,
            name=name,
            token=token,
            account_type=account_type,
        )
        self._notify_config()
        self._persist()

    @Slot(str, str, result=str)
    def wishlistFor(self, account_id: str, channel_profile_id: str) -> str:
        """The list this scope edits, plus whether the toggle is global."""
        entries = self._wishlist.entries_for(account_id, channel_profile_id)
        payload = entries.to_dict()
        payload["global"] = self._wishlist.is_global
        payload["scoped_ready"] = bool(
            self._wishlist.is_global or scope_key(account_id, channel_profile_id)
        )
        return json.dumps(payload)

    @Slot(bool)
    def setWishlistGlobal(self, is_global: bool) -> None:
        if bool(is_global) == self._wishlist.is_global:
            return
        self._wishlist.is_global = bool(is_global)
        self.wishlistChanged.emit()
        self._persist()

    @Slot(str, str, str, result=int)
    def addWishlistCharacters(
        self,
        text: str,
        account_id: str,
        channel_profile_id: str,
    ) -> int:
        """Add every name in one input box; returns how many were new."""
        names = parse_wishlist_input(text)
        if not names:
            return 0
        added = self._wishlist.entries_for(
            account_id, channel_profile_id
        ).add_characters(names)
        if added:
            self.wishlistChanged.emit()
            self._persist()
        return added

    @Slot(str, str, str, result=int)
    def addWishlistSeries(
        self,
        text: str,
        account_id: str,
        channel_profile_id: str,
    ) -> int:
        names = parse_wishlist_input(text)
        if not names:
            return 0
        added = self._wishlist.entries_for(account_id, channel_profile_id).add_series(
            names
        )
        if added:
            self.wishlistChanged.emit()
            self._persist()
        return added

    @Slot(str, str, str, result=bool)
    def removeWishlistCharacter(
        self,
        name: str,
        account_id: str,
        channel_profile_id: str,
    ) -> bool:
        removed = self._wishlist.entries_for(
            account_id, channel_profile_id
        ).remove_character(name)
        if removed:
            self.wishlistChanged.emit()
            self._persist()
        return removed

    @Slot(str, str, str, result=bool)
    def removeWishlistSeries(
        self,
        name: str,
        account_id: str,
        channel_profile_id: str,
    ) -> bool:
        removed = self._wishlist.entries_for(
            account_id, channel_profile_id
        ).remove_series(name)
        if removed:
            self.wishlistChanged.emit()
            self._persist()
        return removed

    @Slot(str, str)
    def setAccountDailyChannel(self, account_id: str, channel_profile_id: str) -> None:
        self._accounts.update_account(account_id, daily_channel_id=channel_profile_id)
        self._notify_config()
        self._persist()

    @Slot(str, str)
    def setAccountEnabledChannels(self, account_id: str, channel_ids_json: str) -> None:
        try:
            raw = json.loads(channel_ids_json) if channel_ids_json else []
            ids = [str(x) for x in raw if x]
        except json.JSONDecodeError:
            return
        self._accounts.update_account(account_id, enabled_channel_ids=ids)
        default_preset = self._presets.default_preset_id
        for channel_id in ids:
            self._targets.ensure_target(account_id, channel_id, default_preset)
        self._notify_config()
        self._persist()

    @Slot(str, result=str)
    def addPreset(self, name: str) -> str:
        preset_id = self._presets.add_preset(name)
        self._notify_config()
        self._persist()
        return preset_id

    @Slot(str)
    def removePreset(self, preset_id: str) -> None:
        if self._presets.remove_preset(preset_id):
            for target in self._targets.targets:
                if target.preset_id == preset_id:
                    target.preset_id = self._presets.default_preset_id
            if self._presets.active_preset_id == preset_id:
                self._apply_active_preset_to_engine()
            self._notify_config()
            self._persist()

    @Slot(str, str, result=str)
    def duplicatePreset(self, preset_id: str, new_name: str) -> str:
        new_id = self._presets.add_preset(new_name, copy_from=preset_id)
        self._notify_config()
        self._persist()
        return new_id

    @Slot(str, result=str)
    def addServer(self, name: str) -> str:
        server_id = self._profiles.add_server(name)
        self._notify_servers()
        self._persist()
        return server_id

    @Slot(str)
    def removeServer(self, server_id: str) -> None:
        self._profiles.remove_server(server_id)
        self._notify_servers()
        self._persist()

    @Slot(str, str)
    def renameServer(self, server_id: str, name: str) -> None:
        self._profiles.rename_server(server_id, name)
        self._notify_servers()
        self._persist()

    @Slot(str, str, str, result=str)
    def addChannel(self, server_id: str, name: str, discord_channel_id: str) -> str:
        try:
            self._parse_int(discord_channel_id, "channel ID")
        except ValueError as exc:
            self._set_status(str(exc))
            return ""
        channel_id = self._profiles.add_channel(server_id, name, discord_channel_id)
        if channel_id:
            self._notify_servers()
            self._persist()
        return channel_id or ""

    @Slot(str, str)
    def removeChannel(self, server_id: str, channel_profile_id: str) -> None:
        self._targets.remove_targets_for_channel(channel_profile_id)
        self._profiles.remove_channel(server_id, channel_profile_id)
        self._notify_config()
        self._persist()

    @Slot(str, str, str, str)
    def updateChannel(
        self,
        server_id: str,
        channel_profile_id: str,
        name: str,
        discord_channel_id: str,
    ) -> None:
        if discord_channel_id.strip():
            try:
                self._parse_int(discord_channel_id, "channel ID")
            except ValueError as exc:
                self._set_status(str(exc))
                return
        self._profiles.update_channel(
            server_id,
            channel_profile_id,
            name=name,
            channel_id=discord_channel_id if discord_channel_id.strip() else None,
        )
        self._notify_servers()
        self._persist()

    @Slot(result=str)
    def getMacroConfigJson(self) -> str:
        return json.dumps(self._presets.active_preset().to_dict())

    @Slot(str)
    def setMacroConfigJson(self, value: str) -> None:
        try:
            data = json.loads(value) if value else {}
            config = MacroConfig.from_dict(data)
            self._presets.update_preset(self._presets.active_preset_id, config)
            self._apply_active_preset_to_engine()
            self._notify_config()
            self._persist()
        except json.JSONDecodeError:
            pass

    @Slot(str, result=str)
    def macroConfigField(self, key: str) -> str:
        return self.presetConfigField(self._presets.active_preset_id, key)

    @Slot(str, str)
    def setMacroConfigField(self, key: str, value: str) -> None:
        self.setPresetConfigField(self._presets.active_preset_id, key, value)

    @Slot(str, str, result=str)
    def presetConfigField(self, preset_id: str, key: str) -> str:
        preset = self._presets.find_preset(preset_id)
        if not preset:
            return ""
        data = preset.to_dict()
        # Legacy aliases used by MacroConfigForm.qml (read from character_claim).
        character = data.get("character_claim") or {}
        if key == "auto_claim_wish":
            return "true" if character.get("claim_on_wish_ping") else "false"
        if key in {"claim_best_at_claim_reset", "auto_claim"}:
            return "true" if character.get("enabled") else "false"
        val = data.get(key, "")
        if isinstance(val, bool):
            return "true" if val else "false"
        if isinstance(val, (dict, list)):
            return json.dumps(val)
        return str(val)

    @Slot(str, str, str)
    def setPresetConfigField(self, preset_id: str, key: str, value: str) -> None:
        preset = self._presets.find_preset(preset_id)
        if not preset:
            return
        data = preset.to_dict()
        character = data.get("character_claim") or {}
        if key == "auto_claim_wish":
            character["claim_on_wish_ping"] = value.lower() in {"1", "true", "yes", "on"}
            data["character_claim"] = character
        elif key in {"claim_best_at_claim_reset", "auto_claim"}:
            character["enabled"] = value.lower() in {"1", "true", "yes", "on"}
            data["character_claim"] = character
        elif key == "roll_delay_sec":
            data[key] = float(value) if value.strip() else 0.6
        elif key == "humanize_roll_delay":
            data[key] = value.lower() in {"1", "true", "yes", "on"}
        elif key == "roll_delay_jitter_sec":
            data[key] = float(value) if value.strip() else 0.4
        else:
            data[key] = value
        self._presets.update_preset(preset_id, MacroConfig.from_dict(data))
        self._sync_engine_config()
        self._notify_config()
        self._persist()

    @Slot(str, result=str)
    def getPresetRulesJson(self, preset_id: str) -> str:
        """Return the full rules tree for a preset (all three blocks)."""
        preset = self._presets.find_preset(preset_id)
        if not preset:
            return ""
        data = preset.to_dict()
        return json.dumps(
            {
                "preset_id": preset_id,
                "basic": {
                    "roll_command": data["roll_command"],
                    "prefix": data["prefix"],
                    "roll_delay_sec": data["roll_delay_sec"],
                    "humanize_roll_delay": data.get("humanize_roll_delay", False),
                    "roll_delay_jitter_sec": data.get("roll_delay_jitter_sec", 0.4),
                    "notification_mode": data["notification_mode"],
                },
                "character_claim": data["character_claim"],
                "kakera_reaction": data["kakera_reaction"],
                "sphere_reaction": data["sphere_reaction"],
                "us_roll_kakera": data["us_roll_kakera"],
                "force_divorce": data["force_divorce"],
                "kakera_loot": data["kakera_loot"],
                "us_mode": {
                    "us_batch_size": data["us_batch_size"],
                    "us_reset_margin_minutes": data["us_reset_margin_minutes"],
                    "us_keep_draining": data.get("us_keep_draining", False),
                    "us_stop_on_power_exhausted": data.get(
                        "us_stop_on_power_exhausted", False
                    ),
                    "us_stop_on_key_limit": data.get("us_stop_on_key_limit", False),
                    "us_stop_after_rolls_enabled": data.get(
                        "us_stop_after_rolls_enabled", False
                    ),
                    "us_stop_after_rolls": data.get("us_stop_after_rolls", 100),
                    "us_schedule_enabled": data.get("us_schedule_enabled", False),
                    "us_schedule_start": data.get("us_schedule_start", "04:00"),
                    "us_schedule_end": data.get("us_schedule_end", "06:00"),
                },
                "expert": {
                    "claim_expire_sec": data["claim_expire_sec"],
                    "us_read_before_add_delay_sec": data["us_read_before_add_delay_sec"],
                    "us_add_delay_sec": data["us_add_delay_sec"],
                    "us_roll_timeout_retry_sec": data["us_roll_timeout_retry_sec"],
                },
            }
        )

    @Slot(str, int, result=str)
    def perk9ThresholdPreview(self, preset_id: str, spawns: int) -> str:
        """Threshold ladder for a preset, so Presets can show the DP's own numbers."""
        from macro.perk9_threshold import (
            build_perk9_threshold_context,
            click_threshold,
            estimate_opportunities_left,
            estimate_sphere_colour_frequency,
            normalize_frequency,
            sphere_base_values,
        )

        preset = self._presets.find_preset(preset_id)
        if not preset:
            return "{}"
        rules = preset.sphere_reaction
        state = self._macro_state
        clicks = int(getattr(state, "perk9_click_max", 20) or 20)
        pool = getattr(state, "perk9_roll_pool", None)
        rolled = getattr(state, "perk9_rolled_today", None)
        live = estimate_opportunities_left(
            state,
            manual_override=rules.expected_daily_opportunities,
            rolls_per_hour=getattr(state, "rolls_per_hour_net", None),
        )
        total = int(spawns) if int(spawns) > 0 else (live or 120)
        ctx = build_perk9_threshold_context(
            opportunities_left=total,
            clicks_left=clicks,
            base_values=rules.sphere_values or None,
            frequency=rules.sphere_frequency or None,
            double_chance_pct=float(
                getattr(self._macro_state, "sphere_double_chance_pct", 0.0) or 0.0
            ),
            additional_spheres=float(
                getattr(self._macro_state, "additional_spheres", 0.0) or 0.0
            ),
            shop9_bonus_pct=float(
                getattr(self._macro_state, "perk9_sphere_value_pct", 0.0) or 0.0
            ),
        )
        if ctx is None:
            return "{}"
        order = sorted(ctx.ev_by_emoji, key=lambda e: ctx.ev_by_emoji[e])
        steps = sorted({total, total // 2, total // 4, clicks * 2, clicks})
        ladder = []
        for left in steps:
            if not 1 <= left <= total:
                continue
            bar = click_threshold(ctx.value_table, left, clicks)
            ladder.append(
                {
                    "left": left,
                    "threshold": round(bar, 1),
                    "clicks": [e for e in order if ctx.ev_by_emoji[e] >= bar],
                }
            )
        measured = estimate_sphere_colour_frequency()
        freq = normalize_frequency(rules.sphere_frequency or None)
        base_values = sphere_base_values(rules.sphere_values or None)
        return json.dumps(
            {
                "spawns": total,
                "clicks_left": clicks,
                "clicks_used": int(getattr(state, "perk9_clicks_today", 0) or 0),
                "ev": {e: round(v, 1) for e, v in ctx.ev_by_emoji.items()},
                "base": dict(base_values),
                "freq": {e: round(v * 100.0, 2) for e, v in freq.items()},
                "ladder": ladder,
                "estimate": {
                    "value": live,
                    "pool": pool,
                    "rolled": rolled,
                    "manual": rules.expected_daily_opportunities or 0,
                    # ``None`` until the account's own arrival rate has been
                    # measured; the panel says so rather than showing a number
                    # fitted on somebody else's account.
                    "hazard": (
                        round(float(hazard), 4)
                        if (hazard := getattr(state, "perk9_hazard", None))
                        else None
                    ),
                },
                "measured": (
                    {e: round(v * 100.0, 2) for e, v in measured.items()}
                    if measured
                    else None
                ),
            }
        )

    @Slot(str, str)
    def updatePresetRules(self, preset_id: str, patch_json: str) -> None:
        """Deep-merge a JSON patch into a preset's rules tree and persist."""
        preset = self._presets.find_preset(preset_id)
        if not preset:
            return
        try:
            patch = json.loads(patch_json) if patch_json else {}
        except json.JSONDecodeError:
            return
        if not isinstance(patch, dict):
            return

        data = preset.to_dict()
        basic_patch = patch.get("basic")
        if isinstance(basic_patch, dict):
            for key in (
                "roll_command",
                "prefix",
                "roll_delay_sec",
                "humanize_roll_delay",
                "roll_delay_jitter_sec",
                "notification_mode",
            ):
                if key in basic_patch:
                    data[key] = basic_patch[key]

        us_mode_patch = patch.get("us_mode")
        if isinstance(us_mode_patch, dict):
            for key in (
                "us_batch_size",
                "us_reset_margin_minutes",
                "us_keep_draining",
                "us_stop_on_power_exhausted",
                "us_stop_on_key_limit",
                "us_stop_after_rolls_enabled",
                "us_stop_after_rolls",
                "us_schedule_enabled",
                "us_schedule_start",
                "us_schedule_end",
            ):
                if key in us_mode_patch:
                    data[key] = us_mode_patch[key]

        expert_patch = patch.get("expert")
        if isinstance(expert_patch, dict):
            for key in (
                "claim_expire_sec",
                "us_read_before_add_delay_sec",
                "us_add_delay_sec",
                "us_roll_timeout_retry_sec",
            ):
                if key in expert_patch:
                    data[key] = expert_patch[key]

        for block in (
            "character_claim",
            "kakera_reaction",
            "sphere_reaction",
            "us_roll_kakera",
            "force_divorce",
            "kakera_loot",
        ):
            block_patch = patch.get(block)
            if isinstance(block_patch, dict):
                current = data.get(block) or {}
                if not isinstance(current, dict):
                    current = {}
                data[block] = _deep_merge(current, block_patch)

        self._presets.update_preset(preset_id, MacroConfig.from_dict(data))
        self._sync_engine_config()
        self._notify_config()
        self._persist()

    def _persist(self) -> None:
        save_app_settings(
            accounts=self._accounts.to_settings_fragment(),
            presets=self._presets.to_settings_fragment(),
            mudae_settings=self._mudae_settings_presets.to_settings_fragment(),
            targets=self._targets.to_settings_fragment(),
            servers=self._profiles.to_settings_fragment(),
            wishlist=self._wishlist.to_settings_fragment(),
            mudae_wishlists=self._mudae_wishlists.to_settings_fragment(),
            mudae_lists=self._mudae_lists.to_settings_fragment(),
            alts=self._alts.to_settings_fragment(),
            bw_options=self._bw_options.to_settings_fragment(),
            invest_options=self._invest_options.to_settings_fragment(),
            run_ui={
                "minimize_to_tray": self._minimize_to_tray,
                "allow_mudae_dms": self._allow_mudae_dms,
                "alts_on": self._alts_on,
            },
            appearance={
                "ui_layout": self._ui_layout,
                "ui_palette": self._ui_palette,
                "ui_palette_pinned": self._ui_palette_pinned,
                "ui_system_fonts": self._ui_system_fonts,
            },
            updates={
                "update_dismissed_sha": self._update_dismissed_sha,
                "update_notified_sha": self._update_notified_sha,
                "update_auto_check_enabled": self._update_auto_check,
            },
        )
        self._record_settings_file_mtime()

    def _patch_run_us_policy(self, **fields: Any) -> None:
        preset_id = self._run_preset_id or self._presets.active_preset_id
        preset = self._presets.find_preset(preset_id)
        if not preset:
            return
        data = preset.to_dict()
        data.update(fields)
        self._presets.update_preset(preset_id, MacroConfig.from_dict(data))
        self._sync_engine_config()
        self._notify_config()
        self._persist()

    @Slot(bool)
    def setUsKeepDraining(self, enabled: bool) -> None:
        self._patch_run_us_policy(us_keep_draining=bool(enabled))

    @Slot(bool)
    def setUsStopOnPowerExhausted(self, enabled: bool) -> None:
        self._patch_run_us_policy(us_stop_on_power_exhausted=bool(enabled))

    @Slot(bool)
    def setUsStopAfterRollsEnabled(self, enabled: bool) -> None:
        self._patch_run_us_policy(us_stop_after_rolls_enabled=bool(enabled))

    @Slot(int)
    def setUsStopAfterRolls(self, count: int) -> None:
        self._patch_run_us_policy(us_stop_after_rolls=max(1, int(count)))

    @Property(str, constant=False, notify=appearanceChanged)
    def uiLayout(self) -> str:
        return self._ui_layout

    @Property(str, constant=False, notify=appearanceChanged)
    def uiPalette(self) -> str:
        return self._ui_palette

    @Property(bool, constant=False, notify=appearanceChanged)
    def uiSystemFonts(self) -> bool:
        return self._ui_system_fonts

    @Property(str, constant=True)
    def systemFontFamily(self) -> str:
        return self._system_font.family()

    @Slot(str)
    def setUiLayout(self, layout: str) -> None:
        layout = str(layout)
        if layout not in _UI_LAYOUTS or layout == self._ui_layout:
            return
        self._ui_layout = layout
        if not self._ui_palette_pinned:
            self._ui_palette = _LAYOUT_PALETTE.get(layout, self._ui_palette)
        self.appearanceChanged.emit()
        self._persist()

    @Slot(str)
    def setUiPalette(self, palette: str) -> None:
        palette = str(palette)
        if palette not in _UI_PALETTES:
            return
        self._ui_palette_pinned = True
        if palette == self._ui_palette:
            self._persist()
            return
        self._ui_palette = palette
        self.appearanceChanged.emit()
        self._persist()

    @Slot(bool)
    def setUiSystemFonts(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self._ui_system_fonts == enabled:
            return
        self._ui_system_fonts = enabled
        self.appearanceChanged.emit()
        self._persist()

    @Slot(str)
    def applyUiFont(self, family: str) -> None:
        """Set the default application font for the current design.

        The design's font lives in gui/skins.js, so QML pushes it here rather
        than the mapping being duplicated in Python. Setting it application-wide
        means the ~50 views that never specify a family follow the design too.
        An empty family (or system-fonts mode) restores the desktop default
        captured at startup.
        """
        app = QGuiApplication.instance()
        if app is None:
            return
        family = str(family).strip()
        font = QFont(self._system_font)
        if family:
            font.setFamily(family)
        current = app.font()
        if current.family() == font.family() and current.pointSize() == font.pointSize():
            return
        app.setFont(font)

    @Slot()
    def resetUiPalette(self) -> None:
        """Re-link the palette to the current design."""
        self._ui_palette_pinned = False
        palette = _LAYOUT_PALETTE.get(self._ui_layout, _DEFAULT_UI_PALETTE)
        if palette != self._ui_palette:
            self._ui_palette = palette
            self.appearanceChanged.emit()
        self._persist()

    @Property(str, constant=False, notify=runSummaryChanged)
    def runSummaryJson(self) -> str:
        return json.dumps(
            build_run_summary(
                self._macro_state,
                self._session_started_at,
                kakera_rules=(
                    getattr(self._macro_config, "kakera_reaction", None)
                    if self._macro_config
                    else None
                ),
                sphere_rules=(
                    getattr(self._macro_config, "sphere_reaction", None)
                    if self._macro_config
                    else None
                ),
                force_divorce=(
                    self._engine.force_divorce_status if self._engine else None
                ),
                smart_kakera=self._smart_kakera_status(),
            )
        )

    def _notify_run_summary(self) -> None:
        if not self._run_summary_timer.isActive():
            self._run_summary_timer.start()

    @Slot(bool)
    def setMinimizeToTray(self, enabled: bool) -> None:
        if not self._tray_available and enabled:
            self._set_status("System tray is not available on this desktop")
            return
        enabled = bool(enabled)
        if self._minimize_to_tray == enabled:
            return
        self._minimize_to_tray = enabled
        self.minimizeToTrayChanged.emit()
        self._persist()

    @Slot(bool)
    def setAllowMudaeDms(self, enabled: bool) -> None:
        """Opt in to reading Mudae's DMs to this account.

        Takes effect on the live gateway immediately — the monitor drops DMs
        on its own when the flag is off, so turning it back off does not need
        a reconnect to stop reading them.
        """
        enabled = bool(enabled)
        if self._allow_mudae_dms == enabled:
            return
        self._allow_mudae_dms = enabled
        if self._monitor is not None:
            self._monitor.allow_mudae_dms = enabled
        self.allowMudaeDmsChanged.emit()
        self._persist()

    def attach_tray(self, tray: Any) -> None:
        self._tray = tray
        self._tray_available = bool(getattr(tray, "available", False))
        self.minimizeToTrayChanged.emit()
        if self._minimize_to_tray and not self._tray_available:
            self._minimize_to_tray = False
            self.minimizeToTrayChanged.emit()

    @staticmethod
    def _repo_root() -> Path:
        return Path(__file__).resolve().parent.parent

    @Slot(bool)
    def setAutoUpdateCheckEnabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self._update_auto_check == enabled:
            return
        self._update_auto_check = enabled
        self.autoUpdateCheckChanged.emit()
        self._persist()
        if enabled:
            self._update_timer.start(_UPDATE_CHECK_INTERVAL_MS)
            self.checkForUpdates()
        else:
            self._update_timer.stop()

    @Slot()
    @Slot(bool)
    def checkForUpdates(self, redisplay: bool = False) -> None:
        if self._update_checking:
            return
        if redisplay:
            self._update_dismissed_sha = ""
            self.updateStatusChanged.emit()
            self._persist()
        self._update_checking = True
        self.updateCheckingChanged.emit()
        threading.Thread(target=self._check_updates_worker, daemon=True).start()

    def _check_updates_worker(self) -> None:
        status = check_for_updates(self._repo_root())
        payload = json.dumps(status.to_dict())
        QMetaObject.invokeMethod(
            self,
            "_deliver_update_status",
            Qt.ConnectionType.QueuedConnection,
            Q_ARG(str, payload),
        )

    @Slot(str)
    def _deliver_update_status(self, payload_json: str) -> None:
        data = json.loads(payload_json)
        self._update_status = UpdateStatus(
            checked_at=float(data.get("checked_at") or time.time()),
            error=data.get("error"),
            branch=data.get("branch"),
            current_sha=data.get("current_sha"),
            remote_sha=data.get("remote_sha"),
            behind=int(data.get("behind") or 0),
            ahead=int(data.get("ahead") or 0),
            dirty=bool(data.get("dirty")),
            commits=list(data.get("commits") or []),
        )
        self._update_checking = False
        self.updateCheckingChanged.emit()
        self.updateStatusChanged.emit()
        status = self._update_status
        if status.available and status.remote_sha != self._update_notified_sha:
            self._update_notified_sha = status.remote_sha
            self._persist()
            tray = self._tray
            notify = getattr(tray, "notify", None) if tray is not None else None
            if callable(notify):
                count = len(status.commits)
                change_word = "change" if count == 1 else "changes"
                notify(
                    "FinalMacro update available",
                    f"{count} {change_word} ready — open Settings to update.",
                )

    @Slot()
    def dismissUpdate(self) -> None:
        status = self._update_status
        if not status or not status.remote_sha:
            return
        self._update_dismissed_sha = status.remote_sha
        self.updateStatusChanged.emit()
        self._persist()

    @Slot()
    def pullUpdate(self) -> None:
        if self._update_pulling:
            return
        if self.sessionActive:
            self._update_pull_message = "Disconnect first — updating while connected could interrupt the macro"
            self._update_pull_ok = False
            self.updateStatusChanged.emit()
            return
        status = self._update_status
        if not status or not status.can_pull:
            return
        self._update_pulling = True
        self.updatePullingChanged.emit()
        branch = status.branch
        threading.Thread(target=self._pull_update_worker, args=(branch,), daemon=True).start()

    def _pull_update_worker(self, branch: str | None) -> None:
        result = pull_update(self._repo_root(), branch=branch)
        payload = json.dumps({"ok": result.ok, "message": result.message, "new_sha": result.new_sha})
        QMetaObject.invokeMethod(
            self,
            "_deliver_pull_result",
            Qt.ConnectionType.QueuedConnection,
            Q_ARG(str, payload),
        )

    @Slot(str)
    def _deliver_pull_result(self, payload_json: str) -> None:
        data = json.loads(payload_json)
        self._update_pulling = False
        self.updatePullingChanged.emit()
        self._update_pull_message = str(data.get("message") or "")
        self._update_pull_ok = bool(data.get("ok"))
        self.updateStatusChanged.emit()
        if data.get("ok"):
            self.checkForUpdates()

    @Slot()
    def showMainWindow(self) -> None:
        if self._tray is not None:
            show = getattr(self._tray, "show_window", None)
            if callable(show):
                show()

    @Slot()
    def requestQuit(self) -> None:
        if self._tray is not None:
            quit_fn = getattr(self._tray, "request_quit", None)
            if callable(quit_fn):
                quit_fn()
                return
        self.shutdown()
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QGuiApplication.instance()
        if app is not None:
            app.quit()

    def _get_daily_resets_for(
        self,
        account_id: str,
        channel_profile_id: str,
    ) -> dict[str, Any]:
        from macro.daily_store import get_account_daily_slice

        found = self._profiles.find_channel_by_profile_id(channel_profile_id)
        if not found:
            return {}
        return get_account_daily_slice(found[1].daily_resets, account_id)

    def _save_daily_resets_for(
        self,
        account_id: str,
        channel_profile_id: str,
        account_daily: dict[str, Any],
    ) -> None:
        """Store daily reset data for one account on one channel.

        Safe to call from the reader thread: the dict swap is atomic and the
        settings write is marshalled to the GUI thread.
        """
        from macro.daily_store import set_account_daily_slice

        found = self._profiles.find_channel_by_profile_id(channel_profile_id)
        if not found or not account_id:
            return
        channel = found[1]
        channel.daily_resets = set_account_daily_slice(
            channel.daily_resets,
            account_id,
            account_daily,
        )
        self._request_persist()

    def _request_persist(self) -> None:
        QMetaObject.invokeMethod(
            self,
            "_deliver_persist",
            Qt.ConnectionType.QueuedConnection,
        )

    @Slot()
    def _deliver_persist(self) -> None:
        self._persist()

    def _parse_int(self, value: str, label: str) -> int:
        try:
            return int(value.strip())
        except ValueError as exc:
            raise ValueError(f"Invalid {label}: must be a numeric Discord ID") from exc

    def _daily_resets_callbacks_for(
        self,
        account_id: str,
        channel_profile_id: str,
    ) -> tuple[Callable[[], dict[str, Any]], Callable[[dict[str, Any]], None]]:
        return (
            lambda: self._get_daily_resets_for(account_id, channel_profile_id),
            lambda daily: self._save_daily_resets_for(
                account_id,
                channel_profile_id,
                daily,
            ),
        )

    def _bind_run_target_metadata(self, resolved: ResolvedRunTarget) -> None:
        """Update session labels, log recorders, and engine persistence for a target."""
        from mudae.chaos_capture import set_recording_account as set_chaos_account
        from mudae.kakera_log import set_recording_account as set_kakera_account
        from mudae.key_log import set_recording_account as set_key_account
        from mudae.soulmate_log import set_recording_account
        from mudae.sphere_log import set_recording_account as set_sphere_account
        from mudae.minigame_log import set_recording_account as set_minigame_account

        self._run_token = resolved.token.strip()
        self._run_account_id = resolved.account_id
        self._run_channel_profile_id = resolved.channel_profile_id
        self._run_preset_id = resolved.preset_id
        self._macro_config = resolved.macro_config

        account = self._accounts.find_account(resolved.account_id)
        account_name = account.name if account else "Main"
        self._run_account_name = account_name
        set_recording_account(resolved.account_id, account_name)
        set_kakera_account(resolved.account_id, account_name)
        set_key_account(resolved.account_id, account_name)
        set_sphere_account(resolved.account_id, account_name)
        set_minigame_account(resolved.account_id, account_name)
        set_chaos_account(resolved.account_id, account_name)

        self._restore_known_run_state(resolved.account_id, resolved.channel_profile_id)

        channel_profile = self._profiles.find_channel_by_profile_id(
            resolved.channel_profile_id
        )
        channel = channel_profile[1] if channel_profile else None
        server = (
            channel_profile[0]
            if channel_profile
            else self._profiles.find_server(self._profiles.active_server_id)
        )
        self._run_channel_name = channel.name if channel else None
        self._run_guild_name = (
            (channel.guild_name if channel else None)
            or (server.name if server else None)
        )
        guild_raw = None
        if channel and channel.guild_id:
            guild_raw = channel.guild_id
        elif server and server.guild_id:
            guild_raw = server.guild_id
        try:
            self._run_guild_id = int(guild_raw) if guild_raw else None
        except (TypeError, ValueError):
            self._run_guild_id = None

        if self._engine:
            daily_get, daily_save = self._daily_resets_callbacks_for(
                resolved.account_id,
                resolved.channel_profile_id,
            )
            settings: dict[str, Any] | None = None
            bundle = self._channel_settings_bundle(resolved.channel_profile_id)
            if bundle:
                _channel, settings = bundle
            self._engine.update_run_target(
                account_id=resolved.account_id,
                daily_resets_get=daily_get,
                daily_resets_save=daily_save,
                channel_settings=settings,
            )
            self._engine.update_config(resolved.macro_config)

    def _reset_macro_state_preserve_identity(self) -> None:
        """Clear channel-specific runtime state while keeping user identity and log."""
        state = self._macro_state
        state.rolls_left = None
        state.rolls_us_bonus = None
        state.us_stacked = None
        state.claim_available = None
        state.claim_cooldown_minutes = None
        state.claim_cooldown_at = ""
        state.power_percent = None
        state.power_tracked_at = 0.0
        state.power_updated_at = ""
        state.dk_stock = None
        state.dk_next_minutes = None
        state.dk_reset_at = ""
        state.rolls_reset_minutes = None
        state.rolls_reset_at = ""
        state.next_claim_reset_minutes = None
        state.claim_reset_at = ""
        state.claim_expire_sec = None
        state.rt_available = None
        state.rt_next_minutes = None
        state.rt_reset_at = ""
        state.phase = MacroPhase.IDLE
        state.kakera_clicks_today = 0
        state.kakera_clicks_day = ""
        state.perk8_priority_mode = "inactive"
        state.perk8_click_max = None
        state.perk8_roll_pool = None
        state.perk8_rolled_today = None
        state.perk8_rolled_day = ""
        state.run_channel_id = ""
        state.clear_perk9_channel_tracking()

    def _restore_known_run_state(
        self,
        account_id: str,
        channel_profile_id: str,
    ) -> None:
        """Fill perk 8/9, roll cap, and cached reset times for this account/channel.

        A new Connect used to start from a blank ``AccountState``. We still do
        not know rolls *left* or claim *ready* until ``$tu``, but the daily
        perk counters, ``$bonus`` roll pool, and last reset deadlines are
        already on disk.
        """
        from macro.minigame_daily import load_minigame_record, refresh_minigames_if_refill_passed
        from macro.perk8_daily import apply_record_to_state, load_perk8_record
        from macro.perk9_daily import (
            apply_record_to_state as apply_perk9_record_to_state,
            load_perk9_record,
            sync_perk9_clicks_from_log,
        )
        from macro.runtime_store import (
            apply_timers_to_state,
            apply_to_state,
            load_runtime_record,
        )

        self._state_scope = (account_id, channel_profile_id)
        if not account_id or not channel_profile_id:
            self._macro_state.run_channel_id = ""
            self._apply_sheet_caps_to_run_state(channel_profile_id)
            return

        # Set before anything reads the sphere log below: the perk-9 click
        # counter and its colour row are scoped to this channel, and without an
        # id they fall back to counting every channel's clicks as this one's.
        found = self._profiles.find_channel_by_profile_id(channel_profile_id)
        self._macro_state.run_channel_id = (
            str(found[1].channel_id or "").strip() if found else ""
        )

        daily = self._get_daily_resets_for(account_id, channel_profile_id)
        apply_record_to_state(self._macro_state, load_perk8_record(daily))
        self._apply_sheet_caps_to_run_state(channel_profile_id)
        apply_perk9_record_to_state(self._macro_state, load_perk9_record(daily))
        refresh_minigames_if_refill_passed(load_minigame_record(daily))
        sync_perk9_clicks_from_log(self._macro_state)

        settings: dict[str, Any] | None = None
        bundle = self._channel_settings_bundle(channel_profile_id)
        if bundle:
            settings = bundle[1]
        record = load_runtime_record(daily)
        persist_tu = bool(self._macro_config.character_claim.persist_tu_state)
        restored_tu = False
        had_rolls = self._macro_state.rolls_left is not None
        if persist_tu:
            result = apply_to_state(self._macro_state, record, settings=settings)
            if result.applied:
                restored_tu = True
                if not had_rolls:
                    self._append_activity_log(
                        f"Restored saved $tu state — {result.message}"
                    )
        if not restored_tu:
            apply_timers_to_state(
                self._macro_state,
                record,
                settings=settings,
            )
        self._notify_macro()
        self._notify_run_summary()

    def _append_activity_log(
        self,
        text: str,
        *,
        severity: ActivitySeverity | None = None,
    ) -> None:
        if self._engine is not None:
            # Through the engine so the line also lands in the session log
            # file (the alts' lines used to reach only the live feed).
            self._engine.write_activity(text, severity=severity)
            return
        ActivityLog(self._macro_state, on_update=self._notify_macro).write(
            text, severity=severity
        )

    def _write_live_feed(
        self,
        snapshot: MudaeMessageSnapshot,
        parsed: ParseResult,
    ) -> None:
        """Mirror Mudae channel text into the Run feed (not macro skip chatter)."""
        # The account's own names are what tell its activity apart from
        # everything else Mudae says in a channel the user also types in.
        formatted = format_live_feed(
            snapshot,
            parsed,
            own_usernames=self._macro_state.own_usernames,
        )
        if not formatted:
            return
        text, severity = formatted
        if self._engine is not None:
            self._engine.write_activity(text, severity=severity)  # type: ignore[arg-type]
        else:
            self._append_activity_log(text, severity=severity)  # type: ignore[arg-type]

    def _schedule_run_target_switch(self) -> None:
        """Move the live Discord session to the newly selected run target."""
        if not self._loop or not self._thread or not self._thread.is_alive():
            return
        if not self._monitor or not self._engine:
            return
        resolved = resolve_run_target(
            self._accounts,
            self._profiles,
            self._presets,
            self._targets,
        )
        if not resolved:
            return
        asyncio.run_coroutine_threadsafe(
            self._apply_run_target_switch(resolved),
            self._loop,
        )

    async def _apply_run_target_switch(self, resolved: ResolvedRunTarget) -> None:
        if not self._monitor or not self._engine or not self._actions:
            return

        channel_id = self._parse_int(resolved.discord_channel_id, "channel ID")
        token = resolved.token.strip()
        same_binding = (
            token == self._run_token
            and resolved.account_id == self._run_account_id
            and resolved.channel_profile_id == self._run_channel_profile_id
            and channel_id == self._monitor.channel_id
        )
        if same_binding:
            self._bind_run_target_metadata(resolved)
            self._on_macro_state()
            return

        was_notification_standby = self._notification_standby

        if self._engine.is_running:
            self._engine.end_session("channel switch")
            self._engine.stop()
            for _ in range(100):
                if not self._engine.is_running:
                    break
                await asyncio.sleep(0.05)

        self._actions.drain_queue()
        token_changed = token != self._run_token
        if token_changed:
            self._monitor.token = token
            self._switching_token = token
            try:
                ready = await self._monitor.reconnect(channel_id=channel_id)
            finally:
                self._switching_token = ""
        elif self._monitor.is_connected:
            ready = await self._monitor.switch_channel(channel_id)
        else:
            # Gateway was dropped (notification standby) — reconnect on the new channel.
            ready = await self._monitor.reconnect(channel_id=channel_id)

        if token_changed and not ready:
            self._on_connected(False)
            if getattr(self._monitor, "login_refused", False):
                self._end_run_for_refused_token(resolved.account_id, token)
            else:
                self._on_status("Channel switch failed")
            return

        self._reset_macro_state_preserve_identity()
        if ready:
            self._macro_state.own_usernames = self._monitor.get_own_usernames()
            own_id = self._monitor.get_own_user_id()
            self._macro_state.own_user_ids = [own_id] if own_id is not None else []

        self._bind_run_target_metadata(resolved)
        suffix = " (reconnected from notification standby)" if was_notification_standby else ""
        self._append_activity_log(f"Switched to {resolved.label}{suffix}")

        # The alts serve the main in its channel: move them with it. Left on
        # the old channel they would answer (and click) where the main is not.
        if self._alt_pool is not None:
            await self._stop_alts()
        if ready and self._alts_on:
            await self._start_alts(resolved.account_id, channel_id)

        if was_notification_standby:
            self._on_notification_standby(False)
        if ready:
            self._on_connected(True)
        else:
            self._on_status(f"Switched · {resolved.label}")
        self._on_macro_state()

    @Slot(str)
    def _deliver_entry_json(self, payload_json: str) -> None:
        entry = json.loads(payload_json)
        self._parse_lab_entries.insert(0, entry)
        if len(self._parse_lab_entries) > 500:
            del self._parse_lab_entries[500:]
        self.entryReceived.emit(entry)

    @Slot()
    def clearParseLabLog(self) -> None:
        self._parse_lab_entries.clear()

    @Slot(result=int)
    def parseLabLogCount(self) -> int:
        return len(self._parse_lab_entries)

    @Slot(result=str)
    def getDataDirUrl(self) -> str:
        data_dir = Path(__file__).resolve().parent.parent / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        return QUrl.fromLocalFile(str(data_dir)).toString()

    @Slot(result=str)
    def getParseLabDefaultSaveUrl(self) -> str:
        data_dir = Path(__file__).resolve().parent.parent / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        default_name = f"parse_lab_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        return QUrl.fromLocalFile(str(data_dir / default_name)).toString()

    def _parse_lab_log_payload(self) -> dict[str, Any]:
        return {
            "saved_at": datetime.now(timezone.utc).isoformat(),
            "channel_id": self.getChannelId(),
            "channel_label": self.activeChannelLabel,
            "status": self._status,
            "entry_count": len(self._parse_lab_entries),
            "entries": list(reversed(self._parse_lab_entries)),
        }

    @Slot(str, result=str)
    def saveParseLabLogToPath(self, path_or_url: str) -> str:
        if not self._parse_lab_entries:
            return "No messages to save"

        path = QUrl(path_or_url).toLocalFile() if path_or_url.startswith("file:") else path_or_url
        if not path:
            return "Save cancelled"
        if not path.lower().endswith(".json"):
            path += ".json"

        payload = self._parse_lab_log_payload()
        try:
            Path(path).write_text(
                json.dumps(payload, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError as exc:
            return f"Save failed: {exc}"
        return f"Saved {len(self._parse_lab_entries)} entries to {path}"

    @Slot(str)
    def _deliver_status(self, text: str) -> None:
        self._set_status(text)

    @Slot(bool)
    def _deliver_connected(self, value: bool) -> None:
        self._set_connected(value)
        if not value and not self._notification_standby and self._status.startswith("Connected"):
            self._set_status("Disconnected")

    @Slot()
    def _clear_run_action_pending(self) -> None:
        self._set_run_action_pending("")

    @Slot()
    def _deliver_macro_notify(self) -> None:
        self._notify_macro()

    def _on_entry(self, payload: dict[str, Any]) -> None:
        QMetaObject.invokeMethod(
            self,
            "_deliver_entry_json",
            Qt.ConnectionType.QueuedConnection,
            Q_ARG(str, json.dumps(payload)),
        )

    def _on_status(self, text: str) -> None:
        QMetaObject.invokeMethod(
            self,
            "_deliver_status",
            Qt.ConnectionType.QueuedConnection,
            Q_ARG(str, text),
        )

    def _on_connected(self, value: bool) -> None:
        QMetaObject.invokeMethod(
            self,
            "_deliver_connected",
            Qt.ConnectionType.QueuedConnection,
            Q_ARG(bool, value),
        )

    def _on_macro_state(self) -> None:
        QMetaObject.invokeMethod(
            self,
            "_deliver_macro_notify",
            Qt.ConnectionType.QueuedConnection,
        )

    def _on_parsed(self, snapshot: MudaeMessageSnapshot, parsed: ParseResult) -> None:
        if self._actions:
            self._actions.feed(snapshot, parsed)
        from mudae.chaos_capture import note_parsed as note_chaos_parsed

        note_chaos_parsed(snapshot, parsed)
        if parsed.kind == MessageKind.TU:
            minutes = parsed.fields.get("daily_reset_minutes")
            if minutes is not None:
                self._sync_daily_from_tu(int(minutes))
        if parsed.kind == MessageKind.COMMAND:
            typed = str(parsed.fields.get("parser_command") or parsed.fields.get("command") or "")
            # "$lk @someone" shows that player's sheet, so it is nobody of ours.
            others = typed in ("k", "kt", "lk") and "<@" in (snapshot.content or "")
            self._sheet_askers.observe(typed, -1 if others else snapshot.author_id)
        profile_kind = profile_kind_from_parse(parsed)
        sheet_account = self._sheet_account_id(profile_kind) if profile_kind else None
        if profile_kind and sheet_account is None:
            self._append_activity_log(
                f"${profile_kind} reply from another player's command — not stored"
            )
        if profile_kind and sheet_account is not None:
            payload = json.dumps(
                {
                    "discord_channel_id": snapshot.channel_id,
                    "kind": profile_kind,
                    "fields": profile_fields_from_parse(parsed, profile_kind),
                    "summary": parsed.summary,
                    "guild_id": snapshot.guild_id,
                    "guild_name": snapshot.guild_name,
                    "channel_name": snapshot.channel_name,
                    # Stamped here rather than read back on the GUI thread: a
                    # scope fetch may have the monitor parked on another
                    # account, and by the time the queued call runs it could
                    # already be home again. Who the sheet belongs to is only
                    # unambiguous at the moment it arrives.
                    "account_id": sheet_account,
                }
            )
            QMetaObject.invokeMethod(
                self,
                "_deliver_profile_update",
                Qt.ConnectionType.QueuedConnection,
                Q_ARG(str, payload),
            )
        if self._engine and parsed.fields.get("settimer") is not None:
            self._engine.apply_settings_fields(parsed.fields)
        if parsed.fields.get("new_soulmate"):
            QMetaObject.invokeMethod(
                self,
                "_deliver_soulmates_notify",
                Qt.ConnectionType.QueuedConnection,
            )
        if self._try_record_kakera_earning(snapshot, parsed):
            QMetaObject.invokeMethod(
                self,
                "_deliver_kakera_notify",
                Qt.ConnectionType.QueuedConnection,
            )
            if parsed.fields.get("spheres"):
                QMetaObject.invokeMethod(
                    self,
                    "_deliver_spheres_notify",
                    Qt.ConnectionType.QueuedConnection,
                )
        elif self._try_record_sphere_earning(snapshot, parsed):
            QMetaObject.invokeMethod(
                self,
                "_deliver_spheres_notify",
                Qt.ConnectionType.QueuedConnection,
            )
        if self._try_record_key_events(snapshot, parsed):
            QMetaObject.invokeMethod(
                self,
                "_deliver_keys_notify",
                Qt.ConnectionType.QueuedConnection,
            )
        self._write_live_feed(snapshot, parsed)

    @Slot()
    def _deliver_soulmates_notify(self) -> None:
        self.soulmatesChanged.emit()

    @Slot()
    def _deliver_kakera_notify(self) -> None:
        self.kakeraChanged.emit()
        self._notify_run_summary()

    @Slot()
    def _deliver_spheres_notify(self) -> None:
        self.spheresChanged.emit()
        self._notify_run_summary()

    @Slot()
    def _deliver_minigames_notify(self) -> None:
        self.minigamesChanged.emit()

    @Slot()
    def _deliver_keys_notify(self) -> None:
        self.keysChanged.emit()
        self._notify_run_summary()

    def _on_keys_recorded(self) -> None:
        QMetaObject.invokeMethod(
            self,
            "_deliver_keys_notify",
            Qt.ConnectionType.QueuedConnection,
        )

    def _kakera_bonuses_now(self, discord_channel_id: int) -> dict[str, float]:
        """The run account's stored bonuses, to log beside a kakera click."""
        from macro.kakera_value import KakeraBonuses

        found = self._profiles.find_channel_by_discord_id(discord_channel_id)
        if not found or not self._run_account_id:
            return {}
        channel = found[1]
        bonus, shop = (
            self._profiles.account_sheet(channel, kind, account_id=self._run_account_id).fields
            for kind in ("bonus", "shop")
        )
        return KakeraBonuses.from_sheets(bonus, shop, channel.settings).logged() if bonus else {}

    def _try_record_kakera_earning(
        self,
        snapshot: MudaeMessageSnapshot,
        parsed: ParseResult,
    ) -> bool:
        from mudae.kakera_log import (
            claim_kakera_amount,
            earn_method_from_parse,
            record_kakera_earning,
            record_roll_bku_earning,
            should_record_earning,
            should_record_roll_bku,
        )

        if parsed.fields.get("bku") is not None:
            if self._alt_is_rolling() or not should_record_roll_bku(
                parsed.fields,
                self._macro_state.own_usernames,
                self._macro_state.phase,
            ):
                return False
            record_roll_bku_earning(snapshot, parsed.fields)
            return True

        if not should_record_earning(
            parsed.kind,
            parsed.fields,
            self._macro_state.own_usernames,
        ):
            return False
        method = earn_method_from_parse(parsed.kind, parsed.fields)
        if not method:
            return False
        # A claim prints its payout as ``kakera``; everything else uses
        # ``amount``. Both land as one kakera event, which is what keeps the
        # Run page's session haul a single figure rather than a second line.
        amount = claim_kakera_amount(parsed.fields) if method == "claim" else None
        if parsed.fields.get("kakera_type") == "kakeraC":
            from mudae.chaos_capture import take_doubled_claim

            if take_doubled_claim():
                parsed.fields["chaos_doubled"] = True
        if method == "kakera_click":
            from mudae.click_situation import take_click

            situation = take_click(str(parsed.fields.get("kakera_type") or ""))
            if situation:
                parsed.fields["situation"] = situation
                parsed.fields["bonuses"] = self._kakera_bonuses_now(snapshot.channel_id)
        record_kakera_earning(
            snapshot, parsed.fields, earn_method=method, amount=amount
        )
        spheres = parsed.fields.get("spheres")
        if spheres is not None:
            try:
                bonus = int(spheres)
            except (TypeError, ValueError):
                bonus = 0
            if bonus > 0:
                from mudae.sphere_log import record_sphere_earning

                record_sphere_earning(
                    snapshot,
                    parsed.fields,
                    source="claim" if method == "claim" else "kakera_bonus",
                    amount=bonus,
                )
        return True

    def _try_record_sphere_earning(
        self,
        snapshot: MudaeMessageSnapshot,
        parsed: ParseResult,
    ) -> bool:
        from mudae.sphere_log import record_sphere_earning, should_record_sphere_click

        if parsed.kind != MessageKind.SPHERE_CLICK:
            return False
        if not should_record_sphere_click(
            parsed.kind,
            parsed.fields,
            self._macro_state.own_usernames,
        ):
            return False
        record_sphere_earning(snapshot, parsed.fields, source="sphere_click")
        from macro.perk9_daily import apply_perk9_click_from_parse

        if apply_perk9_click_from_parse(self._macro_state, parsed.fields):
            self._persist_perk9_progress()
        return True

    def _alt_is_rolling(self) -> bool:
        """An alt's own rolls are landing: no roll now is the main's."""
        return self._alt_rolls is not None and self._alt_rolls.rolling

    def _try_record_key_events(
        self,
        snapshot: MudaeMessageSnapshot,
        parsed: ParseResult,
    ) -> bool:
        from mudae.key_log import record_roll_key_events, should_record_roll_keys

        if self._alt_is_rolling() or not should_record_roll_keys(
            parsed.kind,
            parsed.fields,
            self._macro_state.own_usernames,
            self._macro_state.phase,
            macro_running=bool(self._engine and self._engine.is_running),
        ):
            return False
        return bool(record_roll_key_events(snapshot, parsed.fields))

    def _record_minigame_spheres(self, game: str, amount: int, *, clicks: int = 0) -> None:
        if amount <= 0 or not self._monitor:
            return
        from mudae.sphere_log import record_minigame_earning

        record_minigame_earning(
            game=game,
            amount=amount,
            clicks=clicks or None,
            channel_id=self._monitor.channel_id,
            channel_name=self._run_channel_name,
            guild_id=self._run_guild_id,
            guild_name=self._run_guild_name,
        )
        QMetaObject.invokeMethod(
            self,
            "_deliver_spheres_notify",
            Qt.ConnectionType.QueuedConnection,
        )

    def _record_perk10_spheres(self, amount: int) -> None:
        if amount <= 0 or not self._monitor:
            return
        from mudae.sphere_log import record_perk10_earning

        record_perk10_earning(
            amount=amount,
            channel_id=self._monitor.channel_id,
            channel_name=self._run_channel_name,
            guild_id=self._run_guild_id,
            guild_name=self._run_guild_name,
        )
        QMetaObject.invokeMethod(
            self,
            "_deliver_spheres_notify",
            Qt.ConnectionType.QueuedConnection,
        )

    def _apply_minigame_play_status(self, result: dict[str, Any] | None) -> None:
        if not result or result.get("reason") != "exhausted":
            return
        from mudae.parsers.minigame_exhausted import format_exhausted_activity

        self._persist_minigame_exhausted(result)
        self._set_status(format_exhausted_activity(result))

    def _persist_minigame_exhausted(self, result: dict[str, Any] | None) -> None:
        if not result:
            return
        game = str(result.get("game") or "").lstrip("$").lower()
        if game not in {"oh", "oc", "oq", "ot"}:
            return
        from macro.minigame_daily import (
            load_minigame_record,
            mark_game_exhausted,
            save_minigame_record,
        )

        daily_get, daily_save = self._daily_resets_callbacks_for(
            self._run_account_id, self._run_channel_profile_id
        )
        refill = result.get("refill_minutes")
        try:
            refill_minutes = int(refill) if refill is not None else None
        except (TypeError, ValueError):
            refill_minutes = None
        daily = dict(daily_get())
        daily_save(
            save_minigame_record(
                daily,
                mark_game_exhausted(
                    load_minigame_record(daily),
                    game,
                    refill_minutes=refill_minutes,
                ),
            )
        )

    def _persist_perk9_progress(self) -> None:
        from macro.perk9_daily import (
            load_perk9_record,
            persist_click_progress,
            save_perk9_record,
        )

        daily_get, daily_save = self._daily_resets_callbacks_for(
            self._run_account_id, self._run_channel_profile_id
        )
        daily = dict(daily_get())
        daily_save(
            save_perk9_record(
                daily,
                persist_click_progress(
                    load_perk9_record(daily),
                    clicked_today=int(self._macro_state.perk9_clicks_today),
                    click_max=int(self._macro_state.perk9_click_max),
                ),
            )
        )

    async def _auto_kakera_loot_from_engine(
        self, time_left: Callable[[], float | None]
    ) -> dict[str, Any] | None:
        """The hourly loop's automatic ``$kl`` run (preset › Expert › Kakera loots).

        Same runner as the Run page's button, with a deadline from the engine
        so it stops before the next rolls reset. While it runs it is the
        ``_kl_runner``, so the Run page's stop works on it and nothing else
        starts a minigame on top of it. ``None`` means it never started.
        """
        if not self._actions or not self._monitor or self._minigames_busy():
            return None
        runner = KakeraLootRunner(
            self._actions,
            self._monitor,
            rules=self._macro_config.kakera_loot,
            log=self._append_activity_log,
            time_left=time_left,
        )
        self._kl_runner = runner
        try:
            return await runner.run(prefix=self._macro_config.prefix)
        except Exception as exc:  # noqa: BLE001 - a $kl error must not end the roll loop
            self._append_activity_log(f"Auto $kl error: {exc}")
            return None
        finally:
            self._kl_runner = None

    async def _play_daily_minigames_from_engine(self) -> dict[str, Any] | None:
        """Play-all for the engine, returning the result so it can gate the day.

        ``None`` means no decision was reached — the engine keeps the day open
        and retries on its next cycle instead of writing the day off.
        """
        if not self._actions or not self._monitor:
            return None
        if self._minigames_busy():
            return None
        daily_get, daily_save = self._daily_resets_callbacks_for(
            self._run_account_id, self._run_channel_profile_id
        )
        self._minigames_running = True
        try:
            runner = PlayAllMinigames(
                self._actions,
                self._monitor,
                log=self._append_activity_log,
                on_game_reward=lambda game, amount, clicks: self._record_minigame_spheres(
                    game, amount, clicks=clicks
                ),
                on_game_result=lambda _game, result: self._record_minigame_session(
                    result, log=self._append_activity_log
                ),
                daily_get=daily_get,
                daily_save=daily_save,
                state=self._macro_state,
            )
            result = await runner.play(prefix=self._macro_config.prefix)
            self._minigame_availability = dict(result.get("availability") or {})
            for game_result in (result.get("played") or {}).values():
                if game_result.get("reason") == "exhausted":
                    self._apply_minigame_play_status(game_result)
                    break
            return result
        except Exception as exc:  # noqa: BLE001 - surface to the activity log
            self._append_activity_log(f"play-all error: {exc}")
            return None
        finally:
            self._minigames_running = False

    def _record_minigame_session(
        self,
        result: dict[str, Any] | None,
        *,
        recorder: Any | None = None,
        log: Callable[[str], None] | None = None,
    ) -> None:
        if not result or not self._monitor:
            if log:
                log("minigame stats skipped (no result or not connected)")
            return
        # "no fleet" is $ot failing to read the colour count off the grid —
        # nothing was clicked, so there is no board to record.
        if result.get("reason") in {"exhausted", "no grid", "no fleet"}:
            return
        session = result.get("session")
        if not isinstance(session, dict):
            if log:
                log("minigame stats skipped (no board on this result)")
            return
        from mudae.minigame_log import log_path, record_minigame_session

        try:
            entry = record_minigame_session(
                session,
                channel_id=self._monitor.channel_id,
                channel_name=self._run_channel_name,
                guild_id=self._run_guild_id,
                guild_name=self._run_guild_name,
            )
        except Exception as exc:  # noqa: BLE001 - stats must not kill the game
            if log:
                log(f"minigame stats failed: {exc}")
            return
        if entry is None:
            if log:
                log("minigame stats skipped (empty board)")
            return
        if recorder is not None:
            recorder.attach_minigame(session)
        if log:
            log(f"Minigame stats saved: {log_path()}")
        perk10 = int(session.get("spheres_bonus") or result.get("spheres_bonus") or 0)
        if perk10 > 0:
            self._record_perk10_spheres(perk10)
        QMetaObject.invokeMethod(
            self,
            "_deliver_minigames_notify",
            Qt.ConnectionType.QueuedConnection,
        )

    @Slot(str)
    def _deliver_profile_update(self, payload_json: str) -> None:
        data = json.loads(payload_json)
        self._profiles.apply_parsed(
            int(data["discord_channel_id"]),
            kind=str(data["kind"]),
            fields=dict(data.get("fields") or {}),
            summary=str(data.get("summary") or ""),
            guild_id=data.get("guild_id"),
            guild_name=data.get("guild_name"),
            channel_name=data.get("channel_name"),
            account_id=str(data.get("account_id") or "") or self._run_account_id,
        )
        if str(data.get("kind") or "") in {"k", "kt", "lk"}:
            self._note_invest_reading(
                int(data["discord_channel_id"]), str(data.get("account_id") or "") or self._run_account_id
            )
        self._notify_config()
        self._persist()
        if str(data.get("kind") or "") in {"bonus", "shop", "ov"}:
            if self._alt_pool is not None and str(data.get("account_id") or "") in self._alt_pool.sessions:
                self._refresh_alt_sheets(str(data["account_id"]))
            elif str(data.get("account_id") or "") == self._run_account_id:
                if str(data.get("kind")) == "ov" and self._alt_pool is not None:
                    # The main's $ov is what each alt's is compared with.
                    for acc in list(self._alt_pool.sessions):
                        self._refresh_alt_sheets(acc)
            if str(data.get("kind")) != "ov":
                self._apply_sheet_caps_if_discord_channel(int(data["discord_channel_id"]))

    async def _notification_disconnect(self) -> bool:
        """Drop the Discord gateway between hourly sessions (notification mode)."""
        if not self._monitor or not self._connected:
            return True
        await self._monitor.stop_background()
        if self._alt_pool is not None:
            # Notification mode is the main's setting; the alts follow it.
            await self._alt_pool.release_for_notifications()
        from mudae.kakera_log import flush_disk_log
        from mudae.key_log import flush_disk_log as flush_key_log
        from mudae.sphere_log import flush_disk_log as flush_sphere_log
        from mudae.minigame_log import flush_disk_log as flush_minigame_log
        from mudae.chaos_capture import (
            close_open_window,
            flush_disk_log as flush_chaos_log,
        )

        close_open_window("disconnect")
        flush_disk_log()
        flush_key_log()
        flush_sphere_log()
        flush_minigame_log()
        flush_chaos_log()
        self._on_connected(False)
        self._on_notification_standby(True)
        return True

    async def _notification_reconnect(self) -> bool:
        """Restore the Discord gateway before the next hourly roll session."""
        if not self._monitor:
            return False
        if self._engine and self._engine.is_running and self._engine.stop_requested:
            return False
        if self._monitor.is_connected:
            self._on_notification_standby(False)
            return True
        ready = await self._monitor.start_background()
        if ready:
            self._macro_state.own_usernames = self._monitor.get_own_usernames()
            own_id = self._monitor.get_own_user_id()
            self._macro_state.own_user_ids = [own_id] if own_id is not None else []
            self._on_connected(True)
            self._on_notification_standby(False)
            self._on_macro_state()
            if self._alt_pool is not None:
                # Returns at once: the main never waits for an alt to connect.
                self._alt_pool.restore_for_notifications()
            elif self._alts_on and self._alt_specs(self._alt_main_id()):
                # The first alt was switched on while the main was away.
                channel = self._home_discord_channel_id()
                if channel is not None:
                    asyncio.run_coroutine_threadsafe(
                        self._start_alts(self._alt_main_id(), channel), asyncio.get_running_loop()
                    )
        else:
            self._on_status("Reconnect timed out (notification mode)")
            self._on_connected(False)
        return ready

    def _reader_thread(self) -> None:
        """The connection thread. An error before its loop runs must not leave
        the page on "Connecting…" for good."""
        try:
            self._reader_thread_main()
        except Exception as exc:
            logging.exception("Could not start the connection")
            self._loop = None
            self._report_connect_failure(f"{type(exc).__name__}: {exc}")
            self._on_connected(False)
            QMetaObject.invokeMethod(self, "_emit_session_active", Qt.ConnectionType.QueuedConnection)

    def _report_connect_failure(self, reason: str) -> None:
        text = f"Could not connect: {reason or 'Discord did not answer within 30 seconds'}"[:300]
        self._on_status(text)
        self._append_activity_log(f"{text} — press Connect to try again", severity="error")

    def _reader_thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._stop_event = asyncio.Event()

        resolved = resolve_run_target(
            self._accounts, self._profiles, self._presets, self._targets
        )
        if not resolved:
            raise ValueError("Select account, server, channel, and preset on Run")
        channel_id = self._parse_int(resolved.discord_channel_id, "channel ID")
        daily_get, daily_save = self._daily_resets_callbacks_for(
            resolved.account_id,
            resolved.channel_profile_id,
        )
        channel_settings: dict[str, Any] | None = None
        bundle = self._channel_settings_bundle(resolved.channel_profile_id)
        if bundle:
            _channel, channel_settings = bundle

        self._bind_run_target_metadata(resolved)

        self._monitor = ChannelMonitor(
            token=resolved.token,
            channel_id=channel_id,
            on_entry=self._on_entry,
            on_status=self._on_status,
            on_parsed=self._on_parsed,
            allow_mudae_dms=self._allow_mudae_dms,
        )
        self._monitor.on_login_refused = self._on_run_login_refused
        self._actions = DiscordActions(self._monitor)
        self._actions.set_identity(
            lambda: list(self._macro_state.own_usernames),
            lambda: list(self._macro_state.own_user_ids),
        )
        from macro.account_dailies import seconds_until_due
        from macro.roll_scheduler import earliest_wake_seconds

        self._engine = RollCycleEngine(
            self._actions,
            self._macro_config,
            self._macro_state,
            self._monitor,
            on_state=self._on_macro_state,
            on_keys=self._on_keys_recorded,
            on_persist=self._request_persist,
            daily_resets_get=daily_get,
            daily_resets_save=daily_save,
            notification_disconnect=self._notification_disconnect,
            notification_reconnect=self._notification_reconnect,
            account_id=resolved.account_id,
            on_priority_pause=lambda: self._run_account_dailies(from_engine=True),
            priority_wake_hint=earliest_wake_seconds(
                lambda: seconds_until_due(self._daily_accounts()),
                self._us_schedule_wake_seconds,
            ),
            play_daily_minigames=self._play_daily_minigames_from_engine,
            notification_connection_held=self._minigames_busy,
            minigames_busy=self._minigames_busy,
            wishlist_get=self._wishlist_snapshot,
            run_kakera_loot=self._auto_kakera_loot_from_engine,
        )
        self._engine.smart_kakera = self._smart_kakera
        if channel_settings is not None:
            self._engine.update_run_target(
                account_id=resolved.account_id,
                daily_resets_get=daily_get,
                daily_resets_save=daily_save,
                channel_settings=channel_settings,
            )

        failed: list[str] = []  # why the first connect did not come up

        async def runner() -> None:
            from macro.account_daily_runtime import AccountDailyRuntime

            self._account_daily_lock = asyncio.Lock()
            self._account_daily_runtime = AccountDailyRuntime(
                switch_to=self._switch_monitor_for_dailies,
                send_command=self._send_daily_command,
                wait_for_tick=self._wait_daily_tick,
                wait_for=self._actions.wait_for,
                sleep=asyncio.sleep,
                log=self._append_activity_log,
                persist_account=self._persist_account_daily_fields,
                drain=self._actions.drain_queue,
                refused=self._refused_tokens.__contains__,
            )
            daily_task = asyncio.create_task(
                self._account_daily_loop(),
                name="account-dailies",
            )
            us_task = asyncio.create_task(
                self._us_schedule_loop(),
                name="us-schedule",
            )
            try:
                ready = await self._monitor.start_background(fail_fast=True)
                if ready:
                    self._macro_state.own_usernames = self._monitor.get_own_usernames()
                    own_id = self._monitor.get_own_user_id()
                    self._macro_state.own_user_ids = [own_id] if own_id is not None else []
                    self._on_connected(True)
                    self._on_macro_state()
                    self._log_preflight()
                    if self._alts_on:
                        await self._start_alts(resolved.account_id, channel_id)
                else:
                    # End here, so the next press of Connect starts over: a
                    # thread left waiting only ever answered "already connecting".
                    if not (self._monitor.login_refused or self._stop_event.is_set()):
                        failed.append(self._monitor.last_transport_error)
                    self._stop_event.set()
                await self._stop_event.wait()
                await self._stop_alts()
                if self._engine:
                    self._engine.save_runtime_state()
                if self._engine and self._engine.is_running:
                    self._engine.stop()
                await self._monitor.stop_background()
                self._on_connected(False)
            finally:
                for task in (daily_task, us_task):
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
                self._account_daily_runtime = None
                self._account_daily_lock = None

        try:
            loop.run_until_complete(runner())
        except Exception as exc:
            self._on_status(f"Error: {exc}")
            self._on_connected(False)
        finally:
            from mudae.kakera_log import clear_recording_account, flush_disk_log
            from mudae.key_log import (
                clear_recording_account as clear_key_account,
                flush_disk_log as flush_key_log,
            )
            from mudae.soulmate_log import clear_recording_account as clear_soulmate_account
            from mudae.sphere_log import (
                clear_recording_account as clear_sphere_account,
                flush_disk_log as flush_sphere_log,
            )
            from mudae.minigame_log import (
                clear_recording_account as clear_minigame_account,
                flush_disk_log as flush_minigame_log,
            )
            from mudae.chaos_capture import (
                clear_recording_account as clear_chaos_account,
                close_open_window,
                flush_disk_log as flush_chaos_log,
            )

            close_open_window("disconnect")
            clear_recording_account()
            clear_soulmate_account()
            clear_key_account()
            clear_sphere_account()
            clear_minigame_account()
            clear_chaos_account()
            flush_disk_log()
            flush_key_log()
            flush_sphere_log()
            flush_minigame_log()
            flush_chaos_log()
            self._kakera_history.flush()
            self._run_guild_id = None
            self._run_guild_name = None
            self._run_channel_name = None
            self._run_account_name = ""
            self._run_preset_id = ""
            self._run_account_id = ""
            self._run_channel_profile_id = ""
            self._run_token = ""
            loop.close()
            self._loop = None
            self._on_notification_standby(False)
            if self._refused_run:
                self._on_status(f"Discord refused {self._refused_run['name']}'s token")
            elif failed:
                self._report_connect_failure(failed[0])
            QMetaObject.invokeMethod(
                self,
                "_emit_session_active",
                Qt.ConnectionType.QueuedConnection,
            )

    @Slot()
    def connect(self) -> None:
        if self._thread and self._thread.is_alive():
            self._set_status("Already connected or connecting")
            return
        resolved = resolve_run_target(
            self._accounts, self._profiles, self._presets, self._targets
        )
        if not resolved:
            self._set_status("Select account, server, channel, and preset on Run")
            return
        if not resolved.token:
            self._set_status("Active account needs a token (Accounts tab)")
            return

        self._ensure_target_for_active()
        self._macro_config = resolved.macro_config
        self._run_preset_id = resolved.preset_id
        self._persist()
        self._macro_state = AccountState(perk_pool=self._perk_pool)
        self._session_started_at = datetime.now(timezone.utc)
        self._restore_known_run_state(
            resolved.account_id,
            resolved.channel_profile_id,
        )
        self._refused_tokens.clear()  # connecting by hand asks Discord again
        self._refused_run = {}
        self.refusedTokenChanged.emit()
        self._set_connecting(True)
        self._set_status("Connecting…")
        self._thread = threading.Thread(
            target=self._reader_thread,
            name="channel-monitor",
            daemon=True,
        )
        self._thread.start()
        self._emit_session_active()

    @Slot()
    def disconnect(self) -> None:
        if self._loop and self._stop_event:
            self._set_disconnecting(True)
            self._set_status("Disconnecting…")
            self._set_notification_standby(False)

            def _shutdown() -> None:
                if self._engine and self._engine.is_running:
                    self._engine.stop()
                self._stop_event.set()

            self._loop.call_soon_threadsafe(_shutdown)
        else:
            self._set_status("Not connected")

    @Slot()
    def runTu(self) -> None:
        if not self._loop or not self._engine:
            self._set_status("Connect first")
            return
        self._persist()
        self._engine.update_config(self._macro_config)
        self._set_run_action_pending("tu")

        async def _run() -> None:
            await self._engine.run_tu()

        asyncio.run_coroutine_threadsafe(_run(), self._loop)

    @Slot()
    def runUsCheck(self) -> None:
        if not self._loop or not self._engine:
            self._set_status("Connect first")
            return
        if self._engine.is_running:
            self._set_status("Stop the macro first")
            return
        self._persist()
        self._engine.update_config(self._macro_config)
        self._set_run_action_pending("us_check")

        async def _run() -> None:
            try:
                await self._engine.run_us_check()
            finally:
                QMetaObject.invokeMethod(
                    self,
                    "_clear_run_action_pending",
                    Qt.ConnectionType.QueuedConnection,
                )

        asyncio.run_coroutine_threadsafe(_run(), self._loop)

    # ---- a token Discord refuses -------------------------------------------
    #
    # Nothing but a new token helps, so nothing is retried: the run ends and
    # every Run page says why (components/TokenNotice.qml).

    def _daily_accounts(self) -> list[Any]:
        """Accounts $p/$daily may switch to: not one whose token was refused."""
        return [
            a for a in self._accounts.accounts
            if str(getattr(a, "token", "") or "").strip() not in self._refused_tokens
        ]

    def _note_refused_token(self, token: str) -> None:
        """Remember it, and let Accounts show it (any thread)."""
        self._refused_tokens.add(token)
        QMetaObject.invokeMethod(
            self, "_emit_refused_token", Qt.ConnectionType.QueuedConnection
        )

    def _on_run_login_refused(self, token: str) -> None:
        """The run's own connection was turned away (reader loop)."""
        self._note_refused_token(token)
        if token == self._switching_token:
            return  # the switch itself reports it
        if token == str(self._run_token or "").strip():
            self._end_run_for_refused_token(self._run_account_id, token)
            return
        name = next(
            (a.name for a in self._accounts.accounts if str(a.token or "").strip() == token), "?"
        )
        self._append_activity_log(
            f"Discord refused {name}'s token — its $p/$daily are skipped. "
            "Paste a new one on Accounts",
            severity="error",
        )

    def _end_run_for_refused_token(self, account_id: str, token: str) -> None:
        name = self._account_name(account_id)
        self._refused_run = {"account_id": str(account_id), "name": name, "token": token}
        self._append_activity_log(
            f"Discord refused {name}'s token — stopped, nothing is retried. "
            "Paste a new one on Accounts, then connect again",
            severity="error",
        )
        if self._engine and self._engine.is_running:
            self._engine.stop()
        if self._stop_event is not None:
            self._stop_event.set()
        QMetaObject.invokeMethod(
            self, "_emit_refused_token", Qt.ConnectionType.QueuedConnection
        )

    @Slot()
    def _emit_refused_token(self) -> None:
        self.refusedTokenChanged.emit()

    @Slot(result=str)
    def refusedTokenName(self) -> str:
        """The run account whose token Discord refused, until it has a new one."""
        refused = self._refused_run
        if not refused:
            return ""
        account = self._accounts.find_account(refused["account_id"])
        if account is None or str(account.token or "").strip() != refused["token"]:
            return ""
        return str(refused["name"])

    @Slot(str, result=bool)
    def tokenRefused(self, account_id: str) -> bool:
        """Whether Discord refused the token this account has now."""
        account = self._accounts.find_account(account_id)
        token = str(getattr(account, "token", "") or "").strip()
        return bool(token) and token in self._refused_tokens

    # ---- multi-account: alts ----------------------------------------------
    #
    # The main is the Run target's account; every other account whose type is
    # "Alt" is an alt. Alts connect only while a run is up and "Alts: on" is
    # set, in the main's run channel. While they are up, the main's commands
    # go through the same turn coordinator lane as theirs (macro/turns.py).

    def _alt_main_id(self) -> str:
        return self._run_account_id or self._accounts.active_account_id

    def _alt_specs(self, main_id: str) -> list[Any]:
        """What each enabled alt runs with right now, in turn order."""
        from macro.account_pool import AltSpec
        from macro.preset_scope import alt_config

        self._alts.sync(self._accounts.accounts)
        specs: list[Any] = []
        for acc_id in self._alts.enabled_alt_ids(self._accounts.accounts):
            account = None if acc_id == main_id else self._accounts.find_account(acc_id)
            if account is None:
                continue
            rules = self._alts.get(acc_id)
            own_id = rules.claims.own_preset_id
            own = self._presets.find_preset(own_id) if own_id else None
            specs.append(
                AltSpec(
                    account_id=acc_id,
                    name=account.name,
                    token=account.token.strip(),
                    rules=rules,
                    config=alt_config(self._macro_config, own),
                )
            )
        return specs

    def _sync_alts(self) -> None:
        """Bring running alts in line with the settings, at once.

        Rules and preset edits land in the connected alts here. An alt added,
        switched on or off, moved or given a new token goes through the pool in
        the background (``AccountPool.sync``).
        """
        loop, pool = self._loop, self._alt_pool
        if not self._alts_on or loop is None:
            return
        if pool is None:
            # None was enabled when the run connected.
            channel = self._home_discord_channel_id() if self._connected else None
            if channel is not None and self._alt_specs(self._alt_main_id()):
                asyncio.run_coroutine_threadsafe(
                    self._start_alts(self._alt_main_id(), channel), loop
                )
            return
        specs = self._alt_specs(self._alt_main_id())
        for spec in specs:
            session = pool.sessions.get(spec.account_id)
            if session is not None:
                session.spec.rules, session.spec.config = spec.rules, spec.config
        running = [(acc, s.spec.token) for acc, s in list(pool.sessions.items())]
        if running != [(spec.account_id, spec.token) for spec in specs]:
            asyncio.run_coroutine_threadsafe(self._sync_alt_pool(pool), loop)

    async def _sync_alt_pool(self, pool: Any) -> None:
        channel = self._home_discord_channel_id()
        if channel is None or self._alt_pool is not pool:
            return
        specs = self._alt_specs(self._alt_main_id())
        added = await pool.sync(specs, channel)
        if self._alt_pool is not pool:
            return
        for acc in added:
            self._refresh_alt_sheets(acc)
            if self._alt_claims is not None and acc in pool.sessions:
                pool.sessions[acc].claimed_for_main = list(self._alt_claims.pending.get(acc, []))
        if not pool.sessions:
            await self._stop_alts()

    async def _start_alts(self, main_id: str, channel_id: int) -> None:
        from macro.account_pool import FARM_WAIT_SEC, JUST_READ_SEC, AccountPool
        from macro.turns import ChannelCoordinator

        if self._alt_pool is not None:
            return
        specs = self._alt_specs(main_id)
        if not specs:
            self._append_activity_log("Alts: none enabled — the main runs alone")
            return
        coordinator = ChannelCoordinator(main_id)
        self._coordinator = coordinator
        if self._actions:
            self._actions.set_lane(
                coordinator, main_id, lambda: list(self._macro_state.own_usernames)
            )

        def make_monitor(token: str, channel: int, on_parsed: Any) -> ChannelMonitor:
            monitor = ChannelMonitor(token=token, channel_id=channel, on_parsed=on_parsed)
            # The pool says so; this keeps its $p/$daily from trying it too.
            monitor.on_login_refused = self._note_refused_token
            return monitor

        pool = AccountPool(
            coordinator,
            make_monitor=make_monitor,
            make_actions=DiscordActions,
            log=self._append_activity_log,
            on_change=self._on_alts_live,
        )
        self._alt_pool = pool
        pool.ledger = self._alt_ledger
        main_user_id = self._monitor.get_own_user_id() if self._monitor else None
        pool.set_main(self._actions, main_user_id, lambda: list(self._macro_state.own_usernames))
        self._append_activity_log(f"Alts: connecting {len(specs)}…")
        await pool.start(specs, int(channel_id))
        if self._alt_pool is not pool:
            return  # switched off (or moved channel) while they were connecting
        for acc in list(pool.sessions):
            self._refresh_alt_sheets(acc)
        from macro.alt_kakera import AltKakera

        # Alts take the kakera the main leaves for lack of power.
        self._alt_kakera = AltKakera(pool, log=self._append_activity_log)
        if self._engine is not None:
            self._engine.kakera_power_short = self._alt_kakera.main_power_short
            # Like the main, the alts $tu when a session starts rolling, not
            # when they connect.
            from macro.alt_claims import AltClaims
            from macro.alt_daily import AltDaily
            from macro.alt_passing import AltPassing
            from macro.alt_rolls import AltRolls

            alt_claims = AltClaims(
                pool,
                log=self._append_activity_log,
                farm_active=lambda: self._engine is not None and self._engine.force_divorce_active,
            )
            self._alt_claims = alt_claims
            alt_rolls = AltRolls(
                pool,
                alt_claims,
                log=self._append_activity_log,
                farm_active=lambda: self._engine is not None and self._engine.force_divorce_active,
                should_stop=lambda: self._engine is None
                or self._engine.stop_requested
                or getattr(self._engine, "alts_out_of_time", False),
            )
            self._alt_rolls = alt_rolls
            alt_passing = AltPassing(pool, log=self._append_activity_log)
            alt_daily = AltDaily(
                pool,
                play_minigames=self._play_alt_minigames,
                passing=alt_passing,
                log=self._append_activity_log,
            )

            async def alt_session_start() -> None:
                # Like the main, the alts $tu when a session starts rolling,
                # not when they connect; then each alt's once-a-day steps
                # (minigames, the daily pass), before the main's first roll.
                # Any still in standby (the main came back by another route)
                # start connecting now and catch up by themselves.
                pool.restore_for_notifications()
                # The farm may have asked them a moment ago.
                await pool.refresh_all(unless_read_within=JUST_READ_SEC)
                await alt_daily.run_due()
                self._on_alts_live()

            self._engine.before_roll_batch = alt_session_start

            async def alt_batch_end(ranked: list[Any]) -> None:
                # Main not rolling: claims left this batch, then the alts' own
                # rolls, then the gives, then kakera / spheres per each alt's Transfers setting.
                await alt_claims.wait_idle()
                await alt_claims.batch_end(ranked)
                # A batch cut short by a claim goes on rolling: the alts wait
                # until the main's rolls are spent.
                if int(self._macro_state.rolls_left or 0) <= 0:
                    try:
                        await alt_rolls.batch_end()
                    except Exception as exc:  # noqa: BLE001 - the gives still go out
                        self._append_activity_log(f"Alts: own rolls failed ({exc})")
                    if self._actions:
                        # The main's connection saw those rolls too; its next
                        # roll must not take one as its answer.
                        self._actions.drain_queue()
                await alt_claims.give_pending()
                if int(self._macro_state.rolls_left or 0) <= 0:
                    # Not connected yet when the session started: their
                    # once-a-day steps, now that nobody is rolling.
                    late = pool.take_late()
                    if late:
                        await alt_daily.run_due(late)
                        if self._actions:
                            self._actions.drain_queue()
                await alt_passing.batch_end()
                pool.session_over()
                self._on_alts_live()

            self._engine.alt_spare_claim = alt_claims.offer
            self._engine.alt_batch_end = alt_batch_end

            async def alt_fd_return(account_id: str, character: str) -> bool:
                result = await pool.give_to_main(account_id, character=character, why="force divorce")
                return bool(result.ok)

            # Force-divorce alt cycles: one per alt with a claim, after the main's.
            self._engine.alt_fd_ready = alt_claims.farm_ready

            async def alt_fd_settle() -> None:
                await pool.first_tries(FARM_WAIT_SEC)
                await pool.read_for_farm()

            self._engine.alt_fd_settle = alt_fd_settle
            self._engine.alt_fd_claim = alt_claims.claim_for_farm
            self._engine.alt_fd_return = alt_fd_return
            # The main divorces the target straight from the alt holding it;
            # the prompt's owner must be that alt.
            self._engine.alt_user_id = lambda acc: (
                pool.sessions[acc].user_id if acc in pool.sessions else None
            )

            async def alt_fd_find(character: str) -> str | None:
                for session in pool.connected_sessions():
                    if await pool.holds_character(session.account_id, character):
                        return session.account_id
                return None

            self._engine.alt_account_for = pool.account_for_username
            self._engine.alt_fd_find = alt_fd_find
            if self._macro_state.phase == MacroPhase.ROLLING:
                # Switched on mid-batch: the session's $tu is past, so read
                # theirs now or they sit out this batch with unknown power.
                await pool.refresh_all()

    async def _play_alt_minigames(self, session: Any) -> dict[str, Any] | None:
        """One alt's daily minigames on its own connection (``AltDaily``).

        Rewards go to the alts' ledger, not the main's sphere and minigame
        logs, which are the run account's. The alt's own daily record keeps
        ``$ohu``'s "until refill" the same way the main's does.
        """
        if self._minigames_busy():
            return None
        acc = session.spec.account_id
        ledger = self._alt_ledger
        daily_get, daily_save = self._daily_resets_callbacks_for(acc, self._alt_channel_profile_id())

        def on_result(_game: str, result: dict[str, Any]) -> None:
            if result.get("reason") not in {"exhausted", "no grid", "no fleet"}:
                ledger.add(acc, "minigames_played", 1)
            stock = result.get("sphere_stock")
            if stock is not None:
                # Mudae's "(Stock: N)" after the game: the daily sphere pass
                # needs no $tu after the minigames.
                session.state.sphere_stock = int(stock)

        self._minigames_running = True
        try:
            runner = PlayAllMinigames(
                session.actions,
                session.monitor,
                log=lambda t: self._append_activity_log(f"{session.spec.name}: {t}"),
                on_game_reward=lambda _game, amount, _clicks: ledger.add(acc, "spheres_earned", int(amount)),
                on_game_result=on_result,
                daily_get=daily_get,
                daily_save=daily_save,
                state=session.state,
                games=list(session.spec.rules.spheres.games),
            )
            return await runner.play(prefix=session.spec.config.prefix)
        finally:
            self._minigames_running = False

    async def _stop_alts(self) -> None:
        pool = self._alt_pool
        self._alt_pool = None
        self._alt_kakera = None
        if self._engine is not None:
            self._engine.kakera_power_short = None
            self._engine.before_roll_batch = None
            self._engine.alt_spare_claim = None
            self._engine.alt_batch_end = None
            self._engine.alt_fd_ready = None
            self._engine.alt_fd_settle = None
            self._engine.alt_fd_claim = None
            self._engine.alt_fd_return = None
            self._engine.alt_user_id = None
            self._engine.alt_account_for = None
            self._engine.alt_fd_find = None
        self._alt_claims = None
        self._alt_rolls = None
        self._coordinator = None
        if self._actions:
            self._actions.set_lane(None, "")
        if pool is not None:
            await pool.stop()
            self._append_activity_log("Alts: disconnected")
        self._on_alts_live()

    def _on_alts_live(self) -> None:
        QMetaObject.invokeMethod(self, "_emit_alts_live", Qt.ConnectionType.QueuedConnection)

    @Slot()
    def _emit_alts_live(self) -> None:
        self.altsLiveChanged.emit()

    @Property(bool, notify=altsChanged)
    def altsOn(self) -> bool:
        return self._alts_on

    @Slot(bool)
    def setAltsOn(self, on: bool) -> None:
        on = bool(on)
        if on == self._alts_on:
            return
        self._alts_on = on
        self._persist()
        self.altsChanged.emit()
        if not self._loop or not self._connected:
            return
        if on:
            channel = self._home_discord_channel_id()
            main_id = self._alt_main_id()
            if channel is None:
                return
            asyncio.run_coroutine_threadsafe(self._start_alts(main_id, channel), self._loop)
        else:
            asyncio.run_coroutine_threadsafe(self._stop_alts(), self._loop)

    # ---- Alts › Setup › Sheets ---------------------------------------------

    def _alt_channel_profile_id(self) -> str:
        """The server the alts serve the main on: the Run channel."""
        return self._default_fetch_scope()[1]

    def _alt_sheet_report(self, account_id: str) -> dict[str, Any]:
        """The alt's stored sheets for the run channel, and whether it may act."""
        from macro.alt_readiness import alt_readiness

        profile_id = self._alt_channel_profile_id()
        found = self._profiles.find_channel_by_profile_id(profile_id) if profile_id else None
        reads: dict[str, Any] = {}
        main_ov: dict[str, Any] = {}
        if found:
            channel = found[1]
            for kind in ("bonus", "shop", "ov"):
                reads[kind] = self._profiles.account_sheet(channel, kind, account_id=account_id)
            main_id = self._run_account_id or self._alt_main_id()
            main_ov = self._profiles.account_sheet(channel, "ov", account_id=main_id).fields
        fields = {k: (r.fields if r is not None else {}) for k, r in reads.items()}
        report = alt_readiness(
            bonus=fields.get("bonus"), shop=fields.get("shop"), ov=fields.get("ov"), main_ov=main_ov
        )
        bonus = fields.get("bonus") or {}
        report["main_ov_read"] = bool(main_ov)
        report["channel"] = found[1].name if found else ""
        report["read_at"] = {k: (r.read_at if r is not None else "") for k, r in reads.items()}
        report["bonus"] = {
            "power_cost": bonus.get("power_cost_per_kakera_button"),
            "power_max": bonus.get("kakera_max_power"),
            "dk_cooldown": bonus.get("dk_cooldown"),
            "rt_cooldown": bonus.get("rt_cooldown"),
        }
        report["shop"] = {"perk9_click_max": (fields.get("shop") or {}).get("perk9_click_max")}
        report["_fields"] = fields
        return report

    def _refresh_alt_sheets(self, account_id: str) -> None:
        """Apply the alt's own $bonus / $shop to its state and re-check readiness."""
        from macro.sheet_caps import apply_sheet_caps

        pool = self._alt_pool
        session = pool.sessions.get(account_id) if pool is not None else None
        if session is None:
            return
        report = self._alt_sheet_report(account_id)
        fields = report["_fields"]
        apply_sheet_caps(session.state, bonus=fields.get("bonus") or {}, shop=fields.get("shop") or {})
        was = session.ready
        session.ready = bool(report["ready"])
        session.not_ready = "needs $bonus" if not session.ready else ""
        if session.ready != was:
            self._append_activity_log(
                f"Alts: {session.spec.name} "
                + ("ready — its own $bonus is applied" if session.ready else "not used until its $bonus is read")
            )
        self._on_alts_live()

    @Slot(str)
    def fetchAltSheets(self, account_id: str) -> None:
        """$bonus, $shop and $ov for one alt, filed under that alt.

        On the alt's own pool connection when it has one. Otherwise a short
        connection of the alt's own — never the main's gateway, which the
        general scope fetch would borrow (and move) while it is connected.
        """
        pool = self._alt_pool
        session = pool.sessions.get(account_id) if pool is not None else None
        name = self._account_name(account_id)
        if session is not None and session.connected:
            async def job() -> str:
                await pool.own_gap(session)
                missing = await self._fetch_sheet_set(
                    session.actions, prefix=session.spec.config.prefix, file_as=account_id
                )
                session.last_command_at = time.monotonic()
                return f"No reply to ${', $'.join(missing)}" if missing else ""

            self._run_alt_pass(account_id, "sheets", job)
            return
        if self._engine is not None and self._engine.is_running:
            self._set_status(
                f"{name} isn't connected — stop the macro to fetch its sheets, "
                "or turn it on in Alts and reconnect"
            )
            return
        if self._scope_fetch_command:
            self._set_status(f"Already fetching ${self._scope_fetch_command} — try again in a moment")
            return
        profile_id = self._alt_channel_profile_id()
        resolved = resolve_scope_target(
            self._accounts, self._profiles, self._presets, self._targets, account_id, profile_id
        )
        if resolved is None:
            self._set_status(f"{name} needs a token and the run channel an ID")
            return
        self._scope_fetch_command = "sheets"
        self._scope_fetch_alt = account_id
        self.scopeFetchChanged.emit()
        self.altsChanged.emit()
        self._start_temporary_scope_fetch("sheets", resolved, profile_id)

    def _account_name(self, account_id: str) -> str:
        for acc in self._accounts.accounts:
            if str(acc.id) == str(account_id):
                return str(acc.name or account_id)
        return str(account_id)

    # ---- Alts › Ledger: passing to the main by hand ----------------------

    @Slot(result=str)
    def altPassJson(self) -> str:
        """Per connected alt: stocks, harem page 1, keep defaults, busy state;
        plus this session's transfers."""
        pool = self._alt_pool
        alts = []
        if pool is not None:
            for session in pool.connected_sessions():
                acc = session.account_id
                rules = session.spec.rules
                st = session.state
                alts.append(
                    {
                        "id": acc,
                        "name": session.spec.name,
                        "kakera_stock": st.kakera_stock,
                        "sphere_stock": st.sphere_stock,
                        "harem": session.harem,
                        "harem_pages": session.harem_pages,
                        "fetched_at": session.fetched_at,
                        "fetched_from": session.fetched_from,
                        "kakera_keep": int(rules.kakera.keep),
                        "spheres_keep": int(rules.spheres.keep),
                        "busy": self._alt_pass_busy.get(acc, ""),
                        "note": self._alt_pass_note.get(acc, ""),
                    }
                )
        return json.dumps(
            {
                "connected": pool is not None,
                "main_id": (self._monitor.get_own_user_id() if self._monitor else None),
                "alts": alts,
                "transfers": list(reversed(self._alt_ledger.transfers[-60:])),
                "ledger": self._alt_ledger_summary(),
            }
        )

    def _alt_ledger_summary(self) -> dict[str, Any]:
        """Today and the last 7 days per alt, for Alts › Ledger."""
        ledger = self._alt_ledger
        self._alts.sync(self._accounts.accounts)
        names = {str(a.id): a.name for a in self._accounts.accounts}
        today, week = ledger.day(), ledger.last_days(7)
        order = self._alts.alt_ids(self._accounts.accounts)
        order += [acc for acc in {**today, **week} if acc not in order]
        pool = self._alt_pool
        rows = []
        for acc in order:
            session = pool.sessions.get(acc) if pool is not None else None
            rows.append(
                {
                    "id": acc,
                    "name": names.get(acc, acc),
                    "tier": self._alts.tier(acc),
                    "connected": bool(session is not None and session.connected),
                    "today": today.get(acc, {}),
                    "week": week.get(acc, {}),
                    "pending": list(ledger.pending.get(acc, [])),
                }
            )
        return {"day": ledger.today(), "rows": rows}

    def _run_alt_pass(self, account_id: str, label: str, job: Any) -> None:
        if not self._loop or self._alt_pool is None:
            self._set_status("Alts are not connected")
            return
        if self._alt_pass_busy.get(account_id):
            return
        self._alt_pass_busy[account_id] = label
        self._alt_pass_note[account_id] = ""
        self._on_alts_live()

        async def run() -> None:
            try:
                self._alt_pass_note[account_id] = await job()
            except Exception as exc:  # noqa: BLE001 - shown on the page
                self._alt_pass_note[account_id] = f"{label} failed: {exc}"
            finally:
                self._alt_pass_busy.pop(account_id, None)
                self._on_alts_live()

        asyncio.run_coroutine_threadsafe(run(), self._loop)

    @Slot(str)
    def fetchAltBalances(self, account_id: str) -> None:
        pool = self._alt_pool

        async def job() -> str:
            result = await pool.fetch_balances(account_id)
            if not result.get("ok"):
                return f"Fetch failed: {result.get('reason')}"
            missing = [
                name
                for name, key in (("kakera", "kakera_stock"), ("spheres", "sphere_stock"))
                if result.get(key) is None
            ]
            return f"Could not read {', '.join(missing)}" if missing else ""

        self._run_alt_pass(account_id, "fetching", job)

    @Slot(str, int, int, str)
    def passAltToMain(self, account_id: str, kakera_keep: int, spheres_keep: int, characters_json: str) -> None:
        """``*_keep`` < 0 leaves that currency alone; characters is a JSON list of names."""
        pool = self._alt_pool
        try:
            characters = [str(n) for n in json.loads(characters_json or "[]") if str(n).strip()]
        except (TypeError, ValueError):
            characters = []

        async def job() -> str:
            results = await pool.pass_to_main(
                account_id,
                kakera_keep=kakera_keep if kakera_keep >= 0 else None,
                spheres_keep=spheres_keep if spheres_keep >= 0 else None,
                characters=characters,
            )
            if not results:
                return "Nothing above keep to pass"
            done = sum(1 for r in results if r.ok)
            last = results[-1]
            if last.ok:
                return f"Passed {done} of {done}"
            return f"Stopped after {done}: {last.transfer} — {last.reason}"

        self._run_alt_pass(account_id, "passing", job)

    @Slot()
    def refreshAlts(self) -> None:
        if not self._loop or self._alt_pool is None:
            self._set_status("Alts are not connected")
            return
        asyncio.run_coroutine_threadsafe(self._alt_pool.refresh_all(), self._loop)

    @Slot(result=str)
    def altsLiveJson(self) -> str:
        pool = self._alt_pool
        return json.dumps(pool.snapshot() if pool is not None else [])

    @Slot(result=str)
    def altsJson(self) -> str:
        """Everything the Alts page shows: the main, the alts in turn order, presets."""
        if self._alts.sync(self._accounts.accounts):
            self._persist()
        main_id = self._alt_main_id()
        main = self._accounts.find_account(main_id)
        alts = []
        for turn, acc_id in enumerate(self._alts.alt_ids(self._accounts.accounts), start=1):
            account = self._accounts.find_account(acc_id)
            if account is None:
                continue
            rules = self._alts.get(acc_id)
            alts.append(
                {
                    "id": acc_id,
                    "name": account.name,
                    "turn": turn,
                    "has_token": bool(account.token.strip()),
                    "is_main": acc_id == main_id,
                    "tier": self._alts.tier(acc_id),
                    "rules": rules.to_dict(),
                    "sheets": {k: v for k, v in self._alt_sheet_report(acc_id).items() if k != "_fields"},
                    "busy": self._alt_pass_busy.get(acc_id, "")
                    or ("sheets" if self._scope_fetch_command == "sheets" and self._scope_fetch_alt == acc_id else ""),
                    "note": self._alt_pass_note.get(acc_id, ""),
                    "connected": bool(
                        self._alt_pool is not None
                        and acc_id in self._alt_pool.sessions
                        and self._alt_pool.sessions[acc_id].connected
                    ),
                }
            )
        return json.dumps(
            {
                "main": {"id": main_id, "name": main.name if main else ""},
                "alts": alts,
                "presets": sorted(self._presets.presets),
                "alts_on": self._alts_on,
                "running": self._alt_pool is not None,
            }
        )

    def _alts_edited(self) -> None:
        self._sync_alts()
        self._persist()
        self.altsChanged.emit()

    @Slot(str, str)
    def setAltTier(self, account_id: str, tier: str) -> None:
        try:
            self._alts.apply_tier(account_id, tier)
        except KeyError:
            return
        self._alts_edited()

    @Slot(str, str)
    def setAltRules(self, account_id: str, rules_json: str) -> None:
        try:
            data = json.loads(rules_json or "{}")
        except json.JSONDecodeError:
            return
        if isinstance(data, dict):
            self._alts.set_rules(account_id, data)
            self._alts_edited()

    @Slot(str, bool)
    def setAltEnabled(self, account_id: str, on: bool) -> None:
        self._alts.set_enabled(account_id, on)
        self._alts_edited()

    @Slot(str, int)
    def moveAlt(self, account_id: str, index: int) -> None:
        self._alts.sync(self._accounts.accounts)
        if self._alts.move(account_id, index):
            self._alts_edited()

    def _session_meta(self) -> dict[str, str]:
        channel = self._run_channel_name or self._profiles.active_label() or "?"
        guild = self._run_guild_name or "?"
        return {
            "account": self._run_account_name or "?",
            "channel": channel,
            "guild": guild,
            "preset": self._presets.active_preset_id or "?",
        }

    def _begin_minigame_session(self, mode: str) -> tuple[ActivityLog, Any]:
        from macro.session_log import SessionLogRecorder

        meta = self._session_meta()
        recorder = SessionLogRecorder()
        recorder.start(mode=mode, **meta)
        activity = ActivityLog(
            self._macro_state,
            on_update=self._notify_macro,
            session=recorder,
        )
        activity.clear()
        activity.write(
            "Session started · "
            f"{mode} · {meta['account']} · {meta['preset']} · {meta['channel']}"
        )
        return activity, recorder

    @staticmethod
    def _finish_minigame_session(activity: ActivityLog, recorder: Any, reason: str) -> None:
        if not recorder.active:
            return
        activity.write(f"Session ending ({reason})")
        path = recorder.finish(reason)
        activity.set_session(None)
        if path is not None:
            activity.write(f"Session log saved: {path.name}")

    def _minigames_busy(self) -> bool:
        return bool(
            self._oh_running
            or self._oc_running
            or self._oq_running
            or self._ot_running
            or self._minigames_running
            or self._kl_runner is not None
        )

    def _manual_minigame_blocked_status(self, *, game: str | None) -> str | None:
        """Refuse GUI minigames while the engine is mid-roll (idle wait is ok)."""
        if not self._loop or not self._actions or not self._monitor:
            return "Connect first"
        if self._minigames_busy():
            if game is None:
                return "Stop the minigame before playing all"
            return f"Stop the minigame before playing ${game}"
        engine = self._engine
        if engine and engine.is_running and not engine.waiting_for_hourly_refill:
            if game is None:
                return "Stop the macro before playing minigames"
            return f"Stop the macro before playing ${game}"
        return None

    async def _ensure_gateway_for_manual_minigame(self) -> str | None:
        """Reconnect when the hourly loop is sitting in notification idle."""
        engine = self._engine
        if engine is None or not engine.is_running:
            if not (self._monitor and self._monitor.is_connected):
                return "Connect first"
            return None
        if not engine.waiting_for_hourly_refill:
            return "Stop the macro before playing minigames"
        if not await self._notification_reconnect():
            return "Reconnect failed — cannot play minigame"
        return None

    async def _release_gateway_after_manual_minigame(self) -> None:
        engine = self._engine
        if not (
            engine
            and engine.is_running
            and engine.waiting_for_hourly_refill
            and self._macro_config.notification_mode
        ):
            return
        await self._notification_disconnect()

    def _sync_sheet_main_account(self) -> None:
        """Tell the profile store who a pre-split sheet belongs to."""
        from mudae.account_context import defaults_from_store

        main_id, _name, _by_id = defaults_from_store(self._accounts)
        self._profiles.main_account_id = main_id

    def _apply_sheet_caps_to_run_state(self, channel_profile_id: str = "") -> None:
        from macro.sheet_caps import apply_sheet_caps

        profile_id = channel_profile_id or self._run_channel_profile_id
        found = (
            self._profiles.find_channel_by_profile_id(profile_id) if profile_id else None
        )
        # Caps are per account: a second account on this channel has its own
        # power max and perk-9 click cap, and must not inherit the first's.
        account_id = self._run_account_id or self._profiles.main_account_id
        bonus: dict[str, Any] = {}
        shop: dict[str, Any] = {}
        if found:
            channel = found[1]
            bonus = self._profiles.account_sheet(
                channel, "bonus", account_id=account_id
            ).fields
            shop = self._profiles.account_sheet(
                channel, "shop", account_id=account_id
            ).fields
        apply_sheet_caps(self._macro_state, bonus=bonus, shop=shop)

    def _apply_sheet_caps_if_discord_channel(self, discord_channel_id: int) -> None:
        if not self._run_channel_profile_id:
            return
        found = self._profiles.find_channel_by_profile_id(self._run_channel_profile_id)
        if not found:
            return
        try:
            stored = int(str(found[1].channel_id or "").strip() or "0")
        except ValueError:
            return
        if stored != int(discord_channel_id):
            return
        self._apply_sheet_caps_to_run_state(self._run_channel_profile_id)
        self._notify_macro()

    def _sync_daily_from_tu(self, minutes: int) -> None:
        from macro.account_dailies import iso_ready, ready_after_minutes

        if not self._run_account_id:
            return
        ready = ready_after_minutes(int(minutes))
        self._accounts.update_account(
            self._run_account_id,
            daily_next_ready_at=iso_ready(ready),
        )
        self._request_persist()

    def _persist_account_daily_fields(self, account_id: str, fields: dict[str, str]) -> None:
        kwargs: dict[str, str] = {}
        if "p_next_ready_at" in fields:
            kwargs["p_next_ready_at"] = fields["p_next_ready_at"]
        if "daily_next_ready_at" in fields:
            kwargs["daily_next_ready_at"] = fields["daily_next_ready_at"]
        if not kwargs:
            return
        self._accounts.update_account(account_id, **kwargs)
        self._request_persist()

    async def _wait_daily_tick(self, message_id: int, timeout: float) -> bool:
        if not self._actions:
            return False
        return await self._actions.wait_for_mudae_tick(message_id, timeout=timeout)

    async def _send_daily_command(self, command: str) -> int | None:
        if self._engine:
            return await self._engine._send_command_with_reconnect(
                command,
                label=f"${command}",
            )
        if not self._actions:
            return None
        return await self._actions.send_command(
            command,
            prefix=self._macro_config.prefix,
        )

    async def _switch_monitor_for_dailies(self, token: str, discord_channel_id: int) -> bool:
        monitor = self._monitor
        if not monitor:
            return False
        if self._actions:
            self._actions.drain_queue()
        token = token.strip()
        current_token = str(getattr(monitor, "token", "") or "").strip()
        token_changed = token != current_token
        same_channel = int(monitor.channel_id) == int(discord_channel_id)
        if not token_changed and same_channel and monitor.is_connected:
            return True
        try:
            if token_changed:
                monitor.token = token
                ready = await monitor.reconnect(channel_id=int(discord_channel_id))
            elif monitor.is_connected:
                ready = await monitor.switch_channel(int(discord_channel_id))
            else:
                ready = await monitor.reconnect(channel_id=int(discord_channel_id))
        except Exception as exc:
            self._append_activity_log(f"$p/$daily: switch error ({exc})")
            reconnect = getattr(monitor, "force_reconnect", None)
            if reconnect is not None:
                try:
                    await reconnect()
                except Exception:
                    pass
            return False
        if self._actions:
            self._actions.drain_queue()
        if ready:
            self._macro_state.own_usernames = monitor.get_own_usernames()
            own_id = monitor.get_own_user_id()
            self._macro_state.own_user_ids = [own_id] if own_id is not None else []
            self._on_connected(True)
        return bool(ready)

    def _home_discord_channel_id(self) -> int | None:
        found = self._profiles.find_channel_by_profile_id(self._run_channel_profile_id)
        if found and found[1].channel_id:
            try:
                return int(found[1].channel_id)
            except ValueError:
                return None
        if self._monitor:
            return int(self._monitor.channel_id)
        return None

    async def _run_account_dailies(self, *, from_engine: bool = False) -> None:
        if not self._monitor or not self._actions or not self._account_daily_runtime:
            return
        if self._minigames_busy() or self._settings_apply_running:
            return
        if not from_engine and self._engine and self._engine.is_running:
            return
        lock = self._account_daily_lock
        if lock is None:
            return
        from macro.account_dailies import plans_due

        async with lock:
            plans = plans_due(
                self._daily_accounts(),
                prefer_account_id=self._run_account_id,
            )
            if not plans:
                return
            was_disconnected = not self._monitor.is_connected
            if was_disconnected:
                if not await self._notification_reconnect():
                    self._append_activity_log("$p/$daily: reconnect failed")
                    return
            home_channel = self._home_discord_channel_id()
            home_token = self._run_token or str(getattr(self._monitor, "token", "") or "")
            if home_channel is None or not home_token.strip():
                return

            def discord_id_for(plan: Any) -> int | None:
                pair = self._profiles.find_channel_by_profile_id(plan.channel_profile_id)
                if not pair or not pair[1].channel_id:
                    return None
                try:
                    return int(pair[1].channel_id)
                except ValueError:
                    return None

            await self._account_daily_runtime.run_plans(
                plans,
                home_token=home_token,
                home_channel_id=home_channel,
                discord_channel_id_for=discord_id_for,
            )
            if self._monitor:
                self._macro_state.own_usernames = self._monitor.get_own_usernames()
                own_id = self._monitor.get_own_user_id()
                self._macro_state.own_user_ids = [own_id] if own_id is not None else []
            if (
                was_disconnected
                and self._engine
                and self._engine.is_running
                and self._macro_config.notification_mode
            ):
                await self._notification_disconnect()

    async def _account_daily_loop(self) -> None:
        from macro.account_dailies import seconds_until_due

        while True:
            try:
                await self._run_account_dailies(from_engine=False)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._append_activity_log(f"$p/$daily: {exc}")
            delay = seconds_until_due(self._daily_accounts())
            if delay is None:
                sleep_for = 30.0
            elif delay <= 0:
                sleep_for = 5.0
            else:
                sleep_for = min(delay, 30.0)
            await asyncio.sleep(sleep_for)

    def _us_schedule_wake_seconds(self) -> float | None:
        """Seconds until the next automatic ``$us`` window, if one is armed."""
        from macro.us_schedule import in_local_window, seconds_until_window_start

        cfg = self._macro_config
        if not cfg.us_schedule_enabled:
            return None
        start = cfg.us_schedule_start
        end = cfg.us_schedule_end
        if in_local_window(start, end):
            # Already open — the auto loop starts it. A 0s hint would spam $p.
            return None
        return seconds_until_window_start(start, end)

    def _us_schedule_consumed_id(self) -> str:
        from macro.us_schedule import load_consumed_window_id

        if not self._run_account_id or not self._run_channel_profile_id:
            return ""
        daily = self._get_daily_resets_for(
            self._run_account_id, self._run_channel_profile_id
        )
        return load_consumed_window_id(daily)

    def _mark_us_schedule_consumed(self, window_id: str | None = None) -> None:
        from macro.us_schedule import (
            containing_window_id,
            store_consumed_window_id,
        )

        if not self._run_account_id or not self._run_channel_profile_id:
            return
        cfg = self._macro_config
        wid = window_id or containing_window_id(
            cfg.us_schedule_start, cfg.us_schedule_end
        )
        if not wid:
            return
        daily = dict(
            self._get_daily_resets_for(
                self._run_account_id, self._run_channel_profile_id
            )
        )
        self._save_daily_resets_for(
            self._run_account_id,
            self._run_channel_profile_id,
            store_consumed_window_id(daily, wid),
        )

    def _us_schedule_loop_delay(self) -> float:
        from macro.us_schedule import (
            containing_window_id,
            in_local_window,
            seconds_until_window_end,
            seconds_until_window_start,
        )

        cfg = self._macro_config
        if not cfg.us_schedule_enabled:
            return 30.0
        start = cfg.us_schedule_start
        end = cfg.us_schedule_end
        if in_local_window(start, end):
            current = containing_window_id(start, end)
            if current and current == self._us_schedule_consumed_id():
                until_end = seconds_until_window_end(start, end)
                if until_end is None:
                    return 30.0
                return min(max(1.0, until_end), 30.0)
            return 5.0
        until = seconds_until_window_start(start, end)
        if until <= 0:
            return 5.0
        return min(until, 30.0)

    async def _wait_engine_idle(self, *, timeout: float | None = 30.0) -> bool:
        started = time.monotonic()
        while self._engine and self._engine.is_running:
            if timeout is not None and time.monotonic() - started > timeout:
                return False
            await asyncio.sleep(0.05)
        return True

    async def _ensure_connected_for_us_schedule(self) -> bool:
        if not self._monitor:
            return False
        if self._monitor.is_connected:
            return True
        if not await self._notification_reconnect():
            self._append_activity_log("$us schedule: reconnect failed")
            return False
        return True

    async def _us_schedule_loop(self) -> None:
        while True:
            try:
                await self._maybe_run_scheduled_us()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._append_activity_log(f"$us schedule: {exc}")
            await asyncio.sleep(self._us_schedule_loop_delay())

    async def _maybe_run_scheduled_us(self) -> None:
        from macro.us_schedule import containing_window_id, in_local_window

        if not self._monitor or not self._engine:
            return
        if self._minigames_busy() or self._settings_apply_running:
            return
        if not self._connected and not self._notification_standby:
            return
        cfg = self._macro_config
        if not cfg.us_schedule_enabled:
            return
        start = cfg.us_schedule_start
        end = cfg.us_schedule_end
        if not in_local_window(start, end):
            return
        window_id = containing_window_id(start, end)
        if not window_id:
            return
        if self._us_schedule_consumed_id() == window_id:
            return

        engine = self._engine
        if engine.is_running and engine.running_mode == "us":
            self._mark_us_schedule_consumed(window_id)
            return
        if engine.is_running and engine.running_mode != "hourly":
            return
        if engine.is_running and not engine.waiting_for_hourly_refill:
            return

        resume_hourly = False
        self._us_schedule_skip_hourly_resume = False
        try:
            if engine.is_running and engine.running_mode == "hourly":
                resume_hourly = True
                self._append_activity_log(
                    f"$us schedule: pausing hourly for {start}–{end} local"
                )
                engine.end_session("scheduled $us")
                engine.stop()
                if not await self._wait_engine_idle(timeout=30.0):
                    self._append_activity_log(
                        "$us schedule: hourly did not stop — skipping"
                    )
                    resume_hourly = False
                    return

            if (
                not self._minigames_busy()
                and not self._settings_apply_running
                and not engine.is_running
                and await self._ensure_connected_for_us_schedule()
            ):
                self._mark_us_schedule_consumed(window_id)
                engine.update_config(self._macro_config)
                self._us_schedule_session_active = True
                self._append_activity_log(
                    f"$us schedule: starting ({start}–{end} local)"
                )
                engine.start_us_mode(
                    session_meta=self._session_meta(),
                    us_stop=us_stop_from_config(self._macro_config),
                )
                await self._wait_engine_idle(timeout=None)
        except asyncio.CancelledError:
            self._us_schedule_skip_hourly_resume = True
            raise
        finally:
            self._us_schedule_session_active = False
            if (
                resume_hourly
                and not self._us_schedule_skip_hourly_resume
                and self._engine
                and not self._engine.is_running
                and not self._minigames_busy()
                and (self._connected or self._notification_standby)
            ):
                self._append_activity_log("$us schedule: resuming hourly")
                self._engine.update_config(self._macro_config)
                self._engine.start(session_meta=self._session_meta())

    @Slot()
    def startMacro(self) -> None:
        if not self._loop or not self._engine:
            self._set_status("Connect first")
            return
        if self._engine.is_running:
            self._set_status("Macro already running")
            return
        if self._minigames_busy():
            self._set_status("Stop the minigame before starting the hourly macro")
            return
        self._persist()
        self._engine.update_config(self._macro_config)
        self._set_run_action_pending("start")
        meta = self._session_meta()

        def _start() -> None:
            self._engine.start(session_meta=meta)

        self._loop.call_soon_threadsafe(_start)

    @Slot()
    def startUsMode(self) -> None:
        if not self._loop or not self._engine:
            self._set_status("Connect first")
            return
        if self._engine.is_running:
            self._set_status("Macro already running")
            return
        if self._minigames_busy():
            self._set_status("Stop the minigame before rolling $us")
            return
        self._persist()
        self._engine.update_config(self._macro_config)
        self._set_run_action_pending("us")
        meta = self._session_meta()

        def _start() -> None:
            self._engine.start_us_mode(
                session_meta=meta,
                us_stop=us_stop_from_config(self._macro_config, apply_schedule=False),
            )

        self._loop.call_soon_threadsafe(_start)
        from macro.us_schedule import in_local_window

        if self._macro_config.us_schedule_enabled and in_local_window(
            self._macro_config.us_schedule_start,
            self._macro_config.us_schedule_end,
        ):
            self._mark_us_schedule_consumed()

    @Slot()
    def startForceDivorce(self) -> None:
        """Start the force-divorce farm — hourly rolling that claims one character.

        Same gating as the other roll modes: connected, engine idle, no
        minigame mid-board. The engine re-checks on the loop thread, which is
        the only place that sees a Start and a Play clicked in the same instant.
        """
        if not self._loop or not self._engine:
            self._set_status("Connect first")
            return
        if self._engine.is_running:
            self._set_status("Macro already running")
            return
        if self._minigames_busy():
            self._set_status("Stop the minigame before starting $forcedivorce")
            return
        self._persist()
        self._engine.update_config(self._macro_config)
        self._set_run_action_pending("forcedivorce")
        meta = self._session_meta()

        def _start() -> None:
            self._engine.start_force_divorce_mode(session_meta=meta)

        self._loop.call_soon_threadsafe(_start)

    @Slot()
    def stopMacro(self) -> None:
        if not self._engine or not self._loop:
            return
        self._set_run_action_pending("stop")
        if self._us_schedule_session_active:
            self._us_schedule_skip_hourly_resume = True
        release_session = self._notification_standby

        def _stop() -> None:
            self._engine.stop()
            if release_session and self._stop_event:
                self._stop_event.set()

        self._loop.call_soon_threadsafe(_stop)

    @Slot()
    def playOhSphere(self) -> None:
        blocked = self._manual_minigame_blocked_status(game="oh")
        if blocked:
            self._set_status(blocked)
            return

        activity, recorder = self._begin_minigame_session("oh")
        game = OhSphereGame(self._actions, self._monitor, log=activity.write)
        self._oh_running = True
        self._set_run_action_pending("oh")

        async def _run() -> None:
            reason = "finished"
            try:
                gate = await self._ensure_gateway_for_manual_minigame()
                if gate:
                    reason = "error"
                    activity.write(gate)
                    self._set_status(gate)
                    return
                result = await game.play(prefix=self._macro_config.prefix)
                self._apply_minigame_play_status(result)
                self._record_minigame_session(
                    result, recorder=recorder, log=activity.write
                )
                reward = int(result.get("reward") or 0)
                clicks = int(result.get("clicks") or 0)
                if reward > 0:
                    self._record_minigame_spheres("oh", reward, clicks=clicks)
            except Exception as exc:  # noqa: BLE001 - surface to the activity log
                reason = "error"
                activity.write(f"$oh error: {exc}")
            finally:
                await self._release_gateway_after_manual_minigame()
                self._finish_minigame_session(activity, recorder, reason)
                self._oh_running = False
                QMetaObject.invokeMethod(
                    self,
                    "_clear_run_action_pending",
                    Qt.ConnectionType.QueuedConnection,
                )

        asyncio.run_coroutine_threadsafe(_run(), self._loop)

    @Slot()
    def playOcSphere(self) -> None:
        blocked = self._manual_minigame_blocked_status(game="oc")
        if blocked:
            self._set_status(blocked)
            return

        activity, recorder = self._begin_minigame_session("oc")
        game = OcSphereGame(self._actions, self._monitor, log=activity.write)
        self._oc_running = True
        self._set_run_action_pending("oc")

        async def _run() -> None:
            reason = "finished"
            try:
                gate = await self._ensure_gateway_for_manual_minigame()
                if gate:
                    reason = "error"
                    activity.write(gate)
                    self._set_status(gate)
                    return
                result = await game.play(prefix=self._macro_config.prefix)
                self._apply_minigame_play_status(result)
                self._record_minigame_session(
                    result, recorder=recorder, log=activity.write
                )
                reward = int(result.get("reward") or 0)
                clicks = int(result.get("clicks") or 0)
                if reward > 0:
                    self._record_minigame_spheres("oc", reward, clicks=clicks)
            except Exception as exc:  # noqa: BLE001 - surface to the activity log
                reason = "error"
                activity.write(f"$oc error: {exc}")
            finally:
                await self._release_gateway_after_manual_minigame()
                self._finish_minigame_session(activity, recorder, reason)
                self._oc_running = False
                QMetaObject.invokeMethod(
                    self,
                    "_clear_run_action_pending",
                    Qt.ConnectionType.QueuedConnection,
                )

        asyncio.run_coroutine_threadsafe(_run(), self._loop)

    @Slot()
    def playOqSphere(self) -> None:
        blocked = self._manual_minigame_blocked_status(game="oq")
        if blocked:
            self._set_status(blocked)
            return

        activity, recorder = self._begin_minigame_session("oq")
        game = OqSphereGame(self._actions, self._monitor, log=activity.write)
        self._oq_running = True
        self._set_run_action_pending("oq")

        async def _run() -> None:
            reason = "finished"
            try:
                gate = await self._ensure_gateway_for_manual_minigame()
                if gate:
                    reason = "error"
                    activity.write(gate)
                    self._set_status(gate)
                    return
                result = await game.play(prefix=self._macro_config.prefix)
                self._apply_minigame_play_status(result)
                self._record_minigame_session(
                    result, recorder=recorder, log=activity.write
                )
                reward = int(result.get("reward") or 0)
                clicks = int(result.get("clicks") or 0)
                if reward > 0:
                    self._record_minigame_spheres("oq", reward, clicks=clicks)
            except Exception as exc:  # noqa: BLE001 - surface to the activity log
                reason = "error"
                activity.write(f"$oq error: {exc}")
            finally:
                await self._release_gateway_after_manual_minigame()
                self._finish_minigame_session(activity, recorder, reason)
                self._oq_running = False
                QMetaObject.invokeMethod(
                    self,
                    "_clear_run_action_pending",
                    Qt.ConnectionType.QueuedConnection,
                )

        asyncio.run_coroutine_threadsafe(_run(), self._loop)

    @Slot()
    def playOtSphere(self) -> None:
        """Play one ``$ot`` by hand, on demand.

        ``$ot`` also runs through play-all / after-refill auto-play now — see
        ``PLAYABLE_MINIGAMES`` in :mod:`macro.minigame_daily` — this stays for
        an immediate single play outside that flow.
        """
        blocked = self._manual_minigame_blocked_status(game="ot")
        if blocked:
            self._set_status(blocked)
            return

        activity, recorder = self._begin_minigame_session("ot")
        game = OtSphereGame(self._actions, self._monitor, log=activity.write)
        self._ot_running = True
        self._set_run_action_pending("ot")

        async def _run() -> None:
            reason = "finished"
            try:
                gate = await self._ensure_gateway_for_manual_minigame()
                if gate:
                    reason = "error"
                    activity.write(gate)
                    self._set_status(gate)
                    return
                result = await game.play(prefix=self._macro_config.prefix)
                self._apply_minigame_play_status(result)
                self._record_minigame_session(
                    result, recorder=recorder, log=activity.write
                )
                reward = int(result.get("reward") or 0)
                clicks = int(result.get("clicks") or 0)
                if reward > 0:
                    self._record_minigame_spheres("ot", reward, clicks=clicks)
            except Exception as exc:  # noqa: BLE001 - surface to the activity log
                reason = "error"
                activity.write(f"$ot error: {exc}")
            finally:
                await self._release_gateway_after_manual_minigame()
                self._finish_minigame_session(activity, recorder, reason)
                self._ot_running = False
                QMetaObject.invokeMethod(
                    self,
                    "_clear_run_action_pending",
                    Qt.ConnectionType.QueuedConnection,
                )

        asyncio.run_coroutine_threadsafe(_run(), self._loop)

    @Slot()
    def playAllMinigames(self) -> None:
        blocked = self._manual_minigame_blocked_status(game=None)
        if blocked:
            self._set_status(blocked)
            return

        activity, recorder = self._begin_minigame_session("minigames")
        self._minigames_running = True
        self._set_run_action_pending("minigames")

        def _on_reward(game: str, amount: int, clicks: int) -> None:
            self._record_minigame_spheres(game, amount, clicks=clicks)

        def _on_result(_game: str, result: dict[str, Any]) -> None:
            self._record_minigame_session(
                result, recorder=recorder, log=activity.write
            )

        daily_get, daily_save = self._daily_resets_callbacks_for(
            self._run_account_id, self._run_channel_profile_id
        )
        runner = PlayAllMinigames(
            self._actions,
            self._monitor,
            log=activity.write,
            on_game_reward=_on_reward,
            on_game_result=_on_result,
            daily_get=daily_get,
            daily_save=daily_save,
            state=self._macro_state,
        )

        async def _run() -> None:
            reason = "finished"
            try:
                gate = await self._ensure_gateway_for_manual_minigame()
                if gate:
                    reason = "error"
                    activity.write(gate)
                    self._set_status(gate)
                    return
                result = await runner.play(
                    prefix=self._macro_config.prefix,
                    ignore_daily_skip=True,
                )
                self._minigame_availability = dict(result.get("availability") or {})
                if result.get("reason") == "ohu failed":
                    reason = "error"
                elif result.get("reason") == "skipped until refill":
                    reason = "finished"
                for game_result in (result.get("played") or {}).values():
                    if game_result.get("reason") == "exhausted":
                        self._apply_minigame_play_status(game_result)
                        break
            except Exception as exc:  # noqa: BLE001 - surface to the activity log
                reason = "error"
                activity.write(f"play-all error: {exc}")
            finally:
                await self._release_gateway_after_manual_minigame()
                self._finish_minigame_session(activity, recorder, reason)
                self._minigames_running = False
                QMetaObject.invokeMethod(
                    self,
                    "_clear_run_action_pending",
                    Qt.ConnectionType.QueuedConnection,
                )

        asyncio.run_coroutine_threadsafe(_run(), self._loop)

    @Slot()
    def runKakeraLoot(self) -> None:
        """Spend kakera on ``$kl`` batches until the next one is unaffordable."""
        if not self._loop or not self._actions or not self._monitor:
            self._set_status("Connect first")
            return
        if self._minigames_busy():
            self._set_status("Wait for the running minigame or $kl to finish")
            return
        if self._engine and self._engine.is_running:
            self._set_status("Stop the macro before using $kl")
            return

        activity, recorder = self._begin_minigame_session("kl")
        runner = KakeraLootRunner(
            self._actions,
            self._monitor,
            rules=self._macro_config.kakera_loot,
            log=activity.write,
        )
        self._kl_runner = runner
        self._set_run_action_pending("kl")

        async def _run() -> None:
            reason = "finished"
            try:
                if not self._monitor.is_connected:
                    reason = "error"
                    activity.write("Connect first")
                    return
                result = await runner.run(prefix=self._macro_config.prefix)
                if result.get("reason") in {"ku failed", "failed", "wrong cost"}:
                    reason = "error"
                elif result.get("reason") == "stopped":
                    reason = "stopped"
            except Exception as exc:  # noqa: BLE001 - surface to the activity log
                reason = "error"
                activity.write(f"$kl error: {exc}")
            finally:
                self._finish_minigame_session(activity, recorder, reason)
                self._kl_runner = None
                QMetaObject.invokeMethod(
                    self,
                    "_clear_run_action_pending",
                    Qt.ConnectionType.QueuedConnection,
                )

        asyncio.run_coroutine_threadsafe(_run(), self._loop)

    @Slot()
    def stopKakeraLoot(self) -> None:
        runner = self._kl_runner
        if runner is None or not self._loop:
            return
        self._loop.call_soon_threadsafe(runner.request_stop)
        self._set_status("$kl stops after the batch in flight")

    def _notify_mudae_settings_presets(self) -> None:
        self.mudaeSettingsPresetsChanged.emit()

    def _append_settings_apply_log(self, line: str) -> None:
        self._settings_apply_log.append(line)
        if len(self._settings_apply_log) > 200:
            del self._settings_apply_log[: len(self._settings_apply_log) - 200]
        self.settingsApplyChanged.emit()

    def _clear_settings_apply_log(self) -> None:
        self._settings_apply_log.clear()
        self.settingsApplyChanged.emit()

    def _channel_settings_bundle(
        self,
        channel_profile_id: str,
    ) -> tuple[Any, Any] | None:
        found = self._profiles.find_channel_by_profile_id(channel_profile_id)
        if not found:
            return None
        _server, channel = found
        return channel, normalize_settings_fields(dict(channel.settings or {}))

    @Slot(str, result=str)
    def addMudaeSettingsPreset(self, name: str) -> str:
        preset_id = self._mudae_settings_presets.add_preset(name.strip() or "Preset")
        self._notify_mudae_settings_presets()
        self._persist()
        return preset_id

    @Slot(str, result=bool)
    def removeMudaeSettingsPreset(self, preset_id: str) -> bool:
        removed = self._mudae_settings_presets.remove_preset(preset_id)
        if removed:
            self._notify_mudae_settings_presets()
            self._persist()
        return removed

    @Slot(str, str, result=str)
    def duplicateMudaeSettingsPreset(self, preset_id: str, new_name: str) -> str:
        source = self._mudae_settings_presets.find(preset_id)
        if source is None:
            return ""
        new_id = self._mudae_settings_presets.add_preset(
            new_name.strip() or f"{source.name} copy",
            copy_from=preset_id,
        )
        self._notify_mudae_settings_presets()
        self._persist()
        return new_id

    @Slot(str, str, result=str)
    def saveChannelSettingsAsPreset(self, channel_profile_id: str, name: str) -> str:
        bundle = self._channel_settings_bundle(channel_profile_id)
        if bundle is None:
            return ""
        _channel, settings = bundle
        if not settings:
            return ""
        preset_id = self._mudae_settings_presets.add_preset(
            name.strip() or "From channel",
            fields=settings,
            created_from_channel_id=channel_profile_id,
        )
        self._notify_mudae_settings_presets()
        self._persist()
        return preset_id

    @Slot(str, result=str)
    def formatChannelSettingsDisplayJson(self, channel_profile_id: str) -> str:
        bundle = self._channel_settings_bundle(channel_profile_id)
        if bundle is None:
            return json.dumps({"sections": [], "field_count": 0})
        _channel, settings = bundle
        return json.dumps(fields_to_display_dict(settings))

    def _account_sheet_payload(
        self,
        channel_profile_id: str,
        kind: str,
        account_id: str,
        formatter,
    ) -> str:
        """Shared body for the per-account sheet display slots.

        ``account_id`` blank means "the account this channel is run as", which is
        what every caller wants until the Mudae page can point elsewhere.
        """
        found = self._profiles.find_channel_by_profile_id(channel_profile_id)
        if found is None:
            return json.dumps({"sections": [], "field_count": 0})
        _server, channel = found
        wanted = (
            str(account_id or "").strip()
            or self._run_account_id
            or self._profiles.main_account_id
        )
        sheet = self._profiles.account_sheet(channel, kind, account_id=wanted)
        payload = formatter(dict(sheet.fields))
        payload["account_id"] = wanted
        payload["read_at"] = sheet.read_at
        payload["inferred"] = sheet.inferred
        return json.dumps(payload)

    # ---- Mudae › checks (macro/preflight.py) --------------------------------

    def _preflight_report(self, channel_profile_id: str, account_id: str) -> dict[str, Any] | None:
        """One account's checks on one channel, against the preset it runs there."""
        from gui.alts_store import ALT_TYPE
        from macro.preflight import preflight

        found = self._profiles.find_channel_by_profile_id(channel_profile_id)
        account = self._accounts.find_account(account_id)
        if found is None or account is None:
            return None
        channel = found[1]
        preset_id = preset_id_for(account.id, channel.id, self._presets, self._targets)
        report = preflight(
            settings=channel.settings,
            ov=self._profiles.account_sheet(channel, "ov", account_id=account.id).fields,
            config=self._presets.find_preset(preset_id) or self._presets.active_preset(),
            alt=account.type == ALT_TYPE,
        )
        report.update(account_id=account.id, account_name=account.name, preset=preset_id)
        return report

    @Slot(str, str, result=str)
    def preflightJson(self, channel_profile_id: str, account_id: str) -> str:
        """The checks page: this account in full, the others here as counts."""
        report = self._preflight_report(channel_profile_id, account_id)
        if report is None:
            return json.dumps({"checks": [], "counts": {}, "unread_sheets": [], "others": []})
        found = self._profiles.find_channel_by_profile_id(channel_profile_id)
        serving: set[str] = set()
        if channel_profile_id == self._default_fetch_scope()[1]:
            serving = {self._alt_main_id(), *self._alts.enabled_alt_ids(self._accounts.accounts)}
        report["others"] = []
        for account in self._accounts.accounts:
            if account.id == account_id:
                continue
            read = self._profiles.account_sheet(found[1], "ov", account_id=account.id).fields
            if not read and account.id not in serving:
                continue
            other = self._preflight_report(channel_profile_id, account.id)
            if other is not None:
                report["others"].append(
                    {"id": account.id, "name": account.name, "counts": other["counts"]}
                )
        return json.dumps(report)

    @Slot(result=str)
    def runPreflightJson(self) -> str:
        """The Run target's own checks, for the box on the Run page."""
        account_id, channel_profile_id = self._default_fetch_scope()
        return json.dumps(self._preflight_report(channel_profile_id, account_id) or {})

    def _log_preflight(self) -> None:
        """Say once per connect what the macro will not be able to read."""
        from macro.preflight import feed_lines

        try:
            account_id, channel_profile_id = self._default_fetch_scope()
            report = self._preflight_report(channel_profile_id, account_id)
            for text, severity in feed_lines(report) if report else []:
                self._append_activity_log(text, severity=severity)  # type: ignore[arg-type]
        except Exception as exc:  # noqa: BLE001 - advice must never stop a run
            self._append_activity_log(f"Settings check failed: {exc}")

    @Slot(str, result=str)
    @Slot(str, str, result=str)
    def formatChannelBonusDisplayJson(
        self, channel_profile_id: str, account_id: str = ""
    ) -> str:
        return self._account_sheet_payload(
            channel_profile_id, "bonus", account_id, fields_to_bonus_display_dict
        )

    @Slot(str, result=str)
    @Slot(str, str, result=str)
    def formatChannelShopDisplayJson(
        self, channel_profile_id: str, account_id: str = ""
    ) -> str:
        return self._account_sheet_payload(
            channel_profile_id, "shop", account_id, fields_to_shop_display_dict
        )

    @Slot(str, result=str)
    @Slot(str, str, result=str)
    def formatChannelOvDisplayJson(
        self, channel_profile_id: str, account_id: str = ""
    ) -> str:
        return self._account_sheet_payload(
            channel_profile_id, "ov", account_id, fields_to_ov_display_dict
        )

    @Slot(str, result=str)
    @Slot(str, str, result=str)
    def formatChannelLimroulDisplayJson(
        self, channel_profile_id: str, account_id: str = ""
    ) -> str:
        return self._account_sheet_payload(
            channel_profile_id, "limroul", account_id, fields_to_limroul_display_dict
        )

    @Slot(str, result=str)
    def getMudaeSettingsPresetEditorJson(self, preset_id: str) -> str:
        preset = self._mudae_settings_presets.find(preset_id)
        if preset is None:
            return json.dumps({"sections": [], "preset_id": "", "preset_name": ""})
        display = fields_to_display_dict(preset.fields)
        display["preset_id"] = preset.id
        display["preset_name"] = preset.name
        return json.dumps(display)

    @Slot(str, str, str, result=bool)
    def updateMudaeSettingsPresetField(
        self,
        preset_id: str,
        field: str,
        value_json: str,
    ) -> bool:
        preset = self._mudae_settings_presets.find(preset_id)
        if preset is None or field not in CATALOG_BY_FIELD:
            return False
        try:
            raw = json.loads(value_json)
        except json.JSONDecodeError:
            return False
        if raw is None:
            preset.fields.pop(field, None)
        else:
            preset.fields[field] = coerce_editor_value(field, raw)
        preset.fields = normalize_settings_fields(dict(preset.fields))
        self._notify_mudae_settings_presets()
        self._persist()
        return True

    @Slot(str, str, result=bool)
    def copyChannelSettingsToMudaePreset(
        self,
        channel_profile_id: str,
        preset_id: str,
    ) -> bool:
        bundle = self._channel_settings_bundle(channel_profile_id)
        preset = self._mudae_settings_presets.find(preset_id)
        if bundle is None or preset is None:
            return False
        _channel, settings = bundle
        if not settings:
            return False
        preset.fields = merge_preset_fields(preset.fields, settings)
        self._notify_mudae_settings_presets()
        self._persist()
        return True

    @Slot(str, str, result=bool)
    def copyMudaePresetToPreset(self, source_id: str, target_id: str) -> bool:
        source = self._mudae_settings_presets.find(source_id)
        target = self._mudae_settings_presets.find(target_id)
        if source is None or target is None or source_id == target_id:
            return False
        target.fields = normalize_settings_fields(dict(source.fields))
        self._notify_mudae_settings_presets()
        self._persist()
        return True

    @Slot(str, result=bool)
    def setDefaultMudaeSettingsPreset(self, preset_id: str) -> bool:
        if preset_id not in self._mudae_settings_presets.presets:
            return False
        self._mudae_settings_presets.set_default(preset_id)
        self._notify_mudae_settings_presets()
        self._persist()
        return True

    @Slot(str, str, result=bool)
    def renameMudaeSettingsPreset(self, preset_id: str, new_name: str) -> bool:
        result = self._mudae_settings_presets.rename_preset(preset_id, new_name)
        if result:
            self._notify_mudae_settings_presets()
            self._persist()
        return result is not None

    @Slot(str, str, result=str)
    def getChannelComplianceStatus(self, channel_profile_id: str, preset_id: str) -> str:
        bundle = self._channel_settings_bundle(channel_profile_id)
        preset = self._mudae_settings_presets.find(preset_id)
        if bundle is None or preset is None:
            return "partial"
        _channel, current = bundle
        if not current:
            return "partial"
        return compliance_status(current, preset.fields)

    @Slot(str, str, result=str)
    def diffMudaeSettingsPreset(self, channel_profile_id: str, preset_id: str) -> str:
        bundle = self._channel_settings_bundle(channel_profile_id)
        preset = self._mudae_settings_presets.find(preset_id)
        if bundle is None or preset is None:
            return json.dumps({"items": [], "command_count": 0})
        _channel, current = bundle
        items = diff_settings(
            current,
            preset.fields,
            groups=self._settings_apply_groups,
        )
        commands = [item.command for item in items if item.command]
        return json.dumps(
            {
                "items": [item.to_dict() for item in items],
                "command_count": len(commands),
            }
        )

    @Slot(str)
    def setMudaeSettingsApplyGroups(self, groups_json: str) -> None:
        try:
            parsed = json.loads(groups_json or "[]")
        except json.JSONDecodeError:
            self._settings_apply_groups = None
            return
        if not parsed:
            self._settings_apply_groups = None
            return
        self._settings_apply_groups = frozenset(str(g) for g in parsed if g)

    @Slot(str, str, bool)
    def applyMudaeSettingsPreset(
        self,
        channel_profile_id: str,
        preset_id: str,
        dry_run: bool,
    ) -> None:
        if self._settings_apply_running:
            self._set_status("Settings apply already running")
            return
        if not self._loop or not self._actions or not self._monitor:
            self._set_status("Connect first")
            return
        if self._engine and self._engine.is_running:
            self._set_status("Stop the macro before applying settings")
            return

        bundle = self._channel_settings_bundle(channel_profile_id)
        preset = self._mudae_settings_presets.find(preset_id)
        if bundle is None or preset is None:
            self._set_status("Channel or preset not found")
            return
        channel, _cached_settings = bundle
        if channel.id != self._run_channel_profile_id:
            self._set_status("Select this channel on Run → Run target first")
            return
        if str(self._monitor.channel_id) != str(channel.channel_id):
            self._set_status("Connected channel does not match profile")
            return

        self._clear_settings_apply_log()
        self._settings_apply_running = True
        self.settingsApplyChanged.emit()
        prefix = str(channel.settings.get("prefix") or self._macro_config.prefix or "$")

        async def _run() -> None:
            runner = SettingsApplyRunner(
                self._actions,
                log=self._append_settings_apply_log,
                prefix=prefix,
                stop_check=lambda: not self._settings_apply_running,
            )
            try:
                current = normalize_settings_fields(dict(channel.settings or {}))
                if not current:
                    current = await runner.fetch_current_settings()
                premium = current.get("server_premium")
                result = await runner.apply(
                    preset.fields,
                    current=current,
                    dry_run=dry_run,
                    groups=self._settings_apply_groups,
                    server_premium=int(premium) if premium is not None else None,
                )
                if not dry_run and result.verified_fields:
                    channel.settings = dict(result.verified_fields)
                    timer = result.verified_fields.get("settimer")
                    if self._engine is not None and timer is not None:
                        self._engine.apply_settings_fields(result.verified_fields)
                    self._notify_servers()
                    self._persist()
                summary = (
                    f"Dry run: {result.applied_count} command(s)"
                    if dry_run
                    else f"Applied {result.applied_count} command(s)"
                )
                if result.remaining_mismatches:
                    summary += f"; still mismatched: {', '.join(result.remaining_mismatches)}"
                self._on_status(summary)
            except Exception as exc:  # noqa: BLE001
                self._append_settings_apply_log(f"Error: {exc}")
                self._on_status(f"Settings apply failed: {exc}")
            finally:
                self._settings_apply_running = False
                QMetaObject.invokeMethod(
                    self,
                    "_emit_settings_apply_done",
                    Qt.ConnectionType.QueuedConnection,
                )

        asyncio.run_coroutine_threadsafe(_run(), self._loop)

    @Slot()
    def _emit_settings_apply_done(self) -> None:
        self.settingsApplyChanged.emit()

    @Slot(str, str, result=str)
    def mudaeWishlistFor(self, account_id: str, channel_profile_id: str) -> str:
        """One scope's captured listing, for Spheres → Characters.

        Blank for a pair that has never been captured — a listing is never
        shown under a scope it was not taken on.
        """
        payload = self._mudae_wishlists.get(
            account_id, channel_profile_id
        ).to_client_dict()
        payload["fetching"] = self._scope_fetch_command == "wishlist"
        payload["allow_dms"] = self._allow_mudae_dms
        payload["scoped_ready"] = bool(scope_key(account_id, channel_profile_id))
        return json.dumps(payload)

    # --- Scope fetch ------------------------------------------------------
    #
    # One command, run on the (account, server) pair a page's scope bar is
    # pointed at, whether or not that is where the macro is connected. See
    # `gui/scope_fetch.py` for the routes and why they exist.

    def _sheet_account_id(self, kind: str) -> str | None:
        """Who a sheet arriving *right now* belongs to (``None``: nobody of ours).

        While a scope fetch holds the connection, that fetch's account,
        because the sheet describes the account that asked. Otherwise whoever
        typed the command: the main (the Run target's account), one of the
        alts, or another player, whose sheet is not stored.
        """
        from macro.sheet_attribution import attribute_sheet

        pool = self._alt_pool
        alt_ids = {}
        if pool is not None:
            alt_ids = {
                int(s.user_id): acc for acc, s in pool.sessions.items() if s.user_id is not None
            }
        return attribute_sheet(
            kind,
            asker=self._sheet_askers.asker(kind),
            scope_account=self._scope_fetch_account_id,
            run_account=self._run_account_id,
            main_user_id=self._monitor.get_own_user_id() if self._monitor else None,
            alt_user_ids=alt_ids,
        )

    def _has_live_session(self) -> bool:
        return bool(
            self._loop
            and self._thread
            and self._thread.is_alive()
            and self._monitor
            and self._actions
        )

    def _scope_fetch_busy_reason(self) -> str:
        """Why a fetch must not go through, or "" if it may.

        A sheet is never urgent enough to interrupt live work for: the whole
        point of the temporary connection is that it borrows an idle session
        and gives it back, and it can only promise that when nothing else is
        holding the gateway.
        """
        if self._scope_fetch_command:
            if self._scope_fetch_command == "listsend":
                return "Sending a list to Mudae"
            return f"Already fetching ${self._scope_fetch_command}"
        if self._connecting:
            return "Connecting — try again in a moment"
        if self._disconnecting:
            return "Disconnecting — try again in a moment"
        if self._engine and self._engine.is_running:
            return "Stop the macro first"
        if self._minigames_busy():
            return "Stop the minigame first"
        if self._settings_apply_running:
            return "Applying settings"
        if self._run_action_pending:
            return "A run action is in progress"
        lock = self._account_daily_lock
        if lock is not None and lock.locked():
            return "$p/$daily is running"
        return ""

    @Property(str, constant=False, notify=scopeFetchChanged)
    def scopeFetchJson(self) -> str:
        """What the fetch buttons need: what is running, and what blocks them."""
        return json.dumps(
            {
                "command": self._scope_fetch_command,
                "busy": bool(self._scope_fetch_command),
                "blocked_by": self._scope_fetch_busy_reason(),
            }
        )

    @Slot(str, str, str)
    def fetchForScope(
        self,
        command: str,
        account_id: str,
        channel_profile_id: str,
    ) -> None:
        """Run one Mudae command on the given pair, wherever the macro is.

        Connects if it has to and puts the session back the way it found it.
        """
        plan = plan_scope_fetch(
            command=command,
            account_id=account_id,
            channel_profile_id=channel_profile_id,
            has_session=self._has_live_session(),
            live_account_id=self._run_account_id,
            live_channel_profile_id=self._run_channel_profile_id,
            busy_reason=self._scope_fetch_busy_reason(),
        )
        if not plan.allowed:
            self._set_status(plan.reason)
            return
        resolved = resolve_scope_target(
            self._accounts,
            self._profiles,
            self._presets,
            self._targets,
            account_id,
            channel_profile_id,
        )
        if resolved is None:
            self._set_status("That account needs a token and that channel an ID")
            return

        self._scope_fetch_command = command
        self.scopeFetchChanged.emit()
        if plan.route == ROUTE_TEMPORARY:
            self._start_temporary_scope_fetch(command, resolved, channel_profile_id)
            return
        assert self._loop is not None
        asyncio.run_coroutine_threadsafe(
            self._scope_fetch_on_live_session(plan, command, resolved, channel_profile_id),
            self._loop,
        )

    def _end_scope_fetch(self) -> None:
        # A send whose route failed before it began (could not connect, …)
        # must not leave the Lists page showing "sending" forever.
        if self._scope_fetch_command == "listsend" and self._list_send_state.get("running"):
            self._set_list_send_state(
                running=False, ok=False,
                message="The send did not start — could not reach that server (see the status line)",
            )
        self._scope_fetch_command = ""
        self._scope_fetch_thread = None
        QMetaObject.invokeMethod(
            self,
            "_deliver_scope_fetch_done",
            Qt.ConnectionType.QueuedConnection,
        )

    @Slot()
    def _deliver_scope_fetch_done(self) -> None:
        if self._scope_fetch_alt:
            self._scope_fetch_alt = ""
            self.altsChanged.emit()
        self.scopeFetchChanged.emit()
        self.mudaeWishlistChanged.emit()
        self.mudaeListsChanged.emit()

    async def _scope_fetch_on_live_session(
        self,
        plan: ScopeFetchPlan,
        command: str,
        resolved: ResolvedRunTarget,
        channel_profile_id: str,
    ) -> None:
        """Borrow the running session's gateway, then hand it back.

        Shares `_account_daily_lock` with the `$p`/`$daily` hop so the two
        cannot both be moving the monitor at once — they are the same
        manoeuvre, and interleaving them would strand it on a third channel.
        """
        lock = self._account_daily_lock
        try:
            if lock is None:
                await self._scope_fetch_hop(plan, command, resolved, channel_profile_id)
            else:
                async with lock:
                    await self._scope_fetch_hop(
                        plan, command, resolved, channel_profile_id
                    )
        except Exception as exc:  # noqa: BLE001 - a fetch must not kill the loop
            self._on_status(f"Fetch failed: {exc}")
        finally:
            self._end_scope_fetch()

    async def _scope_fetch_hop(
        self,
        plan: ScopeFetchPlan,
        command: str,
        resolved: ResolvedRunTarget,
        channel_profile_id: str,
    ) -> None:
        actions = self._actions
        monitor = self._monitor
        if actions is None or monitor is None:
            return
        home_token = self._run_token or str(getattr(monitor, "token", "") or "")
        home_channel = self._home_discord_channel_id()
        moved = False
        try:
            if plan.route == ROUTE_HOP:
                channel_id = self._parse_int(resolved.discord_channel_id, "channel ID")
                self._append_activity_log(f"Fetching ${command} on {resolved.label}")
                if not await self._switch_monitor_for_dailies(resolved.token, channel_id):
                    self._on_status(f"Could not reach {resolved.label}")
                    return
                moved = True
            elif not monitor.is_connected:
                # Already on the right pair but the gateway is down (dropped,
                # or parked in notification standby). Bring it back before
                # sending rather than firing into a closed socket.
                if not await self._switch_monitor_for_dailies(
                    home_token, int(monitor.channel_id)
                ):
                    self._on_status(f"Could not reach {resolved.label}")
                    return
            await self._run_scope_command(actions, command, resolved, channel_profile_id)
        finally:
            if moved:
                if home_channel is not None and home_token.strip():
                    if not await self._switch_monitor_for_dailies(
                        home_token, home_channel
                    ):
                        self._on_status(
                            "Fetched, but the connection did not come home"
                        )
                actions.drain_queue()

    async def _run_scope_command(
        self,
        actions: DiscordActions,
        command: str,
        resolved: ResolvedRunTarget,
        channel_profile_id: str,
    ) -> None:
        """Send the command and wait for the answer, attributed to this account."""
        actions.drain_queue()
        # Narrow on purpose: only replies arriving between the send and the
        # answer are filed under this account, so a sheet the *home* account
        # was already receiving cannot be captured by the borrower.
        self._scope_fetch_account_id = resolved.account_id
        try:
            if command == "wishlist":
                await self._capture_wishlist_for(
                    actions, resolved.account_id, channel_profile_id
                )
                return
            if command in ("disablelist", "antidisablelist", "serverdisablelist"):
                await self._capture_mudae_list_for(
                    actions, command, resolved, channel_profile_id
                )
                return
            if command == "listsend":
                await self._send_mudae_list_for(actions, resolved, channel_profile_id)
                return
            sheet_sets = {
                "bonus": ("bonus",),
                "sheets": ("bonus", "shop", "ov"),
                "checks": ("settings", "ov"),
                "kakera": ("bonus", "shop", "settings"),
                "invest": ("k", "kt", "lk"),
            }
            if command in sheet_sets:
                kinds = sheet_sets[command]
                missing = await self._fetch_sheet_set(actions, kinds)
                name = {"bonus": "$bonus", "invest": "$k, $kt, $lk"}.get(command, "Sheets")
                self._on_status(
                    f"{name} · {resolved.label}" + (f" · no reply to ${', $'.join(missing)}" if missing else "")
                )
                return
            if command == "lists":
                # Three different commands back to back: 1 s between each
                # reply and the next send, on top of Mudae's own cooldowns.
                await self._capture_mudae_list_for(
                    actions, "disablelist", resolved, channel_profile_id
                )
                await asyncio.sleep(_LIST_COMMAND_GAP_SEC)
                await self._capture_mudae_list_for(
                    actions, "antidisablelist", resolved, channel_profile_id
                )
                await asyncio.sleep(_LIST_COMMAND_GAP_SEC)
                await self._capture_wishlist_for(
                    actions, resolved.account_id, channel_profile_id
                )
                return
            await actions.send_command(command)
            answered = await actions.wait_for(
                lambda _snapshot, parsed: profile_kind_from_parse(parsed) == command,
                timeout=SCOPE_FETCH_TIMEOUT,
            )
            if answered is None:
                self._on_status(f"No ${command} reply from Mudae")
            else:
                self._on_status(f"${command} · {resolved.label}")
        finally:
            self._scope_fetch_account_id = ""

    async def _fetch_sheet_set(
        self,
        actions: DiscordActions,
        kinds: tuple[str, ...] = ("bonus", "shop", "ov"),
        *,
        prefix: str | None = None,
        file_as: str = "",
    ) -> list[str]:
        """Send each sheet command and wait for its reply; returns those unanswered.

        A ``$bonus`` whose second message never comes counts as unanswered.

        Without ``file_as`` the sheet goes wherever ``_on_parsed`` / the
        temporary connection's handler attributes it. With it (an alt on its
        own pool connection) each reply this waiter took is filed under that
        account directly, so it does not depend on the main's connection
        having seen both the command and the reply.
        """
        missing: list[str] = []
        for index, kind in enumerate(kinds):
            if index:
                await asyncio.sleep(_LIST_COMMAND_GAP_SEC)
            actions.drain_queue()
            await actions.send_command(kind, prefix=prefix)
            got = await actions.wait_for(
                lambda _s, p, k=kind: profile_kind_from_parse(p) == k,
                timeout=SCOPE_FETCH_TIMEOUT,
            )
            if got is None:
                missing.append(kind)
                continue
            if file_as:
                self._file_sheet(got[0], got[1], file_as)
            fields = got[1].fields
            if kind == "bonus" and not bonus_sheet_ends(fields):
                # $bonus arrives in two messages; the second carries the
                # sphere bonuses.
                rest = await actions.wait_for(
                    lambda _s, p, k=kind: profile_kind_from_parse(p) == k,
                    timeout=6.0,
                )
                if rest is None:
                    missing.append(f"{kind} (second half)")
                elif file_as:
                    self._file_sheet(rest[0], rest[1], file_as)
        return missing

    async def _capture_wishlist_for(
        self,
        actions: DiscordActions,
        account_id: str,
        channel_profile_id: str,
    ) -> None:
        """Capture the whole `$wl` listing, by DM or by paging the channel.

        Route follows Settings → Mudae direct messages; the paged route is the
        supported path when that is off, not a fallback.
        """
        from datetime import datetime, timezone

        from macro.wishlist_capture import capture_wishlist

        result = await capture_wishlist(
            actions,
            allow_dms=self._allow_mudae_dms,
            log=self._append_activity_log,
        )
        if not result.ok:
            self._on_status(result.reason or "Wishlist capture failed")
            return
        listing = MudaeWishlist.from_dict(
            {
                **result.data,
                "route": result.route,
                "fetched_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        self._mudae_wishlists.set(account_id, channel_profile_id, listing)
        self._request_persist()
        note = f"Wishlist captured — {len(listing.entries)} characters"
        if not listing.complete:
            note += f" (incomplete: {result.reason})"
        self._append_activity_log(note)
        self._on_status(note)

    async def _capture_mudae_list_for(
        self,
        actions: DiscordActions,
        command: str,
        resolved: ResolvedRunTarget,
        channel_profile_id: str,
    ) -> None:
        """Capture every page of ``$dld``, ``$adl`` or ``$sdl`` and store it.

        `$dld` and `$adl` are channel only. `$sdl` (up to 67 pages) goes by DM
        as `$sdls` when Settings → Mudae direct messages allows it, and pages
        the channel otherwise. A listing that lost a page is stored *as
        partial* — the page says so — rather than dropped, since the pages it
        did read are still the real list.
        """
        from macro.listing_capture import (
            capture_dm_listing,
            capture_paged_listing,
            page_matcher,
        )
        from mudae.parsers.antidisablelist import merge_antidisablelist_pages
        from mudae.parsers.disablelist import merge_disablelist_pages
        from mudae.parsers.serverdisablelist import (
            is_sdl_empty,
            is_serverdisablelist_message,
            merge_sdl_pages,
            parse_sdl_page,
        )
        from mudae.types import MessageKind

        if command == "serverdisablelist":
            kind, label = "sdl", "Server disablelist"
            if self._allow_mudae_dms:
                sent = "sdls"
                result = await capture_dm_listing(
                    actions,
                    command=sent,
                    label=label,
                    parse_part=parse_sdl_page,
                    has_header=is_serverdisablelist_message,
                    merge=merge_sdl_pages,
                    log=self._append_activity_log,
                    is_empty=is_sdl_empty,
                )
            else:
                sent = "sdl"
                result = await capture_paged_listing(
                    actions,
                    command=sent,
                    label=label,
                    is_page=page_matcher("serverdisablelist", MessageKind.SERVERDISABLELIST),
                    merge=merge_sdl_pages,
                    log=self._append_activity_log,
                )
        else:
            if command == "disablelist":
                kind, sent, label = "dl", "dld", "Disablelist"
                matcher = page_matcher("disablelist", MessageKind.DISABLELIST)
                merge = merge_disablelist_pages
            else:
                kind, sent, label = "adl", "adl", "Antidisablelist"
                matcher = page_matcher("antidisablelist", MessageKind.ANTIDISABLELIST)
                merge = merge_antidisablelist_pages
            result = await capture_paged_listing(
                actions,
                command=sent,
                label=label,
                is_page=matcher,
                merge=merge,
                log=self._append_activity_log,
            )
        if not result.data:
            self._on_status(result.reason or f"${sent} capture failed")
            return
        self._mudae_lists.set(
            kind,
            resolved.account_id,
            channel_profile_id,
            result.data,
            route=result.route,
            reason=result.reason,
        )
        self._request_persist()
        note = f"${sent} captured — {len(result.data.get('entries') or [])} entries"
        if not result.complete or result.reason:
            note += f" (partial: {result.reason or 'not every page was read'})"
        self._append_activity_log(note)
        self._on_status(note)

    # --- Mudae lists › Send ------------------------------------------------

    def _set_list_send_state(self, **values: Any) -> None:
        """Update what the Lists page shows about a send, from any thread."""
        self._list_send_state = {**self._list_send_state, **values}
        QMetaObject.invokeMethod(
            self, "_deliver_list_send_changed", Qt.ConnectionType.QueuedConnection
        )

    @Slot()
    def _deliver_list_send_changed(self) -> None:
        self.listSendChanged.emit()

    @Property(str, constant=False, notify=listSendChanged)
    def listSendJson(self) -> str:
        return json.dumps(self._list_send_state)

    @Slot(str, str, str, str, bool)
    def sendMudaeListPreset(
        self,
        kind: str,
        preset_id: str,
        account_id: str,
        channel_profile_id: str,
        nitro: bool,
    ) -> None:
        """Replace Mudae's list with a saved preset: clear, confirm, add back.

        Runs on the scope's pair through the same routes as a fetch. See
        `macro/list_send.py` for each step and what stops it.
        """
        if kind not in MUDAE_LIST_KINDS or self._mudae_lists.find_preset(kind, preset_id) is None:
            self._set_status("Pick a saved preset to send")
            return
        self._list_send_request = {
            "kind": kind,
            "preset_id": preset_id,
            "nitro": bool(nitro),
        }
        self._list_send_state = {
            "running": True,
            "kind": kind,
            "preset_id": preset_id,
            "progress": "starting",
            "ok": None,
            "message": "",
        }
        self.listSendChanged.emit()
        self.fetchForScope("listsend", account_id, channel_profile_id)
        if self._scope_fetch_command != "listsend":
            # The route refused it (busy, no token, …); the status line says why.
            self._list_send_state = {"running": False}
            self.listSendChanged.emit()

    async def _sdl_is_empty(self, actions: DiscordActions) -> bool | None:
        """Send `$sdl` once: ``True`` for "List empty!", ``False`` for a list,
        ``None`` when Mudae did not answer (then the send clears as usual)."""
        from macro.listing_capture import page_matcher
        from mudae.types import MessageKind

        matches = page_matcher("serverdisablelist", MessageKind.SERVERDISABLELIST)
        actions.drain_queue()
        await actions.send_command("sdl")
        found = await actions.wait_for(lambda _s, parsed: matches(parsed), timeout=15.0)
        if found is None:
            self._append_activity_log("$sdl did not answer — clearing anyway")
            return None
        return bool((found[1].fields or {}).get("empty"))

    async def _send_mudae_list_for(
        self,
        actions: DiscordActions,
        resolved: ResolvedRunTarget,
        channel_profile_id: str,
    ) -> None:
        from macro.list_commands import plan_list_commands
        from macro.list_send import (
            COMMAND_GAP_SEC,
            ListSender,
            compare_list,
            starwish_trade_rule,
        )

        request = dict(self._list_send_request)
        kind = str(request.get("kind") or "")
        account_id = resolved.account_id
        preset = self._mudae_lists.find_preset(kind, str(request.get("preset_id") or ""))
        if preset is None:
            self._set_list_send_state(running=False, ok=False, message="That preset no longer exists")
            return
        wanted = json.loads(json.dumps(preset.data))
        label = {"dl": "$dl", "adl": "$adl", "sdl": "$sdl", "wl": "$wl"}[kind]
        try:
            current_toggles = None
            if kind == "dl":
                # Toggles survive $eall, so what must flip depends on what is on
                # *now* — read it rather than trust an old fetch.
                self._set_list_send_state(progress="reading the current $dld")
                await self._capture_mudae_list_for(actions, "disablelist", resolved, channel_profile_id)
                snap = self._mudae_lists.get("dl", account_id, channel_profile_id)
                if not snap.fetched_at:
                    self._set_list_send_state(
                        running=False, ok=False,
                        message="Could not read the current $dld, so the toggles cannot be set safely",
                    )
                    return
                current_toggles = snap.data.get("toggles") or []
                await asyncio.sleep(COMMAND_GAP_SEC)

            skip_clear = False
            if kind == "sdl":
                # `$serverenableall` on an empty server disablelist gets no
                # answer at all, so ask first; "List empty!" skips the clear.
                self._set_list_send_state(progress="checking whether $sdl is empty")
                empty = await self._sdl_is_empty(actions)
                if empty:
                    skip_clear = True
                    self._append_activity_log("$sdl is empty — skipping $serverenableall")
                await asyncio.sleep(COMMAND_GAP_SEC)

            plan = plan_list_commands(kind, wanted, current_toggles=current_toggles)
            # The preset's toggles flip on; ones on but not in the preset flip off.
            toggles = [{"text": t["text"], "on": True} for t in plan.get("toggles") or [] if t.get("send")]
            toggles += [{"text": t["text"], "on": False} for t in plan.get("toggles_off") or [] if t.get("send")]
            sender = ListSender(
                actions,
                log=self._append_activity_log,
                progress=lambda text: self._set_list_send_state(progress=text),
                # Mudae's offer to trade wishlist slots for starwish slots is
                # accepted only while the wishlist keeps room for the preset.
                starwish_trade=(
                    starwish_trade_rule(
                        self._mudae_wishlists.get(account_id, channel_profile_id).wl_max,
                        len(wanted.get("entries") or []),
                        self._mudae_wishlists.get(account_id, channel_profile_id).sw_max,
                    )
                    if kind == "wl"
                    else None
                ),
            )
            self._append_activity_log(f"Sending {label} preset “{preset.name}” to {resolved.label}")
            outcome = await sender.run(
                plan,
                nitro=bool(request.get("nitro")),
                toggles=toggles,
                skip_clear=skip_clear,
            )
            if not outcome.ok:
                self._append_activity_log(f"{label} send stopped: {outcome.reason}")
                self._set_list_send_state(
                    running=False, ok=False,
                    message=f"Stopped after {len(outcome.sent)} command(s): {outcome.reason}",
                )
                return

            # The real check: read the list back and compare it with the preset.
            await asyncio.sleep(COMMAND_GAP_SEC)
            self._set_list_send_state(progress="re-reading the list to check")
            if kind == "wl":
                await self._capture_wishlist_for(actions, account_id, channel_profile_id)
                got = self._mudae_wishlists.get(account_id, channel_profile_id).to_dict()
            else:
                await self._capture_mudae_list_for(
                    actions,
                    {"dl": "disablelist", "adl": "antidisablelist", "sdl": "serverdisablelist"}[kind],
                    resolved,
                    channel_profile_id,
                )
                got = self._mudae_lists.get(kind, account_id, channel_profile_id).data
            problems = compare_list(kind, wanted, got)
            note = f"{len(outcome.sent)} command(s) sent"
            if outcome.unconfirmed:
                note += f", {len(outcome.unconfirmed)} without a tick"
            if outcome.trades:
                note += f", {len(outcome.trades)} $starwish slot trade(s)"
            if outcome.warnings:
                problems = list(problems) + outcome.warnings
            if problems:
                message = f"Sent, but the list on Mudae differs: {'; '.join(problems)} ({note})"
            else:
                message = f"Done — Mudae's {label} now matches “{preset.name}” ({note})"
            self._append_activity_log(message)
            self._on_status(message)
            self._set_list_send_state(running=False, ok=not problems, message=message)
        except Exception as exc:  # noqa: BLE001 - a send must not kill the loop
            self._set_list_send_state(running=False, ok=False, message=f"Send failed: {exc}")
            raise

    # --- Mudae lists (Advisor › Lists) ------------------------------------

    def _mudae_list_source_label(self, account_id: str, channel_profile_id: str) -> str:
        resolved = resolve_scope_target(
            self._accounts,
            self._profiles,
            self._presets,
            self._targets,
            account_id,
            channel_profile_id,
        )
        return resolved.label if resolved is not None else ""

    def _current_mudae_list(
        self, kind: str, account_id: str, channel_profile_id: str
    ) -> tuple[dict[str, Any], str]:
        """The latest capture of ``kind`` for the pair, and when it was taken."""
        if kind == "wl":
            listing = self._mudae_wishlists.get(account_id, channel_profile_id)
            return listing.to_dict(), listing.fetched_at
        snap = self._mudae_lists.get(kind, account_id, channel_profile_id)
        return snap.data, snap.fetched_at

    @Slot(str, str, result=str)
    def mudaeListsFor(self, account_id: str, channel_profile_id: str) -> str:
        """Everything Advisor › Lists draws for one pair.

        ``current`` is that pair's latest capture of each list; ``presets`` are
        the saved copies, global per list type.
        """
        current: dict[str, Any] = {}
        for kind in ("dl", "adl", "sdl"):
            snap = self._mudae_lists.get(kind, account_id, channel_profile_id)
            current[kind] = {
                **snap.data,
                "fetched_at": snap.fetched_at,
                "reason": snap.reason,
                "captured": bool(snap.fetched_at),
            }
        listing = self._mudae_wishlists.get(account_id, channel_profile_id)
        current["wl"] = {
            "owner": listing.owner,
            "wl_used": listing.wl_used,
            "wl_max": listing.wl_max,
            "sw_used": listing.sw_used,
            "sw_max": listing.sw_max,
            "complete": listing.complete,
            "route": listing.route,
            "fetched_at": listing.fetched_at,
            "captured": bool(listing.fetched_at),
            "entries": [
                {
                    "name": entry["name"],
                    "starwish": bool(entry.get("starwish")),
                    "locked": bool(entry.get("locked")),
                    "kakera_wish": bool(entry.get("kakera_wish")),
                    "owned": bool(entry.get("owned")),
                    "server_disabled": bool(entry.get("server_disabled")),
                    "sphere_percent": entry.get("sphere_percent"),
                }
                for entry in listing.entries
            ],
        }
        presets = {
            kind: [preset.to_dict() for preset in self._mudae_lists.presets.get(kind, [])]
            for kind in MUDAE_LIST_KINDS
        }
        return json.dumps(
            {
                "current": current,
                "presets": presets,
                "gamemode": self._server_gamemode(channel_profile_id),
                "fetching": self._scope_fetch_command,
                "allow_dms": self._allow_mudae_dms,
                "scoped_ready": bool(scope_key(account_id, channel_profile_id)),
            }
        )

    def _server_gamemode(self, channel_profile_id: str) -> int | None:
        """The channel's `$settings` gamemode, or ``None`` when never read.

        Gamemode 2 changes what `$disable` / `$antidisable` do (disabling a
        series enables as many characters, within `$limroul`), so the Lists
        page warns before sending `$dl` / `$adl` there. Unknown means no warning.
        """
        found = self._profiles.find_channel_by_profile_id(channel_profile_id)
        if found is None:
            return None
        try:
            value = (found[1].settings or {}).get("gamemode")
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    @Slot(str, str, str, str, result=str)
    def saveMudaeListPreset(
        self, kind: str, name: str, account_id: str, channel_profile_id: str
    ) -> str:
        """Save the pair's latest capture of ``kind`` as a named preset.

        Returns the new preset's id, or "" when there was nothing to save.
        """
        if kind not in MUDAE_LIST_KINDS:
            return ""
        data, fetched_at = self._current_mudae_list(kind, account_id, channel_profile_id)
        if not fetched_at:
            self._set_status("Fetch the list first — there is nothing to save yet")
            return ""
        preset = self._mudae_lists.save_preset(
            kind,
            name,
            data,
            account_id=account_id,
            channel_profile_id=channel_profile_id,
            source_label=self._mudae_list_source_label(account_id, channel_profile_id),
        )
        if preset is None:
            return ""
        self._persist()
        self.mudaeListsChanged.emit()
        return preset.id

    @Slot(str, str, result=str)
    def createMudaeListPreset(self, kind: str, name: str) -> str:
        """A blank preset of ``kind``, to be filled by hand. Returns its id."""
        if kind not in MUDAE_LIST_KINDS:
            return ""
        preset = self._mudae_lists.save_preset(kind, name, {})
        if preset is None:
            return ""
        self._mudae_list_edited()
        return preset.id

    def _mudae_list_edited(self) -> None:
        self._persist()
        self.mudaeListsChanged.emit()

    @Slot(str, str, str, result=str)
    def applyMudaeListInput(self, kind: str, preset_id: str, text: str) -> str:
        """The Add box: names, `$toggle…` and `$wish…`/`$sw…` commands.

        Returns ``{added, updated, toggles, ignored}`` as JSON for the note
        under the box. See `macro/list_input.py` for what is understood.
        """
        summary = self._mudae_lists.apply_input(kind, preset_id, text)
        if summary["added"] or summary["updated"] or summary["toggles"]:
            self._mudae_list_edited()
        return json.dumps(summary)

    @Slot(str, str, int)
    def removeMudaeListEntry(self, kind: str, preset_id: str, index: int) -> None:
        if self._mudae_lists.remove_entry(kind, preset_id, index):
            self._mudae_list_edited()

    @Slot(str, str, int, str, result=bool)
    def renameMudaeListEntry(self, kind: str, preset_id: str, index: int, name: str) -> bool:
        ok = self._mudae_lists.rename_entry(kind, preset_id, index, name)
        if ok:
            self._mudae_list_edited()
        return ok

    @Slot(str, str, int, int)
    def moveMudaeListEntryTo(self, kind: str, preset_id: str, source: int, target: int) -> None:
        """Drag and drop: row ``source`` ends up at index ``target``."""
        if self._mudae_lists.move_entry_to(kind, preset_id, source, target):
            self._mudae_list_edited()

    @Slot(str, str, str, bool)
    def setMudaeListToggle(self, kind: str, preset_id: str, command: str, on: bool) -> None:
        if self._mudae_lists.set_toggle(kind, preset_id, command, on):
            self._mudae_list_edited()

    @Slot(str, str, str, str)
    def setMudaeListCount(self, kind: str, preset_id: str, field_name: str, text: str) -> None:
        """An optional hand-typed figure (`$adl` characters, `$dl` totals); blank clears it."""
        if self._mudae_lists.set_count(kind, preset_id, field_name, text):
            self._mudae_list_edited()

    @Slot(str, str, int, str, bool)
    def setMudaeListEntryFlag(
        self, kind: str, preset_id: str, index: int, flag: str, value: bool
    ) -> None:
        if self._mudae_lists.set_entry_flag(kind, preset_id, index, flag, value):
            self._mudae_list_edited()

    @Slot(str, str, int)
    def removeMudaeListToggle(self, kind: str, preset_id: str, index: int) -> None:
        if self._mudae_lists.remove_toggle(kind, preset_id, index):
            self._mudae_list_edited()

    @Slot(str, str, str, str, result=str)
    def mudaeListCommands(
        self, kind: str, preset_id: str, account_id: str, channel_profile_id: str
    ) -> str:
        """The commands that rebuild a list, for the Copy command popup.

        ``preset_id`` "live" means the pair's latest capture. For a saved
        `$dl` preset the toggle commands are worked out against the pair's last
        fetch — a toggle flips, so only the ones that must change are sent —
        and listed with a warning when there is no fetch to compare with.
        See `macro/list_commands.py`; the macro will send these same commands.
        """
        from macro.list_commands import plan_list_commands

        if kind not in MUDAE_LIST_KINDS:
            return json.dumps({"error": "Unknown list", "regular": [], "nitro": []})
        current_toggles = None
        if preset_id == "live":
            data, _fetched = self._current_mudae_list(kind, account_id, channel_profile_id)
            # The capture *is* this server's state: its toggles are on.
            if kind == "dl":
                current_toggles = data.get("toggles") or []
        else:
            preset = self._mudae_lists.find_preset(kind, preset_id)
            if preset is None:
                return json.dumps({"error": "That preset no longer exists", "regular": [], "nitro": []})
            data = preset.data
            if kind == "dl":
                snap = self._mudae_lists.get("dl", account_id, channel_profile_id)
                if snap.fetched_at:
                    current_toggles = snap.data.get("toggles") or []
        payload = plan_list_commands(kind, data, current_toggles=current_toggles)
        if kind == "dl" and current_toggles is not None:
            payload.setdefault("notes", []).append(
                "Toggles are compared with the last $dld fetch of this server."
            )
        return json.dumps(payload)

    @Slot(str, str, str)
    def renameMudaeListPreset(self, kind: str, preset_id: str, name: str) -> None:
        if self._mudae_lists.rename_preset(kind, preset_id, name):
            self._persist()
            self.mudaeListsChanged.emit()

    @Slot(str, str)
    def deleteMudaeListPreset(self, kind: str, preset_id: str) -> None:
        if self._mudae_lists.delete_preset(kind, preset_id):
            self._persist()
            self.mudaeListsChanged.emit()

    def _start_temporary_scope_fetch(
        self,
        command: str,
        resolved: ResolvedRunTarget,
        channel_profile_id: str,
    ) -> None:
        thread = threading.Thread(
            target=self._temporary_scope_fetch_main,
            args=(command, resolved, channel_profile_id),
            name="scope-fetch",
            daemon=True,
        )
        self._scope_fetch_thread = thread
        thread.start()

    def _temporary_scope_fetch_main(
        self,
        command: str,
        resolved: ResolvedRunTarget,
        channel_profile_id: str,
    ) -> None:
        """A connection that exists only for the length of one command.

        Deliberately *not* a Run session: its own loop and monitor, no engine,
        no roll cycle, no `$p`/`$daily` loops, and none of the run recorders.
        Nothing it sees is written to the kakera, key, sphere, minigame or
        chaos logs, and nothing reaches the Run feed — a one-command
        connection is not a session, and it must not leave one's footprints.
        """
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        monitor: ChannelMonitor | None = None
        try:
            channel_id = self._parse_int(resolved.discord_channel_id, "channel ID")
            holder: dict[str, DiscordActions] = {}

            def on_parsed(snapshot: MudaeMessageSnapshot, parsed: ParseResult) -> None:
                self._on_temporary_parsed(
                    holder["actions"], resolved.account_id, snapshot, parsed
                )

            monitor = ChannelMonitor(
                token=resolved.token,
                channel_id=channel_id,
                on_status=self._on_status,
                on_parsed=on_parsed,
                allow_mudae_dms=self._allow_mudae_dms,
            )
            actions = DiscordActions(monitor)
            holder["actions"] = actions

            async def runner() -> None:
                assert monitor is not None
                self._on_status(f"Connecting to {resolved.label}…")
                if not await monitor.start_background():
                    self._on_status(
                        f"Discord refused the token for {resolved.label} — paste a new one on Accounts"
                        if monitor.login_refused
                        else f"Could not reach {resolved.label}"
                    )
                    return
                try:
                    await self._run_scope_command(
                        actions, command, resolved, channel_profile_id
                    )
                finally:
                    await monitor.stop_background()

            loop.run_until_complete(runner())
        except Exception as exc:  # noqa: BLE001 - a fetch must not kill the app
            self._on_status(f"Fetch failed: {exc}")
        finally:
            try:
                loop.close()
            finally:
                self._end_scope_fetch()

    def _on_temporary_parsed(
        self,
        actions: DiscordActions,
        account_id: str,
        snapshot: MudaeMessageSnapshot,
        parsed: ParseResult,
    ) -> None:
        """A temporary connection's parse handler — narrow by design.

        Two things happen and no more: the waiter is fed, and a parsed sheet is
        filed under the account the fetch was for. Everything `_on_parsed`
        additionally does — the live feed, kakera/key/sphere/chaos recording,
        macro state — belongs to a *run*, and this is not one.
        """
        actions.feed(snapshot, parsed)
        self._file_sheet(snapshot, parsed, account_id)

    def _file_sheet(
        self,
        snapshot: MudaeMessageSnapshot,
        parsed: ParseResult,
        account_id: str,
    ) -> None:
        """File a parsed sheet reply under ``account_id`` (any thread)."""
        profile_kind = profile_kind_from_parse(parsed)
        if not profile_kind:
            return
        payload = json.dumps(
            {
                "discord_channel_id": snapshot.channel_id,
                "kind": profile_kind,
                "fields": profile_fields_from_parse(parsed, profile_kind),
                "summary": parsed.summary,
                "guild_id": snapshot.guild_id,
                "guild_name": snapshot.guild_name,
                "channel_name": snapshot.channel_name,
                "account_id": account_id,
            }
        )
        QMetaObject.invokeMethod(
            self,
            "_deliver_profile_update",
            Qt.ConnectionType.QueuedConnection,
            Q_ARG(str, payload),
        )

    def _default_fetch_scope(self) -> tuple[str, str]:
        """The pair a fetch means when the caller did not name one.

        The Run target while a session holds it, the active selections
        otherwise — which is what the old Servers-page buttons always meant.
        """
        account_id = self._run_account_id or self._accounts.active_account_id
        channel = self._profiles.active_channel()
        channel_profile_id = self._run_channel_profile_id or (
            channel.id if channel else ""
        )
        return account_id, channel_profile_id

    @Slot()
    def fetchMudaeWishlist(self) -> None:
        account_id, channel_profile_id = self._default_fetch_scope()
        self.fetchForScope("wishlist", account_id, channel_profile_id)

    @Slot()
    def fetchSettings(self) -> None:
        account_id, channel_profile_id = self._default_fetch_scope()
        self.fetchForScope("settings", account_id, channel_profile_id)

    @Slot()
    def fetchBonus(self) -> None:
        account_id, channel_profile_id = self._default_fetch_scope()
        self.fetchForScope("bonus", account_id, channel_profile_id)

    @Slot()
    def fetchShop(self) -> None:
        account_id, channel_profile_id = self._default_fetch_scope()
        self.fetchForScope("shop", account_id, channel_profile_id)

    @Slot(str, result=str)
    def formatMudaeCharacterList(self, text: str) -> str:
        return format_mudae_character_list(text)

    @Slot(str, result=str)
    def parseMudaeCharacterListJson(self, text: str) -> str:
        names = extract_character_names(text)
        return json.dumps({"names": names, "count": len(names), "formatted": "$".join(names)})

    @Slot(str)
    def copyToClipboard(self, text: str) -> None:
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)

    @Slot(result=str)
    def importLegacyConfig(self) -> str:
        from gui.import_legacy import import_legacy_config

        message = import_legacy_config(
            self._accounts,
            self._profiles,
            self._presets,
            self._targets,
        )
        self._sync_initial_target()
        self._apply_active_preset_to_engine()
        self._notify_config()
        self._persist()
        self._set_status(message)
        return message

    @Slot()
    def shutdown(self) -> None:
        self._persist()
        self.disconnect()

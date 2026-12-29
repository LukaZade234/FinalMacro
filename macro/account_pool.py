"""The alts' connections, alongside the main's run.

Each alt gets its own Discord gateway in the main's run channel. Claim and
kakera windows are seconds long, and button clicks need a live gateway
session, so the one-connection token switching used for ``$p``/``$daily`` is
not fast enough here.

The pool owns, per alt: the monitor, a ``DiscordActions`` fed only by that
alt's monitor, and the alt's own ``AccountState``. Every alt's commands go
through the channel's :class:`~macro.turns.ChannelCoordinator` lane, as do
the main's while alts are running, so no two accounts' commands or reply
waits overlap.

Alt connections are narrow, like the temporary fetch connection: they feed
their own waiter and nothing else. The main's monitor already records every
roll for the Run feed and the logs; an alt seeing the same messages must not
record them a second time.

**Staying connected.** Each alt has a keeper task (:meth:`AccountPool._keep`)
that connects it, notices when its gateway drops, and reconnects it with
growing pauses until it is back. Nothing the main does waits for a keeper: an
alt that isn't up is simply not in the turn order. One that comes up after the
session's ``$tu`` round reads its own ``$tu`` before it may act, and its
once-a-day steps wait for the end of the batch (:meth:`AccountPool.take_late`).
"""

from __future__ import annotations

import asyncio
import time
import datetime as dt
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from macro.actions import is_harem_parse_result, is_ohu_parse_result
from macro.alt_rules import AltRules, tier_of
from macro.config import MacroConfig
from macro.live_clock import remaining_minutes
from macro.state import AccountState
from macro.transfers import TransferParty, TransferResult, Transfers
from macro.tu_apply import apply_tu_fields
from macro.turns import ChannelCoordinator
from mudae.parsers.ohu import parse_sphere_stock
from mudae.parsers.transfers import KIND_KAKERA, KIND_SPHERES
from mudae.types import MessageKind
from mudae.macro_activity import enter_macro_activity

# One connection attempt.
CONNECT_TIMEOUT_SEC = 45.0
# How long ``start`` waits for the first attempts, so the usual "2/2 connected"
# is known straight away. A slower alt goes on connecting by itself.
START_WAIT_SEC = 10.0
# The one place the main waits: the force-divorce farm decides about 3 s after
# the hourly reconnect whether an alt can claim this cycle, just as the alts
# are coming up. Judging without them would skip that hour's alt cycles.
FARM_WAIT_SEC = 5.0
# The farm counts an alt's claim and ``$rt`` as slots, so it asks an alt whose
# last ``$tu`` is older than this. The session start then doesn't ask again.
FARM_READ_MAX_AGE_SEC = 600.0
JUST_READ_SEC = 60.0
# How often a keeper looks at its gateway, and how long a drop may last before
# it steps in: discord.py resumes most drops itself within a moment.
LINK_POLL_SEC = 1.0
RESUME_GRACE_SEC = 3.0
# Pauses between failed attempts; the last one repeats.
RETRY_PAUSES_SEC = (10.0, 20.0, 40.0, 80.0, 120.0)
# A connection shorter than this counts as another failed attempt, so one that
# drops as soon as it is up is not reopened in a tight loop.
STABLE_SEC = 60.0

# ``AltSession.link``: the state of the alt's connection. Kept apart from
# ``status`` (what the alt is doing), which every action saves and restores.
LINK_OFF = "off"
LINK_CONNECTING = "connecting"
LINK_SYNCING = "reading $tu"
LINK_UP = "up"
LINK_SILENT = "no answer from Mudae"
LINK_DOWN = "offline"
LINK_STANDBY = "standby"
LINK_NO_TOKEN = "no token"
LINK_REFUSED = "token refused"
TU_REPLY_TIMEOUT_SEC = 12.0
# An alt's own $tu, sent again after each wait: a command that hits a rate limit
# or that Mudae just missed normally works a moment later.
TU_WAITS_SEC = (3.0, 3.0, 6.0)
# A single try, for an alt that was silent before. Replies can take 4 s.
TU_WAITS_SILENT_SEC = (4.0,)
# After that, more tries while the main rolls: 1, 3 and 5 minutes in. Then the
# alt sits out until the next rolls refresh.
SILENT_RETRY_SEC = (60.0, 120.0, 120.0)
# Mudae answers $mmk= at once when there is a harem and stays silent when
# there is none, so a quiet wait this long means "empty", not "lost".
HAREM_SILENCE_SEC = 5.0
# Between two of one alt's own commands. Mudae drops a command sent straight
# after the same account's last one ($tu then $mmk= on Fetch; $tu then $givek).
# The channel lane already spaces different accounts.
OWN_COMMAND_GAP_SEC = 1.5

# An alt switched off mid-run gets this long to finish what it is doing.
LEAVE_WAIT_SEC = 60.0

# Called as make_monitor(token, channel_id, on_parsed) → a ChannelMonitor-like
# object with start_background / stop_background / get_own_user_id /
# get_own_usernames / is_connected.
MonitorFactory = Callable[[str, int, Callable[[Any, Any], None]], Any]
ActionsFactory = Callable[[Any], Any]


@dataclass
class AltSpec:
    account_id: str
    name: str
    token: str
    rules: AltRules
    config: MacroConfig


@dataclass
class AltSession:
    spec: AltSpec
    monitor: Any = None
    actions: Any = None
    state: AccountState = field(default_factory=AccountState)
    link: str = LINK_OFF
    status: str = "watching"
    # Came up after the session's $tu round: its start-of-day steps are still
    # to be offered (``AccountPool.take_late``).
    late: bool = False
    keeper: asyncio.Task[None] | None = None
    # Switched off mid-run: takes nothing new, finishes what it is doing.
    leaving: bool = False
    # Set once the first connection attempt has ended, either way.
    first_try: asyncio.Event = field(default_factory=asyncio.Event)
    # Connected, but Mudae doesn't answer it: local "HH:MM" it started, the
    # task that keeps asking, and the "HH:MM" of its next try ("" = none left).
    silent_since: str = ""
    silent_task: asyncio.Task[None] | None = None
    next_try: str = ""
    # Local "HH:MM" its connection was lost or first failed.
    down_since: str = ""
    user_id: int | None = None
    # The alt's Discord *username*, as its own $tu opens with it. Transfer
    # prompts use the same name ("**lukijade**, do you really want to give …"),
    # never the display name ("you guys played sekiro?").
    mudae_name: str = ""
    # Page 1 of the alt's ``$mmk=`` (most valuable first), for passing
    # characters by hand: [{"name", "kakera"}]. ``harem_pages`` is how many
    # pages the whole harem has.
    harem: list[dict[str, Any]] = field(default_factory=list)
    harem_pages: int | None = None
    # When the last Fetch ran (UTC "HH:MM:SS") and what it read.
    fetched_at: str = ""
    fetched_from: list[str] = field(default_factory=list)
    # Its own $bonus is stored for the run channel and applied to ``state``.
    # Until then it takes no trigger (macro/alt_readiness.py).
    ready: bool = False
    not_ready: str = "$bonus not read"
    # Kakera earned clicking the main's rolls this session.
    kakera_from_main_rolls: int = 0
    # monotonic time of this alt's last command (``AccountPool.own_gap``).
    last_command_at: float = 0.0
    # When its last answered ``$tu`` came (monotonic; ``None``: never).
    read_at: float | None = None
    # Characters claimed on the main's rolls, waiting for the batch-end $give.
    claimed_for_main: list[str] = field(default_factory=list)

    @property
    def account_id(self) -> str:
        return self.spec.account_id

    @property
    def connected(self) -> bool:
        """May act right now. False from the moment the gateway drops."""
        return self.link == LINK_UP and bool(getattr(self.monitor, "is_connected", True))

    @property
    def link_text(self) -> str:
        if self.connected:
            return self.status
        return LINK_DOWN if self.link in (LINK_UP, LINK_SILENT) else self.link

    @property
    def alive(self) -> bool:
        """Its gateway is up, whether or not Mudae answers it."""
        return self.link in (LINK_UP, LINK_SILENT) and bool(
            getattr(self.monitor, "is_connected", True)
        )

    def notice(self) -> dict[str, str]:
        """The Run page's box for an alt that can't help right now, or {}."""
        if self.link == LINK_REFUSED:
            return {
                "tone": "bad",
                "title": "Discord refused its token",
                "detail": "Paste a new one on Accounts.",
                "action": "accounts",
            }
        if self.link == LINK_SILENT and self.alive:
            when = (
                f"Tries again at {self.next_try}."
                if self.next_try
                else "Sits out until the next rolls refresh."
            )
            return {
                "tone": "warn",
                "title": f"no answer since {self.silent_since}",
                "detail": f"{when} The main carries on.",
            }
        if self.link_text == LINK_DOWN:
            since = f"Since {self.down_since}. " if self.down_since else ""
            return {
                "tone": "mute",
                "title": "offline · reconnecting",
                "detail": f"{since}The main carries on.",
            }
        return {}

    def names(self) -> list[str]:
        names = [self.mudae_name, *self.state.own_usernames]
        return [n for n in dict.fromkeys(names) if n]

    def snapshot(self, turn: int) -> dict[str, Any]:
        """What the Run page's alts block shows for this alt."""
        st = self.state
        return {
            "account_id": self.account_id,
            "name": self.spec.name,
            "turn": turn,
            "tier": tier_of(self.spec.rules),
            "connected": self.connected,
            "status": self.link_text,
            "notice": self.notice(),
            "claim_available": st.claim_available,
            "claim_cooldown_minutes": st.claim_cooldown_minutes,
            "power_percent": st.power_percent,
            "power_max_percent": st.power_max_percent,
            "dk_stock": st.dk_stock,
            "dk_next_minutes": st.dk_next_minutes,
            "rt_available": st.rt_available,
            "rt_next_minutes": st.rt_next_minutes,
            "rolls_left": st.rolls_left,
            "kakera_stock": st.kakera_stock,
            "sphere_stock": st.sphere_stock,
            "minigames_left": st.minigames_left,
            "daily_available": st.daily_available,
            "ready": self.ready,
            "not_ready": "" if self.ready else self.not_ready,
            "power_cost": st.kakera_base_cost,
            "kakera_from_main_rolls": self.kakera_from_main_rolls,
            "claimed_for_main": list(self.claimed_for_main),
        }


def _clock_text(ahead: float = 0.0) -> str:
    """Local "HH:MM", ``ahead`` seconds from now (the feed's clock is local)."""
    return (dt.datetime.now() + dt.timedelta(seconds=ahead)).strftime("%H:%M")


class AccountPool:
    def __init__(
        self,
        coordinator: ChannelCoordinator,
        *,
        make_monitor: MonitorFactory,
        make_actions: ActionsFactory,
        log: Callable[[str], None] | None = None,
        on_change: Callable[[], None] | None = None,
        keeper_sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ) -> None:
        self._keeper_sleep = keeper_sleep
        # The main's session has had its $tu round (``refresh_all``) and its
        # batch isn't over: an alt coming up now reads its own $tu.
        self._session_open = False
        # The main is disconnected between sessions (notification mode).
        self._standby = False
        self._stopped = False
        self._syncing = asyncio.Lock()
        self.coordinator = coordinator
        self._make_monitor = make_monitor
        self._make_actions = make_actions
        self._log = log or (lambda _t: None)
        self._on_change = on_change or (lambda: None)
        self.sessions: dict[str, AltSession] = {}
        self._main: TransferParty | None = None
        self._main_names: Callable[[], list[str]] = lambda: []
        # This session's transfers, newest last, for Alts › Ledger.
        self.transfer_log: list[dict[str, Any]] = []
        # macro/alt_ledger.py: daily totals, transfers and pending gives on
        # disk. None (tests, previews) keeps everything in memory.
        self.ledger: Any = None

    # ---- lifecycle -------------------------------------------------------

    async def start(self, specs: list[AltSpec], channel_id: int) -> int:
        """Connect every alt in ``specs``; returns how many are up.

        The turn order is ``specs``' order. An alt that isn't connected is
        left out of the order, so a trigger is never handed to an account that
        cannot act on it; its keeper goes on trying.
        """
        self._stopped = False
        for spec in specs:
            self.sessions[spec.account_id] = self._build(spec, channel_id)
        sessions = list(self.sessions.values())
        for session in sessions:
            self._start_keeper(session)
        await self.first_tries(START_WAIT_SEC)
        up = sum(1 for s in sessions if s.connected)
        self._log(f"Alts: {up}/{len(specs)} connected")
        self._on_change()
        return up

    async def sync(self, specs: list[AltSpec], channel_id: int) -> list[str]:
        """Match a running pool to ``specs``; returns the accounts it added.

        New alts connect in the background, alts no longer listed finish what
        they are doing and disconnect, one with a new token connects again with
        it, and the turn order follows ``specs``. The main waits for none of it.
        """
        async with self._syncing:
            if self._stopped:
                return []
            wanted = {spec.account_id: spec for spec in specs}
            pending: dict[str, list[str]] = {}
            for acc, session in list(self.sessions.items()):
                spec = wanted.get(acc)
                if spec is not None and spec.token == session.spec.token:
                    session.spec = spec
                    continue
                self._log(
                    f"Alts: {session.spec.name} "
                    + ("switched off — disconnecting" if spec is None else "has a new token — connecting again")
                )
                session.leaving = True
                self._sync_order()
                end = time.monotonic() + LEAVE_WAIT_SEC
                while session.connected and session.status != "watching" and time.monotonic() < end:
                    await self._keeper_sleep(LINK_POLL_SEC)
                pending[acc] = session.claimed_for_main
                await self._shut(session, LINK_OFF)
                if self._stopped:
                    return []
                self.sessions.pop(acc, None)
            added: list[AltSession] = []
            for spec in specs:
                if spec.account_id not in self.sessions:
                    session = self._build(spec, channel_id)
                    session.claimed_for_main = pending.get(spec.account_id, [])
                    self.sessions[spec.account_id] = session
                    added.append(session)
            ordered = {acc: self.sessions[acc] for acc in wanted}
            self.sessions.clear()
            self.sessions.update(ordered)
            self._sync_order()
            for session in added:
                if self._standby and session.spec.token.strip():
                    session.link = LINK_STANDBY  # comes up with the main
                    continue
                self._log(f"Alts: {session.spec.name} connecting…")
                self._start_keeper(session)
            self._on_change()
            return [s.account_id for s in added]

    def _build(self, spec: AltSpec, channel_id: int) -> AltSession:
        session = AltSession(spec=spec)
        holder: dict[str, Any] = {}

        def on_parsed(snapshot: Any, parsed: Any) -> None:
            actions = holder.get("actions")
            if actions is not None:
                actions.feed(snapshot, parsed)

        session.monitor = self._make_monitor(spec.token, int(channel_id), on_parsed)
        # Pair replies only with what this alt sends itself. Otherwise its own
        # connection also sees the "$wa" it typed (and everyone else's) and
        # hangs it on whatever Mudae says next.
        enter_macro_activity(session.monitor)
        # This pool reconnects it; its own sends and clicks only wait.
        session.monitor.managed = True
        session.actions = self._make_actions(session.monitor)
        holder["actions"] = session.actions
        session.actions.set_lane(
            self.coordinator,
            spec.account_id,
            session.names,
        )
        return session

    # ---- keeping each alt connected --------------------------------------

    def _start_keeper(self, session: AltSession) -> None:
        if session.keeper is not None and not session.keeper.done():
            return
        if not session.spec.token.strip():
            session.link = LINK_NO_TOKEN
            session.first_try.set()
            self._log(f"Alts: {session.spec.name} has no token — left out")
            return
        self._set_link(session, LINK_CONNECTING)
        session.keeper = asyncio.get_running_loop().create_task(
            self._keep(session), name=f"alt-keeper-{session.spec.name}"
        )

    async def _keep(self, session: AltSession) -> None:
        """Connect one alt and keep it connected until cancelled."""
        name = session.spec.name
        fails = 0
        down_since: float | None = None  # None: never up, and no failure logged yet
        while True:
            opened = await self._open(session)
            if opened:
                await self._came_up(session)
                if down_since is not None:
                    self._log(
                        f"Alts: {name} is connected again "
                        f"(offline {time.monotonic() - down_since:.0f}s)"
                    )
            session.first_try.set()
            if opened:
                up_at = time.monotonic()
                await self._until_dropped(session)
                down_since = time.monotonic()
                await self._end_silent_tries(session)
                session.down_since = _clock_text()
                self._set_link(session, LINK_DOWN)
                self._log(f"Alts: {name} lost its connection — reconnecting")
                if down_since - up_at >= STABLE_SEC:
                    fails = 0
                    continue
            elif getattr(session.monitor, "login_refused", False):
                self._set_link(session, LINK_REFUSED)
                self._log(
                    f"Alts: {name} — Discord refused its token. Paste a new one on Accounts"
                )
                return
            else:
                self._set_link(session, LINK_DOWN)
                if down_since is None:
                    down_since = time.monotonic()
                    session.down_since = _clock_text()
                if fails == 0:
                    why = str(getattr(session.monitor, "last_transport_error", "") or "")
                    self._log(
                        f"Alts: {name} could not connect"
                        + (f" ({why})" if why else "")
                        + " — left out until it does"
                    )
            pause = RETRY_PAUSES_SEC[min(fails, len(RETRY_PAUSES_SEC) - 1)]
            fails += 1
            await self._keeper_sleep(pause)

    async def _open(self, session: AltSession) -> bool:
        """One attempt at a fresh gateway; True when it is ready."""
        monitor = session.monitor
        # A dropped client may still be alive and retrying: replace it.
        connect = getattr(monitor, "force_reconnect", None) or monitor.start_background
        ready = False
        try:
            ready = bool(await asyncio.wait_for(connect(), CONNECT_TIMEOUT_SEC))
        except Exception as exc:  # noqa: BLE001 - one alt must not stop the others
            monitor.last_transport_error = f"{type(exc).__name__}: {exc}"
        if not ready:
            # A gateway still coming up must not linger unseen.
            await self._close(session)
        return ready

    async def _came_up(self, session: AltSession) -> None:
        session.user_id = session.monitor.get_own_user_id()
        session.state.own_usernames = list(session.monitor.get_own_usernames() or [])
        session.state.own_user_ids = [session.user_id] if session.user_id is not None else []
        if self._session_open:
            # It missed the session's $tu round, or things while it was away.
            # Not in the turn order until it knows its claim and power.
            session.late = True
            self._set_link(session, LINK_SYNCING)
            try:
                # Its queue is left alone: an action cut short by the drop may
                # still be waiting on a reply there.
                answered = await self._ask_tu(session, drain=False)
            except Exception as exc:  # noqa: BLE001 - the keeper must go on
                self._log(f"Alts: {session.spec.name} $tu failed ({exc})")
                answered = False
            if not answered and not session.actions.maintenance.pending:
                self._went_silent(session)
                return
        self._set_link(session, LINK_UP)

    # ---- connected, but Mudae doesn't answer -----------------------------

    def _went_silent(self, session: AltSession) -> None:
        """Every try of its ``$tu`` went unanswered: out of the turn order, and
        asked again in the background while the session lasts."""
        name = session.spec.name
        if session.silent_since:
            self._log(f"Alts: {name} — still no answer (since {session.silent_since})")
        else:
            session.silent_since = _clock_text()
            self._log(f"Alts: {name} — no answer to $tu, trying again while the main rolls")
        session.next_try = ""
        self._set_link(session, LINK_SILENT)
        if session.silent_task is not None:
            session.silent_task.cancel()  # a leftover from the session before
        if self._session_open:
            session.next_try = _clock_text(SILENT_RETRY_SEC[0])
            session.silent_task = asyncio.get_running_loop().create_task(self._silent_tries(session))

    async def _silent_tries(self, session: AltSession) -> None:
        for i, pause in enumerate(SILENT_RETRY_SEC):
            session.next_try = _clock_text(pause)
            self._on_change()
            await self._keeper_sleep(pause)
            if session.link != LINK_SILENT:
                return  # asked from elsewhere, or its connection went
            if not self._session_open:
                break
            try:
                answered = session.alive and await self._ask_tu(
                    session, drain=False, waits=TU_WAITS_SILENT_SEC
                )
            except Exception as exc:  # noqa: BLE001 - the next try may work
                self._log(f"Alts: {session.spec.name} $tu failed ({exc})")
                answered = False
            if answered:
                session.late = True  # its once-a-day steps: at the batch end
                return
        session.next_try = ""
        if session.link == LINK_SILENT and self._session_open:
            self._log(f"Alts: {session.spec.name} — still no answer, sits out until the next rolls refresh")
        self._on_change()

    async def _end_silent_tries(self, session: AltSession) -> None:
        task, session.silent_task = session.silent_task, None
        session.next_try = ""
        if task is not None and not task.done():
            task.cancel()
            await asyncio.wait({task}, timeout=0.5)

    async def _until_dropped(self, session: AltSession) -> None:
        """Returns once the gateway has been down for :data:`RESUME_GRACE_SEC`."""
        down = 0.0
        while True:
            await self._keeper_sleep(LINK_POLL_SEC)
            if getattr(session.monitor, "is_connected", True):
                if down:
                    self._on_change()
                down = 0.0
                continue
            if not down:
                self._on_change()  # the Run page shows it offline already
            down += LINK_POLL_SEC
            if down >= RESUME_GRACE_SEC:
                return

    def _set_link(self, session: AltSession, link: str) -> None:
        session.link = link
        self._sync_order()
        self._on_change()

    async def _close(self, session: AltSession) -> None:
        try:
            await session.monitor.stop_background()
        except Exception:  # noqa: BLE001
            pass

    async def _shut(self, session: AltSession, link: str) -> None:
        """Stop the keeper, then the gateway, whatever state it is in."""
        keeper, session.keeper = session.keeper, None
        while keeper is not None and not keeper.done():
            # Asked again until it ends: closing a gateway swallows one cancel
            # (``ChannelMonitor.stop_background``).
            keeper.cancel()
            await asyncio.wait({keeper}, timeout=0.5)
        await self._end_silent_tries(session)
        if session.link in (LINK_NO_TOKEN, LINK_REFUSED) and link == LINK_STANDBY:
            return  # nothing to bring back next session
        session.link = link
        await self._close(session)

    async def own_gap(self, session: AltSession) -> None:
        """Wait until :data:`OWN_COMMAND_GAP_SEC` after this alt's last command."""
        wait = OWN_COMMAND_GAP_SEC - (time.monotonic() - session.last_command_at)
        if wait > 0:
            await asyncio.sleep(wait)

    def _sync_order(self) -> None:
        self.coordinator.set_alt_order(
            acc for acc, s in self.sessions.items() if s.link == LINK_UP and not s.leaving
        )

    async def stop(self) -> None:
        self._stopped = True
        self._session_open = False
        await asyncio.gather(*(self._shut(s, LINK_OFF) for s in self.sessions.values()))
        self.coordinator.set_alt_order([])
        self.sessions.clear()
        self._on_change()

    # ---- notification mode follows the main ------------------------------

    async def release_for_notifications(self) -> None:
        """The main disconnected between sessions: the alts do too."""
        self._standby = True
        self._session_open = False
        await asyncio.gather(*(self._shut(s, LINK_STANDBY) for s in self.sessions.values()))
        self._sync_order()
        self._on_change()

    def restore_for_notifications(self) -> None:
        """The main reconnected for its session: bring the alts back.

        Returns at once. The main starts its session whether or not they are
        up; each joins in when its own connection is ready.
        """
        self._standby = False
        for session in self.sessions.values():
            if session.link == LINK_STANDBY:
                session.first_try.clear()
                self._start_keeper(session)

    async def first_tries(self, timeout: float) -> None:
        """Wait, at most ``timeout``, for alts on their first attempt since
        starting (or since standby). One that has failed or dropped is not
        waited for, so this returns at once when there is nothing to expect."""
        waits = [
            asyncio.ensure_future(s.first_try.wait())
            for s in self.sessions.values()
            if s.link == LINK_CONNECTING and not s.first_try.is_set()
        ]
        if not waits:
            return
        try:
            await asyncio.wait(waits, timeout=timeout)
        finally:
            for wait in waits:
                wait.cancel()

    # ---- the main's session ----------------------------------------------

    def session_over(self) -> None:
        """The batch ended: an alt coming up now waits for the next session."""
        self._session_open = False

    def take_late(self) -> list[AltSession]:
        """Connected alts that came up after this session's ``$tu`` round."""
        late = [s for s in self.connected_sessions() if s.late]
        for session in late:
            session.late = False
        return late

    # ---- status ----------------------------------------------------------

    def connected_sessions(self) -> list[AltSession]:
        """Connected alts, in turn order."""
        return [
            self.sessions[acc]
            for acc in self.coordinator.alts
            if acc in self.sessions and self.sessions[acc].connected
        ]

    def notify(self) -> None:
        """Something on an alt changed that the Run page shows."""
        self._on_change()

    def ready_sessions(self) -> list[AltSession]:
        """Connected alts whose own sheets are read, in turn order: the only
        ones any automatic trigger may go to."""
        return [s for s in self.connected_sessions() if s.ready]

    async def refresh_status(self, session: AltSession) -> bool:
        """``$tu`` for one alt, through the lane; True when it answered."""
        if not session.alive:
            return False
        waits = TU_WAITS_SILENT_SEC if session.silent_since else TU_WAITS_SEC
        if await self._ask_tu(session, waits=waits):
            return True
        if session.alive and not session.actions.maintenance.pending:
            self._went_silent(session)
        return False

    async def _ask_tu(
        self, session: AltSession, *, drain: bool = True, waits: tuple[float, ...] | None = None
    ) -> bool:
        if drain:
            session.actions.drain_queue()
        session.actions.maintenance.clear()
        parsed = None
        for wait in waits or TU_WAITS_SEC:
            await self.own_gap(session)
            await session.actions.send_command("tu", prefix=session.spec.config.prefix)
            session.last_command_at = time.monotonic()
            parsed = await session.actions.wait_for_tu(timeout=wait)
            if parsed is not None or session.actions.maintenance.pending:
                break
        if parsed is None:
            if session.actions.maintenance.pending:
                self._log(f"Alts: {session.spec.name} $tu — Mudae is under maintenance")
            else:
                # Nothing came, so nothing else will clear the lane's hold.
                session.actions.release_hold()
            return False
        session.actions.maintenance.reset()
        user = str(parsed.fields.get("tu_user") or "").strip()
        if user:
            session.mudae_name = user
        apply_tu_fields(session.state, parsed.fields)
        session.read_at = time.monotonic()
        was_silent, session.silent_since = session.silent_since, ""
        if session.link == LINK_SILENT:
            self._set_link(session, LINK_UP)
        if was_silent:
            self._log(f"Alts: {session.spec.name} answers again (silent since {was_silent})")
        self._on_change()
        return True

    async def read_for_farm(self) -> None:
        """Alts whose claim and ``$rt`` aren't known (or are old) ``$tu`` now.

        The farm can hunt before any session has started: with no hourly rolls
        left it goes straight to ``$us``, and unread alts counted as having no
        slot, so their ``$rt`` sat unused (2026-12-29).
        """
        for session in [s for s in self.sessions.values() if s.alive]:
            if session.silent_since or not self._read_is_old(session):
                continue
            if await self.refresh_status(session):
                state = session.state
                claim = "can claim" if state.claim_available is True else "claim on cooldown"
                rt = "$rt ready" if state.rt_available is True else "no $rt"
                self._log(f"Alts: {session.spec.name} — {claim} · {rt}")
            elif session.actions.maintenance.pending:
                break

    @staticmethod
    def _read_is_old(session: AltSession) -> bool:
        if session.read_at is None or time.monotonic() - session.read_at > FARM_READ_MAX_AGE_SEC:
            return True
        # Its claim came back since.
        return session.state.claim_available is False and (
            remaining_minutes(session.state.claim_reset_at) == 0
        )

    async def refresh_all(self, *, unless_read_within: float = 0.0) -> None:
        """``$tu`` for every connected alt, one after another in turn order.

        Opens the session: an alt that comes up from here on asks for itself.
        """
        self._session_open = True
        for session in [s for s in self.sessions.values() if s.alive]:
            session.late = False
            if session.read_at is not None and time.monotonic() - session.read_at < unless_read_within:
                continue
            if not await self.refresh_status(session) and session.actions.maintenance.pending:
                break  # the others would only be told the same

    def snapshot(self) -> list[dict[str, Any]]:
        order = self.coordinator.alts
        rows = []
        for acc, session in self.sessions.items():
            turn = order.index(acc) + 1 if acc in order else 0
            rows.append(session.snapshot(turn))
        rows.sort(key=lambda r: (r["turn"] == 0, r["turn"]))
        return rows

    # ---- transfers to the main -------------------------------------------

    def set_main(self, actions: Any, user_id: int | None, names: Callable[[], list[str]]) -> None:
        """The main's side of every transfer (``None`` id: transfers refused)."""
        self._main = None if user_id is None else TransferParty(actions, user_id, [])
        self._main_names = names

    async def give_to_main(
        self,
        account_id: str,
        *,
        character: str | None = None,
        kind: str | None = None,
        amount: int | None = None,
        why: str = "by hand",
    ) -> TransferResult:
        """One ``$give`` (``character``) or ``$givek``/``$givesp`` (``kind`` + ``amount``).

        ``why`` is what the Ledger shows next to it (by hand, claimed for the
        main, end of session, once a day).
        """
        what = "character" if character else str(kind or "")
        session = self.sessions.get(account_id)
        if self._main is None:
            return TransferResult(False, what, reason="main not connected")
        if session is None or not session.connected or session.user_id is None:
            return TransferResult(False, what, reason="alt not connected")
        await self.own_gap(session)
        giver = TransferParty(session.actions, session.user_id, session.names())
        receiver = TransferParty(self._main.actions, self._main.user_id, list(self._main_names()))
        transfers = Transfers(prefix=session.spec.config.prefix, log=self._log)
        previous, session.status = session.status, "giving to main"
        self._on_change()
        try:
            if character:
                result = await transfers.give_character(giver, receiver, character)
            else:
                result = await transfers.give_amount(giver, receiver, str(kind), int(amount or 0))
        finally:
            session.status = previous
            session.last_command_at = time.monotonic()
            self._on_change()
        if not result.ok:
            self._log(f"Alts: {session.spec.name} → main {what} failed ({result.reason})")
        if self.ledger is not None:
            entry = self.ledger.record_transfer(account_id, session.spec.name, result, why=why)
        else:
            entry = {
                "time": dt.datetime.now(dt.timezone.utc).strftime("%H:%M:%S"),
                "alt": session.spec.name,
                "transfer": result.transfer,
                "what": result.character or (f"{result.amount:,}" if result.amount else ""),
                "ok": result.ok,
                "confirmed": result.confirmed,
                "reason": result.reason,
                "why": why,
            }
        self.transfer_log.append(entry)
        del self.transfer_log[:-200]
        return result

    # ---- passing by hand (Alts › Ledger) ---------------------------------

    async def fetch_balances(self, account_id: str) -> dict[str, Any]:
        """Kakera and sphere stock, and page 1 of the harem, for one alt.

        ``$tu`` first: an alt's untrimmed ``$tu`` carries both balances. Only
        what it lacks is asked for separately, ``$ku`` for kakera and ``$ohu``
        for spheres. Then ``$mmk=`` for the characters.
        """
        session = self.sessions.get(account_id)
        if session is None or not session.connected:
            return {"ok": False, "reason": "alt not connected"}
        previous, session.status = session.status, "reading balances"
        self._on_change()
        sources: list[str] = []
        try:
            sources += await self._read_stocks(session)
            harem_source = await self._fetch_harem(session)
            if harem_source:
                sources.append(harem_source)
            session.fetched_at = dt.datetime.now(dt.timezone.utc).strftime("%H:%M:%S")
            session.fetched_from = sources
        finally:
            session.status = previous
            self._on_change()
        return {
            "ok": True,
            "kakera_stock": session.state.kakera_stock,
            "sphere_stock": session.state.sphere_stock,
            "harem": list(session.harem),
            "harem_pages": session.harem_pages,
            "fetched_from": list(session.fetched_from),
        }

    async def read_stocks(self, account_id: str) -> bool:
        """Fresh kakera and sphere stock for one alt (no harem); True when
        both are known afterwards."""
        session = self.sessions.get(account_id)
        if session is None or not session.connected:
            return False
        previous, session.status = session.status, "reading balances"
        self._on_change()
        try:
            await self._read_stocks(session)
        finally:
            session.status = previous
            self._on_change()
        return session.state.kakera_stock is not None and session.state.sphere_stock is not None

    async def _read_stocks(self, session: AltSession) -> list[str]:
        """``$tu`` first; ``$ku`` / ``$ohu`` only for what it lacks."""
        prefix = session.spec.config.prefix
        actions = session.actions
        sources: list[str] = []
        # Stale balances must not survive a fetch that cannot re-read them.
        session.state.kakera_stock = None
        session.state.sphere_stock = None
        if await self.refresh_status(session):
            sources.append("$tu")
        st = session.state
        if st.kakera_stock is None:
            actions.drain_queue()
            await self.own_gap(session)
            await actions.send_command("ku", prefix=prefix)
            session.last_command_at = time.monotonic()
            found = await actions.wait_for(
                lambda _s, p: p.kind != MessageKind.TU and p.fields.get("kakera_stock") is not None,
                timeout=TU_REPLY_TIMEOUT_SEC,
            )
            if found:
                st.kakera_stock = int(found[1].fields["kakera_stock"])
                sources.append("$ku")
        if st.sphere_stock is None:
            actions.drain_queue()
            await self.own_gap(session)
            await actions.send_command("ohu", prefix=prefix)
            session.last_command_at = time.monotonic()
            found = await actions.wait_for(
                lambda _s, p: is_ohu_parse_result(p), timeout=TU_REPLY_TIMEOUT_SEC
            )
            if found:
                stock = found[1].fields.get("sphere_stock")
                if stock is None:
                    stock = parse_sphere_stock(str(found[1].fields.get("content") or ""))
                if stock is not None:
                    st.sphere_stock = int(stock)
                    sources.append("$ohu")
        return sources

    def account_for_username(self, username: str) -> str | None:
        """The alt account a Discord username belongs to, or None."""
        key = str(username or "").strip().casefold()
        if not key:
            return None
        for acc, session in self.sessions.items():
            if key in {n.casefold() for n in session.names()}:
                return acc
        return None

    async def holds_character(self, account_id: str, name: str) -> bool:
        """Whether this alt's ``$mmk=`` page 1 lists ``name``.

        Page 1 is enough for the force-divorce target: it is the main's most
        valuable character, so it tops any harem it is in.
        """
        from macro.wishlist import normalize_wishlist_name

        session = self.sessions.get(account_id)
        if session is None or not session.connected:
            return False
        if not await self._fetch_harem(session):
            return False
        key = normalize_wishlist_name(name)
        return any(normalize_wishlist_name(str(h.get("name") or "")) == key for h in session.harem)

    async def _fetch_harem(self, session: AltSession) -> str | None:
        """Page 1 of ``$mmk=``; returns what to list as the source, or None."""
        names = {n.casefold() for n in session.names()}
        session.actions.drain_queue()
        await self.own_gap(session)
        sent = await session.actions.send_command("mmk=", prefix=session.spec.config.prefix)
        session.last_command_at = time.monotonic()
        if sent is None:
            return None
        # ``is_harem_parse_result``: the alt typed ``$mmk=`` itself, so its own
        # connection labels the reply a command response wrapping the harem,
        # not a bare HAREM. Matching only HAREM timed out on a real reply and
        # read it as an empty harem (2026-11-06).
        found = await session.actions.wait_for(
            lambda _s, p: is_harem_parse_result(p)
            and (not names or str(p.fields.get("owner") or "").casefold() in names),
            timeout=HAREM_SILENCE_SEC,
        )
        if found is None:
            # Mudae says nothing at all for an empty harem.
            session.harem = []
            session.harem_pages = 0
            # Nothing came back, so nothing else will clear the lane's hold.
            session.actions.release_hold()
            return "$mmk= (silent: empty harem)"
        fields = found[1].fields
        session.harem = [
            {"name": str(e.get("name")), "kakera": e.get("kakera")}
            for e in fields.get("entries") or []
            if e.get("name")
        ]
        session.harem_pages = fields.get("pages")
        return "$mmk="

    @staticmethod
    def amount_to_pass(stock: int | None, keep: int) -> int:
        """Everything above ``keep`` (0 when the stock is unknown or below it)."""
        if stock is None:
            return 0
        return max(0, int(stock) - max(0, int(keep)))

    async def pass_to_main(
        self,
        account_id: str,
        *,
        kakera_keep: int | None = None,
        spheres_keep: int | None = None,
        characters: list[str] | tuple[str, ...] = (),
        why: str = "by hand",
    ) -> list[TransferResult]:
        """Hand stock above each ``*_keep`` (``None`` = don't pass) and the
        named characters to the main, one exchange at a time, using the last
        fetched balances. A failed exchange stops the rest."""
        session = self.sessions.get(account_id)
        results: list[TransferResult] = []
        if session is None:
            return results
        plan: list[tuple[str, Any]] = []
        if kakera_keep is not None:
            plan.append((KIND_KAKERA, self.amount_to_pass(session.state.kakera_stock, kakera_keep)))
        if spheres_keep is not None:
            plan.append((KIND_SPHERES, self.amount_to_pass(session.state.sphere_stock, spheres_keep)))
        plan.extend(("character", name) for name in characters)
        for kind, what in plan:
            if kind == "character":
                result = await self.give_to_main(account_id, character=str(what), why=why)
                if result.ok:
                    session.harem = [h for h in session.harem if h["name"] != what]
            else:
                if not what:
                    continue
                result = await self.give_to_main(account_id, kind=kind, amount=int(what), why=why)
                if result.ok:
                    attr = "kakera_stock" if kind == KIND_KAKERA else "sphere_stock"
                    setattr(session.state, attr, int(getattr(session.state, attr) or 0) - int(what))
            results.append(result)
            if not result.ok:
                break
        self._on_change()
        return results

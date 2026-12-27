"""Discord actions and Mudae message waiting for the macro."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from typing import Any

from macro.maintenance import MaintenanceWatch
from mudae.account_context import username_matches_own
from mudae.parsers.classify import snapshot_is_kakera_claim, snapshot_text
from mudae.parsers.reaction_power import is_kakera_react_denied
from mudae.types import MessageKind, MudaeMessageSnapshot, ParseResult


def is_kakera_outcome_message(
    snapshot: MudaeMessageSnapshot,
    parsed: ParseResult,
) -> bool:
    """True for a kakera claim or insufficient-power denial."""
    if parsed.kind in {MessageKind.KAKERA_CLAIM, MessageKind.KAKERA_REACT_DENIED}:
        return True
    text = snapshot_text(snapshot)
    if snapshot_is_kakera_claim(snapshot):
        return True
    return is_kakera_react_denied(text)


def normalize_kakera_outcome(
    snapshot: MudaeMessageSnapshot,
    parsed: ParseResult,
) -> ParseResult:
    """Re-parse claim/denial lines that were misclassified (e.g. embed-only +$k)."""
    if parsed.kind in {MessageKind.KAKERA_CLAIM, MessageKind.KAKERA_REACT_DENIED}:
        return parsed
    from mudae.parsers.kakera import parse_kakera_claim
    from mudae.parsers.reaction_power import parse_kakera_react_denied

    text = snapshot_text(snapshot)
    if is_kakera_react_denied(text):
        return parse_kakera_react_denied(text)
    if snapshot_is_kakera_claim(snapshot):
        return parse_kakera_claim(text)
    return parsed

_ROLL_KINDS = frozenset(
    {
        MessageKind.ROLL,
        MessageKind.CHARACTER_EMBED,
        MessageKind.KAKERA_BUTTONS,
        MessageKind.CLAIM_BUTTONS,
        MessageKind.COMMAND_RESPONSE,
    }
)


def is_roll_limit_parse_result(parsed: ParseResult) -> bool:
    return parsed.kind == MessageKind.ROLL_LIMIT


def is_roll_parse_result(parsed: ParseResult, *, roll_command: str) -> bool:
    if parsed.fields.get("perk_6") or parsed.fields.get("is_perk_6_spawn"):
        return False
    if parsed.kind == MessageKind.ROLL_LIMIT:
        return True
    if parsed.kind in {
        MessageKind.TU,
        MessageKind.KAKERA_CLAIM,
        MessageKind.KAKERA_REACT_DENIED,
        MessageKind.DK_CLAIM,
        MessageKind.SPHERE_CLICK,
        MessageKind.CLAIM,
        MessageKind.MARRIAGE,
        MessageKind.CLAIM_INTERVAL,
        MessageKind.P,
        MessageKind.DAILY,
    }:
        return False
    if parsed.kind in {
        MessageKind.CHARACTER_EMBED,
        MessageKind.KAKERA_BUTTONS,
        MessageKind.CLAIM_BUTTONS,
    }:
        return parsed.fields.get("character_name") is not None
    if parsed.kind == MessageKind.ROLL:
        return parsed.fields.get("character_name") is not None
    if parsed.kind == MessageKind.COMMAND_RESPONSE:
        parser = (parsed.fields.get("parser_command") or "").lower()
        display = (parsed.fields.get("command") or "").lower()
        canonical = roll_command.lower()
        if not (parser == "roll" or display == canonical or canonical in display):
            return False
        return parsed.fields.get("character_name") is not None
    return False


def is_perk6_spawn_parse_result(
    parsed: ParseResult,
    *,
    parent_character: str,
) -> bool:
    """True for the perk-6 follow-up embed spawned by ``parent_character``."""
    from mudae.parsers.roll import perk6_spawner_matches

    if parsed.kind not in {
        MessageKind.ROLL,
        MessageKind.CHARACTER_EMBED,
        MessageKind.KAKERA_BUTTONS,
        MessageKind.CLAIM_BUTTONS,
    }:
        return False
    if not parsed.fields.get("perk_6"):
        return False
    return perk6_spawner_matches(parsed.fields.get("spawned_by"), parent_character)


def is_harem_parse_result(parsed: ParseResult) -> bool:
    """A ``$mm*`` harem page, whichever way the pipeline labelled it.

    A typed ``$mmk=`` comes back as a command response wrapping the harem
    parse; one nobody typed classifies as ``HAREM``. Both carry the rows.
    """
    if parsed.kind == MessageKind.HAREM:
        return True
    if parsed.kind == MessageKind.COMMAND_RESPONSE:
        parser = (parsed.fields.get("parser_command") or "").lower()
        if parser == "harem":
            return True
    return parsed.fields.get("top_name") is not None


def is_tu_parse_result(parsed: ParseResult) -> bool:
    if parsed.kind == MessageKind.TU:
        return True
    if parsed.kind == MessageKind.COMMAND_RESPONSE:
        cmd = (parsed.fields.get("parser_command") or parsed.fields.get("command") or "").lower()
        return cmd in {"tu", "ku"}
    return False


_DK_SETTLE_SEC = 2.5


def is_dk_use_parse_result(snapshot: MudaeMessageSnapshot, parsed: ParseResult) -> bool:
    if parsed.kind == MessageKind.DK_CLAIM:
        return True
    if parsed.kind == MessageKind.TU:
        content = getattr(snapshot, "content", "") or ""
        from mudae.parsers.dk import is_dk_claim

        return is_dk_claim(content)
    return False


from mudae.parsers.ohu import is_ohu9_response, is_ohu_response
from mudae.parsers.ohu8 import is_ohu8_response


def is_ohu_parse_result(parsed: ParseResult) -> bool:
    if parsed.kind == MessageKind.COMMAND_RESPONSE:
        cmd = (
            parsed.fields.get("parser_command")
            or parsed.fields.get("command")
            or ""
        ).lower()
        if cmd in {"ohu", "ohu8"}:
            return True
    content = parsed.fields.get("content") or parsed.summary or ""
    return is_ohu_response(content) or is_ohu8_response(content)


def is_ohu9_parse_result(parsed: ParseResult) -> bool:
    """Only the ``(Perk 9)`` line proves this is an ``$ohu9`` reply, not ``$ohu8``."""
    content = parsed.fields.get("content") or parsed.summary or ""
    if is_ohu9_response(content):
        return True
    return (
        parsed.fields.get("perk9_rolled_today") is not None
        and parsed.fields.get("perk9_roll_pool") is not None
    )


def is_ohu8_parse_result(parsed: ParseResult) -> bool:
    if parsed.kind == MessageKind.COMMAND_RESPONSE:
        cmd = (
            parsed.fields.get("parser_command")
            or parsed.fields.get("command")
            or ""
        ).lower()
        if cmd == "ohu8":
            return True
    content = parsed.fields.get("content") or parsed.summary or ""
    return is_ohu8_response(content)


_CLAIM_REPLY_KINDS = frozenset(
    {MessageKind.CLAIM, MessageKind.MARRIAGE, MessageKind.CLAIM_INTERVAL}
)

# Cap on buffered Mudae messages. The queue is only consumed while the macro
# waits for replies; while idle/sleeping every channel message would otherwise
# accumulate without bound. Old entries are dropped first (stale messages are
# useless to the macro anyway — it drains before each command).
_MAX_QUEUE_SIZE = 512


def prompt_guard(actions: Any) -> Any:
    """The account's open-prompt lock, or a no-op for test doubles without one."""
    opener = getattr(actions, "open_prompt", None)
    return opener() if opener is not None else contextlib.nullcontext()


class DiscordActions:
    """Send commands and wait for parsed Mudae replies on a shared monitor."""

    def __init__(self, monitor: Any) -> None:
        self._monitor = monitor
        self._queue: asyncio.Queue[tuple[MudaeMessageSnapshot, ParseResult]] = asyncio.Queue()
        # Every Mudae message on this account passes through ``feed``, so this
        # is the one place that sees an outage whichever command hit it.
        self.maintenance = MaintenanceWatch()
        # Multi-account: the channel's command lane (macro/turns.py) and whose
        # account this is. ``None`` when only one account runs, which leaves
        # every path exactly as it was.
        self._coordinator: Any = None
        self._lane_account: str = ""
        self._own_names: Callable[[], list[str]] = lambda: []
        self._own_ids: Callable[[], list[int]] = lambda: []
        # Held while this account has a y/n question from Mudae open
        # ($forcedivorce, $kl, a starwish trade, a transfer). A bare "y"
        # answers whatever is open, so two open at once could confirm the
        # wrong one — an alt's $give landing while the main's own
        # $forcedivorce prompt waits, say.
        self._prompt_lock = asyncio.Lock()

    def set_lane(
        self,
        coordinator: Any,
        account_id: str,
        own_names: Callable[[], list[str]] | None = None,
    ) -> None:
        """Send through ``coordinator``'s lane as ``account_id`` (or detach with None)."""
        self._coordinator = coordinator
        self._lane_account = str(account_id or "")
        if own_names is not None:
            self._own_names = own_names

    def set_identity(
        self,
        own_names: Callable[[], list[str]],
        own_ids: Callable[[], list[int]] | None = None,
    ) -> None:
        """Whose account this is, so a reply about somebody else is not taken as ours."""
        self._own_names = own_names
        if own_ids is not None:
            self._own_ids = own_ids

    def is_own_reply(self, snapshot: MudaeMessageSnapshot, parsed: ParseResult) -> bool:
        """False only when a claim / kakera reply names a different account.

        Everyone in the channel (alts included) gets the same messages, and an
        unread one waits in the queue. Anything that names nobody, or arrives
        before our own name is known, still counts as ours.
        """
        fields = parsed.fields or {}
        if parsed.kind == MessageKind.CLAIM_INTERVAL:
            user_id, ids = fields.get("user_id"), self._own_ids()
            return not user_id or not ids or int(user_id) in {int(i) for i in ids}
        if parsed.kind in {MessageKind.CLAIM, MessageKind.MARRIAGE}:
            name = fields.get("winner")
        else:
            name = normalize_kakera_outcome(snapshot, parsed).fields.get("claimed_by")
        own = self._own_names()
        return not name or not own or username_matches_own(str(name), own)

    def drop_queued_claims(self) -> int:
        """Forget claim messages already in the queue: they answer no click of ours yet."""
        return len(self.collect_queued(lambda _s, p: p.kind in _CLAIM_REPLY_KINDS))

    @property
    def lane_account(self) -> str:
        return self._lane_account if self._coordinator is not None else ""

    def open_prompt(self) -> "asyncio.Lock":
        """``async with actions.open_prompt():`` around a command that asks y/n."""
        return self._prompt_lock

    def release_hold(self) -> None:
        """The reply this account's last command was waiting on was read elsewhere."""
        if self._coordinator is not None:
            self._coordinator.reply_seen(self._lane_account)

    def feed(self, snapshot: MudaeMessageSnapshot, parsed: ParseResult) -> None:
        if not snapshot.is_mudae:
            return
        self.maintenance.observe(snapshot, parsed)
        while self._queue.qsize() >= _MAX_QUEUE_SIZE:
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        self._queue.put_nowait((snapshot, parsed))

    def queue_size(self) -> int:
        return self._queue.qsize()

    async def send_command(self, command: str, *, prefix: str | None = None) -> int | None:
        if self._coordinator is None:
            return await self._monitor.send_command(command, prefix=prefix)
        async with self._coordinator.command_lane(self._lane_account):
            return await self._monitor.send_command(command, prefix=prefix)

    async def wait_for_mudae_tick(
        self,
        message_id: int,
        *,
        timeout: float = 5.0,
    ) -> bool:
        wait = getattr(self._monitor, "wait_for_mudae_tick", None)
        if wait is None:
            return False
        result = wait(message_id, timeout=timeout)
        if asyncio.iscoroutine(result):
            return bool(await result)
        return bool(result)

    async def wait_for_mudae_cross(
        self,
        message_id: int,
        *,
        timeout: float = 5.0,
    ) -> bool:
        """Mudae's red cross on a command it refused (``False`` on timeout)."""
        wait = getattr(self._monitor, "wait_for_mudae_cross", None)
        if wait is None:
            return False
        result = wait(message_id, timeout=timeout)
        if asyncio.iscoroutine(result):
            return bool(await result)
        return bool(result)

    async def click_button(self, message_id: int, custom_id: str) -> bool:
        return await self._monitor.click_button(message_id, custom_id)

    async def add_reaction(self, message_id: int, emoji: str) -> bool:
        """React to a message — the claim path when a roll has no claim button."""
        react = getattr(self._monitor, "add_reaction", None)
        if react is None:
            return False
        return bool(await react(message_id, emoji))

    async def fetch_message_snapshot(self, message_id: int) -> MudaeMessageSnapshot | None:
        """Re-fetch a message so stale cached fields (e.g. buttons) can be refreshed."""
        fetch = getattr(self._monitor, "fetch_message_snapshot", None)
        if fetch is None:
            return None
        try:
            return await fetch(message_id)
        except Exception:
            return None

    async def wait_for(
        self,
        predicate: Callable[[MudaeMessageSnapshot, ParseResult], bool],
        *,
        timeout: float = 15.0,
    ) -> tuple[MudaeMessageSnapshot, ParseResult] | None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        deferred: list[tuple[MudaeMessageSnapshot, ParseResult]] = []
        try:
            while loop.time() < deadline:
                remaining = deadline - loop.time()
                try:
                    snapshot, parsed = await asyncio.wait_for(
                        self._queue.get(),
                        timeout=min(remaining, 0.25),
                    )
                except asyncio.TimeoutError:
                    continue
                if predicate(snapshot, parsed):
                    if self._coordinator is not None:
                        self._coordinator.reply_seen(self._lane_account)
                    return snapshot, parsed
                deferred.append((snapshot, parsed))
            return None
        finally:
            # Re-queue skipped messages exactly once so later waits can still
            # match them (the finally also covers the successful return above).
            for item in deferred:
                self._queue.put_nowait(item)

    async def wait_for_tu(self, *, timeout: float = 12.0) -> ParseResult | None:
        result = await self.wait_for(
            lambda _s, p: is_tu_parse_result(p) and self._is_own_tu(p),
            timeout=timeout,
        )
        return result[1] if result else None

    def _is_own_tu(self, parsed: ParseResult) -> bool:
        """With alts in the channel, only this account's own ``$tu`` counts."""
        if self._coordinator is None:
            return True
        user = str((parsed.fields or {}).get("tu_user") or "").strip().lower()
        names = [str(n).strip().lower() for n in self._own_names() if n]
        if not user or not names:
            return True
        return user in names

    async def wait_for_ohu(self, *, timeout: float = 12.0) -> ParseResult | None:
        result = await self.wait_for(
            lambda snapshot, parsed: is_ohu_parse_result(parsed)
            or is_ohu_response(getattr(snapshot, "content", "") or "")
            or is_ohu8_response(getattr(snapshot, "content", "") or ""),
            timeout=timeout,
        )
        return result[1] if result else None

    async def wait_for_ohu8(self, *, timeout: float = 12.0) -> ParseResult | None:
        result = await self.wait_for(
            lambda snapshot, parsed: is_ohu8_parse_result(parsed)
            or is_ohu8_response(getattr(snapshot, "content", "") or ""),
            timeout=timeout,
        )
        return result[1] if result else None

    async def wait_for_sphere_click(
        self, *, timeout: float = 10.0
    ) -> ParseResult | None:
        """Mudae's confirmation of a sphere button click (``N/M buttons clicked``)."""
        result = await self.wait_for(
            lambda _s, parsed: parsed.kind == MessageKind.SPHERE_CLICK,
            timeout=timeout,
        )
        return result[1] if result else None

    async def wait_for_ohu9(self, *, timeout: float = 12.0) -> ParseResult | None:
        result = await self.wait_for(
            lambda snapshot, parsed: is_ohu9_parse_result(parsed)
            or is_ohu9_response(getattr(snapshot, "content", "") or ""),
            timeout=timeout,
        )
        return result[1] if result else None

    async def wait_for_roll(
        self,
        *,
        roll_command: str,
        timeout: float = 20.0,
    ) -> tuple[MudaeMessageSnapshot, ParseResult] | None:
        return await self.wait_for(
            lambda s, p: not s.edited and is_roll_parse_result(p, roll_command=roll_command),
            timeout=timeout,
        )

    async def wait_for_perk6_spawn(
        self,
        *,
        parent_character: str,
        timeout: float = 0.8,
    ) -> tuple[MudaeMessageSnapshot, ParseResult] | None:
        """Wait for a perk-6 spawn embed whose ``[SPAWNED BY …]`` matches ``parent_character``."""
        return await self.wait_for(
            lambda s, p: (
                not s.edited
                and is_perk6_spawn_parse_result(
                    p,
                    parent_character=parent_character,
                )
            ),
            timeout=timeout,
        )

    async def wait_for_kind(
        self,
        kind: MessageKind,
        *,
        timeout: float = 10.0,
    ) -> tuple[MudaeMessageSnapshot, ParseResult] | None:
        return await self.wait_for(
            lambda _s, p: p.kind == kind,
            timeout=timeout,
        )

    async def wait_for_claim(
        self,
        *,
        timeout: float = 15.0,
    ) -> ParseResult | None:
        # A server "once per interval" restriction is a real, fast reply too —
        # without it here, that rejection was invisible to the waiter and the
        # call just burned the full timeout before reporting a plain "timeout".
        result = await self.wait_for(
            lambda s, p: p.kind in _CLAIM_REPLY_KINDS and self.is_own_reply(s, p),
            timeout=timeout,
        )
        return result[1] if result else None

    async def wait_for_kakera_claim(
        self,
        *,
        timeout: float = 8.0,
    ) -> ParseResult | None:
        result = await self.wait_for(
            lambda _s, p: p.kind == MessageKind.KAKERA_CLAIM,
            timeout=timeout,
        )
        return result[1] if result else None

    async def wait_for_kakera_outcome(
        self,
        *,
        timeout: float = 8.0,
    ) -> ParseResult | None:
        """Wait for a successful kakera claim or an insufficient-power denial."""
        result = await self.wait_for(
            lambda s, p: is_kakera_outcome_message(s, p) and self.is_own_reply(s, p),
            timeout=timeout,
        )
        if result is None:
            return None
        return normalize_kakera_outcome(result[0], result[1])

    def count_queued_outcomes(
        self,
        predicate: Callable[[MudaeMessageSnapshot, ParseResult], bool],
    ) -> tuple[int, int]:
        """Return ``(queue_size, matches)`` without consuming (for timeout diagnostics)."""
        items: list[tuple[MudaeMessageSnapshot, ParseResult]] = []
        while True:
            try:
                items.append(self._queue.get_nowait())
            except asyncio.QueueEmpty:
                break
        matches = sum(1 for item in items if predicate(*item))
        for item in items:
            self._queue.put_nowait(item)
        return len(items), matches

    async def send_text(self, text: str) -> int | None:
        """Send a plain (non-``$``) message — the ``y`` a ``$forcedivorce`` needs."""
        send = getattr(self._monitor, "send_text", None)
        if send is None:
            return None
        if self._coordinator is None:
            return await send(text)
        async with self._coordinator.command_lane(self._lane_account):
            return await send(text)

    async def wait_for_harem(self, *, timeout: float = 12.0) -> ParseResult | None:
        result = await self.wait_for(
            lambda _s, p: is_harem_parse_result(p),
            timeout=timeout,
        )
        return result[1] if result else None

    async def wait_for_force_divorce_prompt(
        self,
        *,
        timeout: float = 12.0,
    ) -> ParseResult | None:
        result = await self.wait_for(
            lambda _s, p: p.kind == MessageKind.FORCE_DIVORCE_PROMPT,
            timeout=timeout,
        )
        return result[1] if result else None

    async def wait_for_force_divorce_result(
        self,
        *,
        timeout: float = 12.0,
    ) -> ParseResult | None:
        result = await self.wait_for(
            lambda _s, p: p.kind == MessageKind.FORCE_DIVORCE_RESULT,
            timeout=timeout,
        )
        return result[1] if result else None

    async def wait_for_dk_use(self, *, timeout: float = 12.0) -> ParseResult | None:
        result = await self.wait_for(is_dk_use_parse_result, timeout=timeout)
        return result[1] if result else None

    def drain_queue(self) -> None:
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break

    def peek_queued(
        self, predicate: Callable[[MudaeMessageSnapshot, ParseResult], bool]
    ) -> list[tuple[MudaeMessageSnapshot, ParseResult]]:
        """Matching unread messages, left where they are."""
        return [item for item in list(self._queue._queue) if predicate(*item)]

    def collect_queued(
        self,
        predicate: Callable[[MudaeMessageSnapshot, ParseResult], bool],
    ) -> list[tuple[MudaeMessageSnapshot, ParseResult]]:
        """Remove matching queued messages and put the rest back in order."""
        items: list[tuple[MudaeMessageSnapshot, ParseResult]] = []
        while True:
            try:
                items.append(self._queue.get_nowait())
            except asyncio.QueueEmpty:
                break
        matches = [item for item in items if predicate(*item)]
        for item in items:
            if item not in matches:
                self._queue.put_nowait(item)
        return matches

    async def find_recent_roll(
        self,
        *,
        roll_command: str,
        after_id: int | None,
        ignore_ids: set[int],
    ) -> tuple[MudaeMessageSnapshot, ParseResult] | None:
        """A roll that landed after ``after_id`` but was missed by the waiter.

        Checks the in-memory queue first, then a short channel history fetch.
        History is skipped when the command's own message id is unknown, so an
        older character in the channel cannot be treated as this roll.
        """
        queued = self.collect_queued(
            lambda snapshot, parsed: self._is_unseen_roll(
                snapshot,
                parsed,
                roll_command=roll_command,
                after_id=after_id,
                ignore_ids=ignore_ids,
            )
        )
        if queued:
            for extra in queued[1:]:
                self._queue.put_nowait(extra)
            return queued[0]

        fetch = getattr(self._monitor, "fetch_recent_snapshots", None)
        if fetch is None or after_id is None:
            return None
        try:
            snapshots = await fetch(limit=8)
        except Exception:
            return None
        from mudae.parsers.pipeline import parse_mudae_message

        for snapshot in snapshots or []:
            try:
                parsed = parse_mudae_message(snapshot)
            except Exception:
                continue
            if self._is_unseen_roll(
                snapshot,
                parsed,
                roll_command=roll_command,
                after_id=after_id,
                ignore_ids=ignore_ids,
            ):
                return snapshot, parsed
        return None

    @staticmethod
    def _is_unseen_roll(
        snapshot: MudaeMessageSnapshot,
        parsed: ParseResult,
        *,
        roll_command: str,
        after_id: int | None,
        ignore_ids: set[int],
    ) -> bool:
        if snapshot.edited or snapshot.message_id in ignore_ids:
            return False
        if after_id is not None and snapshot.message_id <= after_id:
            return False
        return is_roll_parse_result(parsed, roll_command=roll_command)

"""Discord self-client: monitor one channel and capture all messages."""

from __future__ import annotations

import asyncio
import time
import logging
import shutil
from collections.abc import Callable
from typing import Any

import discord
from discord import Client as DiscordClient

from mudae.command_ack import (
    message_has_mudae_command_ack,
    message_has_mudae_command_deny,
    reaction_is_mudae_command_ack,
    reaction_is_mudae_command_deny,
)
from mudae.discord_errors import (
    interaction_ack_missing,
    is_fatal_runtime_error,
    is_transient_discord_error,
)
from mudae.claim_context import ClaimContextTracker
from mudae.command_context import CommandContextTracker
from mudae.parsers.embed import get_character_owner, is_character_embed, is_ownership_footer
from mudae.parsers.pipeline import format_entry_for_gui, parse_message
from mudae.message_text import snapshot_visible_text as snapshot_text
from mudae.parsers.wishlist import is_wishlist_message
from mudae.parsers.antidisablelist import is_antidisablelist_message
from mudae.parsers.disablelist import is_disablelist_message
from mudae.parsers.serverdisablelist import is_serverdisablelist_message
from mudae.serialization import is_mudae_message, snapshot_from_message
from mudae.types import MessageKind, MudaeMessageSnapshot, ParseResult

OnEntryCallback = Callable[[dict[str, Any]], None]
OnStatusCallback = Callable[[str], None]
OnParsedCallback = Callable[[MudaeMessageSnapshot, ParseResult], None]

# Keep only the most recent messages for button clicks; older ones can be
# re-fetched on demand. Prevents unbounded memory growth in long sessions.
_MESSAGE_CACHE_MAX = 300
_SEND_ATTEMPTS = 3
_SEND_RETRY_SEC = 2.0
# Button clicks get the same treatment as sends. The backoff is shorter because
# a minigame board expires in 2 minutes, so three attempts cost at most 4.5s.
_CLICK_ATTEMPTS = 3
_CLICK_RETRY_SEC = 1.5
# How often `ensure_connected` re-checks while giving discord.py's own
# resume a chance to land before a full reconnect.
_RESUME_POLL_SEC = 0.25

_RECENT_REACTIONS_MAX = 500


def _remember_id(seen: dict[int, None], message_id: int) -> None:
    """Add to a bounded insertion-ordered set, dropping the oldest."""
    seen[message_id] = None
    while len(seen) > _RECENT_REACTIONS_MAX:
        seen.pop(next(iter(seen)))


def _is_listing_page(text: str) -> bool:
    """A paged Mudae listing, whose page clicks arrive as edits of one message."""
    return (
        is_wishlist_message(text)
        or is_disablelist_message(text)
        or is_antidisablelist_message(text)
        or is_serverdisablelist_message(text)
    )


def connect_error_text(exc: BaseException) -> str:
    """Why a connect failed, with the fix when it is a known one."""
    if getattr(exc, "code", None) != 40333:
        return f"{type(exc).__name__}: {exc}"
    pip = "uv pip install --python .venv/bin/python" if shutil.which("uv") else ".venv/bin/python -m pip install"
    return (
        "Cloudflare refused the connection, usually because curl-cffi is outdated. "
        f"Close the app and run in its folder: {pip} -U curl-cffi"
    )


class ChannelMonitor:
    """Connect with a user token and capture every message in a channel.

    The gateway is the whole *account*, not one channel, so it also delivers
    the account's DMs. Those are dropped unless ``allow_mudae_dms`` is set:
    a few Mudae commands (``$wlsz+z!`` and friends) answer by DM rather than
    in the channel, and reading them is opt-in because it is the account's
    private mail, not the shared channel the user pointed the macro at.
    """

    def __init__(
        self,
        token: str,
        channel_id: int,
        on_entry: OnEntryCallback | None = None,
        on_status: OnStatusCallback | None = None,
        on_parsed: OnParsedCallback | None = None,
        *,
        allow_mudae_dms: bool = False,
    ) -> None:
        self.token = token.strip()
        self.channel_id = channel_id
        self.allow_mudae_dms = bool(allow_mudae_dms)
        self.on_entry = on_entry
        self.on_status = on_status
        self.on_parsed = on_parsed
        self._client: DiscordClient | None = None
        self._ready = asyncio.Event()
        self._connected = False
        self._last_event_at = 0.0
        # Last transport failure, for callers that write a durable log.
        # `_emit_status` only reaches the GUI status bar, which nothing
        # keeps — so a refused click was still unexplained in the session
        # log even once the exception stopped being swallowed.
        self.last_transport_error = ""
        self._commands = CommandContextTracker()
        self._claims = ClaimContextTracker()
        self._messages: dict[int, discord.Message] = {}
        self._pending_macro_command: str | None = None
        self.macro_active = False
        self._connect_task: asyncio.Task[None] | None = None
        # True for an alt (macro/account_pool.py), whose keeper does the
        # reconnecting: a send or click then only waits for the gateway to
        # come back instead of opening a new one itself, and a connect that
        # has already failed is reported at once.
        self.managed = False
        # The last connect ended because Discord rejected the token.
        self.login_refused = False
        self._refused_tokens: set[str] = set()
        # Called with the token Discord turned away.
        self.on_login_refused: Callable[[str], None] | None = None
        self._tick_waiters: dict[int, asyncio.Future[bool]] = {}
        # Messages Mudae has ticked / crossed lately, so a wait that starts
        # *after* the reaction landed still sees it. Without this, a tick that
        # arrived while the macro was still sending (e.g. typing ``confirm``
        # after ``$wrall``) was missed until the wait timed out and re-fetched.
        self._recent_acks: dict[int, None] = {}
        self._recent_crosses: dict[int, None] = {}
        self._cross_waiters: dict[int, asyncio.Future[bool]] = {}

    async def start_background(self, *, fail_fast: bool = False) -> bool:
        """Connect in a background task; return True when the gateway is ready.

        ``fail_fast`` reports a connect that already failed at once, for a
        person waiting on the button."""
        self.last_transport_error = ""
        if self._connect_task is not None and not self._connect_task.done():
            return await self.wait_ready(timeout=30.0)
        self._ready = asyncio.Event()
        self.login_refused = self.token in self._refused_tokens
        if self.login_refused:
            return False  # Discord said no to this token: asking again won't help
        self._connect_task = asyncio.create_task(self._run_connect(), name="discord-connect")
        return await self._ready_or_failed(
            self._connect_task, timeout=30.0, fail_fast=fail_fast or self.managed
        )

    async def _run_connect(self) -> None:
        """:meth:`connect`, noticing when Discord turns the token away."""
        token = self.token
        try:
            await self.connect()
        except Exception as exc:
            # 4004: the gateway's own "authentication failed", which is how a
            # token reset ends a connection that was already up.
            if isinstance(exc, discord.LoginFailure) or getattr(exc, "code", None) == 4004:
                self._refused_tokens.add(token)
                self.login_refused = True
                self._emit_status("Discord refused this account's token")
                if self.on_login_refused:
                    self.on_login_refused(token)
            raise

    async def _ready_or_failed(
        self, connecting: asyncio.Task[None], *, timeout: float, fail_fast: bool
    ) -> bool:
        """Wait for the gateway, but not for one that can't come up.

        A refused token answers at once. Any other failed connect does so only
        for ``managed`` monitors and the Connect button: the main's retry counts were chosen around
        the full wait, so failing faster would make it give up sooner.
        """
        ready = asyncio.create_task(self._ready.wait())
        deadline = time.monotonic() + timeout
        try:
            await asyncio.wait(
                {ready, connecting}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED
            )
            if connecting.done() and not connecting.cancelled():
                exc = connecting.exception()
                if exc is not None:
                    self.last_transport_error = connect_error_text(exc)
            if not (self._ready.is_set() or fail_fast or self.login_refused):
                await asyncio.wait({ready}, timeout=max(0.0, deadline - time.monotonic()))
        finally:
            ready.cancel()
        return self._ready.is_set()

    async def stop_background(self) -> None:
        """Close the gateway and cancel the background connect task."""
        await self.disconnect()
        task = self._connect_task
        self._connect_task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass

    @property
    def claims(self) -> ClaimContextTracker:
        return self._claims

    def get_own_usernames(self) -> list[str]:
        if not self._client or not self._client.user:
            return []
        user = self._client.user
        names: list[str] = []
        for attr in ("name", "global_name", "display_name"):
            value = getattr(user, attr, None)
            if value and str(value).strip():
                names.append(str(value).strip())
        return list(dict.fromkeys(names))

    def get_own_user_id(self) -> int | None:
        if not self._client or not self._client.user:
            return None
        return int(self._client.user.id)

    def _emit_status(self, text: str) -> None:
        if self.on_status:
            self.on_status(text)

    def _emit_entry(self, payload: dict[str, Any]) -> None:
        if self.on_entry:
            self.on_entry(payload)

    def _emit_parsed(self, snapshot: MudaeMessageSnapshot, parsed: ParseResult) -> None:
        if self.on_parsed:
            self.on_parsed(snapshot, parsed)

    async def send_command(self, command: str, *, prefix: str | None = None) -> int | None:
        cmd = command.strip().lstrip("$")
        pre = prefix if prefix is not None else "$"
        return await self._send_payload(f"{pre}{cmd}", pending_command=cmd.lower())

    async def send_text(self, text: str) -> int | None:
        """Send a plain message that is **not** a ``$command``.

        ``$forcedivorce`` asks a question and acts on a bare ``y``. Routing that
        through :meth:`send_command` would work, but it would also stamp
        ``_pending_macro_command = "y"``, and that is what the next Mudae
        message is paired with — so Mudae's answer would be read as the reply
        to a command called ``y``. A confirmation is not a command, so it does
        not claim the pairing.
        """
        return await self._send_payload(str(text), pending_command=None)

    async def _send_payload(
        self,
        payload: str,
        *,
        pending_command: str | None,
    ) -> int | None:
        last_exc: BaseException | None = None
        for attempt in range(1, _SEND_ATTEMPTS + 1):
            try:
                channel = await self._get_text_channel()
                if pending_command is not None:
                    self._pending_macro_command = pending_command
                message = await channel.send(payload)
                self._remember_message(message)
                return int(message.id)
            except Exception as exc:
                last_exc = exc
                if not is_transient_discord_error(exc) or attempt >= _SEND_ATTEMPTS:
                    raise
                self.last_transport_error = f"{type(exc).__name__}: {exc}"
                self._emit_status(
                    f"Send failed ({exc}) — retry {attempt}/{_SEND_ATTEMPTS - 1}"
                )
                # Retrying a send down a dead gateway just burns the attempts.
                # `RollCycleEngine` wraps its own sends in a reconnect, but the
                # minigames call straight through to here, so this is the only
                # place that covers them.
                await self.ensure_connected()
                await asyncio.sleep(_SEND_RETRY_SEC * attempt)
        if last_exc is not None:
            raise last_exc
        return None

    async def force_reconnect(self) -> bool:
        """Close the gateway (if any) and open a fresh Discord connection."""
        self._emit_status("Reconnecting to Discord…")
        try:
            await self.stop_background()
        except Exception:
            pass
        self._clear_channel_state()
        ready = await self.start_background()
        if ready:
            self._emit_status("Reconnected")
        else:
            self._emit_status("Reconnect timed out")
        return ready

    async def switch_channel(self, channel_id: int) -> bool:
        """Point the monitor at another channel without dropping the gateway."""
        self.channel_id = int(channel_id)
        self._clear_channel_state()
        if self.is_connected:
            await self._emit_channel_status("Switched")
        return True

    async def reconnect(self, *, channel_id: int | None = None) -> bool:
        """Restart the gateway — used when the account token changes."""
        if channel_id is not None:
            self.channel_id = int(channel_id)
        self._clear_channel_state()
        try:
            await self.stop_background()
        except Exception:
            pass
        ready = await self.start_background()
        if ready:
            await self._emit_channel_status("Reconnected")
        else:
            self._emit_status("Reconnect timed out")
        return ready

    def _clear_channel_state(self) -> None:
        """Drop cached messages and in-flight waits for the previous channel.

        ``macro_active`` is deliberately left alone: it belongs to whoever is
        *running* (see :mod:`mudae.macro_activity`), not to the gateway. It
        used to be cleared here and restored by each caller afterwards, which
        left it false for the whole reconnect — up to 30s of an overnight run
        during which Mudae's replies to our own commands were attributed to
        whatever the user last typed by hand.
        """
        self._messages.clear()
        self._recent_acks.clear()
        self._recent_crosses.clear()
        for waiters in (self._tick_waiters, self._cross_waiters):
            for future in waiters.values():
                if not future.done():
                    future.set_result(False)
            waiters.clear()
        self._pending_macro_command = None
        self._commands = CommandContextTracker()
        self._claims = ClaimContextTracker()

    async def _resolve_channel_label(self) -> str:
        if not self._client:
            return str(self.channel_id)
        channel_label = str(self.channel_id)
        try:
            ch = self._client.get_channel(self.channel_id)
            if ch is None:
                ch = await self._client.fetch_channel(self.channel_id)
            if hasattr(ch, "name"):
                channel_label = f"#{ch.name} ({self.channel_id})"
        except Exception as exc:
            channel_label = f"{self.channel_id} (could not resolve: {exc})"
        return channel_label

    async def _emit_channel_status(self, verb: str) -> None:
        user = self._client.user if self._client else None
        name = user.name if user else "?"
        label = await self._resolve_channel_label()
        self._emit_status(f"{verb} as {name} · monitoring {label}")

    def _remember_message(self, message: discord.Message) -> None:
        self._messages[message.id] = message
        if len(self._messages) > _MESSAGE_CACHE_MAX:
            # dicts preserve insertion order; drop the oldest entries.
            for stale_id in list(self._messages)[: len(self._messages) - _MESSAGE_CACHE_MAX]:
                del self._messages[stale_id]

        return None

    def _resolve_tick_waiter(self, message_id: int, *, acknowledged: bool) -> None:
        future = self._tick_waiters.pop(message_id, None)
        if future is not None and not future.done():
            future.set_result(acknowledged)

    async def wait_for_mudae_tick(
        self,
        message_id: int,
        *,
        timeout: float = 5.0,
    ) -> bool:
        """Wait until Mudae reacts with a tick on ``message_id``, or time out."""
        if message_id in self._recent_acks:
            return True
        cached = self._messages.get(message_id)
        if cached is not None and await message_has_mudae_command_ack(cached):
            return True

        loop = asyncio.get_running_loop()
        future: asyncio.Future[bool] = loop.create_future()
        self._tick_waiters[message_id] = future
        try:
            return bool(await asyncio.wait_for(future, timeout=max(0.0, timeout)))
        except asyncio.TimeoutError:
            try:
                channel = await self._get_text_channel()
                message = await channel.fetch_message(message_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return False
            self._remember_message(message)
            return await message_has_mudae_command_ack(message)
        finally:
            self._tick_waiters.pop(message_id, None)

    async def wait_for_mudae_cross(
        self,
        message_id: int,
        *,
        timeout: float = 5.0,
    ) -> bool:
        """Wait until Mudae reacts with a red cross on ``message_id``, or time out."""
        if message_id in self._recent_crosses:
            return True
        cached = self._messages.get(message_id)
        if cached is not None and await message_has_mudae_command_deny(cached):
            return True

        loop = asyncio.get_running_loop()
        future: asyncio.Future[bool] = loop.create_future()
        self._cross_waiters[message_id] = future
        try:
            return bool(await asyncio.wait_for(future, timeout=max(0.0, timeout)))
        except asyncio.TimeoutError:
            try:
                channel = await self._get_text_channel()
                message = await channel.fetch_message(message_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return False
            self._remember_message(message)
            return await message_has_mudae_command_deny(message)
        finally:
            self._cross_waiters.pop(message_id, None)

    async def _message_for_click(
        self, message_id: int, *, refresh: bool
    ) -> "discord.Message | None":
        """The message to click on, ``None`` when it is gone for good.

        ``NotFound`` / ``Forbidden`` are permanent and answered with ``None``;
        every other ``HTTPException`` is left to propagate so the caller can
        classify and retry it.
        """
        if not refresh:
            cached = self._messages.get(message_id)
            if cached is not None:
                return cached
        channel = await self._get_text_channel()
        try:
            message = await channel.fetch_message(message_id)
        except (discord.NotFound, discord.Forbidden):
            return None
        self._remember_message(message)
        return message

    @staticmethod
    def _find_button(
        message: "discord.Message", custom_id: str
    ) -> "discord.Button | None":
        for row in message.components or []:
            if not isinstance(row, discord.ActionRow):
                continue
            for child in row.children:
                if isinstance(child, discord.Button) and child.custom_id == custom_id:
                    return child
        return None

    async def click_button(self, message_id: int, custom_id: str) -> bool:
        """Press a component button, retrying transport blips.

        This used to be ``except Exception: return False``, which made a
        mid-game stall impossible to diagnose: on 2026-08-30 a ``$ot`` board
        died at ``click failed — stopping`` with six free cells still on it and
        nothing in the log saying why. Every failure now names itself, transient
        ones are retried the way :meth:`send_command` already retried sends, and
        a dropped gateway reconnects before the retry rather than failing every
        remaining click of the game.

        ``False`` means the click is not going to work — the message or the
        button is gone, the error is not retryable, or the attempts ran out.
        """
        last_error = ""
        for attempt in range(1, _CLICK_ATTEMPTS + 1):
            try:
                # A stale cached copy is the likeliest reason a button vanishes,
                # so every attempt after the first refetches the message.
                message = await self._message_for_click(
                    message_id, refresh=attempt > 1
                )
                if message is None:
                    self._emit_status(f"Click failed: message {message_id} is gone")
                    return False
                button = self._find_button(message, custom_id)
                if button is None:
                    last_error = f"no button {custom_id} on the message"
                    if attempt < _CLICK_ATTEMPTS:
                        continue  # refetch and look again
                    break
                button.message = message
                await button.click()
                self.last_transport_error = ""
                return True
            except Exception as exc:
                if interaction_ack_missing(exc):
                    # The POST landed. The missing gateway event is discord.py
                    # giving up, not Mudae refusing the button.
                    self.last_transport_error = ""
                    return True
                last_error = f"{type(exc).__name__}: {exc}"
                if is_fatal_runtime_error(exc) or attempt >= _CLICK_ATTEMPTS:
                    break
                if not is_transient_discord_error(exc):
                    break
                self._emit_status(
                    f"Click failed ({exc}) — retry {attempt}/{_CLICK_ATTEMPTS - 1}"
                )
                # A retry cannot help while the gateway is down, and every
                # later click of this game would fail the same way.
                await self.ensure_connected()
                await asyncio.sleep(_CLICK_RETRY_SEC * attempt)
        self.last_transport_error = last_error or "unknown error"
        self._emit_status(f"Click failed: {self.last_transport_error}")
        return False

    async def add_reaction(self, message_id: int, emoji: str) -> bool:
        """React to a message, retrying transport blips like :meth:`click_button`.

        This is the claim path on servers (or accounts) with claim buttons off,
        where a roll carries no components and any emoji claims it, so a lost
        reaction costs the same as a lost click and is retried the same way.

        ``False`` means the reaction is not going to land — the message is
        gone, the error is not retryable, or the attempts ran out.
        """
        last_error = ""
        for attempt in range(1, _CLICK_ATTEMPTS + 1):
            try:
                message = await self._message_for_click(
                    message_id, refresh=attempt > 1
                )
                if message is None:
                    self._emit_status(f"React failed: message {message_id} is gone")
                    return False
                await message.add_reaction(emoji)
                self.last_transport_error = ""
                return True
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                if is_fatal_runtime_error(exc) or attempt >= _CLICK_ATTEMPTS:
                    break
                if not is_transient_discord_error(exc):
                    break
                self._emit_status(
                    f"React failed ({exc}) — retry {attempt}/{_CLICK_ATTEMPTS - 1}"
                )
                await self.ensure_connected()
                await asyncio.sleep(_CLICK_RETRY_SEC * attempt)
        self.last_transport_error = last_error or "unknown error"
        self._emit_status(f"React failed: {self.last_transport_error}")
        return False

    async def fetch_message_snapshot(self, message_id: int) -> MudaeMessageSnapshot | None:
        """Re-fetch a message from Discord (used when edits are slow to arrive)."""
        try:
            channel = await self._get_text_channel()
            message = await channel.fetch_message(message_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            message = self._messages.get(message_id)
            if message is None:
                return None
        else:
            self._remember_message(message)
        return snapshot_from_message(message, edited=True)

    async def fetch_recent_snapshots(self, *, limit: int = 8) -> list[MudaeMessageSnapshot]:
        """Recent Mudae messages in the watched channel, newest first.

        Used when a roll embed never arrives on the gateway but is already
        sitting in the channel, so the macro does not send the command twice.
        """
        try:
            channel = await self._get_text_channel()
        except Exception:
            return []
        snapshots: list[MudaeMessageSnapshot] = []
        try:
            async for message in channel.history(limit=max(1, limit)):
                if not is_mudae_message(message):
                    continue
                snapshots.append(snapshot_from_message(message))
        except Exception:
            return snapshots
        return snapshots

    async def _get_text_channel(self) -> discord.TextChannel:
        if not self._client:
            raise RuntimeError("Not connected")
        channel = self._client.get_channel(self.channel_id)
        if channel is None:
            channel = await self._client.fetch_channel(self.channel_id)
        if not isinstance(channel, discord.TextChannel):
            raise RuntimeError(f"Channel {self.channel_id} is not a text channel")
        return channel

    @staticmethod
    def _is_direct_message(message: discord.Message) -> bool:
        """A DM is any message with no guild behind it."""
        return getattr(message, "guild", None) is None

    async def _handle_mudae_dm(self, message: discord.Message, *, edited: bool) -> None:
        """Parse one Mudae DM and hand it to waiters — nothing else.

        Deliberately narrow. It does not touch ``_commands`` / ``_claims``
        (both keyed to the run channel, and a DM is not in it), does not cache
        the message for button clicks, and does **not** reach the live feed:
        that feed mirrors real channel text, and a DM is by definition not in
        the channel. All it does is let ``DiscordActions.wait_for`` see the
        reply to a command whose answer Mudae sends by mail.
        """
        self._last_event_at = time.monotonic()
        snapshot = snapshot_from_message(message, edited=edited)
        parsed = parse_message(snapshot)
        self._emit_parsed(snapshot, parsed)

    async def _handle_message(self, message: discord.Message, *, edited: bool) -> None:
        if message.channel.id != self.channel_id:
            if (
                self.allow_mudae_dms
                and self._is_direct_message(message)
                and is_mudae_message(message)
            ):
                await self._handle_mudae_dm(message, edited=edited)
            return
        self._last_event_at = time.monotonic()
        self._remember_message(message)
        snapshot = snapshot_from_message(message, edited=edited)

        # Roll embed edits: only show when a claim message was seen and footer matches it.
        if snapshot.is_mudae and snapshot.edited and snapshot.embeds:
            embed = snapshot.embeds[0]
            # A listing page is edited in place on every page click, and its
            # embed looks like a character embed (an author line and a body),
            # so the roll-edit filter below would drop every page after the
            # first before it ever reached a parser. Same for `$dl` / `$adl`.
            if _is_listing_page(snapshot_text(snapshot)):
                pass
            elif is_character_embed(embed):
                footer = embed.get("footer") or ""
                owner = get_character_owner(footer)
                if not owner or not is_ownership_footer(footer):
                    return
                confirmed = self._claims.try_confirm_embed(
                    snapshot.channel_id,
                    character_name=embed.get("author") or "",
                    owner=owner,
                )
                if confirmed is None:
                    return

        reply_to_command: str | None = None
        reply_part = 1
        reply_parts = 1
        if snapshot.is_mudae:
            if not snapshot.edited:
                if self._pending_macro_command:
                    reply_to_command = self._pending_macro_command
                    self._pending_macro_command = None
                elif not self.macro_active:
                    pending = self._commands.consume(snapshot.channel_id)
                    if pending is not None:
                        reply_to_command = pending.command
                        reply_part = pending.part
                        reply_parts = pending.parts
        elif not self.macro_active:
            self._commands.observe(snapshot)

        parsed = parse_message(
            snapshot,
            reply_to_command=reply_to_command,
            reply_part=reply_part,
            reply_parts=reply_parts,
        )
        if snapshot.is_mudae and not snapshot.edited:
            winner = parsed.fields.get("winner")
            character = parsed.fields.get("character")
            if parsed.kind in {MessageKind.CLAIM, MessageKind.MARRIAGE} and winner and character:
                self._claims.register(
                    snapshot.channel_id,
                    winner=str(winner),
                    character=str(character),
                )
        self._emit_parsed(snapshot, parsed)
        self._emit_entry(format_entry_for_gui(snapshot, parsed))

    async def _handle_reaction_add(self, reaction: discord.Reaction, user: discord.User | discord.Member) -> None:
        message = reaction.message
        if message.channel.id != self.channel_id:
            return
        user_id = getattr(user, "id", None)
        if reaction_is_mudae_command_ack(reaction, user_id):
            _remember_id(self._recent_acks, message.id)
        elif reaction_is_mudae_command_deny(reaction, user_id):
            _remember_id(self._recent_crosses, message.id)
        if message.id in self._cross_waiters and reaction_is_mudae_command_deny(
            reaction, user_id
        ):
            future = self._cross_waiters.pop(message.id)
            if not future.done():
                future.set_result(True)
            return
        if message.id not in self._tick_waiters:
            return
        if not reaction_is_mudae_command_ack(reaction, user_id):
            return
        self._resolve_tick_waiter(message.id, acknowledged=True)

    async def connect(self) -> None:
        discord_logger = logging.getLogger("discord")
        discord_logger.setLevel(logging.WARNING)

        self._client = DiscordClient(chunk_guilds_at_startup=False)

        @self._client.event
        async def on_ready() -> None:
            self._connected = True
            self._last_event_at = time.monotonic()
            await self._emit_channel_status("Connected")
            self._ready.set()

        @self._client.event
        async def on_disconnect() -> None:
            # discord.py fires this for ordinary resume cycles too, so this
            # only records the state — `ensure_connected` waits for the
            # library's own resume before escalating to a full reconnect.
            self._connected = False

        @self._client.event
        async def on_resumed() -> None:
            self._connected = True
            self._last_event_at = time.monotonic()

        @self._client.event
        async def on_message(message: discord.Message) -> None:
            try:
                await self._handle_message(message, edited=False)
            except Exception:
                logging.exception("Failed to capture message %s", getattr(message, "id", "?"))

        @self._client.event
        async def on_message_edit(_before: discord.Message, after: discord.Message) -> None:
            try:
                await self._handle_message(after, edited=True)
            except Exception:
                logging.exception("Failed to capture edit %s", getattr(after, "id", "?"))

        @self._client.event
        async def on_reaction_add(reaction: discord.Reaction, user: discord.User | discord.Member) -> None:
            await self._handle_reaction_add(reaction, user)

        self._emit_status("Connecting…")
        await self._client.start(self.token)

    async def wait_ready(self, timeout: float = 30.0) -> bool:
        try:
            await asyncio.wait_for(self._ready.wait(), timeout=timeout)
            return True
        except asyncio.TimeoutError:
            return False

    async def disconnect(self) -> None:
        self._connected = False
        self._ready.clear()
        if self._client:
            await self._client.close()
            self._client = None
        self._emit_status("Disconnected")

    @property
    def is_connected(self) -> bool:
        """True when the gateway is up *and* the client is still open.

        ``_connected`` on its own was only ever set by ``on_ready`` and cleared
        by an explicit :meth:`disconnect`, so after the first connect it was
        permanently ``True``. Every ``if not self.is_connected: reconnect``
        guard in the tree was therefore dead code — including the ones in
        :meth:`click_button` and :meth:`send_command`.
        """
        client = self._client
        if client is None or not self._connected:
            return False
        return not client.is_closed()

    def seconds_since_last_event(self) -> float:
        """How long since the gateway delivered anything for this channel.

        A zombie gateway looks identical to a quiet channel from the outside,
        so this is only meaningful to a caller that *knows* it should have
        heard something by now — a minigame that just had to recover a click
        acknowledgement over HTTP, for instance.
        """
        if not self._last_event_at:
            return 0.0
        return max(0.0, time.monotonic() - self._last_event_at)

    async def ensure_connected(self, *, settle: float = 3.0) -> bool:
        """Reconnect if the gateway is down, giving discord.py a chance first.

        discord.py resumes dropped sockets on its own, and a full
        :meth:`force_reconnect` is far more disruptive than waiting a moment,
        so this only escalates when the client has not come back by itself.
        A ``managed`` monitor never escalates: its keeper reconnects it, and
        doing it here too would hold the shared command lane meanwhile.
        """
        if self.is_connected:
            return True
        # Counted rather than clock-driven so the wait is deterministic and a
        # test that stubs out `sleep` does not spin for three real seconds.
        for _ in range(max(1, int(settle / _RESUME_POLL_SEC))):
            await asyncio.sleep(_RESUME_POLL_SEC)
            if self.is_connected:
                return True
        if self.managed:
            return False
        return await self.force_reconnect()


# Backwards-compatible alias
MudaeReader = ChannelMonitor

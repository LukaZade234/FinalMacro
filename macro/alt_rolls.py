"""Alts roll their own hourly rolls and claim the first unclaimed character.

For an alt whose Claims › Whose rolls is "main's, then own" or "own, help when
idle", with On its own rolls set to **first unclaimed**. Runs once the main's
batch is over (its rolls spent, its claim and the alts' spare claims made),
one alt at a time in turn order, so no two accounts roll at once.

Each alt rolls with the run's roll command and pacing until it claims, runs
out of rolls, or the macro stops. The claim goes through :class:`AltClaims`
(same coordinator key, same "are now married" confirmation) and with Then ›
give to main the character joins the batch-end ``$give`` queue.

An alt without a claim doesn't roll: under this policy a roll is only worth
the claim it leads to. With "Spend $rt on one more" its ``$rt`` counts as a
claim: it rolls on, and sends ``$rt`` only once another unclaimed character is
in front of it, so a batch that shows none keeps the ``$rt``. Nor does any alt while the main runs the force-divorce
farm, whose divorced target could come up on an alt's roll.

Not built: following a preset on its own rolls, and kakera / sphere buttons on
them. The first is said in the log rather than skipped silently.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Awaitable, Callable

from macro.actions import is_roll_parse_result
from macro.alt_rules import AFTER_GIVE, POLICY_FIRST
from macro.live_clock import remaining_minutes
from macro.post_roll import RollRecord
from mudae.live_feed import format_roll_line
from mudae.types import MessageKind

# Waits for one roll's embed; the command is sent again between them. In the
# main's logs 0.2% of rolls got no embed within 5 s, and nearly every resend was
# answered within a second (301 of 138,961, October to December 2026).
ROLL_WAITS_SEC = (5.0, 10.0)
# Rolls lost for good (every wait silent) before the alt stops for this batch.
MAX_MISSED_ROLLS = 2


class AltRolls:
    def __init__(
        self,
        pool: Any,
        claims: Any,
        *,
        log: Callable[[str], None] | None = None,
        farm_active: Callable[[], bool] | None = None,
        should_stop: Callable[[], bool] | None = None,
        reply_waits: tuple[float, ...] = ROLL_WAITS_SEC,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ) -> None:
        self._pool = pool
        self._claims = claims
        self._log = log or (lambda _t: None)
        self._farm_active = farm_active or (lambda: False)
        self._should_stop = should_stop or (lambda: False)
        self._waits = tuple(reply_waits)
        self._sleep = sleep
        # True while an alt's rolls are landing: the main's connection sees
        # them too and must not book them as the main's.
        self.rolling = False
        # Mudae went under maintenance during this batch: nobody rolls on.
        self._maintenance = False

    async def batch_end(self) -> int:
        """Every alt that rolls, in turn order; how many characters they claimed."""
        claimed = 0
        self._maintenance = False
        for session in list(self._pool.connected_sessions()):
            if self._should_stop() or self._maintenance:
                break
            rules = session.spec.rules
            if not rules.enabled or not rules.rolls:
                continue
            previous = session.status
            try:
                why_not = await self._blocked(session)
                if why_not:
                    self._log(f"Alts: {session.spec.name} not rolling — {why_not}")
                    continue
                session.status = "rolling"
                self.rolling = True
                self._pool.notify()
                claimed += await self._roll(session)
            except Exception as exc:  # noqa: BLE001 - one alt must not stop the next
                self._log(f"Alts: {session.spec.name} stopped rolling ({exc})")
            finally:
                self.rolling = False
                session.status = previous
                self._pool.notify()
        return claimed

    async def _blocked(self, session: Any) -> str:
        """Why this alt can't roll now, or an empty string."""
        if session.spec.rules.claims.own_policy != POLICY_FIRST:
            return "following a preset on its own rolls isn't built yet (use first unclaimed)"
        if not session.ready:
            return session.not_ready or "$bonus not read"
        if self._farm_active():
            return "the main's force-divorce farm is running"
        if self._stale(session.state) and not await self._pool.refresh_status(session):
            return "no $tu"
        state = session.state
        if state.claim_available is not True and not self._claims.own_rt_ready(session):
            left = remaining_minutes(state.claim_reset_at)
            return "no claim" + (f" (reset in {left}m)" if left else "")
        if int(state.rolls_left or 0) <= 0:
            return "no rolls left this hour"
        return ""

    async def _one_roll(self, session: Any, command: str, seen: set[int]) -> tuple[Any, Any] | None:
        """Send one roll and return its reply, sending again when it got lost.

        Before a resend the channel itself is checked, so a roll that landed
        without reaching this connection isn't rolled twice. ``None``: nothing
        came, or Mudae is under maintenance (``actions.maintenance.pending``).
        """
        actions, name = session.actions, session.spec.name
        first_id: int | None = None
        for attempt, wait in enumerate(self._waits, start=1):
            await self._pool.own_gap(session)
            sent = await actions.send_command(command, prefix=session.spec.config.prefix)
            session.last_command_at = time.monotonic()
            if first_id is None and sent is not None:
                # A slow answer to the first try counts for the second too.
                first_id = int(sent)
            if first_id is None:
                return None
            found = await actions.wait_for(
                lambda s, p: not s.edited
                and int(s.message_id) > first_id
                and int(s.message_id) not in seen
                and (p.kind == MessageKind.MAINTENANCE or is_roll_parse_result(p, roll_command=command)),
                timeout=wait,
            )
            if found is not None and found[1].kind == MessageKind.MAINTENANCE:
                self._maintenance = True
                self._log(f"Alts: Mudae is under maintenance — {name} keeps its rolls for later")
                return None
            if found is None:
                found = await actions.find_recent_roll(
                    roll_command=command, after_id=first_id, ignore_ids=seen
                )
                if found is not None:
                    self._log(f"Alts: {name} — the roll was already in the channel, not sending ${command} again")
            if found is not None:
                seen.add(int(found[0].message_id))
                return found
            if attempt < len(self._waits):
                if self._should_stop() or not session.connected:
                    return None
                self._log(f"Alts: {name} — no roll after {wait:g}s, sending ${command} again")
        return None

    @staticmethod
    def _stale(state: Any) -> bool:
        """Its ``$tu`` is missing, or a reset has passed since it was read."""
        if state.claim_available is None or state.rolls_left is None:
            return True
        return any(remaining_minutes(at) == 0 for at in (state.rolls_reset_at, state.claim_reset_at))

    async def _roll(self, session: Any) -> int:
        """Roll until nothing is left to claim with; how many were claimed."""
        name, state = session.spec.name, session.state
        # The command stays for the batch; the pace follows a preset edit at once.
        actions, command = session.actions, session.spec.config.roll_command
        self._log(f"Alts: {name} rolling its own ${command} (up to {state.rolls_left}) — first unclaimed")
        # The alt also saw the main's whole batch; none of it is an answer.
        actions.drain_queue()
        actions.maintenance.clear()  # an outage from an earlier hour
        seen: set[int] = set()
        rolled = missed = claimed = 0
        while int(state.rolls_left or 0) > 0 and session.connected and not self._should_stop():
            found = await self._one_roll(session, command, seen)
            if found is None:
                if actions.maintenance.pending or not session.connected:
                    break  # the rolls are untouched: they keep for later
                # Only Mudae knows whether the lost roll was spent, and whether
                # it is answering at all.
                self._log(f"Alts: {name} — no answer to ${command}, asking $tu")
                missed += 1
                if not await self._pool.refresh_status(session) or missed >= MAX_MISSED_ROLLS:
                    break
                if state.claim_available is not True and not self._claims.own_rt_ready(session):
                    break
                continue
            snapshot, parsed = found
            fields = dict(parsed.fields)
            if parsed.kind == MessageKind.ROLL_LIMIT:
                state.rolls_left = 0
                if fields.get("rolls_reset_minutes") is not None:
                    state.set_rolls_reset(int(fields["rolls_reset_minutes"]))
                break
            rolled += 1
            left = fields.get("rolls_left")
            state.rolls_left = int(left) if left is not None else int(state.rolls_left) - 1
            self._log(f"Alts: {name} roll {rolled} · {format_roll_line(fields)}")
            self._pool.notify()
            if fields.get("can_claim") and not fields.get("claimed") and not fields.get("free_claim"):
                record = RollRecord(snapshot.message_id, fields.get("character_name"), fields)
                give = session.spec.rules.claims.own_after == AFTER_GIVE
                if await self._claims.claim_own(session.spec.account_id, record, give=give):
                    claimed += 1
                    if not self._claims.own_rt_ready(session):
                        return claimed
                    if int(state.rolls_left or 0) > 0:
                        self._log(f"Alts: {name} rolls on — $rt ready for one more")
                elif state.claim_available is True and not fields.get("claimed"):
                    # No answer either way: only $tu knows if the claim is spent.
                    await self._pool.refresh_status(session)
                if state.claim_available is not True and not self._claims.own_rt_ready(session):
                    self._log(f"Alts: {name} stops rolling — its claim is gone")
                    return claimed
            await self._sleep(session.spec.config.roll_delay())
            if not session.spec.rules.enabled:
                break  # switched off meanwhile
        self._log(f"Alts: {name} rolled {rolled}, " + (f"claimed {claimed}" if claimed else "nothing claimed"))
        return claimed

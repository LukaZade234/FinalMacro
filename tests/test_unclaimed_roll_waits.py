"""An unclaimed roll skips the waits that only an owned character needs."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from macro.config import MacroConfig
from macro.roll_cycle import RollCycleEngine
from macro.state import AccountState
from mudae.types import MessageKind, ParseResult


@pytest.mark.parametrize(
    ("fields", "waits"),
    [
        ({"can_claim": True, "claimed": False}, []),
        ({"can_claim": False, "claimed": True}, ["fetch", "spawn"]),
        # Claim button already dead: not certain, so nothing is skipped.
        ({"can_claim": False, "claimed": False}, ["fetch", "spawn"]),
    ],
)
def test_only_unclaimed_rolls_skip_the_refetch_and_spawn_wait(fields, waits):
    seen: list[str] = []
    snapshot = SimpleNamespace(message_id=1, buttons=[], edited=False)
    parsed = ParseResult(
        kind=MessageKind.ROLL, summary="", fields={"character_name": "X", "buttons": [], **fields}
    )

    async def fetch(_message_id):
        seen.append("fetch")

    async def send_command(_command, *, prefix=None):
        return 1

    async def wait_for_roll(*, roll_command, timeout):
        return snapshot, parsed

    engine = RollCycleEngine(
        SimpleNamespace(send_command=send_command, wait_for_roll=wait_for_roll),
        MacroConfig(),
        AccountState(),
        SimpleNamespace(macro_active=False, fetch_message_snapshot=fetch),
    )

    async def spawn_wait(_parent):
        seen.append("spawn")

    engine._wait_for_matching_perk6_spawn = spawn_wait
    outcome = asyncio.run(engine._perform_roll("wa", 1, []))
    assert outcome.ok
    assert seen == waits

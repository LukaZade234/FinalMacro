"""A claim or kakera reply about another account is not this account's."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from macro.actions import DiscordActions
from macro.config import CharacterClaimRules, MacroConfig
from macro.kakera_reactor import KakeraReactor
from macro.post_roll import PostRollHandler, RollRecord
from macro.state import AccountState
from mudae.parsers.pipeline import parse_mudae_message
from mudae.types import MessageKind, MudaeMessageSnapshot, ParseResult


def _snap(content: str, message_id: int = 1) -> MudaeMessageSnapshot:
    return MudaeMessageSnapshot(
        message_id=message_id, channel_id=1, channel_name="m", guild_id=1, guild_name="s",
        author_id=1, author_name="Mudae", is_mudae=True, content=content, embeds=[],
        buttons=[], created_at="12:00:00",
    )


def _feed(actions: DiscordActions, content: str) -> None:
    snap = _snap(content)
    actions.feed(snap, parse_mudae_message(snap))


def _actions(monitor=None) -> DiscordActions:
    actions = DiscordActions(monitor or SimpleNamespace())
    actions.set_identity(lambda: ["mainuser"], lambda: [7])
    return actions


MARRY = "💖 **{}** and **Lucy** are now married! 💖"
KAKERA = "<:kakeraR:1>**{} +5,934** ($k)"


def test_wait_for_claim_skips_another_accounts_claim():
    async def run():
        actions = _actions()
        _feed(actions, MARRY.format("altuser"))
        assert await actions.wait_for_claim(timeout=0.05) is None
        _feed(actions, MARRY.format("mainuser"))
        return await actions.wait_for_claim(timeout=0.5)

    assert asyncio.run(run()).fields["winner"] == "mainuser"


def test_wait_for_claim_skips_another_accounts_interval_notice():
    async def run(user_id):
        actions = _actions()
        actions.feed(_snap(""), ParseResult(
            kind=MessageKind.CLAIM_INTERVAL, summary="", fields={"user_id": user_id}))
        return await actions.wait_for_claim(timeout=0.05)

    assert asyncio.run(run(8)) is None
    assert asyncio.run(run(7)) is not None


def test_wait_for_kakera_outcome_skips_another_accounts_payout():
    async def run():
        actions = _actions()
        _feed(actions, KAKERA.format("altuser"))
        _feed(actions, KAKERA.format("mainuser"))
        return await actions.wait_for_kakera_outcome(timeout=0.5)

    assert asyncio.run(run()).fields["claimed_by"] == "mainuser"


def test_the_reactor_does_not_take_an_alts_payout_as_its_own():
    async def run():
        actions = _actions()
        reactor = KakeraReactor(actions=actions, config=MacroConfig(),
                                state=AccountState(), log=lambda _t: None)
        _feed(actions, KAKERA.format("altuser"))
        assert not reactor._kakera_outcome_queued()
        assert await reactor._wait_for_kakera_outcome(timeout=0.05) is None
        _feed(actions, KAKERA.format("mainuser"))
        assert reactor._kakera_outcome_queued()
        return await reactor._wait_for_kakera_outcome(timeout=0.5)

    assert asyncio.run(run()).fields["claimed_by"] == "mainuser"


def test_replies_are_accepted_while_our_name_is_unknown():
    async def run():
        actions = DiscordActions(SimpleNamespace())
        _feed(actions, MARRY.format("someone"))
        return await actions.wait_for_claim(timeout=0.5)

    assert asyncio.run(run()) is not None


def test_leaving_the_lane_keeps_the_identity():
    actions = _actions()
    actions.set_lane(None, "")
    assert not actions.is_own_reply(_snap(""), ParseResult(
        kind=MessageKind.CLAIM, summary="", fields={"winner": "altuser"}))


def test_a_claim_already_queued_does_not_confirm_a_new_click():
    """Even our own older claim: only what follows the click answers it."""
    paid: list[dict] = []

    async def run():
        actions = _actions()

        async def click(_message_id, _custom_id):
            _feed(actions, MARRY.format("mainuser"))
            return True

        actions._monitor = SimpleNamespace(click_button=click)
        old = ParseResult(kind=MessageKind.CLAIM, summary="",
                          fields={"winner": "mainuser", "character": "Old"})
        actions.feed(_snap(""), old)
        handler = PostRollHandler(
            actions, MacroConfig(character_claim=CharacterClaimRules(enabled=True)),
            AccountState(own_usernames=["mainuser"]), log=lambda _t: None,
            on_claim=lambda name, _fields: paid.append(name),
        )
        await handler.claim_record(RollRecord(message_id=1, character_name="Lucy", fields={
            "can_claim": True, "claimed": False,
            "buttons": [{"label": "Claim", "custom_id": "1p2p3"}]}))

    asyncio.run(run())
    assert paid == ["Lucy"]

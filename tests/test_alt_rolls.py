"""Alts roll after the main's batch and claim the first unclaimed character."""

from __future__ import annotations

import asyncio
import datetime as dt
from dataclasses import replace
from types import SimpleNamespace

import pytest

from macro.account_pool import AccountPool, AltSpec
from macro.actions import DiscordActions
from macro.alt_claims import AltClaims
from macro.alt_rolls import AltRolls
from macro.alt_rules import AltRules
from macro.config import MacroConfig
from macro.turns import ChannelCoordinator
from mudae.parsers.pipeline import parse_message
from mudae.types import MessageKind, MudaeMessageSnapshot, ParseResult


@pytest.fixture(autouse=True)
def _short_tu_waits(monkeypatch):
    monkeypatch.setattr("macro.account_pool.TU_WAITS_SEC", (0.05, 0.05))


async def _nosleep(_s):
    return None


def _snap(message_id: int, content: str = "") -> MudaeMessageSnapshot:
    return MudaeMessageSnapshot(
        message_id=message_id, channel_id=1, channel_name="c", guild_id=1, guild_name="s",
        author_id=432610292342587392, author_name="Mudae", is_mudae=True,
        content=content, embeds=[], buttons=[], created_at="",
    )


class Channel:
    """One channel every account sees; ``script`` is what each roll shows."""

    def __init__(self, script):
        self.script = list(script)
        self.mons: dict[str, Mon] = {}
        self.next_id = 100
        self.rolled: dict[int, str] = {}
        self.sent: list[tuple[str, str]] = []

    def id(self):
        self.next_id += 1
        return self.next_id

    def say(self, snap, parsed):
        for mon in self.mons.values():
            asyncio.get_running_loop().call_soon(mon.on_parsed, snap, parsed)

    def roll(self):
        item = self.script.pop(0) if self.script else None
        if item is None:
            return
        mid = self.id()
        if item == "limit":
            self.say(_snap(mid), ParseResult(MessageKind.ROLL_LIMIT, "limit", {"rolls_left": 0}))
            return
        if item == "maintenance":
            self.say(_snap(mid), ParseResult(MessageKind.MAINTENANCE, "maintenance", {"maintenance_minutes": 3}))
            return
        name, unclaimed = item
        self.rolled[mid] = name
        self.say(_snap(mid), ParseResult(MessageKind.ROLL, name, {
            "character_name": name, "can_claim": unclaimed, "claimed": not unclaimed,
            "claim_method": "button" if unclaimed else None,
            "buttons": [{"kind": "claim", "custom_id": f"claim-{mid}"}] if unclaimed else None,
        }))


class Mon:
    def __init__(self, name, channel, on_parsed):
        self.name, self.channel, self.on_parsed = name, channel, on_parsed

    async def start_background(self):
        return True

    async def stop_background(self):
        pass

    def get_own_user_id(self):
        return abs(hash(self.name)) % 10_000

    def get_own_usernames(self):
        return [self.name]

    async def wait_for_mudae_tick(self, _message_id, *, timeout):
        return True

    async def send_command(self, command, prefix=None):
        self.channel.sent.append((self.name, command))
        sent = self.channel.id()
        if command == "wa":
            self.channel.roll()
        return sent

    async def click_button(self, message_id, _custom_id):
        text = f"\U0001f496 {self.name} and {self.channel.rolled[message_id]} are now married! \U0001f496"
        snap = _snap(self.channel.id(), text)
        self.channel.say(snap, parse_message(snap))
        return True


async def _setup(script, *, source="both", policy="first", after="give", can_claim=(True, True), rolls=5,
                 own_rt=False, rt=True, claim_reset="", **kw):
    channel = Channel(script)
    log: list[str] = []

    def make_monitor(token, _channel_id, on_parsed):
        channel.mons[token] = Mon(token, channel, on_parsed)
        return channel.mons[token]

    pool = AccountPool(ChannelCoordinator("main", [], command_gap=0, reply_hold=0),
                       make_monitor=make_monitor, make_actions=DiscordActions, log=log.append)
    rules = {"claims": {"source": source, "own_policy": policy, "own_after": after, "own_rt": own_rt}}
    await pool.start([AltSpec(a, a, a, AltRules.from_dict(rules), MacroConfig(roll_command="wa"))
                      for a in ("alt1", "alt2")], 1)
    pool.own_gap = _nosleep
    for session, ok in zip(pool.sessions.values(), can_claim):
        session.ready = True
        session.state.claim_available = ok
        session.state.rolls_left = rolls
        session.state.rt_available = rt
        session.state.claim_reset_at = claim_reset
    claims = AltClaims(pool, log=log.append, reply_timeout=0.3, rt_settle=0)
    helper = AltRolls(pool, claims, log=log.append, reply_waits=(0.1, 0.1), sleep=_nosleep, **kw)
    return SimpleNamespace(channel=channel, pool=pool, claims=claims, helper=helper, log=log)


def _run(script, **kw):
    async def go():
        t = await _setup(script, **kw)
        t.claimed = await t.helper.batch_end()
        return t

    return asyncio.run(go())


def test_each_alt_rolls_in_turn_until_it_claims_the_first_unclaimed():
    t = _run([("Owned", False), ("Reze", True), ("Makima", True)])
    assert t.claimed == 2
    assert t.channel.sent == [("alt1", "wa"), ("alt1", "wa"), ("alt2", "wa")]
    assert t.claims.pending == {"alt1": ["Reze"], "alt2": ["Makima"]}  # given at the batch end
    assert all(s.state.claim_available is False for s in t.pool.sessions.values())
    assert t.pool.sessions["alt1"].state.rolls_left == 3
    assert t.helper.rolling is False


def test_kept_claims_are_not_given_and_source_own_rolls_too():
    t = _run([("Reze", True), ("Makima", True)], source="own", after="keep")
    assert t.claimed == 2 and t.claims.pending == {}


def test_an_alt_without_a_claim_or_on_the_mains_rolls_only_does_not_roll():
    t = _run([("Reze", True)], can_claim=(False, True))
    assert t.channel.sent == [("alt2", "wa")]
    assert any("alt1 not rolling — no claim" in line for line in t.log)
    assert _run([("Reze", True)], source="main").channel.sent == []


def test_rt_buys_a_second_claim_once_another_unclaimed_character_appears():
    t = _run([("Reze", True), ("Owned", False), ("Makima", True), ("Power", True)],
             own_rt=True, can_claim=(True, False), rt=True, rolls=3)
    alt1 = [c for who, c in t.channel.sent if who == "alt1"]
    assert alt1 == ["wa", "wa", "wa", "rt"]
    assert t.claims.pending["alt1"] == ["Reze", "Makima"]
    # alt2 had no claim but its $rt: same rule, one claim.
    assert [c for who, c in t.channel.sent if who == "alt2"] == ["wa", "rt"]
    assert t.claims.pending["alt2"] == ["Power"] and t.claimed == 3


def test_rt_is_kept_when_nothing_unclaimed_appears_or_the_switch_is_off():
    t = _run([("Reze", True)] + [("Owned", False)] * 4, own_rt=True, can_claim=(True, False), rolls=4)
    assert ("alt1", "rt") not in t.channel.sent and t.pool.sessions["alt1"].state.rt_available is True
    t = _run([("Reze", True), ("Makima", True)], can_claim=(True, False))
    assert t.channel.sent == [("alt1", "wa")]


def test_rt_is_not_wasted_right_before_the_claim_reset():
    soon = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=40)).isoformat()
    t = _run([("Reze", True), ("Makima", True)], own_rt=True, can_claim=(True, False), claim_reset=soon)
    assert t.channel.sent == [("alt1", "wa")]


def test_a_claim_after_the_alts_own_roll_is_not_read_as_the_rolls_reply():
    text = "\U0001f496 **alt1** and **Pancham** are now married! \U0001f496"
    parsed = parse_message(_snap(1, text), reply_to_command="wa")
    assert parsed.kind == MessageKind.MARRIAGE
    assert (parsed.fields["winner"], parsed.fields["character"]) == ("alt1", "Pancham")


def test_an_alts_connection_pairs_replies_only_with_its_own_commands():
    async def go():
        return await _setup([])

    t = asyncio.run(go())
    assert all(mon.macro_active is True for mon in t.channel.mons.values())


def test_a_claim_whose_reply_was_missed_is_read_off_the_roll():
    async def go():
        t = await _setup([("Reze", True)], can_claim=(True, False))
        mon = t.channel.mons["alt1"]

        async def silent_click(_mid, _cid):
            return True

        async def fetch(mid):
            snap = _snap(mid)
            return replace(snap, embeds=[{"author": "Reze", "description": "Chainsaw Man\n**100**:kakera:",
                                          "footer": "Belongs to alt1"}])

        mon.click_button, mon.fetch_message_snapshot = silent_click, fetch
        await t.helper.batch_end()
        return t

    assert asyncio.run(go()).claims.pending == {"alt1": ["Reze"]}


def test_no_rolls_during_the_farm_or_after_a_stop_and_a_preset_policy_says_so():
    assert _run([("Reze", True)], farm_active=lambda: True).channel.sent == []
    assert _run([("Reze", True)], should_stop=lambda: True).channel.sent == []
    t = _run([("Reze", True)], policy="preset")
    assert t.channel.sent == [] and any("isn't built yet" in line for line in t.log)


def test_rolling_ends_with_the_rolls_the_limit_or_silence():
    assert len(_run([("Owned", False)] * 9, rolls=2).channel.sent) == 4
    assert len(_run(["limit", "limit"]).channel.sent) == 2


def test_an_unread_status_is_asked_for_first():
    async def go():
        t = await _setup([("Reze", True)], can_claim=(None, False))

        async def refresh_status(session):
            session.state.claim_available = True
            return True

        t.pool.refresh_status = refresh_status
        await t.helper.batch_end()
        return t

    assert asyncio.run(go()).channel.sent == [("alt1", "wa")]


def test_a_roll_seen_before_the_command_is_not_the_answer():
    async def go():
        t = await _setup([("Reze", True)], can_claim=(True, False))
        real = t.pool.sessions["alt1"].actions

        def stale_after_drain():
            DiscordActions.drain_queue(real)
            real.feed(_snap(5), ParseResult(MessageKind.ROLL, "Old", {"character_name": "Old", "can_claim": True}))

        real.drain_queue = stale_after_drain
        await t.helper.batch_end()
        return t

    assert asyncio.run(go()).claims.pending == {"alt1": ["Reze"]}


def test_bridge_pushes_rule_edits_to_connected_alts_and_books_no_alt_roll_as_the_mains():
    from gui.bridge import AppBridge

    old, new = AltRules(), AltRules.from_dict({"claims": {"source": "both"}})
    config = MacroConfig(roll_delay_sec=3)
    session = SimpleNamespace(spec=SimpleNamespace(rules=old, config=MacroConfig(), token="t"))
    spec = SimpleNamespace(account_id="a", rules=new, config=config, token="t")
    stub = SimpleNamespace(
        _alt_pool=SimpleNamespace(sessions={"a": session}),
        _alts_on=True, _loop=object(), _alt_main_id=lambda: "main", _alt_specs=lambda _main: [spec],
        _persist=lambda: None,
        altsChanged=SimpleNamespace(emit=lambda: None),
        _alt_is_rolling=lambda: True,
    )
    stub._sync_alts = lambda: AppBridge._sync_alts(stub)
    AppBridge._alts_edited(stub)
    # The same path carries a preset edit; nothing to connect, so no loop work.
    assert session.spec.rules is new and session.spec.config is config
    keyed = ParseResult(MessageKind.ROLL, "x", {"character_name": "x", "keys": [1], "bku": 5})
    assert AppBridge._try_record_key_events(stub, _snap(1), keyed) is False
    assert AppBridge._try_record_kakera_earning(stub, _snap(1), keyed) is False


# ---- lost rolls and late replies (2026-12-27) ------------------------------


def _lossy(script, tu=True, **kw):
    """``None`` in the script is a command Mudae never answers."""

    async def go():
        t = await _setup(script, can_claim=(True, False), **kw)
        t.tu = 0

        async def refresh_status(session):
            t.tu += 1
            return tu

        t.pool.refresh_status = refresh_status
        await t.helper.batch_end()
        return t

    return asyncio.run(go())


def test_a_lost_roll_is_sent_again_and_costs_no_roll():
    t = _lossy([None, ("Owned", False), ("Reze", True)])
    assert t.channel.sent == [("alt1", "wa")] * 3
    assert t.claims.pending == {"alt1": ["Reze"]} and t.tu == 0
    assert t.pool.sessions["alt1"].state.rolls_left == 3


def test_a_roll_the_gateway_missed_is_found_in_the_channel_not_rolled_twice():
    async def go():
        t = await _setup([None], can_claim=(True, False), rolls=1)

        async def recent(limit=8):
            return [replace(_snap(999), embeds=[{"author": "Reze", "description": "Chainsaw Man\n**100**:kakera:",
                                              "footer": "Belongs to someone"}])]

        t.channel.mons["alt1"].fetch_recent_snapshots = recent
        await t.helper.batch_end()
        return t

    t = asyncio.run(go())
    assert t.channel.sent == [("alt1", "wa")]
    assert any("already in the channel" in line for line in t.log)
    assert any("roll 1 · Reze" in line for line in t.log)


def test_when_the_resend_is_lost_too_tu_decides():
    # Mudae answers $tu: one more go. Lost again: enough for this batch.
    t = _lossy([None, None, None, None, ("Reze", True)])
    assert len(t.channel.sent) == 4 and t.tu == 2
    # It answers and the next roll lands.
    assert _lossy([None, None, ("Reze", True)]).claims.pending == {"alt1": ["Reze"]}
    # It doesn't answer at all: stop at once.
    t = _lossy([None, None, ("Reze", True)], tu=False)
    assert len(t.channel.sent) == 2 and t.tu == 1


def test_maintenance_stops_every_alt_at_once_and_keeps_the_rolls():
    async def go():
        t = await _setup(["maintenance", ("Reze", True)])
        await t.helper.batch_end()
        return t

    t = asyncio.run(go())
    assert t.channel.sent == [("alt1", "wa")]
    assert t.pool.sessions["alt1"].state.rolls_left == 5
    # The next batch starts afresh.
    asyncio.run(t.helper.batch_end())
    assert t.channel.sent[1] == ("alt1", "wa")

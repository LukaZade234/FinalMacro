"""Alt connections, the lane's reply hold, and per-account $tu."""

from __future__ import annotations

import asyncio
from asyncio import sleep as _real_sleep  # conftest makes asyncio.sleep instant
from types import SimpleNamespace

from macro.account_pool import AccountPool, AltSpec
from macro.actions import DiscordActions
from macro.alt_rules import rules_for_tier
from macro.config import MacroConfig
from macro.turns import ChannelCoordinator
from mudae.parsers.tu import parse_tu
from mudae.types import MessageKind, ParseResult


def _tu(user: str, *, claim: bool = True) -> str:
    claim_line = "you __can__ claim right now!" if claim else "you can't claim for another **1h 05** min."
    return (
        f"**{user}**, {claim_line} The next claim reset is in **41** min.\n"
        "You have **11** rolls left. Next rolls reset in **41** min.\n"
        "Power: **62%**\n"
    )


def test_tu_names_its_user():
    assert parse_tu(_tu("noa_alt")).fields["tu_user"] == "noa_alt"
    assert "tu_user" not in parse_tu("You have **3** rolls left.").fields


class FakeMonitor:
    def __init__(self, token, channel_id, on_parsed, *, user=None, fail=False):
        self.token, self.channel_id, self.on_parsed = token, channel_id, on_parsed
        self.user = user or token
        self.fail = fail
        self.sent: list[str] = []
        self.is_connected = False
        self.after_send = None

    async def start_background(self):
        self.is_connected = not self.fail
        return not self.fail

    async def stop_background(self):
        self.is_connected = False

    def get_own_user_id(self):
        return abs(hash(self.user)) % 10_000

    def get_own_usernames(self):
        return [self.user]

    async def send_command(self, command, prefix=None):
        self.sent.append(command)
        if self.after_send is not None:
            asyncio.get_running_loop().call_soon(self.after_send)
        return 1


def _spec(acc, token=None):
    return AltSpec(account_id=acc, name=acc, token=token if token is not None else acc, rules=rules_for_tier("support"), config=MacroConfig())


def _pool(fail=()):
    coord = ChannelCoordinator("main", [], reply_hold=0)
    monitors: dict[str, FakeMonitor] = {}

    def make_monitor(token, channel_id, on_parsed):
        mon = FakeMonitor(token, channel_id, on_parsed, fail=token in fail)
        monitors[token] = mon
        return mon

    pool = AccountPool(coord, make_monitor=make_monitor, make_actions=DiscordActions)
    return pool, coord, monitors


def test_failed_or_tokenless_alts_are_left_out_of_the_turn_order():
    pool, coord, _ = _pool(fail={"a2"})
    up = asyncio.run(pool.start([_spec("a1"), _spec("a2"), _spec("a3", token=""), _spec("a4")], 1))
    assert up == 2
    assert coord.roster == ["main", "a1", "a4"]
    rows = pool.snapshot()
    assert [(r["name"], r["turn"]) for r in rows][:2] == [("a1", 1), ("a4", 2)]
    assert {r["status"] for r in rows if r["turn"] == 0} == {"offline", "no token"}


def test_notification_standby_takes_alts_out_of_turns_and_back():
    pool, coord, _ = _pool()

    async def run():
        await pool.start([_spec("a1"), _spec("a2")], 1)
        await pool.release_for_notifications()
        assert coord.alts == []
        pool.restore_for_notifications()  # returns at once: the main never waits
        assert coord.alts == []
        await pool.first_tries(1)
        assert coord.alts == ["a1", "a2"]

    asyncio.run(run())


def test_alt_reads_only_its_own_tu():
    pool, _, monitors = _pool()

    async def run():
        await pool.start([_spec("a1")], 1)
        session = pool.sessions["a1"]
        mon = monitors["a1"]

        def replies():
            # The main's $tu arrives first on the alt's connection too — ignored.
            for user, claim in (("lukazade234", False), ("a1", True)):
                text = _tu(user, claim=claim)
                parsed = ParseResult(kind=MessageKind.TU, summary="", fields=parse_tu(text).fields, warnings=[])
                mon.on_parsed(SimpleNamespace(is_mudae=True, content=text, message_id=5), parsed)

        mon.after_send = replies
        task = asyncio.create_task(pool.refresh_status(session))
        assert await task is True
        assert session.state.claim_available is True
        assert mon.sent == ["tu"]
        # Mudae's name for the alt, which its transfer prompts use.
        assert session.mudae_name == "a1"
        assert session.names()[0] == "a1"

    asyncio.run(run())


def test_lane_hold_keeps_others_out_until_the_reply_is_read():
    async def run():
        coord = ChannelCoordinator("main", ["a1"], command_gap=0, reply_hold=5.0)
        events: list[str] = []

        async with coord.command_lane("main"):
            events.append("main sends $tu")

        async def alt_send():
            async with coord.command_lane("a1"):
                events.append("a1 sends")

        task = asyncio.create_task(alt_send())
        for _ in range(5):
            await asyncio.sleep(0)
        events.append("main reads reply")
        coord.reply_seen("main")
        await task
        return events

    assert asyncio.run(run()) == ["main sends $tu", "main reads reply", "a1 sends"]


def test_actions_without_a_lane_behave_as_before():
    mon = FakeMonitor("t", 1, None)
    actions = DiscordActions(mon)
    assert actions.lane_account == ""
    asyncio.run(actions.send_command("tu"))
    assert mon.sent == ["tu"]


def test_transfers_are_refused_without_the_main():
    pool, _, _ = _pool()

    async def run():
        await pool.start([_spec("a1")], 1)
        return await pool.give_to_main("a1", kind="kakera", amount=100)

    result = asyncio.run(run())
    assert not result.ok and result.reason == "main not connected"


# The alts' full $tu (2026-11-05). The main trims its own with $tuarrange.
ALT_FULL_TU = (
    "**lukijade**, you can't claim for another **27** min.\n"
    "You have **34** rolls (+**3** $mk) left. Next rolls reset in **27** min.\n"
    "$daily is available!\n\n"
    "You __can__ react to kakera right now!\n"
    "Power: **145%**\n"
    "Each kakera button consumes 30% of your reaction power.\n"
    "Your characters with 10+ keys consume half the power (15%)\n"
    "Stock: **6,337,375**<:kakera:469835869059153940>\n\n"
    "$rt is available!\n"
    "$dk is ready!\n"
    "You may vote right now!\n\n"
    "**4** $oh left for today, **1** $oc, **0** $oq and **0** $ot.\n"
    "**11h 27** min before the refill.\n"
    "Stock: **128** <:sp:1437140700604137554>\n"
    "=> $tuarrange"
)


def test_full_tu_gives_balances_minigames_and_dk():
    f = parse_tu(ALT_FULL_TU).fields
    assert f["tu_user"] == "lukijade"
    assert f["dk_stock"] == 1  # "$dk is ready!": a single-use account
    assert f["rt_available"] is True
    assert (f["kakera_stock"], f["sphere_stock"]) == (6_337_375, 128)
    assert (f["oh_total"], f["oc_total"], f["oq_total"], f["ot_total"]) == (4, 1, 0, 0)
    assert f["daily_available"] is True and f["vote_available"] is True


def test_stock_lines_without_emojis_go_by_position():
    # Copied text loses custom emojis (the user's paste of kleinam0n's $tu).
    text = ALT_FULL_TU.replace("<:kakera:469835869059153940>", "").replace(
        " <:sp:1437140700604137554>", " "
    )
    f = parse_tu(text).fields
    assert (f["kakera_stock"], f["sphere_stock"]) == (6_337_375, 128)


def test_multi_dk_wording_and_trimmed_tu():
    f = parse_tu("**lukazade234**, you __can__ claim right now!\n**2** $dk available!").fields
    assert f["dk_stock"] == 2
    # A trimmed $tu has no balances: nothing to overwrite the last values with.
    assert "kakera_stock" not in f and "oh_total" not in f
    assert "kakera_stock" not in parse_tu("+2 rolls stacked (Stock: 22,946.4)").fields


def test_full_tu_lands_on_the_alt_row():
    from macro.state import AccountState
    from macro.tu_apply import apply_tu_fields

    state = AccountState()
    apply_tu_fields(state, parse_tu(ALT_FULL_TU).fields)
    from macro.account_pool import AltSession

    session = AltSession(spec=_spec("a1"), state=state)
    pool_row = session.snapshot(1)
    assert pool_row["dk_stock"] == 1
    assert pool_row["kakera_stock"] == 6_337_375 and pool_row["sphere_stock"] == 128
    assert pool_row["minigames_left"] == {"oh": 4, "oc": 1, "oq": 0, "ot": 0}
    # A later trimmed $tu keeps the balances.
    apply_tu_fields(state, parse_tu("**a1**, you __can__ claim right now!").fields)
    assert state.kakera_stock == 6_337_375


def test_stock_lines_with_short_emoji_names():
    # Mudae's balance lines carry :kakera: and :sp: — that alone says which is which.
    text = (
        "Power: **145%**\nStock: **589** :kakera:\n\n"
        "**4** $oh left for today, **1** $oc, **0** $oq and **0** $ot.\nStock: **128** :sp:"
    )
    f = parse_tu(text).fields
    assert (f["kakera_stock"], f["sphere_stock"]) == (589, 128)
    # Order does not matter when the emoji is there.
    swapped = "Stock: **128** :sp:\nPower: **145%**\nStock: **589** :kakera:"
    f = parse_tu(swapped).fields
    assert (f["kakera_stock"], f["sphere_stock"]) == (589, 128)


def test_pass_to_main_keeps_the_reserve_and_stops_on_failure():
    from macro.transfers import TransferResult

    pool, _, _ = _pool()
    calls: list[tuple] = []

    async def run(fail_on=None):
        await pool.start([_spec("a1")], 1)
        session = pool.sessions["a1"]
        session.state.kakera_stock, session.state.sphere_stock = 6_337_375, 128
        session.harem = [{"name": "Anna (PC)", "kakera": 400}, {"name": "Lucy", "kakera": 300}]

        async def give(acc, *, character=None, kind=None, amount=None, why=""):
            calls.append((character or kind, amount))
            ok = (character or kind) != fail_on
            return TransferResult(ok, character or kind, amount=amount, character=character)

        pool.give_to_main = give
        results = await pool.pass_to_main(
            "a1", kakera_keep=337_375, spheres_keep=500, characters=["Anna (PC)", "Lucy"]
        )
        return session, results

    session, results = asyncio.run(run())
    # Spheres are below the reserve: nothing sent for them.
    assert calls == [("kakera", 6_000_000), ("Anna (PC)", None), ("Lucy", None)]
    assert session.state.kakera_stock == 337_375 and session.harem == []

    calls.clear()
    pool2, _, _ = _pool()
    pool = pool2
    session, results = asyncio.run(run(fail_on="Anna (PC)"))
    assert [c[0] for c in calls] == ["kakera", "Anna (PC)"]  # Lucy never tried
    assert not results[-1].ok


def test_silent_mmk_means_an_empty_harem(monkeypatch):
    import macro.account_pool as ap

    monkeypatch.setattr(ap, "HAREM_SILENCE_SEC", 0.2)
    pool, _, monitors = _pool()

    async def run():
        await pool.start([_spec("a1")], 1)
        session = pool.sessions["a1"]
        session.harem = [{"name": "stale", "kakera": 1}]
        source = await pool._fetch_harem(session)
        return session, source, monitors["a1"].sent

    session, source, sent = asyncio.run(run())
    assert sent == ["mmk="]
    assert session.harem == [] and session.harem_pages == 0
    assert "empty" in source


def test_mmk_reply_to_the_alts_own_command_is_read():
    """2026-11-06: kleinam0n's '$mmk=' came back as a command response, which
    the alt's harem wait did not accept — so a harem holding Lucy read as empty."""
    from mudae.parsers.pipeline import parse_message
    from mudae.types import MudaeMessageSnapshot

    pool, _, monitors = _pool()

    async def run():
        await pool.start([_spec("a1")], 1)
        session = pool.sessions["a1"]
        mon = monitors["a1"]
        content = "a1's harem\n\nTotal value: 2,931,854\n\nLucy 2,931,854 ka"
        snap = MudaeMessageSnapshot(
            message_id=5, channel_id=1, channel_name="c", guild_id=1, guild_name="s",
            author_id=432610292342587392, author_name="Mudae", is_mudae=True,
            content=content, embeds=[], buttons=[], created_at="",
        )
        mon.after_send = lambda: mon.on_parsed(snap, parse_message(snap, reply_to_command="mmk="))
        source = await pool._fetch_harem(session)
        held = await pool.holds_character("a1", "Lucy")
        return session, source, held

    session, source, held = asyncio.run(run())
    assert source == "$mmk="
    assert session.harem == [{"name": "Lucy", "kakera": 2_931_854}]
    assert held is True


def test_an_alts_commands_are_spaced_from_its_own_last_one(monkeypatch):
    """Fetch sent $tu then $mmk= at once and Mudae sometimes missed the second."""
    import macro.account_pool as ap

    slept: list[float] = []

    async def fake_sleep(sec):
        slept.append(sec)

    monkeypatch.setattr(ap.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(ap, "HAREM_SILENCE_SEC", 0)
    pool, _, monitors = _pool()

    async def run():
        await pool.start([_spec("a1")], 1)
        session = pool.sessions["a1"]
        session.last_command_at = 0.0
        await pool._fetch_harem(session)  # first command: no wait
        first = list(slept)
        await pool._fetch_harem(session)  # straight after: waits out the gap
        return first

    first = asyncio.run(run())
    assert first == []
    assert slept and slept[-1] > ap.OWN_COMMAND_GAP_SEC - 0.5


def test_an_alt_that_misses_one_reconnect_is_tried_again_the_next_hour():
    async def go():
        monitors = []

        def make_monitor(token, channel_id, on_parsed):
            monitors.append(FakeMonitor(token, channel_id, on_parsed))
            return monitors[-1]

        pool = AccountPool(ChannelCoordinator("main", []), make_monitor=make_monitor, make_actions=DiscordActions)
        await pool.start([_spec("alt1")], 1)
        up = []
        for fail in (True, False):
            await pool.release_for_notifications()
            monitors[0].fail = fail
            pool.restore_for_notifications()
            await pool.first_tries(1)
            up.append(pool.coordinator.alts)
        return up

    assert asyncio.run(go()) == [[], ["alt1"]]


# ---- keeping alts connected (2026-12-27) ----------------------------------


def _kept_pool(fail=(), tu=True):
    """A pool whose keepers run on a fast clock; ``mon.is_connected`` drops one."""
    import macro.account_pool as ap

    log: list[str] = []
    pauses: list[float] = []
    monitors: dict[str, FakeMonitor] = {}

    async def quick(sec):
        if sec != ap.LINK_POLL_SEC:
            pauses.append(sec)
        await _real_sleep(0.001)

    def make_monitor(token, channel_id, on_parsed):
        mon = FakeMonitor(token, channel_id, on_parsed, fail=token in fail)
        monitors[token] = mon

        def reply():
            parsed = ParseResult(kind=MessageKind.TU, summary="", fields=parse_tu(_tu(token)).fields, warnings=[])
            mon.on_parsed(SimpleNamespace(is_mudae=True, content=_tu(token), message_id=5), parsed)

        mon.after_send = reply if tu else None
        return mon

    pool = AccountPool(
        ChannelCoordinator("main", [], command_gap=0, reply_hold=0),
        make_monitor=make_monitor, make_actions=DiscordActions, log=log.append, keeper_sleep=quick,
    )
    return SimpleNamespace(pool=pool, mons=monitors, log=log, pauses=pauses, coord=pool.coordinator)


async def _until(check, timeout=2.0):
    end = asyncio.get_running_loop().time() + timeout
    while not check():
        assert asyncio.get_running_loop().time() < end, "never happened"
        await _real_sleep(0.002)


def test_a_dropped_alt_is_noticed_at_once_and_reconnected():
    async def go():
        t = _kept_pool()
        await t.pool.start([_spec("a1"), _spec("a2")], 1)
        t.mons["a1"].fail = True  # the first tries at coming back fail
        t.mons["a1"].is_connected = False
        # No waiting for the keeper: it may not act from this moment.
        assert [s.account_id for s in t.pool.connected_sessions()] == ["a2"]
        assert t.pool.snapshot()[0]["status"] == "offline"
        await _until(lambda: len(t.pauses) >= 3)
        assert t.coord.alts == ["a2"]
        t.mons["a1"].fail = False
        await _until(lambda: t.coord.alts == ["a1", "a2"])
        assert t.mons["a1"].sent == []  # no session running: no $tu
        await t.pool.stop()
        return t

    t = asyncio.run(go())
    assert t.pauses == sorted(t.pauses)
    assert any("a1 lost its connection" in line for line in t.log)
    assert any("a1 is connected again" in line for line in t.log)


def test_a_resume_within_the_grace_is_not_a_reconnect():
    async def go():
        t = _kept_pool()
        await t.pool.start([_spec("a1")], 1)
        t.mons["a1"].is_connected = False
        await _real_sleep(0)
        t.mons["a1"].is_connected = True
        await _real_sleep(0.03)
        assert t.coord.alts == ["a1"]
        await t.pool.stop()
        return t.log

    assert asyncio.run(go()) == ["Alts: 1/1 connected"]


def test_an_alt_that_never_connected_is_retried_without_notification_mode():
    async def go():
        t = _kept_pool(fail={"a1"})
        assert await t.pool.start([_spec("a1"), _spec("a2")], 1) == 1
        t.mons["a1"].fail = False
        await _until(lambda: t.coord.alts == ["a1", "a2"])
        await t.pool.stop()
        return t.log

    log = asyncio.run(go())
    assert sum("could not connect" in line for line in log) == 1


def test_an_alt_back_mid_session_reads_its_tu_before_it_may_act():
    async def go():
        t = _kept_pool(fail={"a1"})
        await t.pool.start([_spec("a1"), _spec("a2")], 1)
        await t.pool.refresh_all()  # the session's $tu round, without a1
        assert t.mons["a1"].sent == [] and t.mons["a2"].sent == ["tu"]
        seen = []
        t.pool._on_change = lambda: seen.append((t.pool.sessions["a1"].link, "a1" in t.coord.alts))
        t.mons["a1"].fail = False
        await _until(lambda: "a1" in t.coord.alts)
        assert ("reading $tu", False) in seen
        assert t.mons["a1"].sent == ["tu"]
        assert t.pool.sessions["a1"].state.claim_available is True
        # Its once-a-day steps are offered once, at the end of the batch.
        assert [s.account_id for s in t.pool.take_late()] == ["a1"]
        assert t.pool.take_late() == []
        t.pool._on_change = lambda: None
        await t.pool.stop()

    asyncio.run(go())


def test_a_refused_token_is_not_tried_again():
    async def go():
        t = _kept_pool(fail={"a1"})
        real = t.pool._make_monitor

        def refused(*args):
            mon = real(*args)
            mon.login_refused = True
            return mon

        t.pool._make_monitor = refused
        await t.pool.start([_spec("a1")], 1)
        await _real_sleep(0.02)
        assert t.pauses == []
        await t.pool.release_for_notifications()
        t.pool.restore_for_notifications()
        assert t.pool.sessions["a1"].link == "token refused"
        return t.log

    assert any("refused its token" in line for line in asyncio.run(go()))


def test_an_action_ending_after_the_release_does_not_strand_the_alt():
    """Its ``finally`` puts "watching" back; the restore used to go by that."""

    async def go():
        t = _kept_pool()
        await t.pool.start([_spec("a1")], 1)
        await t.pool.release_for_notifications()
        t.pool.sessions["a1"].status = "watching"
        assert t.pool.snapshot()[0]["status"] == "standby"
        t.pool.restore_for_notifications()
        await t.pool.first_tries(1)
        assert t.coord.alts == ["a1"]
        await t.pool.stop()

    asyncio.run(go())


def test_the_main_does_not_wait_for_a_slow_alt():
    async def go():
        t = _kept_pool()
        await t.pool.start([_spec("a1"), _spec("a2")], 1)
        await t.pool.release_for_notifications()
        gate = asyncio.Event()

        async def slow():
            await gate.wait()
            t.mons["a1"].is_connected = True
            return True

        t.mons["a1"].start_background = slow
        t.pool.restore_for_notifications()
        await _until(lambda: t.coord.alts == ["a2"])
        loop = asyncio.get_running_loop()
        began = loop.time()
        await t.pool.first_tries(0.05)  # the farm's wait is bounded
        assert loop.time() - began < 1
        # And leaving again ends the attempt instead of waiting it out.
        await asyncio.wait_for(t.pool.release_for_notifications(), 1)
        assert t.pool.sessions["a1"].keeper is None
        gate.set()
        await t.pool.stop()

    asyncio.run(go())


def test_release_ends_a_keeper_whose_cancel_was_swallowed():
    """``ChannelMonitor.stop_background`` swallows a cancel while it awaits its task."""

    async def go():
        t = _kept_pool()
        await t.pool.start([_spec("a1")], 1)
        await t.pool.release_for_notifications()

        async def stubborn():
            try:
                await _real_sleep(30)
            except asyncio.CancelledError:
                pass
            await _real_sleep(30)

        t.mons["a1"].start_background = stubborn
        t.pool.restore_for_notifications()
        await _real_sleep(0.01)
        await asyncio.wait_for(t.pool.release_for_notifications(), 3)
        assert t.pool.sessions["a1"].link == "standby"

    asyncio.run(go())


def test_a_real_monitor_under_the_keeper_drops_reconnects_and_closes():
    """The fakes above skip ``ChannelMonitor``'s own reconnect and cancel handling."""
    from mudae.discord_reader import ChannelMonitor

    class Client:
        def __init__(self):
            self.closed = False
            self.user = SimpleNamespace(id=7, name="a1", global_name=None, display_name=None)

        def is_closed(self):
            return self.closed

        async def close(self):
            self.closed = True

    opened: list[Client] = []

    class Monitor(ChannelMonitor):
        hang = False

        async def connect(self):
            self._client = Client()
            opened.append(self._client)
            if not self.hang:
                self._connected = True
                self._ready.set()
            await asyncio.Event().wait()

    async def quick(_sec):
        await _real_sleep(0.001)

    async def go():
        log: list[str] = []
        pool = AccountPool(
            ChannelCoordinator("main", []),
            make_monitor=lambda token, channel, on_parsed: Monitor(token, channel, on_parsed=on_parsed),
            make_actions=DiscordActions, log=log.append, keeper_sleep=quick,
        )
        assert await pool.start([_spec("a1")], 1) == 1
        monitor = pool.sessions["a1"].monitor
        opened[0].closed = True  # the gateway dies by itself
        await _until(lambda: len(opened) == 2 and pool.coordinator.alts == ["a1"])
        assert monitor.macro_active is True
        await pool.release_for_notifications()
        assert opened[1].closed and not monitor.is_connected
        # Leaving while an attempt is still hanging.
        monitor.hang = True
        pool.restore_for_notifications()
        await _until(lambda: len(opened) == 3)
        await asyncio.wait_for(pool.release_for_notifications(), 3)
        assert opened[2].closed and len(opened) == 3
        await pool.stop()

    asyncio.run(go())


def test_the_bridge_lets_a_late_alt_catch_up_at_the_batch_end(tmp_path):
    from unittest.mock import AsyncMock, patch

    import gui.bridge as gb
    import macro.account_pool as ap
    from macro.alt_ledger import AltLedger

    t = _kept_pool(fail={"a2"})
    bridge = gb.AppBridge()
    bridge._alt_ledger = AltLedger(tmp_path / "ledger.json")
    accounts = {a: SimpleNamespace(id=a, name=a, token=a) for a in ("a1", "a2")}
    bridge._accounts = SimpleNamespace(accounts=[], find_account=accounts.get)
    bridge._alts = SimpleNamespace(
        sync=lambda _a: False, enabled_alt_ids=lambda _a: list(accounts),
        get=lambda _acc: rules_for_tier("support"),
    )
    engine = SimpleNamespace(write_activity=lambda *_a, **_k: None, force_divorce_active=False, stop_requested=False)
    bridge._engine = engine
    daily: list[list[str]] = []

    async def run_due(self, sessions=None):
        chosen = self._pool.connected_sessions() if sessions is None else sessions
        daily.append([s.account_id for s in chosen])

    async def go():
        with (
            patch.object(ap, "AccountPool", lambda *_a, **_k: t.pool),
            patch.object(bridge, "_refresh_alt_sheets"),
            patch("macro.alt_daily.AltDaily.run_due", run_due),
            patch("macro.alt_passing.AltPassing.batch_end", AsyncMock()),
        ):
            await bridge._start_alts("main", 1)
            await engine.before_roll_batch()
            assert daily == [["a1"]]
            t.mons["a2"].fail = False
            await _until(lambda: t.pool.sessions["a2"].connected)
            bridge._macro_state.rolls_left = 3
            await engine.alt_batch_end([])  # cut short by a claim: still rolling
            assert daily == [["a1"]]
            bridge._macro_state.rolls_left = 0
            await engine.alt_batch_end([])
            assert daily == [["a1"], ["a2"]]
            before = [len(m.sent) for m in t.mons.values()]
            await engine.alt_fd_settle()  # nobody on a first try, all just read
            assert [len(m.sent) for m in t.mons.values()] == before
            await bridge._stop_alts()
            assert engine.alt_fd_settle is None

    asyncio.run(go())


def test_an_alts_lost_tu_is_sent_again(monkeypatch):
    import macro.account_pool as ap

    monkeypatch.setattr(ap, "TU_WAITS_SEC", (0.05, 0.05))
    monkeypatch.setattr(ap, "OWN_COMMAND_GAP_SEC", 0)

    async def go(lost):
        t = _kept_pool()
        await t.pool.start([_spec("a1")], 1)
        mon = t.mons["a1"]
        reply = mon.after_send
        mon.after_send = lambda: reply() if len(mon.sent) > lost else None
        ok = await t.pool.refresh_status(t.pool.sessions["a1"])
        await t.pool.stop()
        return ok, mon.sent

    assert asyncio.run(go(1)) == (True, ["tu", "tu"])
    assert asyncio.run(go(9)) == (False, ["tu", "tu"])


def _silent_pool(monkeypatch):
    import macro.account_pool as ap

    monkeypatch.setattr(ap, "TU_WAITS_SEC", (0.01, 0.01, 0.01))
    monkeypatch.setattr(ap, "TU_WAITS_SILENT_SEC", (0.01,))
    monkeypatch.setattr(ap, "OWN_COMMAND_GAP_SEC", 0)
    return _kept_pool()


def test_a_silent_alt_leaves_the_turns_and_is_back_at_its_first_answer(monkeypatch):
    async def go():
        t = _silent_pool(monkeypatch)
        await t.pool.start([_spec("a1"), _spec("a2")], 1)
        mon, session = t.mons["a1"], t.pool.sessions["a1"]
        reply = mon.after_send
        mon.after_send = lambda: reply() if len(mon.sent) > 4 else None
        await t.pool.refresh_all()
        assert mon.sent == ["tu"] * 3 and t.coord.alts == ["a2"]
        assert not session.connected and session.alive
        assert session.snapshot(0)["notice"]["detail"].startswith("Tries again at ")
        await _until(lambda: "a1" in t.coord.alts)
        assert mon.sent == ["tu"] * 5  # one lost background try, then the answer
        assert session.notice() == {} and session.silent_since == ""
        assert [s.account_id for s in t.pool.take_late()] == ["a1"]
        await t.pool.stop()
        return t.log

    log = asyncio.run(go())
    assert sum("no answer to $tu" in line for line in log) == 1
    assert any("answers again" in line for line in log)


def test_a_silent_alt_sits_out_until_the_next_session_after_its_tries(monkeypatch):
    async def go():
        t = _silent_pool(monkeypatch)
        await t.pool.start([_spec("a1")], 1)
        mon, session = t.mons["a1"], t.pool.sessions["a1"]
        reply, mon.after_send = mon.after_send, None
        await t.pool.refresh_all()
        await _until(lambda: session.silent_task.done())
        assert mon.sent == ["tu"] * 6  # three at the start, three in the background
        assert [p for p in t.pauses if p >= 60] == [60.0, 120.0, 120.0]
        assert "next rolls refresh" in session.notice()["detail"]
        # Next session: one try, and an answer puts it straight back.
        t.pool.session_over()
        mon.after_send = reply
        await t.pool.refresh_all()
        assert mon.sent == ["tu"] * 7 and t.coord.alts == ["a1"]
        await t.pool.stop()

    asyncio.run(go())


def test_a_silent_alt_that_drops_or_is_released_stops_asking(monkeypatch):
    async def go():
        t = _silent_pool(monkeypatch)

        async def slow(sec):
            await _real_sleep(0.001 if sec < 60 else 30)

        t.pool._keeper_sleep = slow
        await t.pool.start([_spec("a1")], 1)
        t.mons["a1"].after_send = None
        await t.pool.refresh_all()
        task = t.pool.sessions["a1"].silent_task
        assert not task.done()
        await t.pool.release_for_notifications()
        assert task.done() and t.pool.sessions["a1"].link == "standby"
        await t.pool.stop()

    asyncio.run(go())


# ---- changes while the pool runs (2026-12-27) ------------------------------


def test_an_alt_switched_on_mid_run_joins_and_one_switched_off_leaves():
    async def go():
        t = _kept_pool()
        await t.pool.start([_spec("a1")], 1)
        await t.pool.refresh_all()
        assert await t.pool.sync([_spec("a2"), _spec("a1")], 1) == ["a2"]
        await _until(lambda: "a2" in t.coord.alts)
        assert t.coord.alts == ["a2", "a1"]  # the order given, not of joining
        assert t.mons["a2"].sent == ["tu"]  # the session's $tu round had passed
        kept = t.mons["a2"]
        assert await t.pool.sync([_spec("a2")], 1) == []
        assert t.coord.alts == ["a2"] and list(t.pool.sessions) == ["a2"]
        assert not t.mons["a1"].is_connected and t.mons["a2"] is kept
        await t.pool.stop()

    asyncio.run(go())


def test_an_alt_switched_off_finishes_what_it_is_doing_first():
    async def go():
        t = _kept_pool()
        await t.pool.start([_spec("a1")], 1)
        t.pool.sessions["a1"].status = "giving to main"
        task = asyncio.create_task(t.pool.sync([], 1))
        await _until(lambda: t.coord.alts == [])  # nothing new goes to it
        await _real_sleep(0.02)
        assert t.mons["a1"].is_connected and not task.done()
        t.pool.sessions["a1"].status = "watching"
        await task
        assert not t.mons["a1"].is_connected and t.pool.sessions == {}

    asyncio.run(go())


def test_a_new_token_replaces_a_refused_alt_and_keeps_what_it_owes():
    async def go():
        t = _kept_pool()
        await t.pool.start([_spec("a1")], 1)
        old = t.pool.sessions["a1"]
        old.link, old.claimed_for_main = "token refused", ["Flareon"]
        await t.pool.sync([_spec("a1", token="fresh")], 1)
        await _until(lambda: t.coord.alts == ["a1"])
        new = t.pool.sessions["a1"]
        assert new is not old and new.spec.token == "fresh"
        assert new.claimed_for_main == ["Flareon"]
        await t.pool.stop()

    asyncio.run(go())


def test_an_alt_added_between_sessions_waits_for_the_main():
    async def go():
        t = _kept_pool()
        await t.pool.start([_spec("a1")], 1)
        await t.pool.release_for_notifications()
        await t.pool.sync([_spec("a1"), _spec("a2")], 1)
        await _real_sleep(0.01)
        assert not t.mons["a2"].is_connected and t.coord.alts == []
        t.pool.restore_for_notifications()
        await _until(lambda: t.coord.alts == ["a1", "a2"])
        await t.pool.stop()
        assert await t.pool.sync([_spec("a1")], 1) == [] and t.pool.sessions == {}

    asyncio.run(go())


def test_the_bridge_connects_an_alt_enabled_mid_run(tmp_path):
    from unittest.mock import patch

    import gui.bridge as gb
    import macro.account_pool as ap
    from macro.alt_ledger import AltLedger

    t = _kept_pool()
    bridge = gb.AppBridge()
    bridge._alt_ledger = AltLedger(tmp_path / "ledger.json")
    accounts = {a: SimpleNamespace(id=a, name=a, token=a) for a in ("a1", "a2")}
    on = ["a1"]
    bridge._accounts = SimpleNamespace(accounts=[], active_account_id="main", find_account=accounts.get)
    bridge._alts = SimpleNamespace(
        sync=lambda _a: False, enabled_alt_ids=lambda _a: list(on),
        get=lambda _acc: rules_for_tier("support"),
    )
    bridge._engine = SimpleNamespace(write_activity=lambda *_a, **_k: None, force_divorce_active=False, stop_requested=False)

    async def go():
        with (
            patch.object(ap, "AccountPool", lambda *_a, **_k: t.pool),
            patch.object(bridge, "_refresh_alt_sheets") as sheets,
            patch.object(bridge, "_home_discord_channel_id", lambda: 1),
        ):
            bridge._alts_on, bridge._loop = True, asyncio.get_running_loop()
            await bridge._start_alts("main", 1)
            on.append("a2")
            bridge._sync_alts()
            await _until(lambda: t.coord.alts == ["a1", "a2"])
            sheets.assert_called_with("a2")
            on.clear()
            bridge._sync_alts()
            await _until(lambda: bridge._alt_pool is None)
            assert bridge._engine.before_roll_batch is None
            bridge._loop = None

    asyncio.run(go())


def test_the_farm_reads_alts_it_knows_nothing_about(monkeypatch):
    """2026-12-29: started with no hourly rolls, the farm hunted before the
    alts' first $tu, so their claims and $rt never counted as slots."""
    import macro.account_pool as ap

    monkeypatch.setattr(ap, "OWN_COMMAND_GAP_SEC", 0)

    async def go():
        t = _kept_pool()
        await t.pool.start([_spec("a1"), _spec("a2")], 1)
        first, second = t.pool.sessions["a1"], t.pool.sessions["a2"]
        assert first.state.rt_available is None
        await t.pool.read_for_farm()
        assert [m.sent for m in t.mons.values()] == [["tu"], ["tu"]]
        assert first.state.claim_available is not None
        # Known now: neither the farm nor the session start asks again.
        await t.pool.read_for_farm()
        await t.pool.refresh_all(unless_read_within=ap.JUST_READ_SEC)
        assert [m.sent for m in t.mons.values()] == [["tu"], ["tu"]]
        # A passed claim reset, or an old reading, is asked again.
        first.state.claim_available = False
        first.state.claim_reset_at = "2020-01-01T00:00:00+00:00"
        second.read_at -= ap.FARM_READ_MAX_AGE_SEC + 1
        await t.pool.read_for_farm()
        assert [m.sent for m in t.mons.values()] == [["tu"] * 2, ["tu"] * 2]
        await t.pool.stop()

    asyncio.run(go())

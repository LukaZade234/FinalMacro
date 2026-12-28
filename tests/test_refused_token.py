"""A token Discord refuses: nothing is retried, and the user is told."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import discord
import pytest

import gui.bridge as gb
from macro.account_daily_runtime import AccountDailyRuntime
from mudae.discord_reader import ChannelMonitor


class _Closed(Exception):
    code = 4004


class _Monitor(ChannelMonitor):
    error: Exception = discord.LoginFailure("Improper token has been passed")
    up_first = False

    async def connect(self) -> None:
        self.tries = getattr(self, "tries", 0) + 1
        if self.up_first:
            self._ready.set()
            await asyncio.sleep(0)
        raise self.error


def test_a_refused_login_answers_at_once_and_is_never_tried_again():
    async def go():
        told: list[str] = []
        mon = _Monitor(token="bad", channel_id=1)
        mon.on_login_refused = told.append
        assert await asyncio.wait_for(mon.start_background(), 1) is False
        assert await asyncio.wait_for(mon.force_reconnect(), 1) is False
        assert mon.login_refused and mon.tries == 1 and told == ["bad"]
        mon.token = "new"  # a different token is asked about
        await asyncio.wait_for(mon.force_reconnect(), 1)
        assert mon.tries == 2

    asyncio.run(go())


def test_a_token_reset_mid_run_counts_as_refused():
    async def go():
        told: list[str] = []
        mon = _Monitor(token="bad", channel_id=1)
        mon.error, mon.up_first, mon.on_login_refused = _Closed(), True, told.append
        await mon.start_background()
        await asyncio.wait({mon._connect_task})
        assert told == ["bad"]
        assert await mon.force_reconnect() is False and mon.tries == 1

    asyncio.run(go())


@pytest.fixture
def bridge():
    b = gb.AppBridge()
    accounts = [SimpleNamespace(id="m", name="main", token="tok-m"), SimpleNamespace(id="x", name="other", token="tok-x")]
    b._accounts = SimpleNamespace(
        accounts=accounts, find_account=lambda i: next((a for a in accounts if a.id == i), None)
    )
    b.lines = []
    b._append_activity_log = lambda text, **_k: b.lines.append(text)
    b._run_token, b._run_account_id = "tok-m", "m"
    b._stop_event = SimpleNamespace(set=lambda: b.lines.append("STOP"), is_set=lambda: False)
    yield b
    b._stop_event = None


def test_the_run_stops_and_the_notice_stays_until_the_token_changes(bridge):
    stopped = []
    bridge._engine = SimpleNamespace(is_running=True, stop=lambda: stopped.append(1))
    bridge._on_run_login_refused("tok-m")
    assert stopped == [1] and bridge.lines[-1] == "STOP"
    assert "refused main's token" in bridge.lines[0] and "tok-m" not in bridge.lines[0]
    assert bridge.refusedTokenName() == "main"
    bridge._accounts.accounts[0].token = "tok-new"
    assert bridge.refusedTokenName() == ""
    bridge._engine = None


def test_another_accounts_refused_token_only_skips_its_dailies(bridge):
    bridge._on_run_login_refused("tok-x")
    assert "STOP" not in bridge.lines and "refused other's token" in bridge.lines[0]
    assert [a.id for a in bridge._daily_accounts()] == ["m"]
    assert bridge.refusedTokenName() == ""


def test_dailies_do_not_repeat_a_switch_to_a_refused_token():
    calls: list[str] = []

    async def switch(token, _channel):
        calls.append(token)
        return False

    runtime = AccountDailyRuntime.__new__(AccountDailyRuntime)
    runtime._switch_to, runtime._refused = switch, lambda token: token == "bad"
    assert asyncio.run(runtime.switch_with_retries("bad", 1)) is False
    assert calls == ["bad"]


def test_accounts_marks_a_refused_token_until_it_is_replaced(bridge):
    bridge._note_refused_token("tok-x")  # how an alt's connection reports it
    assert bridge.tokenRefused("x") and not bridge.tokenRefused("m")
    assert not bridge.tokenRefused("gone")
    bridge._accounts.accounts[1].token = ""
    assert not bridge.tokenRefused("x")
    bridge._accounts.accounts[1].token = "tok-new"
    assert not bridge.tokenRefused("x")

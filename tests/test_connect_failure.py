"""Connect that fails says why, and can be pressed again."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import discord
import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication

import gui.bridge as gb


@pytest.fixture
def bridge(monkeypatch):
    app = QApplication.instance() or QApplication([])
    b = gb.AppBridge()
    b._alts_on = False
    target = SimpleNamespace(
        token="t", discord_channel_id="1", macro_config=b._presets.active_preset(), preset_id="default",
        account_id="acc", channel_profile_id="chan", label="x",
    )
    monkeypatch.setattr(gb, "resolve_run_target", lambda *_a: target)
    for name in ("_persist", "_ensure_target_for_active", "_restore_known_run_state", "_bind_run_target_metadata"):
        monkeypatch.setattr(b, name, lambda *_a, **_k: None)

    async def idle() -> None:
        await asyncio.sleep(0)

    monkeypatch.setattr(b, "_account_daily_loop", idle)
    monkeypatch.setattr(b, "_us_schedule_loop", idle)
    b.said, b.logged = [], []
    b.statusChanged.connect(b.said.append)
    monkeypatch.setattr(b, "_append_activity_log", lambda text, **_k: b.logged.append(text))
    yield b
    app.processEvents()


def _press(b) -> None:
    b.connect()
    deadline = time.monotonic() + 5
    while b._thread.is_alive() and time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.01)
    QCoreApplication.processEvents()


def test_a_failed_connect_shows_the_reason_and_the_button_works_again(bridge, monkeypatch):
    tries = []

    async def unreachable(self) -> None:
        tries.append(1)
        raise ConnectionError("cannot reach discord")

    monkeypatch.setattr(gb.ChannelMonitor, "connect", unreachable)
    for press in (1, 2):
        _press(bridge)
        assert not bridge._thread.is_alive() and not bridge.connecting and not bridge.connected
        assert bridge.said[-1] == "Could not connect: ConnectionError: cannot reach discord"
        assert len(tries) == len(bridge.logged) == press


def test_an_error_before_the_connection_does_not_stay_on_connecting(bridge, monkeypatch):
    def broken(*_a, **_k):
        raise RuntimeError("bad setup")

    monkeypatch.setattr(gb, "ChannelMonitor", broken)
    _press(bridge)
    assert not bridge.connecting and bridge.said[-1] == "Could not connect: RuntimeError: bad setup"


@pytest.mark.parametrize(("uv", "command"), [("/usr/bin/uv", "uv pip install"), (None, "-m pip install")])
def test_a_cloudflare_refusal_says_how_to_fix_it(bridge, monkeypatch, uv, command):
    async def refused(self) -> None:
        response = SimpleNamespace(status=403, status_code=403, reason="Forbidden")
        raise discord.Forbidden(response, {"message": "internal network error", "code": 40333})

    monkeypatch.setattr("mudae.discord_reader.shutil.which", lambda _name: uv)
    monkeypatch.setattr(gb.ChannelMonitor, "connect", refused)
    _press(bridge)
    said = bridge.said[-1]
    assert "Cloudflare refused" in said and command in said and said.endswith("-U curl-cffi")

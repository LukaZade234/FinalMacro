"""Tests for persisted macro session logs."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from macro.activity_log import ActivityLog, ActivityLogEntry
from macro.session_log import SessionLogRecorder, format_session_text, session_log_dir
from macro.state import AccountState


def test_session_log_writes_json_and_text(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("macro.session_log._SESSION_DIR", tmp_path)
    recorder = SessionLogRecorder()
    recorder.start(mode="hourly", account="Main", preset="default", channel="#mudae")
    recorder.write(
        ActivityLogEntry(text="Sent $tu", severity="info"),
        ts="2026-07-07T01:00:00+00:00",
    )
    recorder.write(
        ActivityLogEntry(text="kakera: wait outcome", severity="debug"),
        ts="2026-07-07T01:00:04+00:00",
    )
    path = recorder.finish("finished")
    assert path is not None
    assert path.is_file()
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["meta"]["mode"] == "hourly"
    assert payload["meta"]["reason"] == "finished"
    assert len(payload["lines"]) == 2
    text_path = path.with_suffix(".log")
    assert text_path.is_file()
    text = text_path.read_text(encoding="utf-8")
    assert "Sent $tu" in text
    assert "[debug] kakera: wait outcome" in text


def test_activity_log_debug_is_session_only(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("macro.session_log._SESSION_DIR", tmp_path)
    state = AccountState()
    recorder = SessionLogRecorder()
    recorder.start(mode="us", account="A", preset="p", channel="c")
    log = ActivityLog(state, session=recorder)
    log.write("visible line")
    log.debug("hidden debug line")
    assert [entry.text for entry in state.activity_log] == ["visible line"]
    path = recorder.finish("stopped")
    assert path is not None
    payload = json.loads(path.read_text(encoding="utf-8"))
    texts = [row["text"] for row in payload["lines"]]
    assert texts == ["visible line", "hidden debug line"]


def test_format_session_text_header() -> None:
    text = format_session_text(
        {
            "meta": {
                "mode": "hourly",
                "account": "Main",
                "preset": "default",
                "channel": "#x",
                "started_at": "2026-07-07T01:00:00+00:00",
                "ended_at": "2026-07-07T01:30:00+00:00",
                "reason": "finished",
                "line_count": 1,
            },
            "lines": [{"ts": "2026-07-07T01:00:01+00:00", "severity": "info", "text": "Roll 1"}],
        }
    )
    assert "# mode=hourly" in text
    assert "Roll 1" in text


def test_session_log_embeds_minigame_board(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("macro.session_log._SESSION_DIR", tmp_path)
    recorder = SessionLogRecorder()
    recorder.start(mode="oh", account="Main", preset="default", channel="#mudae")
    recorder.attach_minigame(
        {
            "game": "oh",
            "clicks": [{"cell": 7, "emoji": "spD", "resolved": ["spP"], "paid": True}],
            "board": ["spU"] * 25,
            "clicks_paid": 1,
            "clicks_budget": 5,
            "base_value": 5,
        }
    )
    path = recorder.finish("finished")
    assert path is not None
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["minigames"][0]["game"] == "oh"
    assert payload["minigames"][0]["clicks"][0]["resolved"] == ["spP"]
    text = path.with_suffix(".log").read_text(encoding="utf-8")
    assert "$oh" in text
    assert "1/5 paid" in text


def test_session_log_dir_points_under_data() -> None:
    # Tests run with the folder redirected (conftest), so ask a fresh import.
    code = "from macro.session_log import session_log_dir as d; print(d().parent.name, d().name)"
    root = Path(__file__).resolve().parent.parent
    out = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True)
    assert out.stdout.split() == ["data", "session_logs"]


def test_lines_are_on_disk_before_the_session_ends(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("macro.session_log._SESSION_DIR", tmp_path)
    recorder = SessionLogRecorder()
    recorder.start(mode="hourly", account="Main", preset="default", channel="c")
    recorder.write(ActivityLogEntry(text="Roll 1: $wa"), ts="2026-07-07T01:00:00+00:00")
    recorder.write(ActivityLogEntry(text="detail", severity="debug"), ts="2026-07-07T01:00:01+00:00")
    # A crash here: nothing calls finish().
    (live,) = tmp_path.iterdir()
    text = live.read_text(encoding="utf-8")
    assert "reason=running" in text
    assert text.endswith("[01:00:00] Roll 1: $wa\n[01:00:01] [debug] detail\n")
    path = recorder.finish("stopped")
    assert path is not None and path.with_suffix(".log") == live  # the same file, completed
    assert "reason=stopped" in live.read_text(encoding="utf-8")
    assert len(list(tmp_path.iterdir())) == 2


def test_a_session_survives_an_unwritable_log_folder(tmp_path: Path, monkeypatch) -> None:
    blocked = tmp_path / "file"
    blocked.write_text("")
    monkeypatch.setattr("macro.session_log._SESSION_DIR", blocked / "logs")
    recorder = SessionLogRecorder()
    recorder.start(mode="hourly", account="Main", preset="p", channel="c")
    recorder.write(ActivityLogEntry(text="x"), ts="")
    assert recorder.active


def test_state_payload_leaves_the_activity_log_to_its_own_feed() -> None:
    state = AccountState()
    ActivityLog(state).write("line")
    assert "activity_log" not in state.to_dict()

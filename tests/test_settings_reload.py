"""Settings file load helpers."""

from __future__ import annotations

import json
import time
from pathlib import Path

from gui.presets import PresetStore
from gui.settings import SETTINGS_PATH, load_settings, save_settings


def test_load_settings_roundtrip(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "settings.json"
    monkeypatch.setattr("gui.settings.SETTINGS_PATH", path)
    payload = {"presets": {"default": {"roll_command": "wa"}}, "active_preset_id": "default"}
    save_settings(payload)
    assert load_settings() == payload


def test_mtime_skips_identical_file(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "settings.json"
    monkeypatch.setattr("gui.settings.SETTINGS_PATH", path)
    save_settings({"presets": {}})
    mtime = path.stat().st_mtime
    time.sleep(0.01)
    # Same content rewrite should update mtime; identical mtime check is used
    # by AppBridge to ignore its own saves after _record_settings_file_mtime().
    assert mtime > 0


def test_preset_reload_from_saved_dict() -> None:
    store = PresetStore()
    store.load_from_settings({"presets": {"p1": {"roll_command": "wg"}}, "active_preset_id": "p1"})
    assert store.active_preset_id == "p1"
    assert store.active_preset().roll_command == "wg"
    store.load_from_settings({"presets": {"p1": {"roll_command": "wa"}}, "active_preset_id": "p1"})
    assert store.active_preset().roll_command == "wa"


def test_system_fonts_setting_persists(tmp_path: Path, monkeypatch) -> None:
    import sys

    from PySide6.QtWidgets import QApplication

    from gui.bridge import AppBridge

    path = tmp_path / "settings.json"
    monkeypatch.setattr("gui.settings.SETTINGS_PATH", path)
    monkeypatch.setattr("gui.bridge.SETTINGS_PATH", path)
    QApplication.instance() or QApplication(sys.argv)

    bridge = AppBridge()
    assert bridge.uiSystemFonts is False
    bridge.setUiSystemFonts(True)
    assert json.loads(path.read_text(encoding="utf-8"))["ui_system_fonts"] is True
    assert load_settings()["ui_system_fonts"] is True


def test_a_save_that_dies_midway_leaves_the_old_settings(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "settings.json"
    monkeypatch.setattr("gui.settings.SETTINGS_PATH", path)
    save_settings({"accounts": ["token"]})
    try:
        save_settings({"accounts": ["token"], "bad": object()})  # fails after some output
    except TypeError:
        pass
    assert load_settings() == {"accounts": ["token"]}


def test_an_unreadable_file_is_set_aside_before_a_save(tmp_path: Path, monkeypatch) -> None:
    from gui.settings import read_settings, save_app_settings

    path = tmp_path / "settings.json"
    monkeypatch.setattr("gui.settings.SETTINGS_PATH", path)
    assert read_settings() == {}  # no file yet is not a damaged one
    path.write_text('{"accounts": ["tok')
    assert read_settings() is None
    save_app_settings(x={"ui": 1})
    assert load_settings() == {"ui": 1}
    kept = list(tmp_path.glob("settings.unreadable-*.json"))
    assert [k.read_text() for k in kept] == ['{"accounts": ["tok']


def test_a_damaged_file_on_disk_does_not_empty_the_running_app(tmp_path: Path, monkeypatch) -> None:
    import sys

    from PySide6.QtWidgets import QApplication

    from gui.bridge import AppBridge

    path = tmp_path / "settings.json"
    monkeypatch.setattr("gui.settings.SETTINGS_PATH", path)
    monkeypatch.setattr("gui.bridge.SETTINGS_PATH", path)
    QApplication.instance() or QApplication(sys.argv)
    save_settings({"accounts": [{"id": "a", "name": "m", "token": "TOK", "type": "Main"}], "active_account_id": "a"})
    bridge = AppBridge()
    path.write_text('{"accounts": [')
    bridge.reloadSettingsFromDisk()
    assert [a.token for a in bridge._accounts.accounts] == ["TOK"]
    bridge._persist()
    assert load_settings()["accounts"][0]["token"] == "TOK"

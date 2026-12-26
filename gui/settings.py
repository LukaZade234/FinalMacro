"""Persist app configuration locally in ``data/settings.json`` (gitignored).

This file is never committed; each machine keeps its own copy. Loaded on startup
and written by ``save_app_settings()`` from ``gui/bridge.py``. While the app is
running, ``AppBridge`` watches this file and reloads stores when it changes on
disk (external editor, sync tool, second instance, etc.). Kakera / key / sphere
/ soulmate stats live in ``data/events.jsonl`` (not the old ``*_log.json``
backups); the same watcher reloads that file so a Syncthing peer's Statistics
tab updates without a restart.

Typical top-level keys:

- ``accounts`` — Discord tokens and account metadata
- ``presets`` / ``active_preset_id`` — macro roll/claim presets
- ``mudae_settings_presets`` / ``default_mudae_settings_preset_id`` — Mudae
  server ``$settings`` templates (Servers → Settings presets tab)
- ``servers`` / ``active_server_id`` / ``active_channel_id`` — server profiles;
  each channel may store fetched ``settings``, ``bonus``, and ``shop`` snapshots
- ``targets`` — per (account, channel) run bindings
"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any

SETTINGS_PATH = Path(__file__).resolve().parent.parent / "data" / "settings.json"

_LEGACY_KEYS = frozenset({"token", "channel_id", "macro"})


def read_settings() -> dict[str, Any] | None:
    """The saved settings; ``{}`` when there is no file, ``None`` when there is
    one that can't be read (cut short, corrupt, no access)."""
    if not SETTINGS_PATH.is_file():
        return {}
    try:
        with SETTINGS_PATH.open(encoding="utf-8") as f:
            data = json.load(f)
    except (ValueError, OSError):  # ValueError: bad JSON or bad UTF-8
        return None
    return data if isinstance(data, dict) else None


def load_settings() -> dict[str, Any]:
    return read_settings() or {}


def save_settings(values: dict[str, Any]) -> None:
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    for key in _LEGACY_KEYS:
        values.pop(key, None)
    # Written beside the real file and swapped in: a crash mid-write leaves the
    # old settings (and their tokens) intact instead of half a file.
    tmp = SETTINGS_PATH.with_name(SETTINGS_PATH.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(values, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    if SETTINGS_PATH.exists():
        shutil.copymode(SETTINGS_PATH, tmp)
    tmp.replace(SETTINGS_PATH)


def _keep_unreadable_copy() -> None:
    """Set an unreadable settings file aside so a save can't destroy it.

    A failure here is raised, not swallowed: not saving is better than
    overwriting the only copy of the tokens.
    """
    stamp = time.strftime("%Y%m%d-%H%M%S")
    shutil.copy2(SETTINGS_PATH, SETTINGS_PATH.with_name(f"settings.unreadable-{stamp}.json"))


def save_app_settings(**fragments: dict[str, Any]) -> None:
    data = read_settings()
    if data is None:
        _keep_unreadable_copy()
        data = {}
    for fragment in fragments.values():
        data.update(fragment)
    save_settings(data)

"""A newly read ``$bonus`` replaces the old one, once both messages are in."""

from __future__ import annotations

from unittest.mock import patch

from gui.server_profiles import ServerProfileStore
from macro.perk8_power import dk_cooldown_minutes_from_bonus

FIRST = {"rolls_per_hour": {"net": 142}, "dk_cooldown": "10h", "mk_per_hour": 2, "kakera_max_power": 480}
LAST = {"additional_spheres": 18, "oh_daily": {"spheres": 2800}, "megaspheres": {"rewards": 15}}
FIRST_NO_PREMIUM = {"rolls_per_hour": {"net": 132}, "kakera_max_power": 480}


def _store():
    store = ServerProfileStore()
    store.main_account_id = "main"

    def send(fields, account="main"):
        store.apply_parsed(
            discord_channel_id=1, kind="bonus", fields=dict(fields), summary="", account_id=account
        )
        channel = store.servers[0].channels[0]
        return store.account_sheet(channel, "bonus", account_id=account).fields

    return send


def test_a_line_mudae_stopped_printing_is_dropped():
    """Player Premium ran out and $dk stayed at 10h (2026-12-27)."""
    send = _store()
    send(FIRST)
    assert send(LAST) == {**FIRST, **LAST}
    # Half a sheet: the old values stay underneath until the rest is in.
    assert send(FIRST_NO_PREMIUM) == {**FIRST, **LAST, **FIRST_NO_PREMIUM}
    sheet = send(LAST)
    assert sheet == {**FIRST_NO_PREMIUM, **LAST}
    assert dk_cooldown_minutes_from_bonus(sheet.get("dk_cooldown")) == 20 * 60


def test_a_lone_or_late_second_half_only_adds():
    send = _store()
    send({**FIRST, **LAST})
    assert send({**LAST, "additional_spheres": 8})["dk_cooldown"] == "10h"
    with patch("gui.server_profiles.time.monotonic", return_value=1_000.0):
        send(FIRST_NO_PREMIUM)
    with patch("gui.server_profiles.time.monotonic", return_value=1_100.0):
        assert send(LAST)["dk_cooldown"] == "10h"


def test_two_accounts_fetching_together_stay_apart():
    send = _store()
    send(FIRST, "main")
    send(FIRST_NO_PREMIUM, "alt")
    assert send(LAST, "main") == {**FIRST, **LAST}
    assert send(LAST, "alt") == {**FIRST_NO_PREMIUM, **LAST}

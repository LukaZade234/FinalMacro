#!/usr/bin/env python3
"""Replay the smart kakera claimer on the logged rolls, against fixed colour lists.

Usage: ``.venv/bin/python scripts/smart_kakera_bakeoff.py ACCOUNT_ID [--since 2026-11-01] [--until ...]``

Every policy sees the same rolls with the same bar and ``$dk``, and every click
is worth what ``macro/kakera_value.py`` says, from the account's stored sheets.
Four paces are played, because a policy tuned for a heavy day can starve on a
quiet one: every logged roll, at most 132 an hour, five hours a day, and three
evening hours.

``smart`` uses the saved wishlist to tell which perk-8 characters can still turn
up; ``smart, whole pool`` counts all of them. That only matters when more
characters have the perk than are wished: give Mudae's own pool size
(``$ohu8``) with ``--pool``, and dates on which today's wishlist applied.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from macro.kakera_history import DAY, HOUR, KakeraHistory, kind_of
from macro.kakera_value import KakeraBonuses
from macro.perk_pool import PerkPool, _has_perk
from macro.smart_kakera import FREE_COLOUR, SmartKakera, full_cost, value_of

LINE = re.compile(r"\[(\d\d):(\d\d):(\d\d)\] (.*)")
PACES = {"all": None, "132/h": range(24), "5 h/day": (0, 9, 14, 20, 21), "evening": (20, 21, 22)}
GOOD = {"kakeraR", "kakeraW", "kakeraL", "kakeraC"}
POLICIES = {
    "smart": None,
    "smart, whole pool": None,
    # (on ordinary rolls, on perk-8 clicks)
    "good only": (GOOD, GOOD | {"kakeraO", "kakeraD"}),
    "good + orange, dark": (GOOD | {"kakeraO", "kakeraD"},) * 2,
    "red, rainbow + perk 8": ({"kakeraR", "kakeraW"}, GOOD | {"kakeraD"}),
}


def read_log(path: str) -> list[dict]:
    day = dt.datetime.fromisoformat(Path(path).name[:10]).replace(tzinfo=dt.timezone.utc).timestamp()
    last, rolls, current = None, [], None
    for line in open(path, encoding="utf8", errors="replace"):
        found = LINE.match(line)
        if not found:
            continue
        sec = int(found[1]) * 3600 + int(found[2]) * 60 + int(found[3])
        if last is not None and sec < last - 40000:
            day += DAY
        last, text = sec, found[4]
        if " ka · " in text and not text.startswith("[debug]") and re.search(
            r":kakera\w*:|chaoskey|belongs to", text
        ):
            head, rest = text.split(" ka · ", 1)
            levels = [int(k.replace(",", "")) for k in re.findall(r"key: ([\d,]+)", rest)]
            current = {
                "t": day + sec,
                "name": head.split(" · ")[0],
                "colours": re.findall(r":(kakera\w*):", rest.split("belongs to")[0]),
                "keys": max(levels, default=0),
                "chaos": ":chaoskey:" in rest,
                "starwish": ":starwish:" in rest,
                "perk8": False,
            }
            rolls.append(current)
        elif current and current["name"] in text and text.startswith("[debug] kakera"):
            # Only perk-8 characters are judged with a list holding both.
            listed = re.search(r"filter \[([^\]]*)\]", text)
            if listed and {"kakeraO", "kakeraD"} <= set(listed[1].split(",")) or "perk-8 clicks" in text:
                current["perk8"] = True
    return rolls


def paced(rolls: list[dict], pace: str) -> list[dict]:
    hours = PACES[pace]
    if hours is None:
        return rolls
    out, seen = [], Counter()
    for roll in rolls:
        hour = int(roll["t"] // HOUR)
        seen[hour] += 1
        if hour % 24 in hours and seen[hour] <= 132:
            out.append(roll)
    return out


def replay(job: tuple) -> tuple[str, str, float, int, int]:
    policy, pace, rolls, pool, bonuses, max_power, base_cost, dk_hours, wishes, pool_size = job
    rolls = paced(rolls, pace)
    now = [rolls[0]["t"]]
    state = SimpleNamespace(
        power_percent=max_power, power_max_percent=max_power, power_tracked_at=0.0,
        kakera_base_cost=base_cost, dk_stock=1, dk_reset_at="", dk_next_minutes=0,
        dk_cooldown_minutes=dk_hours * 60, perk8_click_max=40, perk8_roll_pool=pool_size or len(pool),
        kakera_clicks_today=0, rolls_per_hour_net=None, rolls_left=None,
    )
    state.remaining_kakera_budget = lambda cap: max(0, cap - state.kakera_clicks_today)
    rules = SimpleNamespace(auto_use_dk=True, smart_never=[])
    smart = SmartKakera(KakeraHistory(), lambda: "x", lambda: bonuses, clock=lambda: now[0])
    if policy == "smart":
        smart.pool = PerkPool(smart.history, lambda: "x", lambda: wishes, clock=lambda: now[0])
    dk_at, day, seen = 0.0, None, set()
    total, unpaid, clicks8 = 0.0, 0, 0
    for roll in rolls:
        gained = (roll["t"] - now[0]) / 180
        now[0] = roll["t"]
        state.power_percent = min(max_power, state.power_percent + gained)
        state.dk_stock = int(now[0] >= dk_at)
        state.dk_next_minutes = max(0.0, dk_at - now[0]) / 60
        if int(now[0] // DAY) != day:
            day, seen = int(now[0] // DAY), set()
            state.kakera_clicks_today = 0
        first = roll["name"] in pool and roll["name"] not in seen
        seen.add(roll["name"])
        fields = {
            "character_name": roll["name"],
            "keys": [{"type": "chaos" if roll["chaos"] else "key", "level": roll["keys"]}],
            "starwish": roll["starwish"],
            "starwish_share": first and not roll["starwish"],
            "perk_8": first and state.kakera_clicks_today < 40,
            "buttons": [{"emoji": c, "is_kakera": True} for c in roll["colours"]],
        }
        if policy.startswith("smart"):
            smart.record(fields, state)
            verdicts = smart.judge(fields, state, rules)
            picks = [(v.kind, v.value, v.cost) for v in verdicts if v.take]
        else:
            allowed = POLICIES[policy][int(fields["perk_8"])]
            picks = []
            for button in fields["buttons"]:
                kind = kind_of(button, fields)
                if kind.colour in allowed or kind.colour == FREE_COLOUR:
                    cost = full_cost(kind, base_cost) / (2 if fields["perk_8"] else 1)
                    picks.append((kind, value_of(kind, bonuses), cost))
        for _kind, value, cost in picks:
            if state.power_percent < cost and state.dk_stock:
                state.power_percent, state.dk_stock = max_power, 0
                dk_at = now[0] + dk_hours * HOUR
                state.dk_next_minutes = dk_hours * 60
            if state.power_percent < cost:
                unpaid += int(fields["perk_8"])
                continue
            state.power_percent -= cost
            total += value
            if fields["perk_8"] and cost:
                state.kakera_clicks_today += 1
                clicks8 += 1
    return policy, pace, total / len({int(r["t"] // DAY) for r in rolls}), clicks8, unpaid


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("account")
    parser.add_argument("--since", default="2026-11-01")
    parser.add_argument("--until", default="9999")
    parser.add_argument("--pool", type=int, default=0)
    args = parser.parse_args()
    settings = json.loads((ROOT / "data/settings.json").read_text(encoding="utf8"))
    name = next(a["name"] for a in settings["accounts"] if a["id"] == args.account)
    channel = next(
        c for s in settings["servers"] for c in s["channels"]
        if args.account in (c.get("bonus_by_account") or {})
    )
    bonus = channel["bonus_by_account"][args.account]["fields"]
    shop = (channel.get("shop_by_account") or {}).get(args.account, {}).get("fields")
    bonuses = KakeraBonuses.from_sheets(bonus, shop, channel.get("settings"))
    from macro.sheet_caps import apply_sheet_caps

    caps = SimpleNamespace(power_percent=None)
    apply_sheet_caps(caps, bonus=bonus, shop=shop)
    wishes = settings.get("mudae_wishlists", {}).get(f"{args.account}|{channel['id']}", {}).get("entries", [])
    files = sorted(
        str(p) for p in (ROOT / "data/session_logs").glob(f"*_{name}.log")
        if args.since <= p.name[:10] <= args.until and "minigames" not in p.name
    )
    with ProcessPoolExecutor(8) as pool:
        rolls = sorted((r for part in pool.map(read_log, files) for r in part), key=lambda r: r["t"])
        if not rolls:
            parser.error("no logged rolls between those dates")
        # The logs name a perk-8 character only while clicks were left.
        names = {r["name"] for r in rolls if r["perk8"]} | {w["name"] for w in wishes if _has_perk(w, 8)}
        print(f"{len(rolls):,} rolls, {len(names)} characters with perk 8")
        jobs = [
            (policy, pace, rolls, names, bonuses, caps.power_max_percent, caps.kakera_base_cost,
             caps.dk_cooldown_minutes / 60, wishes, args.pool)
            for policy in POLICIES for pace in PACES
        ]
        results = {(r[0], r[1]): r for r in pool.map(replay, jobs)}
    print("thousand kakera a day (perk-8 clicks made / wanted but not payable)")
    print(f"{'':24}" + "".join(f"{pace:>24}" for pace in PACES))
    for policy in POLICIES:
        cells = [results[policy, pace] for pace in PACES]
        print(f"{policy:24}" + "".join(f"{r[2] / 1000:>10,.0f} ({r[3]:>5}/{r[4]:>4})" for r in cells))


if __name__ == "__main__":
    main()

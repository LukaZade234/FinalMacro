#!/usr/bin/env python3
"""Score the $oh policy against real logged boards, or synthetic ones.

``--from-log PATH``  replays the REAL boards recorded in a minigame log
                     (docs/minigames_to_use.jsonl, data/minigame_log.json).
                     Ground truth — prefer it. Reports paired per-board
                     deltas with a t-statistic. The starting cells are drawn
                     at random, since most rows don't record them.

``--reveals``        how many cells start uncovered (1 on a fresh account, 10
                     with every upgrade). Without a log, on synthetic boards.

Each run compares the shipped rule with the one before it, which never went for
the hidden $oc. An $oc found counts as the 345 SP its game pays.

Unveil targets are random, so every $oh replay is stochastic: each board is
averaged over several seeds. Synthetic boards are calibrated against the
logged ones but are still a model — confirm anything important --from-log.

Usage: ``.venv/bin/python scripts/oh_bakeoff.py --from-log docs/minigames_to_use.jsonl``
       ``.venv/bin/python scripts/oh_bakeoff.py --reveals 1,3,5,7,10``
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from macro.oc_replay import paired_delta
from macro.oh_replay import (
    replay_logged_boards,
    score_oh_trials,
)


def _seeds(count: int) -> tuple[int, ...]:
    return tuple(range(count))


def _compare(new: dict, old: dict) -> str:
    stat = paired_delta(new["per_board"], old["per_board"])
    return (
        f"{stat['mean']:+.1f} SP a game"
        f" [{stat['ci_low']:+.1f}, {stat['ci_high']:+.1f}], t {stat['t']:+.1f}"
    )


def run_from_log(path: str, seeds: int, reveals: list[int]) -> None:
    print(f"REAL logged boards, {path}")
    print(f"  {'uncovered':>9} {'before':>7} {'now':>7} {'$oc found':>14}   change")
    for level in reveals:
        old, new = (
            replay_logged_boards(path, policy=p, seeds=_seeds(seeds), initial_revealed=level)
            for p in ("visible_first", "current")
        )
        if not new["boards"]:
            print("no recoverable $oh boards found")
            return
        found = f"{old['oc_grants_per_game']:.0%} -> {new['oc_grants_per_game']:.0%}"
        print(
            f"  {level:9} {old['avg_sp']:7.1f} {new['avg_sp']:7.1f} {found:>14}   "
            f"{_compare(new, old)}"
        )


def run_reveals(reveals: list[int], trials: int) -> None:
    print(f"synthetic boards per level: {trials}")
    print(f"  {'uncovered':>9} {'before':>7} {'now':>7} {'$oc found':>14}   change")
    for level in reveals:
        old, new = (
            score_oh_trials(trials=trials, initial_revealed=level, policy=p)
            for p in ("visible_first", "current")
        )
        found = f"{old['oc_grants_per_game']:.0%} -> {new['oc_grants_per_game']:.0%}"
        print(
            f"  {level:9} {old['avg_sp']:7.1f} {new['avg_sp']:7.1f} {found:>14}   "
            f"{new['avg_sp'] - old['avg_sp']:+.1f} SP a game"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--from-log",
        dest="from_log",
        type=str,
        default=None,
        help="Replay real boards from a minigame log (.json or .jsonl)",
    )
    parser.add_argument(
        "--reveals",
        type=str,
        default="1,3,5,7,10",
        help="Comma-separated numbers of cells uncovered at the start",
    )
    parser.add_argument("--trials", type=int, default=4000, help="Synthetic boards per level")
    parser.add_argument("--seeds", type=int, default=8, help="Seeds averaged per logged board")
    args = parser.parse_args()

    reveals = [int(x) for x in args.reveals.split(",") if x.strip()]
    if args.from_log:
        run_from_log(args.from_log, args.seeds, reveals)
        return
    run_reveals(reveals, args.trials)


if __name__ == "__main__":
    main()

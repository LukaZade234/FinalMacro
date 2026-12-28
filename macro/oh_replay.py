"""Replay ``$oh`` sessions — against real logged boards, or synthetic ones.

``$oh`` had no simulator at all until this module, so no change to
:func:`macro.sphere_game.choose_oh_click` could be scored. This is that
missing measurement, built the same way as :mod:`macro.oc_replay`: fake the
Discord button dicts and drive the **real** decision function through them,
so the harness tests shipped code rather than a copy of it.

**Prefer** :func:`replay_logged_boards` — real Mudae boards are ground
truth. :func:`generate_board` exists for volume and is calibrated against
those boards.

Two things make ``$oh`` different from ``$oc`` / ``$oq``:

* **The replay is stochastic.** Blue unveils 3 covered cells and teal
  unveils 1, and the targets are uniformly random — so replaying the same
  board twice gives different scores. Every scoring entry point averages a
  fixed set of seeds and reports how many.
* **An ``$oc`` spawn is invisible.** It renders as ``spU`` whether or not it
  has been unveiled, so it never leaves the face-down pool and can never be
  targeted, only made likelier by clicking covered cells.

Mechanics here are measured, not assumed. The logged ``$oh`` rows carry a
per-click ``unveiled`` field (cell indices) written by an external
enrichment step; across 586 unveil events it confirms blue→3, teal→1, and
that the targets are uniform random rather than positional (26.8% land
adjacent to the clicked cell, against 24.0% expected by chance).
"""

from __future__ import annotations

import json
import random
import statistics
from typing import Any

from macro.minigame_board import GRID_CELLS
from macro.sphere_game import OC_BOARD_SHARE, OC_GAME_SP, choose_oh_click, oh_click_value

# Per-cell spawn rates as a share of all 25 cells (Colblitz, confirmed
# against 96 logged boards / 2,317 revealed cells in 2026-08). The colour
# rates sum to 98%; the remaining 2% is an $oc spawn, which stays `spU`.
OH_SPAWN_RATES: dict[str, float] = {
    "spW": 0.04,
    "spR": 0.22,
    "spD": 1.46,
    "spO": 0.97,
    "spL": 2.96,
    "spY": 2.57,
    "spG": 7.88,
    "spT": 23.48,
    "spB": 54.49,
    "spP": 3.93,
    "oc": 2.00,
}

# SP each cell pays. Dark and light have no fixed value — they transform on
# click — so these are their measured means.
OH_CELL_SP: dict[str, float] = {
    "spW": 500.0,
    "spR": 150.0,
    "spD": 104.0,
    "spO": 90.0,
    "spL": 76.0,
    "spY": 55.0,
    "spG": 35.0,
    "spT": 20.0,
    "spB": 10.0,
    "spP": 5.0,
}

# Cells that unveil more of the board when clicked, and how many.
OH_UNVEILS: dict[str, int] = {"spB": 3, "spT": 1}

OH_FREE = "spP"          # costs no click
OH_HIDDEN = "spU"        # face-down
OC_CELL = "oc"           # an $oc spawn; renders as spU forever

DEFAULT_CLICKS_BUDGET = 5

# Clicking an $oc spawn grants a whole extra $oc game. It reads face-down even
# after being unveiled, so it cannot be aimed at, only made more likely by
# clicking covered cells. Set to 0 to score the spheres alone.
OC_GRANT_VALUE = OC_GAME_SP

# Number of initially revealed cells: 1 on a fresh account, up to 10 with
# upgrades.
DEFAULT_INITIAL_REVEALS = 3

_SEEDS = tuple(range(8))


def _btn(index: int, emoji: str = OH_HIDDEN, *, disabled: bool = False) -> dict[str, Any]:
    return {
        "label": "",
        "emoji": emoji,
        "custom_id": f"cmd s{index}",
        "kind": "sphere",
        "disabled": disabled,
    }


def cell_sp(kind: str) -> float:
    """SP a cell pays when clicked (``$oc`` uses :data:`OC_GRANT_VALUE`)."""
    if kind == OC_CELL:
        return OC_GRANT_VALUE
    return OH_CELL_SP.get(kind, 0.0)


# --- The rule before 2026-12-28, for the bakeoff only -----------------------


def _visible_first_oh_click(
    buttons: list[dict[str, Any]],
    *,
    clicks_spent: int = 0,
    clicks_budget: int = DEFAULT_CLICKS_BUDGET,
    rng: random.Random | None = None,
) -> dict[str, Any] | None:
    """Always the best revealed green or better, else a face-down cell.

    It never hunted the hidden ``$oc``.
    """
    open_cells = [b for b in buttons if b.get("custom_id") and not b.get("disabled")]
    free = [b for b in open_cells if b["emoji"] == OH_FREE]
    if free:
        return free[0]
    if clicks_spent >= clicks_budget:
        return None
    hidden = [b for b in open_cells if b["emoji"] == OH_HIDDEN]
    shown = [b for b in open_cells if b["emoji"] != OH_HIDDEN]
    good = [b for b in shown if b["emoji"] not in OH_UNVEILS]
    if good or (shown and not hidden):
        return max(good or shown, key=lambda b: oh_click_value(b["emoji"]))
    return (rng or random).choice(hidden) if hidden else None


def generate_board(rng: random.Random) -> list[str]:
    """A 25-cell board from the measured rates; half of them hide one ``$oc``."""
    kinds = [k for k in OH_SPAWN_RATES if k != OC_CELL]
    weights = [OH_SPAWN_RATES[k] for k in kinds]
    board = rng.choices(kinds, weights=weights, k=GRID_CELLS)
    if rng.random() < OC_BOARD_SHARE:
        board[rng.randrange(GRID_CELLS)] = OC_CELL
    return board


def _visible_emoji(kind: str, seen: bool) -> str:
    """What the player sees. An ``$oc`` cell reads face-down even when seen."""
    if kind == OC_CELL or not seen:
        return OH_HIDDEN
    return kind


def simulate_oh_board(
    truth: list[str],
    *,
    rng: random.Random,
    initial_revealed: int = DEFAULT_INITIAL_REVEALS,
    budget: int = DEFAULT_CLICKS_BUDGET,
    revealed_cells: list[int] | None = None,
    policy: str = "current",
) -> dict[str, Any]:
    """Play one board to completion with the live ``choose_oh_click``.

    ``revealed_cells`` pins which cells start face-up (a logged board knows
    this); otherwise ``initial_revealed`` are chosen at random. ``policy``
    is ``"current"`` (the shipped chooser), or ``"visible_first"`` or ``"dp"``
    for the bakeoff.
    """
    if policy == "visible_first":
        chooser = _visible_first_oh_click
    elif policy == "dp":
        from macro.oh_solver import choose_oh_click_dp

        chooser = choose_oh_click_dp
    else:
        chooser = choose_oh_click
    if revealed_cells is None:
        seen = set(rng.sample(range(GRID_CELLS), min(initial_revealed, GRID_CELLS)))
    else:
        seen = set(revealed_cells)
    taken: set[int] = set()
    total = 0.0
    spent = 0
    free_clicks = 0
    oc_grants = 0

    def unveil(count: int) -> None:
        pool = [i for i in range(GRID_CELLS) if i not in seen and i not in taken]
        for index in rng.sample(pool, min(count, len(pool))):
            seen.add(index)

    while spent < budget:
        buttons = [
            _btn(i, _visible_emoji(truth[i], i in seen), disabled=i in taken)
            for i in range(GRID_CELLS)
        ]
        choice = chooser(
            buttons, clicks_spent=spent, clicks_budget=budget, rng=rng,
            **({"oc_found": oc_grants > 0} if chooser is choose_oh_click else {}),
        )
        if choice is None:
            break
        index = int(choice["custom_id"].split("s")[1])
        kind = truth[index]
        taken.add(index)
        seen.add(index)
        total += cell_sp(kind)

        if kind == OH_FREE:
            free_clicks += 1  # purple never costs a click
        else:
            spent += 1
        if kind == OC_CELL:
            oc_grants += 1
        if kind in OH_UNVEILS:
            unveil(OH_UNVEILS[kind])

    return {
        "base_value": total,
        "clicks_paid": spent,
        "free_clicks": free_clicks,
        "oc_grants": oc_grants,
        "seen": len(seen),
    }


# --- Real logged boards -----------------------------------------------------

# A completed board that still shows this many `spU` is simply unfinished,
# not an $oc spawn. Logged games leave at most one genuine $oc cell.
_MAX_LEFTOVER_HIDDEN = 2


def load_logged_boards(path: str) -> list[dict[str, Any]]:
    """Fully-recoverable ``$oh`` boards from a JSON or JSONL minigame log.

    Leftover ``spU`` on a *completed* board is an ``$oc`` spawn — ``$oc``
    renders face-down forever, so a cell that stayed hidden to the end of a
    finished game is one. Those cells are relabelled :data:`OC_CELL`, which
    recovers the full truth for boards that are otherwise complete. Games
    abandoned early (many cells left hidden) are dropped, since their
    unrevealed cells are unknown rather than ``$oc``.
    """
    raw = open(path, encoding="utf-8").read()
    stripped = raw.lstrip()
    rows = (
        json.loads(raw)
        if stripped.startswith("[")
        else [json.loads(line) for line in raw.splitlines() if line.strip()]
    )

    boards: list[dict[str, Any]] = []
    for row in rows:
        if row.get("game") != "oh":
            continue
        board = row.get("board") or []
        if len(board) != GRID_CELLS:
            continue
        hidden = [i for i, c in enumerate(board) if c == OH_HIDDEN]
        if len(hidden) > _MAX_LEFTOVER_HIDDEN:
            continue
        if any(c not in OH_CELL_SP and c != OH_HIDDEN for c in board):
            continue
        truth = [OC_CELL if c == OH_HIDDEN else c for c in board]
        initial = row.get("initial_board") or []
        revealed = (
            [i for i, c in enumerate(initial) if c != OH_HIDDEN]
            if len(initial) == GRID_CELLS
            else None
        )
        boards.append(
            {
                "truth": truth,
                "budget": int(row.get("clicks_budget") or DEFAULT_CLICKS_BUDGET),
                "revealed_cells": revealed,
                "logged_sp": int(row.get("base_value") or 0),
                "date_key": row.get("date_key"),
            }
        )
    return boards


def _score_boards(
    boards: list[dict[str, Any]],
    *,
    seeds: tuple[int, ...],
    initial_revealed: int | None,
    policy: str = "current",
) -> tuple[list[float], dict[str, float]]:
    """Mean SP per board across ``seeds``, plus aggregate counters."""
    per_board: list[float] = []
    grants = 0.0
    free = 0.0
    for position, entry in enumerate(boards):
        runs = []
        for seed in seeds:
            rng = random.Random((seed << 20) ^ position)
            result = simulate_oh_board(
                entry["truth"],
                rng=rng,
                budget=entry.get("budget", DEFAULT_CLICKS_BUDGET),
                revealed_cells=(
                    entry.get("revealed_cells") if initial_revealed is None else None
                ),
                initial_revealed=initial_revealed or DEFAULT_INITIAL_REVEALS,
                policy=policy,
            )
            runs.append(result["base_value"])
            grants += result["oc_grants"]
            free += result["free_clicks"]
        per_board.append(statistics.mean(runs))
    total_runs = max(len(boards) * len(seeds), 1)
    return per_board, {
        "oc_grants_per_game": grants / total_runs,
        "free_clicks_per_game": free / total_runs,
    }


def replay_logged_boards(
    path: str,
    *,
    seeds: tuple[int, ...] = _SEEDS,
    policy: str = "current",
    initial_revealed: int | None = None,
) -> dict[str, Any]:
    """Replay every recoverable logged board, averaging over ``seeds``.

    ``initial_revealed`` uncovers that many random cells instead of the ones the
    log recorded, which most rows don't have.

    Unveil targets are random, so a single pass is noisy; the per-board
    figure is a mean over ``seeds`` and ``seeds`` is reported so a caller
    can say how stable the number is.
    """
    boards = load_logged_boards(path)
    per_board, counters = _score_boards(
        boards, seeds=seeds, initial_revealed=initial_revealed, policy=policy,
    )
    n = len(boards) or 1
    return {
        "policy": policy,
        "boards": len(boards),
        "seeds": len(seeds),
        "avg_sp": sum(per_board) / n,
        "logged_avg_sp": sum(b["logged_sp"] for b in boards) / n,
        "per_board": per_board,
        **counters,
    }


def score_oh_trials(
    *,
    trials: int = 2000,
    initial_revealed: int = DEFAULT_INITIAL_REVEALS,
    budget: int = DEFAULT_CLICKS_BUDGET,
    seed: int = 0,
    policy: str = "current",
) -> dict[str, Any]:
    """Play ``trials`` synthetic boards at a fixed initial-reveal count."""
    rng = random.Random(seed)
    boards = [
        {"truth": generate_board(rng), "budget": budget} for _ in range(trials)
    ]
    per_board, counters = _score_boards(
        boards, seeds=(seed,), initial_revealed=initial_revealed, policy=policy,
    )
    n = len(per_board) or 1
    return {
        "policy": policy,
        "trials": trials,
        "initial_revealed": initial_revealed,
        "budget": budget,
        "avg_sp": sum(per_board) / n,
        **counters,
    }

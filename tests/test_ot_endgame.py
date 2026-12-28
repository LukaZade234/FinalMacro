"""The exact end of an ``$ot`` game (macro/ot_endgame.py)."""

from __future__ import annotations

import random

import pytest

from macro.minigame_board import GRID_CELLS
from macro.ot_endgame import _cells, _Endgame, best_cell, possible_boards
from macro.ot_replay import generate_board
from macro.ot_solver import (
    BLUE,
    OT_CELL_SP,
    choose_ot_cell,
    enumerate_ot,
    expected_two_cell_sp,
    fleet_for_colors,
    ot_game_over,
    placement_weight,
)


def _positions(limit: int, count: int, seed: int = 3):
    """Boards revealed at random until at most ``limit`` layouts are left."""
    rng = random.Random(seed)
    found = 0
    while found < count:
        n_colors = rng.choice((6, 7, 8))
        board = generate_board(rng, n_colors, generator="sequential")
        fleet = fleet_for_colors(n_colors)
        seen: dict[int, str] = {}
        for cell in rng.sample(range(GRID_CELLS), GRID_CELLS):
            seen[cell] = board[cell]
            if len(seen) > 6 and 1 < enumerate_ot(fleet, seen).placements <= limit:
                found += 1
                yield fleet, board, seen
                break


def test_possible_boards_agree_with_the_counting_solver():
    for fleet, _board, seen in _positions(300, 40):
        boards = possible_boards(fleet, seen)
        marginals = enumerate_ot(fleet, seen)
        assert len(set(boards)) == len(boards) == marginals.placements
        blue = [0] * GRID_CELLS
        for *ships, pairs in boards:
            taken = ships[0] | ships[1] | ships[2] | sum(pairs)
            for cell in _cells(~taken & (1 << GRID_CELLS) - 1):
                blue[cell] += placement_weight(*ships, fleet.two_ships)
        assert tuple(blue) == marginals.blue


def test_a_certain_ship_always_goes_before_a_guess():
    """Once a blue can end the game; what the owner saw go wrong."""
    checked = 0
    for fleet, _board, seen in _positions(3000, 150):
        marginals = enumerate_ot(fleet, seen)
        hidden = [c for c in range(GRID_CELLS) if c not in seen]
        certain = [c for c in hidden if marginals.is_certain_ship(c)]
        if certain:
            checked += 1
            choice = choose_ot_cell(fleet, seen, hidden, blues_spent=5, ship_hits=6)
            assert choice in certain
    assert checked > 20


def test_the_promised_average_is_what_playing_it_out_earns():
    for fleet, _board, seen in _positions(12, 12):
        boards = possible_boards(fleet, seen)
        clicked = sum(1 << c for c in seen)
        for blues, hits in ((3, 5), (1, 6), (4, 3)):
            promised = _Endgame(fleet, seen, boards, 10**6).best(
                (1 << len(boards)) - 1, clicked, blues, hits
            )[0]
            earned = weight = 0.0
            for *ships, pairs in boards:
                w = placement_weight(*ships, fleet.two_ships)
                weight += w
                earned += w * _play(fleet, seen, ships, pairs, blues, hits)
            assert earned / weight == pytest.approx(promised)


def _play(fleet, seen, ships, pairs, blues, hits) -> float:
    """Score one board, naming unseen pairs by an average-value stand-in."""
    truth = {}
    for colour, ship in zip("TGY", ships):
        truth |= dict.fromkeys(_cells(ship), colour)
    owner = {cell: pair for pair in pairs for cell in _cells(pair)}
    names = {owner[c]: v for c, v in seen.items() if c in owner}
    average = expected_two_cell_sp(fleet, set(names.values()))
    boards = possible_boards(fleet, seen)
    game = _Endgame(fleet, seen, boards, 10**6)
    left = (1 << len(boards)) - 1
    clicked = sum(1 << c for c in seen)
    total = 0.0
    while clicked != (1 << GRID_CELLS) - 1:
        cell = game.best(left, clicked, blues, hits)[1]
        me = 1 << boards.index((*ships, pairs))
        if cell in truth or cell in owner:
            total += OT_CELL_SP[truth.get(cell) or names.get(owner[cell])] if (
                cell in truth or owner[cell] in names
            ) else average
            left = next(b for b, _sp in game.reveals(cell, left, clicked) if b & me)
            hits += 1
            clicked |= 1 << cell
            continue
        total += OT_CELL_SP[BLUE]
        blues += 1
        left &= game.blue[cell]
        clicked |= 1 << cell
        if ot_game_over(blues, hits):
            break
    return total


def test_it_gives_up_instead_of_thinking_too_long():
    fleet, _board, seen = next(_positions(300, 1))
    assert best_cell(fleet, seen, blues_spent=0, ship_hits=2, nodes=0) is None

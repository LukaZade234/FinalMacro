"""Play the last part of an ``$ot`` board out exactly.

The one-click score in :mod:`macro.ot_solver` can't see what a click leads to:
it would rather finish a half-found orange (+90, maybe) than start a teal that
is almost certain and opens three more free cells. Once few boards are still
possible, every way the rest of the game can go is small enough to work out, so
this does that and returns the click with the best average total.

Each possible board is one bit, so "the boards where cell 7 is green" is an
``int`` and splitting on a reveal is an ``&``.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache

from macro.minigame_board import GRID_CELLS
from macro.ot_solver import (
    _DOMINOES,
    BLUE,
    EXTRA_CHANCE_SHIP_HITS,
    OT_CELL_SP,
    SEGMENTS,
    TWO_CELL_COLORS,
    OtFleet,
    expected_two_cell_sp,
    placement_weight,
)

# Positions looked at before giving up and leaving it to the one-click score.
NODE_BUDGET = 6000

Board = tuple[int, int, int, tuple[int, ...]]  # teal, green, yellow, length-2 ships


class _OutOfBudget(Exception):
    pass


@lru_cache(maxsize=1)
def _triples() -> tuple[tuple[int, int, int], ...]:
    return tuple(
        (teal, green, yellow)
        for teal in SEGMENTS[4]
        for green in SEGMENTS[3]
        if not green & teal
        for yellow in SEGMENTS[3]
        if not yellow & (teal | green)
    )


def possible_boards(fleet: OtFleet, observations: Mapping[int, str]) -> list[Board]:
    """Every fleet placement that matches what has been revealed."""
    fixed = {BLUE: 0, "T": 0, "G": 0, "Y": 0}
    named: dict[str, int] = {}
    seen = 0
    for cell, colour in observations.items():
        seen |= 1 << cell
        if colour in fixed:
            fixed[colour] |= 1 << cell
        else:
            named[colour] = named.get(colour, 0) | 1 << cell
    left = fleet.two_ships - len(named)
    boards: list[Board] = []
    if left < 0:
        return boards
    for ships in _triples():
        if any(
            fixed[colour] & ~ship or ship & seen & ~fixed[colour]
            for colour, ship in zip("TGY", ships)
        ):
            continue
        used = ships[0] | ships[1] | ships[2]
        partial: list[tuple[int, tuple[int, ...]]] = [(used, ())]
        for cells in named.values():
            partial = [
                (taken | domino, pairs + (domino,))
                for taken, pairs in partial
                for domino in _DOMINOES
                if not (cells & ~domino or domino & taken or domino & seen & ~cells)
            ]
        free = [d for d in _DOMINOES if not d & (seen | used)]
        for _ in range(left):
            # Dominoes in rising order, so each set comes up once.
            start = len(named)
            partial = [
                (taken | domino, pairs + (domino,))
                for taken, pairs in partial
                for domino in free
                if not domino & taken and (len(pairs) == start or domino > pairs[-1])
            ]
        boards.extend((*ships, pairs) for _taken, pairs in partial)
    return boards


class _Endgame:
    def __init__(
        self, fleet: OtFleet, observations: Mapping[int, str], boards: list[Board], nodes: int
    ) -> None:
        self.budget = fleet.clicks_budget
        self.nodes = nodes
        self.memo: dict[tuple[int, int, int, int], float] = {}
        self.weights: dict[int, int] = {}  # weight -> the boards that have it
        named = {c: v for c, v in observations.items() if v in TWO_CELL_COLORS}
        self.named = {cell: OT_CELL_SP[colour] for cell, colour in named.items()}
        self.unnamed = expected_two_cell_sp(fleet, set(named.values()))
        self.blue = [0] * GRID_CELLS
        self.fixed = [[0] * GRID_CELLS for _ in "TGY"]
        self.two: list[dict[int, int]] = [{} for _ in range(GRID_CELLS)]  # by partner cell
        for index, (*ships, pairs) in enumerate(boards):
            bit = 1 << index
            weight = placement_weight(*ships, fleet.two_ships)
            self.weights[weight] = self.weights.get(weight, 0) | bit
            taken = 0
            for ship, masks in zip(ships, self.fixed):
                taken |= ship
                for cell in _cells(ship):
                    masks[cell] |= bit
            for pair in pairs:
                taken |= pair
                a, b = _cells(pair)
                self.two[a][b] = self.two[a].get(b, 0) | bit
                self.two[b][a] = self.two[b].get(a, 0) | bit
            for cell in _cells(~taken & ((1 << GRID_CELLS) - 1)):
                self.blue[cell] |= bit

    def weigh(self, boards: int) -> int:
        return sum(w * (boards & mask).bit_count() for w, mask in self.weights.items())

    def reveals(self, cell: int, boards: int, clicked: int) -> list[tuple[int, float]]:
        """``(boards left, SP)`` for each ship ``cell`` can turn out to be."""
        out = []
        for colour, masks in zip("TGY", self.fixed):
            if left := masks[cell] & boards:
                out.append((left, OT_CELL_SP[colour]))
        fresh = 0
        for partner, mask in self.two[cell].items():
            if left := mask & boards:
                if clicked >> partner & 1:
                    out.append((left, self.named.get(partner, self.unnamed)))
                else:
                    fresh |= left
        if fresh:
            out.append((fresh, self.unnamed))
        return out

    def ships_left(self, boards: int, clicked: int) -> float:
        """SP of every ship cell not clicked yet: the same on all ``boards``."""
        one = boards & -boards
        return sum(
            sp
            for cell in range(GRID_CELLS)
            if not clicked >> cell & 1
            for _left, sp in self.reveals(cell, one, clicked)
        )

    def after(self, boards: int, clicked: int, blues: int, hits: int) -> float:
        """Average SP still to come with the best play."""
        hits = min(hits, EXTRA_CHANCE_SHIP_HITS)
        blues = min(blues, self.budget)
        key = (boards, clicked, blues, hits)
        value = self.memo.get(key)
        if value is None:
            self.nodes -= 1
            if self.nodes < 0:
                raise _OutOfBudget
            value = self.memo[key] = self.best(boards, clicked, blues, hits)[0]
        return value

    def click(self, cell: int, boards: int, clicked: int, blues: int, hits: int) -> float:
        then = clicked | 1 << cell
        total = 0.0
        if left := self.blue[cell] & boards:
            value = OT_CELL_SP[BLUE]
            if blues + 1 < self.budget or hits < EXTRA_CHANCE_SHIP_HITS:
                value += self.after(left, then, blues + 1, hits)
            total += self.weigh(left) * value
        for left, sp in self.reveals(cell, boards, clicked):
            total += self.weigh(left) * (sp + self.after(left, then, blues, hits + 1))
        return total / self.weigh(boards)

    def best(self, boards: int, clicked: int, blues: int, hits: int) -> tuple[float, int | None]:
        cells = [cell for cell in range(GRID_CELLS) if not clicked >> cell & 1]
        if not cells:
            return 0.0, None
        hunting = hits < EXTRA_CHANCE_SHIP_HITS
        for cell in cells:
            # Free and can't end the game: a sure blue while hunting, a sure ship after.
            sure = not boards & ~self.blue[cell] if hunting else not boards & self.blue[cell]
            if sure:
                return self.click(cell, boards, clicked, blues, hits), cell
        fatal = not hunting and blues + 1 >= self.budget
        weight = self.weigh(boards)
        odds = {cell: self.weigh(boards & self.blue[cell]) / weight for cell in cells}
        most = self.ships_left(boards, clicked) + OT_CELL_SP[BLUE] if fatal else 0.0
        value, choice = -1.0, None
        for cell in sorted(cells, key=lambda c: -odds[c] if hunting else odds[c]):
            if fatal and odds[cell] * OT_CELL_SP[BLUE] + (1 - odds[cell]) * most <= value:
                break  # sorted by risk, so nothing after this can win either
            score = self.click(cell, boards, clicked, blues, hits)
            if score > value + 1e-9:
                value, choice = score, cell
        return value, choice


def _cells(mask: int) -> list[int]:
    return [cell for cell in range(GRID_CELLS) if mask >> cell & 1]


def best_cell(
    fleet: OtFleet,
    observations: Mapping[int, str],
    *,
    blues_spent: int,
    ship_hits: int,
    nodes: int = NODE_BUDGET,
) -> int | None:
    """The best next click, or ``None`` when there is too much to work out."""
    if any(c != BLUE and c not in "TGY" and c not in TWO_CELL_COLORS for c in observations.values()):
        return None
    boards = possible_boards(fleet, observations)
    if not boards:
        return None
    game = _Endgame(fleet, observations, boards, nodes)
    clicked = sum(1 << cell for cell in observations)
    try:
        return game.best((1 << len(boards)) - 1, clicked, blues_spent, ship_hits)[1]
    except _OutOfBudget:
        return None

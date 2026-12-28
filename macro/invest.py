"""What to spend kakera on next: badges, tower floors or loots.

An adviser only. It turns the stored ``$k``, ``$kt`` and ``$lk`` replies into a
short list of commands for the user to copy; nothing here sends anything. The
rules, prices and where they come from: ``docs/KAKERA_INVESTING.md``.

Path: badges, three towers, the reset (tear the tower down for loot quantity and
quality), then tower and loots by a split. What was spent under a split is the
difference between the readings now and those when it was set, so purchases
typed by hand count without tracking any of them.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

BADGES = ("bronze", "silver", "gold", "sapphire", "ruby", "emerald", "diamond")
ROMAN = ("0", "I", "II", "III", "IV")
# Badge and the level to take it to before moving on.
BADGE_PATH = (
    ("bronze", 1), ("silver", 1), ("gold", 4), ("sapphire", 4), ("ruby", 4),
    ("emerald", 4), ("silver", 4), ("bronze", 4), ("diamond", 4),
)
BADGE_GIVES = {
    "bronze": "+1 wish slot",
    "silver": "+25% wish chance",
    "gold": "clicks cost 10% less power",
    "sapphire": "+1 roll an hour",
    "ruby": "wish slots, wish chance, cheaper clicks, rolls",
    "emerald": "shorter $rt cooldown",
    "diamond": "+1 $oh a day",
}
BADGE_MAX_GIVES = {
    "bronze": "500 kakera for claiming your own wish",
    "silver": "200 kakera when someone claims your wish",
    "gold": "$dk refills power",
    "sapphire": "blue kakera become yellow",
    "ruby": "badges cost 25% less",
    "emerald": "claims pay the character's value",
    "diamond": "+1 $oc a day",
}
BADGE_UNIT = 1000
FLOOR_UNIT = 5000
# From here on a floor costs ten times as much.
DEAR_FLOOR = 900
MAX_TOWERS = 100
RESET_TOWERS = 3
LOOT_CAP = 12_000
# Sizes worth typing. A split only has to be roughly right.
ROUND_LOOTS = (
    100, 150, 200, 300, 400, 500, 600, 800, 1000, 1200, 1500, 2000, 2500,
    3000, 4000, 5000, 6000, 8000, 10_000, LOOT_CAP,
)
RESET_LOOTS = 2000
# Loots pay back about a fifth of their price in kakera.
LOOT_REFUND = 0.2


# --- what the tower gives ------------------------------------------------------

_STARWISH = (50, 25, 20, 16, 13, 10, 8, 6, 5, 4, 3, 3, 2, 2, 2)


def _starwish(i: int) -> int:
    return _STARWISH[i - 1] if i <= len(_STARWISH) else 1


def _second_key(i: int) -> int:
    return 10 if i < 3 else 5 if i < 23 else 0


def _max_power(i: int) -> int:
    return 10 if i == 1 else 5 if i < 76 else 1


def _click_cost(i: int) -> int:
    return 4 if i == 1 else 2 if i < 5 else 0


def _gold_keys(i: int) -> int:
    return 500 if i < 12 else 100 if i < 22 else 50


def _badge_kakera(i: int) -> int:
    return 0 if i < 11 else 30 if i < 31 else 40 if i < 51 else 50


def _total(count: int, step: Any) -> int:
    return sum(step(i) for i in range(1, count + 1))


def perk_text(perk: int, n: int) -> tuple[str, str]:
    """What ``n`` floors of ``perk`` add up to, and what one more gives."""
    if perk == 1:
        return f"+{2 * n} wish slots", "+2 wish slots"
    if perk == 2:
        return f"starwish chance +{_total(n, _starwish)}%", f"+{_starwish(n + 1)}% starwish chance"
    if perk == 3:
        have = f"$limroul limits −{100 + 100 * n:,} animanga, −{70 + 70 * n:,} game" if n else "nothing yet"
        return have, "$limroul limits −100 / −70" if n else "$limroul limits −200 / −140"
    if perk == 4:
        have = f"{_total(n, _second_key)}% second key on wishes" if n < 23 else f"second key on wishes, {n - 22}% third"
        return have, f"+{_second_key(n + 1)}% second key" if n < 22 else "+1% third key"
    if perk == 5:
        have = f"$oh shows {n + 1 if n else 0} buttons" if n < 9 else f"$oh shows 9 buttons, {(n - 8) * 0.5:g}% double spheres"
        return have, "+2 $oh buttons" if n == 0 else "+1 $oh button" if n < 8 else "+0.5% double spheres"
    if perk == 6:
        early = ("nothing yet", "+30 spheres a claim", "+30 spheres a claim or $dk",
                 "+30 spheres a claim or $dk, +20 with bronze IV")
        gives = ("+30 spheres a claim", "+30 spheres with $dk", "+20 spheres with bronze IV", "+10 spheres with $rolls")
        have = early[n] if n < 4 else f"+{30 + 2 * (n - 4) if n < 10 else 31 + n} spheres a claim or $dk"
        return have, gives[n] if n < 4 else "+2 spheres each" if n < 9 else "+1 sphere each"
    if perk == 7:
        return f"max power {100 + _total(n, _max_power)}%", f"+{_max_power(n + 1)}% max power"
    if perk == 8:
        less = f"clicks cost {_total(n, _click_cost)}% less power" if n else "nothing yet"
        have = less + (f", red and rainbow +{250 * (n - 4):,}" if n > 4 else "")
        return have, f"clicks cost {_click_cost(n + 1)}% less power" if n < 4 else "red and rainbow +250"
    if perk == 9:
        return f"gold-key limit +{_total(n, _gold_keys):,}", f"+{_gold_keys(n + 1)} gold-key limit"
    if perk == 10:
        have = f"light gives {3 + n}-{4 + n} pieces" if n <= 10 else f"light gives 13-14 pieces, chaos extras {n - 10}% likelier"
        return have, "+1 light piece" if n < 10 else "chaos extras 1% likelier"
    if perk == 11:
        have = f"+{min(n, 10)} roll{'' if n == 1 else 's'} an hour"
        if n > 10:
            have += f", bronze and silver IV kakera +{_total(n, _badge_kakera):,}%"
        return have, "+1 roll an hour" if n < 10 else f"bronze and silver IV kakera +{_badge_kakera(n + 1)}%"
    have = "nothing yet" if n == 0 else "colour commands" if n < 3 else f"chaos kakera +{165 * (n - 2) if n < 11 else 1320 + 3 * (n - 10):,}"
    return have, "colour commands" if n < 2 else "chaos kakera +165" if n < 10 else "chaos kakera +3"


def _rank(perk: int, tower: int) -> int:
    """How soon to buy ``perk`` in the ``tower``-th tower; lower is sooner."""
    t = tower
    return {
        1: 20,
        2: 22 if t < 7 else 70,
        # Loots lower these limits far more, and there is a floor under them.
        3: 23 if t < 2 else 98,
        # Still the best one after 100% second key: third keys.
        4: 5 if t < 11 else 1,
        5: 25 if t < 9 else 62,
        6: 26 if t < 5 else 72,
        7: 2 if t < 2 else 4,
        8: 1 if t < 5 else 60,
        9: 31 if t < 4 else 16 if t < 12 else 63 if t < 22 else 71,
        10: 30 if t < 4 else 15 if t < 11 else 61,
        11: 3 if t < 11 else 64,
        12: 99 if t < 3 else 21 if t < 11 else 95,
    }[perk]


# (perk, tower) -> why its place changed there.
ORDER_NOTES = {
    (7, 2): "gives +5% instead of +10%",
    (3, 2): "goes last: loots lower these limits far more",
    (12, 3): "now raises chaos kakera",
    (10, 4): "counts for more now that you roll more",
    (9, 4): "counts for more once you have gold keys",
    (8, 5): "no longer makes clicks cheaper",
    (6, 5): "is down to +2 spheres",
    (2, 7): "is down to +8% or less",
    (5, 9): "no longer opens $oh buttons",
    (10, 11): "no longer adds light pieces",
    (11, 11): "no longer adds a roll",
    (12, 11): "drops from +165 to +3",
    (9, 12): "drops from +500 to +100",
    (9, 22): "drops to +50",
}


def parse_order(text: str) -> list[int]:
    """Floors named in a hand-typed order, each once; anything else is ignored."""
    out: list[int] = []
    for word in "".join(c if c.isdigit() else " " for c in str(text or "")).split():
        number = int(word)
        if 1 <= number <= 12 and number not in out:
            out.append(number)
    return out


def floor_order(tower: int, own: list[int] | tuple[int, ...] = ()) -> list[int]:
    """The twelve floors in buying order for the ``tower``-th tower (1-based)."""
    auto = sorted(range(1, 13), key=lambda perk: (_rank(perk, tower), perk))
    return [*own, *(perk for perk in auto if perk not in own)]


# --- the account's situation ---------------------------------------------------


@dataclass
class Situation:
    balance: int = 0
    badges: dict[str, int] = field(default_factory=dict)
    towers: int = 0
    built: tuple[int, ...] = ()
    quantity: int = 0
    quality: int = 0
    loots: int = 0
    badge_unit: float = BADGE_UNIT
    floor_unit: float = FLOOR_UNIT

    @property
    def floors(self) -> int:
        return self.towers * 12 + len(self.built)

    @classmethod
    def from_sheets(cls, k: dict[str, Any], kt: dict[str, Any], lk: dict[str, Any], balance: int) -> Situation:
        badges = {name: int((k.get("badges") or {}).get(name) or 0) for name in BADGES}
        out = cls(
            balance=balance,
            badges=badges,
            towers=int(kt.get("towers") or 0),
            built=tuple(int(p) for p in kt.get("built") or ()),
            quantity=int(lk.get("quantity") or 0),
            quality=int(lk.get("quality") or 0),
            loots=int(lk.get("loots_opened") or 0),
        )
        # Servers can set their own prices, so work back from the printed ones.
        discount = 0.75 if badges["ruby"] == 4 else 1.0
        for name, price in (k.get("badge_prices") or {}).items():
            out.badge_unit = float(price) / (badges[name] + 1) / discount
            break
        if kt.get("next_price"):
            step = float(kt["next_price"]) / (out.floors + 1)
            out.floor_unit = step / 10 if out.floors >= DEAR_FLOOR else step
        return out


@dataclass
class Options:
    keep: int = 0
    loot_price: int = 500
    # Percent of spending that goes to the tower; None picks by tower count.
    split: int | None = None
    order: tuple[int, ...] = ()
    # Floors built and loots opened when the split was set.
    base_floors: int | None = None
    base_loots: int | None = None

    def split_for(self, towers: int) -> int:
        if self.split is not None:
            return self.split
        # Past 75 towers a floor costs ten times as much: loots only.
        return 0 if towers >= DEAR_FLOOR // 12 else 50


def _upgrade_cost(level: int) -> int:
    """Kakera to take loot quantity or quality from ``level`` to 100."""
    return sum(2000 + 200 * (n - 1) for n in range(level + 1, 101))


def _round_loots(limit: float) -> int:
    return max((size for size in ROUND_LOOTS if size <= limit), default=0)


def _loot_row(size: int, times: int, price: int) -> dict[str, Any]:
    cost = size * times * price
    why = f"pays back about {cost * LOOT_REFUND:,.0f}"
    if times > 1:
        why += "; wait 20 seconds between them"
    return {
        "icon": "LootMorekakera",
        "title": f"{times} times {size:,} loots" if times > 1 else f"{size:,} loots",
        "why": why,
        "cost": cost,
        "command": f"$kl {size}",
        "times": times,
    }


class _Planner:
    def __init__(self, now: Situation, options: Options) -> None:
        self.now = now
        self.options = options
        self.balance = float(now.balance - options.keep)
        self.badges = dict(now.badges)
        self.floors = now.floors
        self.built = set(now.built)
        self.rows: list[dict[str, Any]] = []
        self.next: dict[str, Any] | None = None

    # -- prices --

    def floor_price(self, number: int) -> float:
        return self.now.floor_unit * number * (10 if number > DEAR_FLOOR else 1)

    def floors_price(self, first: int, last: int) -> float:
        return sum(self.floor_price(n) for n in range(first, last + 1))

    def spend(self, cost: float) -> None:
        self.balance -= cost

    def save_for(self, title: str, why: str, cost: float) -> None:
        self.next = {"title": title, "why": why, "cost": round(cost), "missing": round(cost - self.balance)}

    # -- purchases --

    def buy_badges(self) -> None:
        bought: dict[str, dict[str, Any]] = {}
        for name, target in BADGE_PATH:
            while self.badges[name] < target:
                level = self.badges[name] + 1
                cost = self.now.badge_unit * level * (0.75 if self.badges["ruby"] == 4 else 1)
                why = BADGE_MAX_GIVES[name] if level == 4 else BADGE_GIVES[name]
                title = f"{name.capitalize()} {ROMAN[level]}"
                if cost > self.balance:
                    self.save_for(title, why, cost)
                    return
                self.spend(cost)
                self.badges[name] = level
                row = bought.get(name)
                if row is None:
                    row = bought[name] = {"cost": 0, "levels": 0, "times": 1}
                    self.rows.append(row)
                row["cost"] = round(row["cost"] + cost)
                row["levels"] += 1
                more = f" {row['levels']}" if row["levels"] > 1 else ""
                row.update(icon=f"{name.capitalize()}Badge{level}", title=title, why=why, command=f"${name}{more}")

    def _single_floors(self, want: float, limit: int = 12) -> float:
        """Finish the open tower, floor by floor, for about ``want`` kakera."""
        tower = self.floors // 12
        got: list[int] = []
        used = 0.0
        for perk in floor_order(tower + 1, self.options.order):
            if perk in self.built or len(got) >= limit:
                continue
            cost = self.floor_price(self.floors + 1)
            # The first floor may overshoot a little; prices this lumpy would
            # otherwise never fit a split exactly.
            fits = used + cost <= want or (not used and want >= cost * 0.6)
            if cost > self.balance or not fits:
                break
            self.spend(cost)
            used += cost
            self.floors += 1
            self.built.add(perk)
            got.append(perk)
        if len(self.built) == 12:
            self.built.clear()
        if got:
            self.rows.append({
                "icon": f"Tow{got[0]}",
                "title": ("Floors " if len(got) > 1 else "Floor ") + ", ".join(map(str, got)),
                "why": " · ".join(perk_text(p, tower)[1] for p in got) if len(got) <= 4 else "",
                "cost": round(used),
                "command": "$b " + " ".join(map(str, got)),
                "times": 1,
            })
        return used

    def buy_tower(self, want: float, up_to: int = MAX_TOWERS * 12) -> float:
        """Spend about ``want`` on floors: the open tower, then whole ones."""
        used = self._single_floors(want) if self.built else 0.0
        if self.built:
            return used
        whole, cost = 0, 0.0
        while self.floors + 12 <= up_to:
            price = self.floors_price(self.floors + 1, self.floors + 12)
            if price > self.balance or used + price > want:
                break
            self.spend(price)
            used += price
            cost += price
            self.floors += 12
            whole += 1
        if whole:
            self.rows.append({
                "icon": "Tow12",
                "title": f"{whole} full towers" if whole > 1 else "1 full tower",
                "why": f"brings you to {self.floors // 12} towers",
                "cost": round(cost),
                "command": f"$buildall {whole}",
                "times": 1,
            })
        elif not used and self.floors < up_to:
            used = self._single_floors(want)
        return used

    def save_for_floor(self) -> None:
        tower = self.floors // 12
        perk = next(p for p in floor_order(tower + 1, self.options.order) if p not in self.built)
        cost = self.floor_price(self.floors + 1)
        if cost > self.balance:
            self.save_for(f"floor {perk}", perk_text(perk, tower)[1], cost)

    # -- the path --

    def reset_rows(self) -> dict[str, Any]:
        """Loot quantity and quality to 100, tearing the tower down if needed."""
        todo = [(name, _upgrade_cost(level), level) for name, level in
                (("quantity", self.now.quantity), ("quality", self.now.quality)) if level < 100]
        upgrades = sum(cost for _, cost, _ in todo)
        rebuild = self.floors_price(1, 4)
        refund = 0.0
        if self.floors and self.balance < upgrades + rebuild:
            refund = self.floors_price(1, self.floors)
            self.balance += refund
            self.floors, self.built = 0, set()
            self.rows.append({
                "icon": "Tow12", "title": "Take the tower down",
                "why": "pays back everything you put in; possible once every 20 hours",
                "cost": -round(refund), "command": "$destroy", "times": 1,
            })
        for name, cost, level in todo:
            self.spend(cost)
            self.rows.append({
                "icon": f"Loot{name.capitalize()}",
                "title": f"{name.capitalize()} to 100",
                "why": ("doubles every loot" if name == "quantity" else "every reward is twice as likely")
                + ". Not refundable",
                # Mudae counts levels to add, not the level to reach.
                "cost": cost, "command": f"${name} {100 - level}", "times": 1,
            })
        price = self.options.loot_price
        short = max(0, round(RESET_LOOTS * price - self.balance)) if self.floors < 4 else 0
        if self.floors < 4:
            size = min(RESET_LOOTS, _round_loots(self.balance / price))
            if size:
                self.rows.append(_loot_row(size, 1, price))
                self.balance += -size * price + size * price * LOOT_REFUND
            self._single_floors(self.balance, limit=4 - self.floors)
        return {"refund": round(refund), "short": short}

    def split_rows(self) -> tuple[int, int]:
        """Tower and loots by the split; returns what each had before."""
        now, options = self.now, self.options
        price = options.loot_price
        share = options.split_for(now.towers) / 100
        base_floors = min(options.base_floors if options.base_floors is not None else now.floors, now.floors)
        base_loots = min(options.base_loots if options.base_loots is not None else now.loots, now.loots)
        tower_spent = self.floors_price(base_floors + 1, now.floors)
        loots_spent = (now.loots - base_loots) * price
        # The four floors that matter most come back before any split.
        if now.floors < 4:
            self._single_floors(self.balance, limit=4 - now.floors)
        total = tower_spent + loots_spent + max(0.0, self.balance)
        cap = DEAR_FLOOR if now.floors < DEAR_FLOOR else MAX_TOWERS * 12
        tower_now = 0.0
        if share and self.floors < cap:
            tower_now = self.buy_tower(max(0.0, share * total - tower_spent) * 1.1, cap)
        wanted = max(0.0, (1 - share) * total - loots_spent) / price
        # Never a batch that is tiny next to what this account has opened.
        smallest = _round_loots(max(100, now.loots / 100))
        can = min(max(0.0, self.balance) / price, wanted * 1.25)
        size, times = 0, 1
        if can >= LOOT_CAP:
            size, times = LOOT_CAP, int(can // LOOT_CAP)
        else:
            sizes = [s for s in ROUND_LOOTS if smallest <= s <= can]
            size = min(sizes, key=lambda s: abs(s - wanted), default=0)
        bought = size * times * price
        if size:
            self.spend(bought)
            self.rows.append(_loot_row(size, times, price))
        behind = (tower_spent + tower_now) * (1 - share) <= (loots_spent + bought) * share
        if share and behind and self.floors < cap:
            self.save_for_floor()
        elif share < 1 and smallest * price > self.balance:
            self.save_for(f"$kl {smallest}", "", smallest * price)
        if self.next and size:
            self.next["refund_pending"] = True
        return round(tower_spent), loots_spent


STAGES = ("Badges", "3 towers", "Reset for quantity and quality", "Tower and loots")


def plan(now: Situation, options: Options | None = None) -> dict[str, Any]:
    """The purchases to make now and what to save for after them."""
    options = options or Options()
    p = _Planner(now, options)
    out: dict[str, Any] = {"refund": 0, "short": 0, "tower_spent": 0, "loots_spent": 0}
    upgraded = now.quantity >= 100 and now.quality >= 100
    affords_upgrades = p.balance >= _upgrade_cost(now.quantity) + _upgrade_cost(now.quality) + p.floors_price(1, 4)
    target = RESET_TOWERS * 12
    if any(now.badges.get(name, 0) < 4 for name in BADGES):
        stage = 0
        p.buy_badges()
        if p.next is None and not upgraded and p.floors < target:
            p.buy_tower(p.floors_price(p.floors + 1, target), target)
            if p.floors < target:
                p.save_for_floor()
    elif upgraded and not (now.floors == 0 and now.loots < RESET_LOOTS and p.balance >= p.floors_price(1, 4)):
        stage = 3
        out["tower_spent"], out["loots_spent"] = p.split_rows()
    elif upgraded or now.floors >= target or affords_upgrades:
        stage = 2
        out.update(p.reset_rows())
    else:
        stage = 1
        p.buy_tower(p.floors_price(p.floors + 1, target), target)
        if p.floors < target:
            p.save_for_floor()
    out.update(stage=stage, rows=p.rows, next=p.next, left=round(p.balance + options.keep))
    return out


# --- what the page shows -------------------------------------------------------

def tower_rows(now: Situation, own: tuple[int, ...] = ()) -> list[dict[str, Any]]:
    """The twelve floors in buying order, with what each has given so far."""
    rows, place = [], 0
    for perk in floor_order(now.towers + 1, own):
        built = perk in now.built
        have, gives = perk_text(perk, now.towers + built)
        place += not built
        rows.append({
            "perk": perk, "icon": f"Tow{perk}", "have": have, "gives": gives,
            "built": built, "place": 0 if built else place,
        })
    return rows


def order_notes(tower: int) -> list[str]:
    return [f"Floor {perk} {why}." for (perk, at), why in ORDER_NOTES.items() if at == tower]


def loot_rows(lk: dict[str, Any]) -> list[dict[str, str]]:
    """The loot profile as labelled values; a reward not won yet is left out."""
    rows = [
        {"icon": "LootQuantity", "label": "Quantity", "value": f"{lk.get('quantity', 0)} of 100"},
        {"icon": "LootQuality", "label": "Quality", "value": f"{lk.get('quality', 0)} of 100"},
    ]

    def add(icon: str, label: str, key: str, text: Any) -> None:
        if lk.get(key) is not None:
            rows.append({"icon": icon, "label": label, "value": text(lk[key])})

    add("LootAddroll", "Permanent rolls", "permanent_rolls", lambda v: f"+{v:,}")
    add("LootWlslot", "Wish slots", "wish_slots", lambda v: f"+{v:,}")
    add("LootStarwish", "Star branches", "star_branches",
        lambda v: f"{v:,}" + (f" (+{lk['star_wishes']:,} $sw)" if lk.get("star_wishes") else ""))
    add("LootDisablemore", "$limroul limits", "limroul_animanga",
        lambda v: f"−{abs(v):,}" + (f" / −{abs(lk['limroul_game']):,}" if lk.get("limroul_game") is not None else ""))
    add("LootWishprotect", "Protected wish", "protected_wish_odds", lambda v: f"1/{v:,}")
    add("LootRtcd", "$rt cooldown", "rt_hours", lambda v: f"−{abs(v):g} h")
    add("LootBku", "$bku reset on starwishes", "bku_reset_pct", lambda v: f"+{v:,}%")
    add("LootRollstack", "Rolls stacked", "rolls_stacked", lambda v: f"{math.floor(v):,}")
    add("LootMudapin", "Mudapins", "mudapins", lambda v: f"{v:,}")
    return rows


def badge_rows(now: Situation) -> list[dict[str, Any]]:
    discount = 0.75 if now.badges.get("ruby") == 4 else 1
    rows = []
    for name in BADGES:
        level = now.badges.get(name, 0)
        rows.append({
            "name": f"{name.capitalize()} {ROMAN[level]}", "level": level,
            "icon": f"{name.capitalize()}Badge{max(1, level)}",
            "price": 0 if level == 4 else round(now.badge_unit * (level + 1) * discount),
            "gives": BADGE_MAX_GIVES[name],
        })
    return rows

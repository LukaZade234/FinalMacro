"""The kakera investor: reading $k / $kt / $lk and planning from them.

The reply texts are Mudae's own, from the owner's logs of 2026-12-28.
"""

from __future__ import annotations

import pytest

from gui.invest_options_store import InvestOptions, InvestOptionsStore
from macro import invest
from macro.invest import Options, Situation, plan
from macro.sheet_attribution import SheetAskers, attribute_sheet
from mudae.parsers.pipeline import parse_message
from mudae.types import MessageKind, MudaeMessageSnapshot

KA = "<:kakera:469835869059153940>"
K_EARLY = f"""How to collect kakera in your server (change the options with $togglekakera):
- Divorce a character with **$divorce** (value depends on claim/like ranks AND number of claimed characters)

You have **68,596**{KA}!

Melt your kakera into power badges:
<:BronzeIII:605042877382262786> **Bronze III** \u00b7 Next level: **3,000**{KA} +1 wishlist slot
<:SilverI:605042910957797376> **Silver I** \u00b7 Next level: **1,500**{KA} +25% wishlist spawn
<:GoldIV:605042917618483240> **Gold IV** \u00b7 Max reached!
<:SapphireIV:605042915202301972> **Sapphire IV** \u00b7 Max reached!
<:RubyIV:605042914640396294> **Ruby IV** \u00b7 Max reached!
<:EmeraldIV:605042913914781706> **Emerald IV** \u00b7 Max reached!
<:DiamondIV:1436810924035014718> **Diamond IV** \u00b7 Max reached!

Unlock a level with **$bronze**, **$silver**...
Spend a total of **8,000**{KA}to enhance multitrading"""

KT_HEAD = f"Spend your{KA}to build the 12 floors of the tower:\n- The next floor is more expensive (+5,000 per floor, $towervalue)\n\n\n"
KT_PERKS = "\n".join(
    f"{'\u2611\ufe0f ' if n in (7, 8, 11) else ''}[**{n}**] \u200b perk {n}" for n in range(1, 13)
)
KT_EARLY = (
    f"{KT_HEAD}Your current level is<:tow3:811185247177670697>\nThe next level costs **20,000**{KA}\n"
    f"You have **68,596**{KA}\n\n{KT_PERKS}"
)
KT_MAIN = (
    f"{KT_HEAD}Your current level is **0**  (+ **75** towers)\nThe next level costs **45,050,000**{KA}\n"
    f"You have **10,678,290**{KA}\n\n" + KT_PERKS.replace("\u2611\ufe0f ", "")
)
LK_MAIN = f"""<:rollstack:633217516461883404> Rolls stacked: **10,946,497.8** ($us)
<:disablemore:633217511218872329> $limroul limits: **-81,639** $wa/$ha, **-54,426** $wg/$hg
<:wishprotect:633217581725122570> Protected wish: LVL **6,489,081** (spawn probability: 1/499)
<:mudapin:633217444365729792> Mudapins: **2,347** ($mp)
<:wlslot:633217442151137280> Wishlist: **+1,443** slots
<:rtcd:633217436992143361> $rt: **-15h** cooldown
<:addroll:633217436044492801> **+1,101** permanent rolls
<:bku:1163913181920497755> **+55,116%** bku reset on starwishes
<:sw:1163913219782492220> **154** star branches (**+30** $sw)


Quantity LVL **100**
Quality LVL **100**
$kl usage: **13,828,000** (<:kakeraC:1441097472587075758>**+835**)
**10,678,290**{KA}"""

MAXED = dict.fromkeys(invest.BADGES, 4)


def _parse(text: str, command: str | None = None):
    snapshot = MudaeMessageSnapshot(
        message_id=1, channel_id=2, channel_name="mudae", guild_id=3, guild_name="S",
        author_id=4, author_name="Mudae", is_mudae=True, content="",
        embeds=[{"title": "", "author": "", "description": text, "footer": "", "image_url": ""}],
        components=[], buttons=[], created_at="", edited=False,
    )
    return parse_message(snapshot, reply_to_command=command)


def _commands(result: dict) -> list[str]:
    return [row["command"] for row in result["rows"]]


# --- parsing ---


@pytest.mark.parametrize("typed", [True, False])
@pytest.mark.parametrize(
    ("text", "command", "kind"),
    [(K_EARLY, "k", MessageKind.KAKERA_BADGES), (KT_MAIN, "kt", MessageKind.KAKERA_TOWER),
     (LK_MAIN, "lk", MessageKind.LOOT_PROFILE)],
)
def test_each_sheet_is_recognised_with_or_without_its_command(text, command, kind, typed):
    # $k used to read as a character claim.
    assert _parse(text, command if typed else None).kind == kind


def test_k_gives_balance_levels_and_only_the_open_prices():
    fields = _parse(K_EARLY).fields
    assert fields["balance"] == 68_596
    assert fields["badges"] == {**MAXED, "bronze": 3, "silver": 1}
    assert fields["badge_prices"] == {"bronze": 3000, "silver": 1500}


def test_kt_reads_the_emoji_level_the_ticks_and_the_full_towers():
    early, main = _parse(KT_EARLY), _parse(KT_MAIN)
    assert (early.fields["towers"], early.fields["built"], early.fields["next_price"]) == (0, [7, 8, 11], 20_000)
    assert (main.fields["towers"], main.fields["built"], main.fields["next_price"]) == (75, [], 45_050_000)
    assert not early.warnings and not main.warnings


def test_lk_reads_every_reward():
    fields = _parse(LK_MAIN).fields
    assert fields["loots_opened"] == 13_828_000
    assert (fields["quantity"], fields["quality"]) == (100, 100)
    assert (fields["limroul_animanga"], fields["limroul_game"]) == (-81_639, -54_426)
    assert (fields["permanent_rolls"], fields["star_branches"], fields["star_wishes"]) == (1101, 154, 30)
    assert fields["balance"] == 10_678_290
    assert len(invest.loot_rows(fields)) == 11


def test_a_reward_not_won_yet_is_left_out():
    assert [r["label"] for r in invest.loot_rows({"quantity": 0, "quality": 0})] == ["Quantity", "Quality"]


# --- the plan ---


def _early() -> Situation:
    return Situation.from_sheets(_parse(K_EARLY).fields, _parse(KT_EARLY).fields, {}, 68_596)


def test_badges_come_first_then_the_open_tower():
    result = plan(_early())
    assert result["stage"] == 0
    assert _commands(result) == ["$silver 3", "$bronze", "$b 4 1"]
    assert [row["cost"] for row in result["rows"]] == [6750, 3000, 45_000]
    assert (result["next"]["cost"], result["next"]["missing"]) == (30_000, 16_154)


def test_ruby_four_makes_the_badges_after_it_cheaper():
    badges = {**MAXED, "ruby": 3, "diamond": 3}
    rows = plan(Situation(balance=8000, badges=badges))["rows"]
    assert [(r["command"], r["cost"]) for r in rows[:2]] == [("$ruby", 4000), ("$diamond", 3000)]


def test_prices_follow_the_server():
    now = Situation.from_sheets(
        {"badges": {**MAXED, "ruby": 0}, "badge_prices": {"ruby": 2000}},
        {"towers": 0, "built": [8], "next_price": 20_000}, {}, 0,
    )
    assert (now.badge_unit, now.floor_unit) == (2000, 10_000)
    main = Situation.from_sheets({"badges": MAXED}, _parse(KT_MAIN).fields, {}, 0)
    assert main.floor_unit == 5000


def test_the_reset_opens_loots_before_rebuilding():
    result = plan(Situation(balance=62_300, badges=MAXED, towers=3))
    assert result["stage"] == 2 and result["refund"] == 3_330_000 and result["short"] == 0
    assert _commands(result) == ["$destroy", "$quantity 100", "$quality 100", "$kl 2000", "$b 8 7 11 4"]


def test_the_reset_says_what_is_missing_and_still_fits():
    result = plan(Situation(balance=0, badges=MAXED, towers=3))
    assert result["short"] == 50_000
    assert "$kl 1500" in _commands(result)


@pytest.mark.parametrize(
    ("now", "first"),
    [(dict(balance=3_392_300), "$quantity 100"),
     (dict(balance=2_202_300, quantity=100), "$quality 100"),
     (dict(balance=1_012_300, quantity=100, quality=100), "$kl 2000")],
)
def test_a_reading_halfway_through_the_reset_carries_on(now, first):
    result = plan(Situation(badges=MAXED, **now))
    assert result["stage"] == 2
    assert _commands(result)[0] == first


def test_the_good_floors_come_back_before_the_split():
    result = plan(Situation(balance=212_300, badges=MAXED, quantity=100, quality=100, loots=2000))
    assert result["stage"] == 3
    assert _commands(result)[0] == "$b 8 7 11 4"


def _steady(**changes) -> Situation:
    return Situation(**{**dict(balance=1_600_000, badges=MAXED, towers=8, quantity=100, quality=100, loots=139_000), **changes})


def test_a_big_balance_buys_whole_towers_then_full_loots():
    result = plan(_steady(balance=32_000_000))
    assert [(r["command"], r["times"]) for r in result["rows"]] == [("$buildall 2", 1), ("$kl 12000", 3)]


@pytest.mark.parametrize("balance", range(200_000, 9_000_000, 370_000))
def test_loots_are_always_a_round_number_and_affordable(balance):
    result = plan(_steady(balance=balance))
    for row in result["rows"]:
        if row["command"].startswith("$kl"):
            assert int(row["command"].split()[1]) in invest.ROUND_LOOTS
    assert sum(row["cost"] for row in result["rows"]) + result["left"] == balance
    assert result["left"] >= 0


def test_a_maxed_account_only_gets_full_loots():
    main = Situation.from_sheets({"badges": MAXED}, _parse(KT_MAIN).fields, _parse(LK_MAIN).fields, 10_678_290)
    result = plan(main)
    assert _commands(result) == ["$kl 12000"]
    assert result["next"]["missing"] == 1_321_710
    main.balance = 5_000_000
    waiting = plan(main)
    assert waiting["rows"] == [] and waiting["next"]["title"] == "$kl 12000"


def test_spending_since_the_split_was_set_decides_who_is_behind():
    # Two floors bought by hand and no loots: loots are due.
    now = _steady(built=(11, 4), balance=600_000)
    result = plan(now, Options(base_floors=96, base_loots=139_000))
    assert result["tower_spent"] == 97 * 5000 + 98 * 5000
    assert _commands(result)[0].startswith("$kl")
    # The other way round, the tower is.
    result = plan(_steady(balance=600_000), Options(base_floors=96, base_loots=137_000))
    assert result["loots_spent"] == 1_000_000
    assert _commands(result)[0].startswith("$b ")


def test_kept_kakera_is_never_spent():
    result = plan(_steady(balance=3_000_000), Options(keep=2_900_000))
    assert result["left"] >= 2_900_000


# --- floors ---


def test_the_floor_order_changes_with_the_tower():
    assert invest.floor_order(1) == [8, 7, 11, 4, 1, 2, 3, 5, 6, 10, 9, 12]
    # The owner's rules for the towers after it.
    assert invest.floor_order(2)[:4] == [8, 11, 7, 4]
    assert invest.floor_order(3).index(12) == invest.floor_order(3).index(1) + 1
    for tower in range(11, 101):
        assert invest.floor_order(tower)[:2] == [4, 7]
    for tower in range(2, 101):
        assert 3 in invest.floor_order(tower)[-2:]
    assert all(sorted(invest.floor_order(n)) == list(range(1, 13)) for n in range(1, 101))


def test_a_typed_order_goes_first():
    own = invest.parse_order("12, 9 9 99 x 0")
    assert own == [12, 9]
    assert invest.floor_order(1, own)[:4] == [12, 9, 8, 7]


def test_perk_totals_match_a_75_tower_bonus_sheet():
    # Read off the main's stored $bonus sheet, which has exactly 75 towers.
    have = {perk: invest.perk_text(perk, 75)[0] for perk in range(1, 13)}
    assert have[1] == "+150 wish slots"
    assert have[3].startswith("$limroul limits \u22127,600")
    assert have[7] == "max power 480%"
    assert have[9] == "gold-key limit +9,200"
    assert "+17,750" in have[8] and "+2,650%" in have[11]
    assert "\u2212100" in invest.perk_text(3, 75)[1]


# --- storage ---


def test_settings_stay_with_their_pair_and_survive_a_round_trip():
    store = InvestOptionsStore()
    store.set("a", "one", InvestOptions(keep=5, split=70, order="8 7", base_floors=96, base_loots=1))
    again = InvestOptionsStore()
    again.load_from_settings(store.to_settings_fragment())
    assert again.get("a", "one") == store.get("a", "one")
    assert again.get("a", "two") == InvestOptions() == again.get("b", "one")


@pytest.mark.parametrize("junk", [None, [], {"keep": "x", "split": 900, "loot_price": 0}, {"split": float("inf")}])
def test_bad_settings_fall_back(junk):
    options = InvestOptions.from_dict(junk)
    assert options.keep == 0 and options.loot_price >= 1
    assert options.split is None or 0 <= options.split <= 100


@pytest.mark.parametrize("kind", ["k", "kt", "lk"])
def test_another_players_sheet_is_not_ours(kind):
    askers = SheetAskers()
    askers.observe(kind, -1)
    owner = attribute_sheet(kind, asker=askers.asker(kind), scope_account="", run_account="main",
                            main_user_id=7, alt_user_ids={})
    assert owner is None


def test_a_part_upgraded_account_buys_only_the_missing_levels():
    # "$quality 50" adds 50 levels (owner): 10 becomes 60.
    result = plan(Situation(balance=5_000_000, badges=MAXED, quantity=100, quality=10))
    assert _commands(result)[0] == "$quality 90"

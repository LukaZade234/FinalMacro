# What to spend kakera on

Reference for the kakera investor: `macro/invest.py` plans, Advisor › Invest shows
the commands to copy. It sends nothing itself. Sources: the Mudae wiki
([badges](https://mudae.fandom.com/wiki/Kakera_Badges),
[tower](https://mudae.fandom.com/wiki/Kakera_Tower),
[loots](https://mudae.fandom.com/wiki/Kakera_Loots), read 2026-12-28), the
owner's experience, and our own stored `$bonus` sheets. **Checked** = a sheet of
ours agrees. Everything here is per account **and** per server.

## Progression

1. **Badges**, about 10,000 each at the cheapest server price.
2. **Tower** until 3 full towers (3,330,000 invested).
3. **Reset once:** `$destroy` refunds the tower; buy quantity and quality to 100
   (2,380,000); rebuy the good floors; put the rest in `$kl`.
4. **From then on** split income between tower and `$kl`, normally 50:50.
5. **From 75 towers** floors cost 10 times as much: everything into `$kl` until
   that is worth paying (owner).

## Commands

| Command | Does |
| --- | --- |
| `$k` (`$kakera`) | balance, badges owned, price of each next level |
| `$bronze` … `$diamond`, `$silver 3` | buy one more badge level, or that many more. Asks y/n without naming the price |
| `$kt` | balance, full towers, floors built in this one (☑️), price of the next, what each perk gives next |
| `$b 8`, `$b 8 7 11` (`$build`) | build floors by perk number. Asks y/n with the total price |
| `$buildall N` | build N full towers |
| `$destroy` | refund the whole tower and reset its price; 20 h cooldown |
| `$quantity N`, `$quality N` | buy N **more** levels (at 10, `$quality 50` makes 60). Asks y/n with the price ("Not refundable") |
| `$kl N` | open N loots, up to 12,000 (already in the app) |
| `$lk` | balance, quantity/quality levels, total loots, rewards so far. A reward not won yet is not printed |
| `$ku` | kakera balance (already in the app) |
| `$infokl` | loot help |

Server owner only: `$badgevalue` (and `$goldvalue` …), `$towervalue`
(5,000-50,000), `$klvalue` (500-20,000), `$kakerarefund`, `$klreset`.

## Badges

Level N costs N × x, so a full badge is 10x. x is 1,000 at the cheapest setting.
Defaults: bronze 1,000, silver 2,000, gold 3,000, sapphire 5,000, ruby 7,000,
emerald 9,000, diamond 12,000.

| Badge | Each level | Level 4 also | Needs |
| --- | --- | --- | --- |
| Bronze | +1 wish slot | +500 kakera for claiming your own wish | – |
| Silver | +25% wish chance | +200 when someone else claims your wish | – |
| Gold | kakera clicks cost 10% less power | `$dk` refills power | – |
| Sapphire | +1 roll an hour | blue kakera become yellow | bronze, silver and gold 1 |
| Ruby | 1: +2 wish slots · 2: +50% wish chance · 3: clicks cost 20% less | +2 rolls, badges cost 25% less | bronze, silver and gold 2 |
| Emerald | 1: `$rt` every 50 h · 2, 3: 10 h sooner | 10 h sooner, claims pay the character's value | bronze, silver and gold 3 |
| Diamond | +1 `$oh` a day | +1 `$oc` a day | – |

"Needs" is also met by any two badges at level 4. Gold 4 and ruby 3 together
bring a click from 100% to 40% power (checked).

**Order: bronze 1, silver 1, gold 4, sapphire 4, ruby 4, emerald 4, silver 4,
bronze 4, diamond 4.** The owner's order, tested with a small simulation of a
new account (10 rolls an hour, 1,000 per step, spending income as it arrives,
diamond left out). Days to finish:

| Order | 24 h a day, busy server | 24 h, few characters claimed | 6 h a day |
| --- | --- | --- | --- |
| **owner's** | **10.6** | **16.2** | **23.7** |
| bronze 2, silver 2, gold 4, ruby 4 | 11.6 | 19.1 | 27.0 |
| wiki's cheapest: bronze 2, silver 2, gold 2, ruby 4 | 11.4 | 18.6 | 26.9 |

The wiki's order is 3,250 cheaper but slower. The days lean on assumed spawn
rates; the ranking held in all three cases. Building floors 8 and 7 before the
badges are done changes the total by 2% or less at best, so it is left out.

## Tower

Floor N costs N × 5,000 (`$towervalue`), whichever perk it is, and all 12 must be
built before the next tower. **From tower 76 the price is 10 times that**: floor
901 costs 45,050,000 (seen in `$kt`). Limit: 100 towers.

| Full towers | Total cost | Next floor | Next full tower |
| --- | --- | --- | --- |
| 0 | 0 | 5,000 | 390,000 |
| 1 | 390,000 | 65,000 | 1,110,000 |
| 2 | 1,500,000 | 125,000 | 1,830,000 |
| 3 | 3,330,000 | 185,000 | 2,550,000 |
| 5 | 9,150,000 | 305,000 | 3,990,000 |
| 8 | 23,280,000 | 485,000 | 6,150,000 |
| 10 | 36,300,000 | 605,000 | 7,590,000 |
| 20 | 144,600,000 | 1,205,000 | 14,790,000 |
| 50 | 901,500,000 | 3,005,000 | 36,390,000 |
| 75 | 2,027,250,000 | 45,050,000 | 543,900,000 |

`$kt` says exactly what is built. The last column is whether `$bonus` alone would.

| Perk | Gives, by tower number | Read from `$bonus` |
| --- | --- | --- |
| 1 | +2 wish slots every time | no (mixed with loots) |
| 2 | starwish chance +50, 25, 20, 16, 13, 10, 8, 6, 5, 4, 3, 3, 2, 2, 2, then 1% | when nothing else adds to it; checked at 8 |
| 3 | `$limroul`/`$disable` limits −200 animanga / −140 game, then −100 / −70 | yes, checked at 8 and 75 |
| 4 | second key on wishes +10, 10, then 5% up to 100% at tower 22; then third key +1% | yes, checked |
| 5 | `$oh` shows +2, then +1 buttons up to 9 at tower 8; then +0.5% double spheres | from tower 9, checked |
| 6 | spheres: 1 claims +30 · 2 `$dk` +30 · 3 bronze 4 +20 · 4 `$rolls` +10 · 5-9 all +2 · then all +1 | yes, checked |
| 7 | max power +10%, then +5% to tower 75, then +1% | yes, checked |
| 8 | clicks cost 4, 2, 2, 2% less (30% from tower 4); then red and rainbow +250 | yes, checked |
| 9 | gold-key limit +500 to tower 11, +100 to 21, then +50 per 3 h | no (mixed with loots) |
| 10 | light kakera +1 piece to tower 10; then chaos extras 1% likelier | yes, checked |
| 11 | +1 roll an hour to tower 10; then bronze 4/silver 4 kakera +30%, +40% from 31, +50% from 51 | yes, checked |
| 12 | colour commands in towers 1-2; chaos +165 to tower 10; then +3 | from tower 3, checked |

Perk 3: the wiki's Perks page says −140 / −70 after the first tower, its Towers
page −100 / −70. Ours fit the second exactly. Loots move the same limits by 3 / 2,
so floors = (3 × game − 2 × animanga) / 10 − 1, using the reductions.

**Order inside a tower.** First tower (owner): 8, 7, 11, 4, 1, 2, 3, 5, 6, 10,
9, 12. After that a floor's place follows what it gives *in that tower*
(`floor_order` in `macro/invest.py`):

| Tower | Order | What moved |
| --- | --- | --- |
| 1 | 8 7 11 4 1 2 3 5 6 10 9 12 |  |
| 2 | 8 11 7 4 1 2 5 6 10 9 3 12 | 7 gives +5% instead of +10%; 3 goes last: loots lower these limits far more |
| 3 | 8 11 7 4 1 12 2 5 6 10 9 3 | 12 now raises chaos kakera |
| 4 | 8 11 7 4 10 9 1 12 2 5 6 3 | 10 counts for more now that you roll more; 9 counts for more once you have gold keys |
| 5-6 | 11 7 4 10 9 1 12 2 5 8 6 3 | 8 no longer makes clicks cheaper; 6 is down to +2 spheres |
| 7-8 | 11 7 4 10 9 1 12 5 8 2 6 3 | 2 is down to +8% or less |
| 9-10 | 11 7 4 10 9 1 12 8 5 2 6 3 | 5 no longer opens $oh buttons |
| 11 | 4 7 9 1 8 10 5 11 2 6 12 3 | 10 no longer adds light pieces; 11 no longer adds a roll; 12 drops from +165 to +3 |
| 12-21 | 4 7 1 8 10 5 9 11 2 6 12 3 | 9 drops from +500 to +100 |
| 22-100 | 4 7 1 8 10 5 11 2 9 6 12 3 | 9 drops to +50 |

Owner's rules (2026-12-28): 7 stays right after 11; 4 is the best floor once 11 is
done, also when it only adds third keys; 12 comes after 1; 3 goes last from the
second tower, because loots lower the `$limroul` limits far more and the limits have
a hard cap.

It matters for the first towers; from about 10 on, income is high enough not to
be picky.

The simulation put 10 (light kakera) near 8 on a busy server. The owner's
experience says otherwise: an early account rarely rolls a light, and most of its
extra pieces are blue. It gets better with more rolls and bonuses.

## Loots

`$klvalue` 500 on most servers. Need sapphire, ruby and emerald 1; quantity needs
all three at 2, quality at 3. Not refundable.

- **Quantity / quality:** level N costs 2,000 + 200 × (N − 1); 1,190,000 each to
  100. Quantity: +1% chance to double a loot. Quality: +1% more rewards. They
  multiply, so level them together.
- **Kakera back:** about 20% of the spend at 100 / 100 (`$kl 12000`, our logs).
- **Without limit, but rarer each time:** permanent rolls, wish slots, limits.
  Also `$us` rolls, star branches, `$bku` resets, mudapins.
- **Stops:** `$rt` cooldown at 5 h, wishprotect at level 4,022 (1/499).
- **Permanent rolls** ≈ 0.236 × loots^0.509 at 100 / 100 (players' fit, on the
  wiki). The main has 1,101 from 13,828,000 loots; the formula says 1,017, so it
  is 8% low there. By the formula, net of the 20%:

| Rolls from loots | Loots opened | Next roll costs about |
| --- | --- | --- |
| 6 | 600 | 75,000 |
| 20 | 6,100 | 240,000 |
| 50 | 37,000 | 580,000 |
| 98 | 139,000 | 1,100,000 |
| 500 | 3,400,000 | 5,400,000 |
| 1,097 | 16,000,000 | 11,500,000 |

## The reset

At 3 towers, in this order: `$destroy` (+3,330,000), `$quantity 100`,
`$quality 100`, `$kl 2000`, `$b 8 7 11 4`. Quantity and quality leave 950,000, so
50,000 spare kakera are needed for a clean `$kl 2000`; it pays back about 200,000,
which covers the four floors (50,000).

## Round numbers (owner)

A split only has to be roughly right; the command should be simple.

- Loots come in 100, 150, 200, 300, 400, 500, 600, 800, 1,000, 1,200, 1,500,
  2,000 … 12,000.
- Nothing below 1% of the loots opened so far, so an account past 1.2 million
  only gets 12,000.
- With a lot saved: whole towers first (`$buildall 2`), then `$kl 12000` several
  times, not floor by floor.

## Not known yet

- Mudae's reply to `$destroy`.
- The server's loot price: `$lk` doesn't print it, so it is a setting on the page
  (500 by default). Badge and floor prices are read off `$k` and `$kt`.

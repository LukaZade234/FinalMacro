# Mudae statistics

Measured rates for Mudae's random parts, kept for features that need them. How
the mechanics work is in [`MUDAE_LOGIC.md`](MUDAE_LOGIC.md).

**Source:** <https://colblitz.com/mudae/stats>, read 2026-12-27. Its two data
files (`/mudae/solver/stats-public.json`, updated daily, and
`stats-external.json`, from 2026-09-28) cover different servers and are added
together here. These are one person's observations, not Mudae's own numbers. "Ours"
is what this app's logs show. Prefer an account's own logs once they hold enough,
and use these as the starting point.

## Spheres

| Colour | Base SP | `$oh` cell | Perk 9 button | Light piece | Megasphere piece |
| --- | --- | --- | --- | --- | --- |
| Blue | 10 | 54.41% | 59.56% | 59.87% | 10.07% |
| Teal | 20 | 23.50% | 23.95% | 24.16% | 20.09% |
| Green | 35 | 7.87% | 7.98% | 7.93% | 51.46% |
| Purple | 5 | 3.90% | never | 4.01% | 4.05% |
| Light | 76.0 | 2.94% | 2.94% | never | never |
| Yellow | 55 | 2.61% | 2.68% | 2.67% | 9.50% |
| Hidden (`$oc` in `$oh`) | – | 2.01% | – | – | 1.01% |
| Dark | 104.7 / 117 | 1.45% | 1.51% | never | never |
| Orange | 90 | 0.97% | 1.02% | 0.99% | 3.45% |
| Red | 150 | 0.28% | 0.31% | 0.31% | 0.28% |
| Rainbow | 500 | 0.05% | 0.05% | 0.06% | 0.10% |
| **Sample** | | 142,216 games | 515,460 buttons | 59,096 lights | 12,033 megaspheres |

- **Real payout** per sphere: `base × (1 + double chance) + flat bonus`.
  Megasphere pieces get neither bonus.
- **Dark depends on where it is clicked.** In a minigame it becomes one of nine
  colours equally often, purple included (mean 104.7, 47,536 seen). On a perk-9
  button it is never purple, so one of eight (8,429 seen; exact mean 117).
- **Light** splits into 4 or 5 pieces, equally often.
- **Megasphere:** about 23.4 pieces worth 759 SP. 20.5% also hold at least one
  hidden sphere, a stored minigame (`$ot` 30%, `$oh` 29%, `$oc` 21%, `$oq` 20%).
- **Perk 9** pays about 20.6 base SP a button, and 14.3% of clicks store an
  `$oq` (87,341 clicks).

## Minigames

- **`$oh`:** half of all boards hide one `$oc` (71,274 of 142,215 known).
- **`$oc`:** red is equally likely on each of the 24 cells other than the centre
  (46,190 games, p = 0.21).
- **`$oq`:** the special cell is rainbow 9.9% of the time and red otherwise
  (40,964 boards). Ours: 22 of 160.

**`$ot` colours.** Orange is always there. The other rare ships depend on the
number of colours, and **a 6-colour board never has red or rainbow**:

| Colours | Share of boards | Rare ships besides orange | Ours (134 boards) |
| --- | --- | --- | --- |
| 6 | 72.1% | light 67%, dark 33% | 61 light, 34 dark |
| 7 | 25.0% | dark+light 41%, light+red 30%, dark+red 13%, light+rainbow 10%, dark+rainbow 6% | 15, 6, 9, 1, 3 |
| 8 | 2.8% | dark+light+red 55%, dark+light+rainbow 25%, light+red+rainbow 12%, dark+red+rainbow 8% | 5, 0, 0, 0 |
| 9 | 0.04% | all four | none |

Red with rainbow and no light or dark was never seen (1,389 seven-colour boards).

**`$ot` placement:** teal, green, yellow, then the pairs, each at a random free
spot (134 of our boards; every other order tried fits worse or no better).

### What the best known solvers earn

Base SP per game, from
[their solver comparison](https://github.com/colblitz/mudae-sphere-games-evaluation).
Ours is only roughly comparable: other boards, slightly different rules.

| Game | Best known | Ours |
| --- | --- | --- |
| `$oh`, 1 / 5 / 7 / 10 cells uncovered at the start (a found `$oc` counts 344.7) | 178 / 200 / 212 / 236 | 186 / 212 / 225 / 252 (158 real boards) |
| `$oc` | 344.7 | 335.8 (100 real boards) |
| `$oq` | 356.3 | 344.8 |
| `$ot`, 6 / 7 / 8 / 9 colours | 750 / 1030 / 1478 / 2212 | about 725 / 1005 / 1380 / – on generated boards; 814 over 134 real ones |

## Kakera buttons

Colour of a button on a character with fewer than 3 keys, for a player without
Sapphire IV (105,840 buttons; the blue/yellow split is estimated):

| Blue | Teal | Green | Purple | Light | Yellow | Chaos | Dark | Orange | Red | Rainbow |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 55.18% | 23.57% | 7.86% | 3.97% | 2.98% | 1.75% | 1.47% | 1.47% | 1.40% | 0.30% | 0.05% |

Upgrades change that, in this order:

1. **Sapphire IV:** blue becomes yellow.
2. **Silver key:** teal and green become orange.
3. **Perk 3** adds a button with chance 7 / 14 / 21 / 28 / 35 / 45 / 55% (levels
   1-7). **Shop 3** (10% a level) keeps that extra button from being blue, or
   yellow with Sapphire IV.
4. **Perk 7:** 1% of purple, blue, teal, green, yellow and orange become chaos.
5. **Perk 8** (the once-a-day roll): exactly 4 buttons, never purple, and no
   perk-3 extra.

## Chaos kakera

From 152,179 clicks by 795 players (March to September 2026).

**Kakera** = (tower bonus + random base) × the usual bonuses. The tower bonus is 0
for towers 1-2, +165 for each of towers 3-10, then +3 each. It matches our
`$bonus` sheets exactly: 1,515 on the main is tower 75, 990 on the alts is
tower 8. The base averages 919.8:

| 800 | 900 | 1000 | 1100 | 1200 | 1300 | 1400-1900 |
| --- | --- | --- | --- | --- | --- | --- |
| 43.3% | 32.2% | 8.7% | 7.3% | 2.9% | 2.6% | 2.9% together |

**Extras** are independent chances, each `base × m`, where
`m = 1 + (tower − 10) / 100`, at least 1 and at most 1.9:

| Extra | Up to tower 10 | Tower 75 | Tower 100 | Size when it happens |
| --- | --- | --- | --- | --- |
| Rolls this hour | 33.0% | 54.4% | 62.7% | 5 (75%), 10 (19%), 15 (7%); mean 6.6 |
| Kakeraloots | 12.3% | 20.3% | 23.4% | 1 (90%), 10 (10%) |
| Own character with free buttons | 6.3% | 10.4% | 12.0% | 1-4 buttons, mean 1.9 |
| 50% of the power back | 5.9% | 9.8% | 11.2% | |
| `$oh` stored | 3.9% | 6.5% | 7.4% | 1 |
| Omega keys | 2.9% | 4.7% | 5.4% | 3 (41%), 5 (40%), 10 (19%) |
| `$oc` stored | 2.8% | 4.7% | 5.4% | 1 |
| `$oq` stored | 2.0% | 3.3% | 3.8% | 1 |
| `$ot` stored | 0.3% | 0.5% | 0.6% | 1 |
| Wish spawn | 0.3% | 0.5% | 0.5% | never together with the own character |

Sizes are before shop perk 7's doubling.

**Spheres:** 20, plus independent extras of +10 (14.4% × m), +30 (3.9% × m),
+80 (1.3% × m) and +130 (0.7% × m). Mean 24.5 at `m` = 1 and 27.5 at tower 75.

Ours agree: the main's chance of bonus rolls rose from 33% in August to 59% in
November and December as its tower grew (1,846 clicks).

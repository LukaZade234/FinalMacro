# TODO

Open work. Game rules: [`MUDAE_LOGIC.md`](MUDAE_LOGIC.md). Code map: [`ARCHITECTURE.md`](ARCHITECTURE.md). Unused parsed fields: [`PARSED_FIELDS.md`](PARSED_FIELDS.md).

Follow **Unlock path** unless you specifically want a quick win or a single high-impact slice. Skip list is at the bottom of **Colblitz tools**. Completed work is kept as short history — full forensic detail for anything struck through lives in git history, the referenced modules, and `MUDAE_LOGIC.md`, not here.

---

## Next up

~~**Discord cancelled a friend's token**~~: done 2026-12-28, the friend says it works now. The token had come from the Discord desktop app, the likely cause ([discord.py-self #954](https://github.com/dolfies/discord.py-self/issues/954)); Accounts now says to use a browser. If a token is refused again, get the Run page's message and the latest `data/session_logs` file.

The **one-click lists are finished** (2026-11-04): `$dl`, `$adl`, `$sdl` and `$wl` are fetched, saved as presets, edited, copied as commands and sent back from **Advisor › Lists** — see the section of that name below, and only first-live-send checks remain.

**Settings preflight check: built 2026-12-26** ([`PARSED_FIELDS.md`](PARSED_FIELDS.md) §A, `macro/preflight.py`). Mudae › checks, a warning box on Run, and a feed line at connect. Not checked yet: `displaykeys`, `perstogglebutton`, the snipe delays and `hideinfodisable`.

**Mudae updates of December 2026** — done 2026-12-26: minigames take up to 25 tries at once, `$us` up to 100 (`us_request_cap`), `$shop` perk 8's starwish share, the `:wlslot:` / 🌠 roll marker, and a preflight check for `$spheredm`. A 25-try minigame and a `$us` above 20 have not been seen live yet. Still open:

- **`$mk` kakera can be free** (1 in 12, green background, only you can click it). Low priority; do it with `$mk` support.

**Kakera value model** — formula found and checked 2026-12-26 (`MUDAE_LOGIC.md` › *What a kakera button pays*). `macro/kakera_value.py` computes it (2,097 of 2,104 logged payouts fit). Advisor › Kakera shows it (built 2026-12-26), and each main click now logs its keys, starwish and perk 8 (`situation`). `$kl` and chaos kakeraloots stay out of Statistics (decided 2026-12-27: the page shows income, and chaos loots are negligible).

**Smart kakera claimer** — built 2026-12-27, off by default (Presets › Kakera › Smart). `macro/smart_kakera.py` decides, `macro/kakera_history.py` counts what the rolls show; how it works is in `MUDAE_LOGIC.md` › *Smart kakera*. Still open:

- **First live session** (2026-12-27, 11:14): doubled chaos is blue (3 of 3), and paid clicks earned 3.45M against 3.77M predicted (25 clicks; one dark turned teal explains most of the gap). Compare a few days of logs before calling it better.
- **Dark's consolation discount** (5-20% off that click, 12 logged in November-December) is not credited to the tracked power. About 2% power each time, and `$tu` corrects it.
- **On heavy days it only ties** the best fixed list (red + rainbow, plus light, chaos and dark on perk 8): 27.1M against 27.2M a day on 2-12 November. Its lead comes from quieter days, where that list earns 35-40% less.
- **Chaos's extras** are only partly counted: the free kakera it goes on to give (8% of its payout, 1,854 logged). The bonus rolls were tested and make no difference (below); spheres and power discounts are left out.
- Alts keep their colour lists for their own rolls.
- ~~Presets › Kakera is crowded~~: rebuilt 2026-12-27 to `docs/mockups/kakera-page.html`, shared with the preset wizard.

The design's replay, kept for the reasoning (`scripts/smart_kakera_bakeoff.py` replays the shipped code):

**Perk 8 is one chance a day**: a character has it only on its first roll of the UTC day (361 of 362 perk-8 rolls logged in November and December), so a skipped one is lost. It works like perk 9: a table over the perk-8 buttons still to come and the clicks left says what a click is worth saving for. Once the 40 are used, those first rolls give double spheres at full price instead.

**Power** gets a price per 1%: the last 4 days' buttons, scaled to the next 72 hours of rolls, against the power that will come back in that time (bar, regeneration, `$dk`). Buttons right at the price are taken while the bar is ahead of a straight line down to empty when `$dk` returns, or while one is in stock.

Replay, as a share of an upper limit with hindsight (27 December bonuses, no premium or event, 20h `$dk`). Settings were chosen on November and December only; August to October are the check:

| Rolls | Nov-Dec: now | red + rainbow* | smart | Aug-Oct: now | red + rainbow* | smart |
| ----- | --- | --- | --- | --- | --- | --- |
| every logged roll | 58% | 85% | 87% | 50% | 57% | 77% |
| at most 132 an hour | 59% | 82% | 89% | 52% | 54% | 76% |
| 5 separate hours a day | 62% | 50% | 76% | 65% | 44% | 73% |
| 3 evening hours | 58% | 51% | 68% | 63% | 34% | 73% |

\* plus light, chaos and dark on perk-8 rolls. Assumed: average payouts, a flat 25k per chaos for the kakera it goes on to give, any character ever seen with perk 8 has it every day.

**Set aside power for perk 8** (tested after the table above): taking the expected perk-8 clicks of the next 72 hours (up to 40 a day at 7.5%) out of the power before pricing normal clicks gave 0-15% more and roughly halved the perk-8 clicks it couldn't pay for on most volumes. Smart then scores 87 / 89 / 78 / 78% (Nov-Dec) and 81 / 79 / 77 / 76% (Aug-Oct). Build it this way. A separate rule for a bar about to cap added nothing: the price already falls as the bar fills.

**Small accounts** (made-up rolls, 5-20 an hour, 100% or 40% a click, few or no keys, no perk 8): between 9% below and 8% above the best fixed list for that volume, and the best list changes with volume. No perk 8 or `$shop` must simply mean those parts are off. General colour rates stand in until the account has shown about 50 buttons of its own. Check on the alts' real rolls.

**Spheres** are not a priority for the owner (shop is maxed). Valuing the doubled ones at 100 kakera each cost up to 12% of the kakera for 2-7% more spheres, so they are left out; a sphere-focused mode could come later. Never take yellow for spheres.

**Decided 2026-12-27:** while on, it replaces the colour lists, apart from an optional "never click" list. Alts keep taking what the main skips.

**From Colblitz's statistics** ([`MUDAE_STATS.md`](MUDAE_STATS.md), read 2026-12-27):

- ~~**`$oh`: go for the hidden `$oc` more often**~~ — built 2026-12-28 (`MUDAE_LOGIC.md` › *`$oh`*): +19.8 SP a game on real boards with 10 cells uncovered. Check live that about 23% of games find the `$oc` (12% before).
- ~~**New accounts, smart kakera**~~ — `_STARTER_MIX` uses the measured colour rates since 2026-12-28.
- ~~**Chaos extras in smart kakera:** value the bonus rolls~~ — tested 2026-12-28, not built: no gain (-0.5% to +0.3%) in a replay where chaos clicks granted rolls at tower 75's odds. A roll is worth only 1.5-4.8k once its buttons' power is paid for, so 3.6 of them add 3-10% to a chaos, and that rarely changes which button wins. Counting a roll at 3 times that did not help, and at 8 times it lost up to 7%. `$forcedivorce` claims (about 8M each) are limited by claim resets, not rolls.
- **Small corrections, little or no effect on play:** perk-9 dark is worth 117, not 104.5; `$oq` rainbow is 9.9%, not 12.5%; chaos base mean 919.8, not 911.
- **`$ot`:** three fixes built 2026-12-28 (`MUDAE_LOGIC.md` › *Three fixes from Colblitz's solver*), +35 SP a game on real boards. What is left is their opening tables: about 25 SP a game on 6 and 7 colours, and about 100 on the rare 8-colour boards.

**Full daily autonomy** — ~~automatic `$kl`~~ shipped (preset › Expert › Kakera loots: once a day with the start-of-day steps before any rolling, or every hour after each roll session; never in `$us` mode). Minigames already auto-play at start and reset and skip exhausted games, and `$p`/`$daily` run on their own; anything else still manual should be listed before it is built. The **auto sphere/kakera investor** is blocked on one hand-typed invest exchange (command syntax and reply). Phase D and achievements only matter if multi-account or a leaderboard is actually wanted.

---

## By ease

Cheapest first. “Easy” means a sitting or two and little new machinery.

1. ~~**Empty states**~~ — `gui/emptyStates.js`: disconnected vs nothing recorded vs filters.
2. ~~**Compile leftover parser regexes**~~ — module-level `_…_RE` across `mudae/parsers/`.
3. ~~**Humanized delays**~~ — opt-in roll jitter on the Presets Rolls tab.
4. ~~**Reaction power max on the account page**~~ — wired from the run channel's `$bonus` (`macro/sheet_caps.py`).
5. ~~**Timezones**~~ — UTC for Mudae dailies / stats “today”; live feed stays local.
6. ~~**`$p` / `$daily`**~~ — account-global, designated channel, priority over rolls.
7. ~~**Chaos parser**~~ — `mudae/parsers/chaos.py`: extra rolls spent, free kakera/wish acted on, power discount applied, omega keys logged.
8. ~~**`$dl` / `$adl` / `$sdl` / `$wl` one-click**~~ — fetch, presets, edit, Copy command and Send all shipped in **Advisor › Lists**. Remaining live checks are listed under that section.
8b. ~~**`$kl` kakera loots**~~ — Run-page button, `$ku` balance then `$kl <batch>` until unaffordable (`macro/kakera_loot.py`).
9. ~~**Perk 8 power save / `$us` control**~~ — perk-8 reserve in `macro/perk8_power.py`; `$us` drain/schedule on the preset. Run page is only the Roll `$us` button.
10. ~~**Sphere tracking audit**~~ — perk-9 colour on `sphere_click`, `$oc` from `$oh` not double-counted, no overlap between SP sources; Statistics “today” matches hand tally.
11. ~~**`$oc` leftover-click lookahead**~~ — remaining-need-aware EV + widened hunt threshold. +1.25 SP/board on 100 real boards, not significant; blocked on sample size, not ideas.
12. ~~**`$oh` histogram → DP**~~ (confirms the shipped heuristic) and ~~**app-only wishlist**~~ (shipped) — both done. **Auto investor** — new module, known shape, still open.
13. ~~**EventLog + JSONL**~~ then ~~**daily cube + paged stats**~~ — shared filter state across tabs and a Qt list model can wait.
14. ~~**Perk 9 threshold**~~ / ~~**`$bw` advisory**~~ — both wired (`macro/perk9_threshold.py`, `macro/bw_calc.py`).
15. ~~**`$ot` full pipeline**~~ — solver, harness, Extra Chance, and auto-play all shipped (`PLAYABLE_MINIGAMES`); the manual **Play $ot** button stays. / **use parsed `$settings`/`$bonus` in decisions** / **full daily autonomy** / **Phase D** — real projects, still open.
16. Last: split `bridge.py`, achievements, GUI polish.

---

## By importance

Highest first. What makes an overnight run correct and complete.

1. **Use parsed `$settings` / `$bonus` in decisions** — parse-and-store is done; perk 9 DP and the `$bw` sweep read those fields, but any *behavioural* rule from them still waits. Field-by-field survey of what is wired vs. sitting unused: [`PARSED_FIELDS.md`](PARSED_FIELDS.md). ~~Claim-via-emoji~~ shipped, but deliberately reads the roll's own components instead — the server and account can disagree, and only the roll shows the live combination.
2. **Full daily autonomy** — the product: one connect covers rolls, reacts, minigames, `$p`/`$daily`, and skips what is already exhausted.
3. ~~**Sphere tracking + EventLog / shared stats**~~ — daily cube + paged stats tables; totals/charts no longer walk every event in QML.
4. **Alts (multi-account)** — in progress; next is alts that roll (Shared / Independent) (see **Accounts and servers**).
5. ~~**Unused or mis-spent daily budget**~~ — `$ot` Extra Chance (+168.9 SP, t=3.72, 100.2% of ceiling, 7/27 boards cleared outright) and the perk-9 adaptive threshold both shipped.
6. ~~**Reconnect / overlap holes**~~ — `mudae/macro_activity.py`'s owner **depth count** replaced the save/restore idiom, closing a stale-true bug, a reconnect window, and a real minigame/hourly-refill collision.
7. ~~**Timezones**~~ — UTC `date_key` + UTC stats buckets; live feed local.
8. ~~**Overnight completeness**~~ — chaos parser + follow-up wired end to end.
9. ~~**More SP from games we already play**~~ — `$oh` DP confirms the shipped heuristic, `$oc` lookahead measured (+1.25 SP/board, n.s.), `$oq` MIXED matches Colblitz. Nothing obvious left in this line.
10. ~~**App-only wishlist**~~ and ~~**`$bw` advisory**~~ both shipped, including the base pool — no longer a guessed input, it now comes from `$limroul`.
11. ~~**`$dl` switch**~~ (done — Advisor › Lists), shell Run parity.
12. Last: achievements, split `bridge.py`, leftover regexes, GUI polish.

---

## Unlock path

Do this order. Early waves make later ones cheaper; items in the same wave can run in parallel.

**Waves 1–4 are complete.** Rolls, claims, minigames (`$oh`/`$oc`/`$oq`/`$ot`), dailies, perk 8/9 budgets, `$us`, the `$settings`/`$bonus`/`$shop`/`$limroul`/`$ov` parsers, EventLog + daily-cube stats, and the perk-9/`$bw` calculators are all shipped — see **By ease**, **By importance**, and **Found in audit** above for what each one fixed, and `MUDAE_LOGIC.md` for the mechanics themselves.

**Wave 5 — after one account is boringly reliable**

- ~~App-only wishlist → `$bw` advisory~~ — both shipped. Never auto-send `$bw`; the page prints the command.
- **Auto investor** — spend stock without a manual click. Two separate sides (owner, 2026-12-28); **kakera first**:
  - **Kakera:** ~~adviser~~ built 2026-12-28 (Advisor › Invest, `macro/invest.py`; costs, order and rules in [`KAKERA_INVESTING.md`](KAKERA_INVESTING.md)). It lists commands to copy. **Open:** buying automatically, once we decide when it should. That needs Mudae's reply to `$destroy` and to a confirmed `$b`.
  - **Spheres**, later, in two parts: `$op` upgrades and `$shop`. Each has 10 options, so picking the most efficient upgrade route is the hard part.
- **Phase D**.
- **Daily report / session row / achievements** — daily report shipped (`Statistics › Report`); session row and achievements still open.
- Split `bridge.py`, GUI polish. (Leftover regexes done.)

~~Optional / when asked: `$ov` parser~~ — shipped; also feeds the `$bw` sweep's `$persrare` N. Skip unless someone wants them: disablelist optimizer, spcalc, YOGRTBot, klcalc.

---

## Parsers and server rules

- ~~**`$settings` / `$bonus` parse audit**~~ — parsers trusted for storage (`tests/mudae_sheet_fixtures.py`, `mudae/parsers/bonus_catalog.py`); capture skips the 16 direct toggles, `$bonus` dump is read-only. **Open follow-up:** driving `CharacterClaimRules` / kakera / sphere reacts from these fields — claim-via-emoji deliberately reads the roll instead.
- ~~**`$shop` parser**~~ — ouroperk sheet (OP1–OP10, perk-9 extra clicks + SP%, megasphere rewards); `perk9_click_max` drives the daily click cap. p9calc/spcalc-style planners still wait. Do not send `$shoprefund`.
- ~~**Chaos parser**~~ — `mudae/parsers/chaos.py` + `macro/chaos_followup.py`. Extra hourly rolls are spent, not left for `$tu`/refill; free kakera and wish spawns are clicked/claimed; `$kl` and stored minigames are logged only.
- ~~**`$limroul` parser**~~ — feeds the `$bw` sweep's base pool directly and flat (the wishlist is part of the pool, not subtracted out); the page asks which roulette you roll only when the four disagree, rather than averaging.
- ~~**`$ov` parser**~~ — feeds the `$bw` sweep's `$persrare` N (a multiplier, not a reroll count); fetched only by the scope bar, never sent on its own.
- ~~**Sphere tracking audit**~~ — see Wave 1; perk-9 colour, `$oh`→`$oc` accounting, and perk-10/perk-9/kakera overlap all verified against hand tally.
- ~~**`$p` / `$daily`**~~ — account-global; one designated channel per account; sequential if several accounts have a channel set.

Do not change per-server claim / kakera / roll rules until a slice *uses* the parsed settings / bonus fields.

---

## Daily loop and scheduling

- **Full daily autonomy** — one connect covers rolls, reacts, minigames, `$p`/`$daily`, and skips minigames already exhausted until refill. ~~Automatic `$kl`~~ done (`daily` / `hourly`, preset › Expert).
- ~~**Save power for perk 8 refresh**~~ — `macro/perk8_power.py`, horizon `min(N hours, time until UTC midnight)`, default 4h. Purple stays free.
- **Auto investor** — kakera first, spheres later; see Wave 5 above.
- ~~**`$ot` solver + auto-play**~~ — in `PLAYABLE_MINIGAMES`, same as `$oh`/`$oc`/`$oq`; the **Play $ot** button stays for an on-demand single play.
- ~~**`$us` control**~~ — drain / optional local schedule on the preset; session roll cap and window end are hard stops.
- ~~**Humanized delays**~~ — opt-in roll jitter.

---

## Accounts and servers

- **Alts supplementing the main (multi-account)** — in progress (2026-11-04). Plan: `~/.claude/plans/i-captured-me-sending-indexed-lampson.md`; design in `ARCHITECTURE.md` › Multi-account runtime. **Preventing clashes between accounts comes before any feature.** That means one account per trigger, a fixed turn order (main, then alts), one command lane, and `$us` for the main only.
  1. ~~Foundation~~ — done: turn coordinator, command lane with reply hold, preset scopes, alt rules and tiers, the alts store, alt connections (`AccountPool`), the Alts page (Setup; Ledger placeholder), and Console Run's alts block plus the `$rt` cell.
  2. ~~**Transfers**~~ — captured 2026-11-05 (`data/alts_log.json`); parser `mudae/parsers/transfers.py`, gated exchange `macro/transfers.py`, `AccountPool.give_to_main`. The `$give` prompt no longer reads as a claim. An open-prompt lock per account keeps two y/n questions from being open at once. Manual **Pass to main** on Alts › Ledger (fetch, keep amounts, pick characters, give). Transfers confirmed live 2026-11-05. An empty harem's `$mmk=` gets no reply, which is handled. **Open:** the character list is `$mmk=` page 1 only.
  3. **Support tier,** in this order:
     - ~~sheets gate~~: an alt takes no trigger until its own `$bonus` is read (Alts › Setup › Sheets, with `$shop` and an `$ov` comparison with the main). Sheets are now credited to whoever typed the command.
     - ~~kakera on the main's rolls once the main is out of power~~: built 2026-11-05 (`macro/alt_kakera.py`), seen live 2026-11-06. Full price for the alt, never perk 8, purple or spheres. Also takes what the main **holds back** for the perk-8 power save or budget, and only the buttons the main didn't take. Alts `$tu` at session start, not on connect. The alt's own `$dk` when it runs short followed on 2026-11-06 (the "$dk when power runs out" switch); not yet seen live.
     - ~~perk-8 reserve below the floor~~ (2026-11-05): a bar already short of tomorrow's burst used to be spent freely (210% → 121%). Now the reserve counts burst clicks; a full bar keeps the old rule.
     - ~~spare claims on the main's rolls, then `$give`~~: built 2026-11-05 (`macro/alt_claims.py`), confirmed live 2026-11-05. Mid-batch when the main is on cooldown; at batch end the alts take the 2nd, 3rd … best after the main's pick; given to the main at batch end. Pending gives are saved in the ledger across a restart.
     - ~~pass kakera and spheres automatically (session end / daily), and save the ledger totals~~: built 2026-11-05 (`macro/alt_passing.py`, `macro/alt_ledger.py`), confirmed live 2026-11-06. "Above reserve" passes at every batch end and after the alt's minigames.
     - ~~per-alt minigames at the reset~~: built 2026-11-06 (`macro/alt_daily.py`), confirmed live 2026-11-06. Once a day at the first session start, saved in the ledger, never re-checked that day. The once-a-day pass moved here (after the minigames).
  4. ~~**Force-divorce alt cycle,** in turn order, ending on the main, with a "held by alt" restart record.~~ Built 2026-11-06; two alt cycles seen live 2026-11-06 (13:05). An alt's own `$rt` for an extra cycle followed on 2026-11-06 (only when the main has no claim, and with 30 m or more before the alt's claim reset); not yet seen live. From 2026-11-06 the main divorces the target straight from the alt that claimed it (the prompt names the alt as owner); the alt `$give`s it back only when no slot is left. Not yet seen live.
  5. **Alts that roll** (Shared and Independent), after the main's batch and one alt at a time.
     - ~~first unclaimed~~: built 2026-12-26 (`macro/alt_rolls.py`): rolls until it claims, then `$give`s or keeps. Rolls seen live 2026-12-26, but the claims were misread (the alt's own `$wa` was paired with the marriage line) and never given; fixed the same day, along with an optional `$rt` for one more claim. Neither seen live yet.
     - follow a preset on its own rolls (logged as not built until then)
     - kakera and sphere buttons on its own rolls, plus "20 sphere clicks then stop"
  6. **Alts on a par with the main** (noted 2026-12-26, deliberately not fixed yet). The alt code is young; everything the main does to stay correct over a long run should eventually hold for each alt too:
     - ~~**Settings changes**~~: built 2026-12-27 (`AppBridge._sync_alts`, `AccountPool.sync`). A preset edit reaches connected alts at once; enabling, disabling, moving an alt or giving it a new token works mid-run. Not seen live yet.
     - ~~**Reconnects**~~: built 2026-12-27 (`AccountPool._keep`, `ARCHITECTURE.md` › *Staying connected*). A dropped or never-connected alt is retried until it is back, with or without notification mode, and the main doesn't wait. Not seen live yet: the logs hold no alt drop, but until now a drop or a timed-out connect wrote no line either.
     - ~~**Retries**~~: built 2026-12-27 (`AltRolls._one_roll`): a roll with no embed after 5 s is looked up in the channel, then sent again; still nothing after 10 s and one `$tu` decides. A lost `$tu` is sent up to twice more. Maintenance ends the alts' rolls for that batch. Not seen live yet.
     - **Kakera clicks with no answer** (about 10 of 200): on 2026-12-26 both alts got nothing from the same buttons (Dark Magician Girl, Lain Iwakura), 8 s each. The cause is open; since 2026-12-27 the line says whether the button is still there and which other kakera lines that alt saw.
     - ~~**Rolling without the main**~~: built 2026-12-27. 24 of 169 logged hourly sessions started with no rolls for the main; the alts now have their session then too. Not seen live yet.
     - **Kakera on their own rolls:** an alt's own rolls don't get the kakera and sphere rules the main's do.
     - ~~**Never in the main's way**~~: built 2026-12-27 (`AccountPool._went_silent`, mockup `docs/mockups/alt-backoff.html`). An alt Mudae doesn't answer costs the main about 12 s once, then single tries in the background for 5 minutes, then nothing until the next refresh. The Console alts block says so. Not seen live yet.
     - ~~**Refused token**~~: built 2026-12-27, main and alts: nothing is retried and the Run page says to paste a new token. Not seen live yet.
  7. **Extras:**
     - wishlist overflow
     - complementary `$dl`
     - snipe guard
     - gateway backup
     - the alts block on the other four Run designs
- **Second server at once** — still one run target. The `(account, channel) → preset` rule in `ARCHITECTURE.md` stands.
- ~~**`$dl` / `$adl` / `$wl` one-click switch**~~ — done, plus `$sdl`; see **Advisor › Lists** below. Still not the same as Colblitz's disablelist *optimizer* (needs a bundle database we do not have).

---

## Advisor › Lists (2026-11-04)

- ~~**Read**~~ — parsers for `$dld` (totals, per-pool counts, **toggles** apart from disables, names only), `$adl`, `$sdl` / `$sdls` (names only, 💞 and series dropped) and plain `$wl` rows (starwish / locked / kakera wish / owned). All four used to parse as **roll cards**. Paged capture up to 100 pages (`macro/listing_capture.py`); `$sdls` and `$wlsz+z!z-` by DM when allowed. `z-` was added because `z+z!` alone hides every wish with no spheres.
- ~~**Presets**~~ — save from a fetch or **Add new**; edit by pasting names or commands (`$swl reze$lucy`, `$wishk …`, `$wishli 4$…`, `$togglewestern`), drag-and-drop, rename, wish-type flags, toggle checkboxes, optional typed counts. Saved presets drop ✅ and show only their own counts.
- ~~**Copy command**~~ — clear, then adds, then toggles (`macro/list_commands.py`); wishlists rebuilt per wish type with position inserts, fewest commands, split at 2,000 / 4,000 characters; replayed against a model of Mudae in tests.
- ~~**Send to Mudae**~~ — clear + `confirm` + tick (`$eall` / `$aeall` / `$serverenableall` / `$wrall`), adds with ticks, the starwish-trade question (accepted only while the wishlist keeps room for the preset), toggles from a fresh `$dld` by their reply (toggles are never ticked), `$sdl` checked first (an empty list makes `$serverenableall` silent), 1 s between messages, then a re-read and compare. Gamemode-2 servers warn before a `$dl` / `$adl` send.
- **Live checks still open** — none blocks use; each is reported by the post-send compare if it goes wrong:
  - `$sw` appends to the end and `i <n>` inserts at *n* (the wishlist plan relies on both).
  - `$sdc` is ticked like the other adds, and `$serverenableall` on a non-empty list asks "Type confirm…".
  - `$dld` pages 2+ parse (only page 1 seen) and whether `42/62` counts toggles.
  - A kakera-wish row has never been captured (parser matches `:kakera:` from a hand-made row); how no-sphere rows print in the `$wlsz+z!z-` DM.
  - The `$wrall` confirm tick: the activity log's "ticked N s after confirm" will say whether the 2 s re-check is doing the work.
- **Possible next:** series in `$sdl` presets (`$sd`), kept as a separate **Series** section beside **Characters** — `$sdl` only lists characters, so series would exist in presets only.

---

## New sections (Mudae / Spheres / Advisor)

A dozen planned features shared one problem: they all read off — or advise on —
one `(account, server)` pair, and had nowhere to live. Agreed shape: **three hubs**
(Mudae / Spheres / Advisor), each a pill bar over a `Loader`, each carrying a
`ScopeBar` that starts on the Run target and can then move without disturbing a
live run.

- ~~**Account-scope the sheets**~~, ~~**fetch buttons with temporary connections**~~ (`gui/scope_fetch.py`), ~~**one `MudaeSheetPanel`**~~ — all shipped.
- ~~**Mudae hub**~~ — `$settings` (parsed sheet only; the drift/copy editor is unmounted, see `ARCHITECTURE.md`) / `$ov` / `$bonus`.
- ~~**Statistics › Report**~~ — `DailyReportView.qml`: KPI row vs a trailing 7-day baseline, 14-day trend, per-kind breakdowns, and a **daily budgets** panel (today-only and scoped-only by design, since perk-8/9 budgets are live daily state per (account, server)).
- ~~**Spheres hub**~~ — Stock & shop / Upgrades / Characters.
  - Stock and shop balance are **one pool**, confirmed by the account owner — the bridge publishes one resolved `stock.spheres` + `stock.spheres_source`; Upgrades prices affordability off the same figure so the two pages cannot disagree.
  - Upgrade cost is `(level + 1) × level_cost_step`, not a flat per-upgrade amount.
  - `macro/sphere_upgrades.py` prices perk 9 only. **Open:** wire OP1's perk-1 spawn-bonus value through the `$bw` sweep now that the `$wl` capture supplies each character's roster and bonus.
  - Invest stays blocked — no kakera balance, and the invest command's syntax/reply are undocumented.
- ~~**Advisor hub**~~ — `$bw` / Key EV / Wishlist / Lists / Formatter.
  - `$bw` is deliberately **not** converted to kakera — the log has no marginal kakera-per-roll figure, only a meaningless average (499 ka/roll on the live account). The page shows rolls lost and stops.
  - Only chaos keys are priced (power saved → extra clicks). Claim-key *count* per wish spawn is modelled via perk 4; their *value* still abstains, since perk 4 says how many keys arrive, never what one unlocks.
  - ~~`$bw` optimum~~ — unblocked by the `$wl` capture. Two findings folded into `MUDAE_LOGIC.md`: the `+N%` on a `$wl` row is the perk-1 spawn bonus (it wraps around the wishlist), and `starwish_spawn_bonus_pct` is the extra on top of wish, not the total.

---

## Statistics and GUI

- **Four stats views still copy filter chrome** — share filter state across Kakera/Spheres/Keys/Soulmates so “account: X” carries over between tabs.
- ~~Stats payload rebuilt from scratch~~, ~~`uniqueSources()` O(n²)~~, ~~`filteredEntries()` walked the full log in QML~~ — all fixed by the daily cube + `App.statsQuery` paging. A `QAbstractListModel` can still replace JSON paging later.
- ~~One EventLog + JSONL~~ — `data/events.jsonl`; old `data/*_log.json` arrays imported once, left on disk.
- ~~Timezones~~, ~~reaction power max hardcoded `155`~~, ~~empty states~~ — done.
- **Session row on Statistics** — one line per connect/disconnect with kakera + spheres + keys + claims (`gui/run_summary.py` already does a session haul on Run).
- ~~**Daily report**~~ — `Statistics › Report`, a mosaic tuned to what each metric can honestly claim: kakera colour is measured over clicks only (payouts carry no type); the perk-8 tape is a labelled approximation (nothing records which click consumed a perk-8 slot); minigame rates are per-*use*, only over days that recorded use counts; perk 8/9 refuse to generalise across accounts/servers and require the scope bar.
- **GUI polish** — leftover layout/copy/empty-page work.

---

## Kakera decisions

- ~~**Learned kakera cutoff**~~ — built 2026-12-27 as the smart kakera claimer (see **Next up**).
- **Power reserve assumes a chaos key.** `_filter_perk8_power_reserve` (`macro/rule_eval.py`) prices every click as if the character had one, so a roll without a key looks half as expensive as it is. It rarely matters on an account whose characters nearly all have chaos keys; it does for smaller setups. Use the roll's own `_has_chaos_key(fields)`.

## Later (not blocking)

- **Split `gui/bridge.py`** — ~2.7k lines, 90+ slots. Logical groups already exist (run, config, stats, mudae settings, updates). Leave `macro/roll_cycle.py` alone; it is long because the domain is.
- ~~Compile leftover parser regexes~~ — done.
- ~~**`$oq` opening move**~~ — Colblitz overlay `(1,1)`, short-circuits on a blank board. Hunt is MIXED; leave the Bellman DP.
- **Achievements** — soulmate / chaos-key / rainbow milestones. The logs are one `EventLog` now, so this is open to start.

---

## Found in audit

Pass over the running app after the rankings above.

### Bugs (all fixed)

- ~~ParseLab wrote the live token on every keystroke~~ — Debug no longer edits the token.
- ~~Hourly Start was allowed during a minigame~~ — the busy check is now re-verified on the loop thread, not just the Qt thread.
- ~~`force_reconnect` cleared `macro_active` and never restored it~~ — the gateway no longer owns the flag.
- ~~Hardcoded `lukazade234` display fallback~~ — soulmate rows get `account_name` from Mudae's `owner`.
- ~~`$us` alternated `$tu` → one roll → `$tu` mid-bonus~~ — the bonus batch now rolls first in both paths (lost 7 rolls across 8 `$tu` polls on 2026-08-30).
- ~~Mudae's 2,200 keys/h limit was invisible~~ — now parsed, shown on the feed, with an optional pause (`us_stop_on_key_limit`).
- ~~`CLAIM_INTERVAL` was parsed and then ignored~~ — `wait_for_claim` now matches it and syncs `claim_available` immediately.
- ~~Rolls without claim buttons were treated as unclaimable~~ — claim mode (button vs. react) is now read per-roll rather than from `$settings`, since the two can disagree.
- ~~A multiplied `$oh` banked only 1 of 4 `$oc` uses~~ — the reward line's own count is read now, not the line count.
- ~~Mudae maintenance replies were parsed as valid sheets~~ — recognised first (`MessageKind.MAINTENANCE`) and waited out on a 5/10/30-minute ladder.
- ~~Unknown reaction power treated as infinite~~ — **judged correct as-is**: a wrong guess self-corrects on the very next denial and costs at most one click, while guessing "no power" would wrongly skip real, affordable clicks every session.
- ~~`$oh` dark "turns into" / light "breaks down into" lines were dropped~~ — both parsed and logged now.
- ~~Roll-button dark clicks were logged as their payout colour~~ — `sphere_type` now reads the transform, not the result. **Not backfilled:** rows written before this fix still over-count red/rainbow, and the 500-sample threshold for frequency estimation has never actually been reached.
- ~~Perk-9 budget expired unspent because the static colour filter ran before the budget gate~~ — budget mode now ignores `types_allowed` entirely (greyed out in Presets to say so). One day threw away 22 live spawns with 5 clicks unspent.
- ~~…and `spawns_left` never decayed~~ — replaced the "pool minus rolled" ceiling with a per-account urn-forecast hazard rate (`$us` rolls excluded from learning); 82 → 13 clicks expired unspent across 7 replayed days.
- ~~Daily reset left `rolled_today` stale, and `$ohu8` suppressed the `$ohu9` re-query~~ — rollover now zeroes the counter; `rolled_synced_at` tracks the roll line separately from `$ohu8`'s reply timestamp. Caught live 2026-09-02 00:01 UTC.
- ~~`$bonus`/`$shop` were stored once per channel, so two accounts on one channel overwrote each other~~ — now keyed by account id; a legacy blob is read for the main account only and flagged `inferred`.
- ~~A hand-played minigame board printed itself into the feed as a claim~~ — grids are recognised first (`MessageKind.MINIGAME_BOARD`), ahead of the claim heuristic.
- ~~…and so did other Mudae prose (upgrade panels, `$kakeracopy` syntax)~~ — the real fix: a message is mirrored only when it names the connected account; edits are never mirrored; roll cards are logged by the roller directly instead.
- ~~`is_connected` stayed True forever~~ — no `on_disconnect` handler existed; now consults `on_resumed`/`client.is_closed()`, and `$ot` reconnects after a silent gateway stall.
- ~~Button clicks swallowed every error~~ — clicks now retry, refetch, reconnect, and log the reason (429/rate-limit/timeout/500 now treated as transient).
- ~~Minigames auto-played on every hourly cycle/wake instead of only at start and reset~~ — gated on a per-day flag; on-demand Run-page buttons unaffected.

### Robustness (not wrong today, fail overnight)

- **`$oc` / `$oq` have no click retry** — `$oh` resends on ack timeout; the other two abort the batch. Transport retry now covers all four; the game loops themselves still `break` on a refusal, deliberately, since every click there is paid.
- **Minigames do not wait out a maintenance window themselves** — the outage is seen, but only the roll loops act on it. Cosmetic ordering today; worth closing if maintenance ever lands mid-grid.
- **`$us` slow-path add does not use the reconnect wrapper** — a single 503 fails the add.
- **Perk-6 queue drain does not match parent character** — a stale entry can attach to the next roll.
- **`SphereReactor` is fire-and-forget** — no wait for the `(used/max)` line; `$ohu` count is persisted for the Run counter instead.
- **Resume holes** — `macro_runtime` snapshot omits perk-8 click counts; claim cooldown restore uses wall-clock minutes instead of the claim-reset instant; legacy flat `daily_resets` has no migration.
- **Quit is fire-and-forget** — `shutdown()` doesn't wait for the reader thread or an in-flight minigame.

### GUI (shells drifted)

Classic Run and Haul/Console/Boxed (`RunModel` + `*RunPage`) are two products:

- ~~`$us` stop-on-power / stop-after-N only on Classic~~ — drain/schedule policy moved to the preset.
- ~~Update banner only on Classic~~ — compact notice on every layout now; changelog/Update live on Settings.
- Session haul / last claim / perk 8·9 chips only on the new shells; Classic never reads `runSummaryJson`.
- `RunModel.dkNextMinutes` and `TargetModel.warning` are computed and not shown.
- Notification-standby banner only on Classic.
- No confirm on delete account/server/preset, live `$settings` Apply, or legacy import.
- Changing Run target while connected silently stops the macro.
- Mudae "Apply to server" channel pickers don't follow the Run target, and still hard-require the target channel to *be* the connected Run target — deliberately not fixed yet, since Apply also has no confirm/preview and a batch of live edits to an unwatched server is a worse failure than a stale sheet.
- Compact Run preset combo shows preset **ids**, not names.
- Dead: `PhaseStepper.qml`, `ServerChannelSelectors.qml`, `App.mudaeSettingsCatalogJson`, `App.macroActivityLog`.

### Ideas that fit this app

- **Shared `RunControls`** — one gating/loading implementation; Classic migrates onto `RunModel`.
- ~~Update banner in `Main.qml` / Settings~~ — done.
- **Confirm + command preview before live `$settings` Apply.**
- **Tray: notify on wish/claim** (menu is currently Show + Quit only).
- **Claim-interval hold** — on `CLAIM_INTERVAL`, set cooldown from `next_interval_minutes` instead of timing out.
- **Sphere daily-cap advisor** — parse `$ohu` button/megasphere lines; disable the sphere reactor when the roll-button cap is hit.
- **`$oc`/`$oq` retry + play-all continues after one failed batch.**
- **Stats CSV/JSON export** of the filtered rows.
- **Minigame resume checkpoint** — persist grid signature after each ack so a disconnect doesn't forfeit the `$ohu` use.
- **ParseLab sandbox token** — debug connection isolated from the Accounts store.
- **Custom claim-react emoji** — cosmetic polish, low priority.

Not bugs: `min_kakera` is labelled "instant trigger" in Presets and is *not* an end-of-batch floor — `claim_best` picking the highest remaining ka is the intended fallback.

---

## Colblitz tools vs this app

Compared [colblitz.com/mudae](https://colblitz.com/mudae/) and [`docs/archive/mudae-tools-dev-guide.md`](archive/mudae-tools-dev-guide.md) against our solvers. Their site is a browser helper + hosted Discord bot; we already auto-play `$oh`/`$oc`/`$oq`/`$ot`. Do not rebuild their website or YOGRTBot. Steal algorithms that raise our SP; skip tools that need datasets or a second UI we would never keep current.

Full section-by-section build notes: [`docs/archive/mudae-tools-dev-guide.md`](archive/mudae-tools-dev-guide.md). Index: [`docs/archive/README.md`](archive/README.md).

### Solvers — room to improve

- **`$oq`** — MIXED is live, leave it: hunt scores `α·P(purple) + β·Gini`, opening at Colblitz's `(1,1)`. Full replay over all 12,650 worlds: MIXED 95.6%/344.8 vs Colblitz's published 95.4%/342.7 (their Bellman DP: 98.1%/356.3 — not worth chasing for ~11 SP). World model validated exact against 64 real logged boards, pinned by tests. Fixed while validating: the auto-revealed 4th sphere is 12.5% rainbow, not always red (`avg_base_sp_rainbow_adjusted` reports the corrected figure); left the solver's flat internal valuation alone since correcting it was decision-neutral.
- ~~`$oh` DP~~ — done, and it **confirms** the shipped heuristic rather than beating it: a face-down click dominates a revealed blue/teal at every clicks-left level 1–10 (cross-checked by Monte Carlo and against 94 real boards — 0 boards change). Reveal table validated against 96 logged boards. Fixed one real bug: the old heuristic forfeited a click it should have taken.  Superseded 2026-12-28 for revealed spheres: the `$oc` is priced in now, see *From Colblitz's statistics*.
- **`$oc`** — done (medium); priors measured from 100 real fully-revealed boards (region table in `MUDAE_LOGIC.md`); the "generator is inconsistent" caveat did not reproduce and is retired. Hunt is 1-ply info-gain + `(4,2)` opening; collect scores by true remaining need per region. +1.25 SP/board (t=1.41, not significant, ~200 boards needed) — do not chase further without a much larger log.
- ~~`$ot`~~ — solver + game loop done, promoted to auto-play. We don't enumerate placements: fleet size comes from the message text, and a memoised DP counts the ~5,520 legal configurations directly (0.28s cold, ~0.002s warm). **Extra Chance is the whole game** — a blue only ends the board past the 4th-or-later blue with ≥5 ship cells clicked; below that it's free and repeatable. Two-phase policy (hunt blues while the board can't end, then harvest-and-probe with `risk = ev − λ·P(blue)`, λ=60) measures **+168.9 SP (t=3.72), 100.2% of ceiling, 7/27 real boards cleared outright**. Measured dead end: one-ply lookahead scoring a probe by what it unlocks loses in every tested setting — a stock/flow double-count, not a bug; do not re-derive. The end of the game is played out exactly since 2026-12-28.

### Calculators — new features, not solver ports

- ~~Perk 9 click/skip DP~~ — `macro/perk9_threshold.py`, verified to ±0.04 SP against Colblitz's published EV column. +121%/+47%/+6%/+28% SP at 30/60/120/250 spawns vs a static filter tuned for 120.
- ~~`$bw` / key EV~~ — `macro/bw_calc.py` + Advisor pages. Tier tables confirmed against the live `$bonus`. Base pool now comes from `$limroul`, `$persrare` from `$ov` — no guessed inputs left. `$bw` is never auto-sent. Slash commands are modelled but not applied (the macro rolls with `$`).
- **Disablelist optimizer — skip for now.** The ILP is a day's work; the bundle↔character dump is the real product and goes stale. Revisit only with a refreshable dump ([MudaeDB](https://github.com/LilJamJam/MudaeDB) / [DL-Builds](https://github.com/PRCSakura/Mudae-DL-Builds)).
- **Sphere upgrade planner (spcalc) — skip.** Heaviest of their tools; `$mmsz=z!` isn't parsed. Multi-day transcription if ever wanted.

### Skip entirely

- **Smarter timing for the final-hour claim** (decided 2026-12-26) — that claim only stops the slot going to waste. Claiming mid-batch for a slightly better character risks not having the slot when a wish turns up, which is worth far more. It stays: best of the last 45 s, at the end of the batch.
- **YOGRTBot live solver** — a different product and ToS surface; we already parse and click the 5×5 directly.
- **klcalc** — unlisted from Colblitz's own index. Ignore.
- **Heatmaps / click-history / harvest explainer** — web-solver chrome; our log line is enough.
- **Their hosted stats tables** — games *their* bot saw, not ours.

Solver/calculator pickup order is the **Unlock path** waves 1 and 4 (and `$bw` in wave 5) — done. Public Python references if a port ever stalls: [Svessinn/Mudae](https://github.com/Svessinn/Mudae), [GAP22/oq-solver](https://github.com/GAP22/oq-solver), [mudae-sphere-solver](https://github.com/ShrimpandGGrits/mudae-sphere-solver).

---

## Quiet shell (2026-09-07)

- ~~**Quiet design**~~ — `gui/shells/Quiet*.qml` + the `flatPanels` skin token, reaching every page through `components/PanelCard.qml`. Mockup: `docs/mockups/quiet-tabs.html`.
- ~~**Registering a shell touched three places and needed four**~~ — `tests/test_appearance.py` now fails if `skins.js`, `palettes.js`, `ShellSwitcher.qml`, `ui_preview.py`, and the bridge drift apart.
- ~~**`$settings` / `$bonus` shown in two places**~~ — the duplicate panels are off Servers; Mudae is the one place the sheets are read.
- **Still open on Quiet:** the Mudae `$settings` editor (drift/preset/diff/dry-run/apply) is unmounted and wants a deliberate home — it changes a live server, unlike everything else on that page. The perk-9 sphere row on the Run page hasn't been seen with live data; previews all run disconnected.

## Force-divorce farm (2026-09-08)

- ~~**Shipped**~~ — Emerald IV pays a character's kakera value on every claim, so
  the harem's most valuable character is divorced with `$forcedivorce` (which,
  unlike `$divorce`, keeps its keys) and re-claimed each reset. `macro/force_divorce.py`
  holds the policy, the ordinary hourly loop does the rolling, and the button
  sits beside **Roll `$us`** on all five shells. Target comes from `$mmk=` once
  a day; `$us` is spent hunting only in the final hour; nothing else is claimed
  all day. Two invariants carry the risk: a claim slot must be in hand *before*
  the divorce, and the confirmation prompt's character **and owner** are checked
  before `y` is sent. See `MUDAE_LOGIC.md`.
- ~~**Two live misparses, both the wishlist-listing bug again**~~ — `$mmk=`
  parsed as a claimable roll (`can_claim: true`, 4.8M kakera, page arrows typed
  as claim buttons) and the `$forcedivorce` prompt parsed as a claim
  (`winner="Lucy", character="$sphererefund"`), which could also satisfy
  `wait_for_claim`. Both now have parsers and classify ahead of the claim
  heuristics; `mm`/`mmk` joined the alias table the way `wl` did.
- ~~**Claim kakera was parsed and thrown away**~~ — `parse_claim` already read
  `kakera`/`spheres` off the claim line; `_handle_claim_reply` dropped both.
  Now logged as a kakera event with `earn_method="claim"` (and spheres with
  `source="claim"`), so it lands in Statistics, the daily report, and the Run
  page's existing session total rather than a separate line. The bonus label
  was mangled (`469835869059153940>(Emerald IV bonus) +92`) and now reads
  `Emerald IV bonus`.
- ~~**Two perk-9 tests failed for one hour a day**~~ — they asserted a low
  sphere is skipped, which is deliberately untrue inside the spend-down window
  (the last hour of the UTC day, when unspent clicks expire). Found because they
  went red at 23:46 UTC having passed at 22:00. The clock is pinned now.
- ~~**First live run, three fixes**~~ (2026-09-08). **`kakera banked` read 0**:
  the session was told a claim happened but never what it paid, because the
  figure is only on the claim message, which `PostRollHandler` sees and the
  caller does not — an `on_claim` callback now carries it back. **Spheres were
  under-counted**: `_parse_claim_spheres` read only the first line, so a claim
  paying `+92` and `+72` reported 92; summed now, like the kakera lines beside
  them. **`$rt` sat unspent**: the next cycle only began at the top of the next
  hour, by which time the rolls that could have hunted the character were gone.
  It now starts the moment a claim lands, and a reset is spent only with
  `RT_MIN_MINUTES_BEFORE_RESET` (30) minutes or more before the claim reset —
  under that the free slot arrives first and holding the `$rt` is better.
- Mudae's reply to the confirmation is exactly `Successful divorce...` — the
  whole message, no character name — confirmed live and now pinned.
- ~~**The `$us` hunt was gated on the wrong clock**~~ — it required the final
  hour, but on a live run at `claim reset 60m · rolls reset 55m` that was false,
  so 39 rolls missed the divorced character and the macro waited **53 minutes**
  with it sitting unowned. The trigger is now simply "a divorce has happened and
  this hour's rolls did not close it", which cannot burn the stack casually
  because a divorce is only ever made with a claim slot in hand.
- ~~**A restart mid-cycle would have divorced a second character**~~ — the
  divorced one is absent from `$mmk=`, so the next start would take a *new* top
  name and leave two of the account's most valuable unowned. `ForceDivorceRecord`
  (in the account's daily blob) records `owned` at both edges of the exposure
  window, and an outstanding name missing from the page is claimed back before
  any new cycle starts.
- **Main first, no 30-minute `$rt` limit, and a hunt that doesn't quit**
  (2026-12-29, from a live run). The main's claim and `$rt` go before the alts;
  the hunt carries on after a claim that already led to the next divorce (it
  used to stop, leaving Lucy unowned with the `$rt` unspent); the first `$us N`
  waits 2 s after the stack reply; an alt's "(Free)" claim is recognised. Not
  seen live yet.
- **Still open:** Classic's Run page has the button but not the farm status
  block.

## `$rt` claim path (2026-09-07)

- ~~**Every `$rt` waited 12s for a reply Mudae never sends, then cancelled the
  claim**~~ — `$rt` is confirmed by a **tick reaction on the command message and
  nothing else** (confirmed by the account's owner). The macro waited for a
  reply message afterwards, so the wait could only ever time out, and a wished
  character plus a scarce daily reset were lost together. The reply waiter
  (`wait_for_rt_use` / `is_rt_use_parse_result`) is deleted; the tick is the
  confirmation, followed by a 1s settle (so the claim does not land in the same
  instant as the reset) and then the claim, with the existing 1/3/5s retry
  ladder behind it — a claim window is ~45s, so the up-front wait stays small
  and only a real failure pays for a longer one. A **lost tick** — the
  only remaining failure — falls through to a `$tu` check that asks whether the
  slot actually opened, rather than writing the reset off.

## Perk-8 stale count (2026-09-07)

- ~~**A wrong perk-8 count wedged the reactor for a night**~~ — `38/40` stored against Mudae's `40/40`. Fixed two ways: the hoard opens when the power bar is pinned, and `macro/perk8_recheck.py` re-sends `$ohu8` on Mudae's own last-click line, two hours without a perk-8 character, or ten minutes of pinned power.
- ~~**Run showed 21 rolls against a real pool of 83**~~ — `macroRollsMax` now goes through `account_sheet` instead of the pre-split channel blob.
- **Not diagnosed:** *why* the count drifted by two. Deliberately skipped: a plain time-based `$ohu8` re-query regardless of signal, to keep the command rare.

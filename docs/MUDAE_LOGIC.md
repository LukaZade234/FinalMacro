# Mudae logic

How Mudae works, and how FinalMacro uses each mechanic. Code locations are
pointers only — the file map lives in `[ARCHITECTURE.md](ARCHITECTURE.md)`.

Source of truth for button names and ranks is `mudae/constants.py` (and
`gui/SphereAssets.qml` for artwork). If this doc and those files disagree,
trust the code.

Measured rates (sphere and kakera colours, chaos rewards, minigame boards) are in
[`MUDAE_STATS.md`](MUDAE_STATS.md).

---

## What Mudae is

Mudae is a Discord bot. Players roll character cards, claim them into a harem,
react to **kakera** (currency gems) and **spheres**, and play small minigames.
Servers set their own timers, roll counts, and button styles via `$settings`.

FinalMacro is a desktop client that connects as a **user account**, reads
Mudae's messages in one channel, and clicks buttons / sends commands according
to a preset. That violates Discord's Terms of Service. See the README
disclaimer.

The official Mudae application id is `432610292342587392` /
`432618578496954900` (`mudae.constants.MUDAE_BOT_IDS`). Commands below assume
the usual `$` prefix; servers can change it with `$prefix`.

---



## Spacing commands

**General rule for every feature:** leave a short delay between two
*different* commands. Mudae struggles to process two commands that arrive too
close together, and the second one is liable to be dropped or answered wrongly.
A very slight pause is enough. **1 second** is the default for a new feature
(e.g. `$ku` → 1 s → `$kl`). This is on top of any cooldown Mudae
enforces for repeating the *same* command, such as `$kl`'s 5 s / 20 s.

---



## Rolls

A roll command (`$wa`, `$ha`, `$wg`, `$hg`, `$ma`, …) asks Mudae to spawn a
character embed. Short and long forms (`wa` / `waifu`, `h` / `husbando`) are
the same command. The preset stores which command to send
(`MacroConfig.roll_command`, default `wa`).

Each hour you have a limited pool of rolls (`$setrolls` on the server, often
around 10–21). `$tu` reports how many are left and when the pool resets.

**Macro:** `RollCycleEngine` sends `$tu`, then the configured roll command
until the pool is empty or a stop rule fires. Delay between rolls is at least
0.6s. If no embed arrives, the macro looks in the queue and then in recent
channel history for a roll newer than the command it just sent before it
resends `$wa`. A full miss does not end the hour while `$tu` still shows rolls
left; it skips that attempt and continues, and stops the batch only after
several misses in a row.

**A batch that runs into the reset stops there.** A large pool, or chaos
kakera adding `+N rolls this hour`, can leave a batch rolling when the hour
resets. On 2026-11-06, 298 rolls plus 63 from chaos ran from 12:45 to 13:03.
The 65 rolls after 13:00 came from the new hour's pool. They were counted
against the old pool and rolled before that hour's `$tu` and the
force-divorce step. Two rules follow:

- **Stop before the reset.** The rolls left in the old pool vanish at the
  reset anyway, so the batch stops about 3 s before it. In the final roll hour
  it stops 20 s before, so the end-of-batch claims (the main's, then the alts')
  land before the claim slot resets too. The macro then waits until just past
  the reset and starts the new hour from `$tu`, like any other hour
  (`_RESET_CUT_SEC`, `_RESET_CUT_FINAL_SEC`, `_rolls_reset_due`).
- **The reset is on a whole minute, and `$tu` rounds up.** For example, `15m`
  read at 12:45:17 means 13:00. `rolls_reset_at` (read time plus the minutes)
  can therefore be up to a minute late. The cut uses the start of that minute
  (`seconds_until_rolls_reset_estimate`). Across the session logs, the read
  time plus the minutes fell inside the reset's minute about 3,000 times
  (servers resetting at :00 and at :41). The waits that ask `$tu` after a reset
  still use the unsnapped time plus a buffer.

---



## `$tu` — the status snapshot

`$tu` is the account's current state on that server. The parser in
`mudae/parsers/tu.py` pulls:


| Field                      | Meaning                                                                |
| -------------------------- | ---------------------------------------------------------------------- |
| Claim available / cooldown | Whether you can marry right now                                        |
| Next claim reset           | Minutes until the claim slot refills                                   |
| Rolls left                 | Hourly pool, plus optional `+$us` / `+$mk` bonus                       |
| Next rolls reset           | Minutes until the hourly pool refills                                  |
| Reaction power %           | Kakera click budget                                                    |
| `$rt` ready / next         | Extra claim token                                                      |
| `$dk` stock / next         | Daily kakera power top-up                                              |
| `$daily` reset             | Minutes until the account-global `$daily` (not the hourly rolls reset) |
| Perk 8 refill              | When daily perk-8 clicks come back                                     |
| Whose `$tu`                | The opening name, the account's Discord **username** (`tu_user`)       |
| Kakera / sphere stock      | The two `Stock:` lines of a full `$tu`                                 |
| Minigames left             | `4 $oh left for today, 1 $oc, 0 $oq and 0 $ot.` (full `$tu`)           |
| `$daily` / vote ready      | `$daily is available!`, `You may vote right now!`                      |

**Two layouts.** `$tuarrange` trims what `$tu` shows. The main's is trimmed;
the alts' are not, so theirs also carry both balances, the minigame counts and
`$daily` / vote status. The trimmed layout has no such lines, and the state
keeps its last value instead of zeroing it.

- **Stock lines.** The kakera balance sits under the power block, the sphere
  balance under the minigame counts. Each is told apart by its emoji, or by
  position when the emoji is missing (copied text drops custom emojis). A
  parenthesised `(Stock: 22,946.4)` is a roll stack, not a balance.
- **`$dk` wording follows its capacity.** An account that can hold several says
  `**2** $dk available` (the main). One that holds a single use says
  `$dk is ready!` (the alts, 2026-11-05), which reads as stock 1. Both fall
  back to `Next $dk in …` when empty.


**Macro:** almost every session starts with `$tu`. Claim timing, `$us`
stacking, `$dk`, and reaction-power estimates all come from this message.
Between rolls the engine tracks power locally instead of polling `$tu` every
time (`macro/reaction_power.py`).

---



## Claims

Claiming a character uses the claim **button** on the roll embed (💍 / 💖 /
similar) *where buttons exist*. `$togglebutton` (per server) and the user's own
settings can switch them off, and an unclaimed roll then arrives with no
components at all — you claim it by **reacting** to the roll with any emoji.
The macro supports both.

**It reads the mode off the roll, not off `$settings`.** The two settings can
disagree (a server can have buttons on while the account has them off), and the
roll is the only place their combination actually shows up, so nothing here
depends on `$settings` being parsed:

| roll's components | mode | `claim_method` |
| --- | --- | --- |
| an **enabled** claim button (💍 / green `:free:`) | button | `"button"` |
| **no** claim button at all | reaction | `"reaction"` |
| a **disabled** claim button | button, window shut | `None` |

The perk-6 once-a-day free wish is the green `:free:` button. Kakera
buttons on the same message must not hide it — that used to look like
"no claim button", so the macro reacted instead of clicking. `free_claim`
on the parse means the click does not spend the ordinary claim slot.
The marriage line is `lukazade234 and (Free) Lucy are now married`; the
`(Free)` is a marker, not part of the name, and is stripped before the
farm decides the target was claimed.

`mudae.buttons.claim_method_from_buttons` owns that table; `parse_roll` adds the
two roll-level vetoes (already claimed, or a profile embed rather than a roll)
and sets `can_claim = claim_method is not None`, which is what every claim rule
downstream gates on. The disabled-button row matters: that is button mode with
the claim window already closed, and reacting there would do nothing, so it must
not be confused with the button-less case.

`PostRollHandler._send_claim` (`macro/post_roll.py`) then either clicks or
reacts; everything after the claim is sent — the `wait_for_claim` reply, the
`CLAIM_INTERVAL` sync, marking the slot spent — is the same path either way.
The reaction is `CLAIM_REACTION_EMOJI` (`✅`, `mudae/constants.py`), the same
green tick Mudae itself uses to acknowledge a command; Mudae accepts *any*
emoji, so the choice is cosmetic and picking a custom one is a future polish
item. `ChannelMonitor.add_reaction` retries transport blips exactly like
`click_button`, since a lost claim react loses the character just as a lost
click does.

You get one claim slot per claim interval (`$setclaim`, often 60–180 minutes).
`$rt` (reset claim) is a separate token that grants an extra claim; it has
its own long cooldown.

**Final hour:** the last roll session of the current claim window — when
`$tu`'s claim-reset minutes **equal** the rolls-reset minutes. Example: 3h
claims and 1h rolls → final hour is the hour where both timers show 60.
Implemented in `macro/claim_window.py`.

**Macro claim rules** (`CharacterClaimRules` / `passes_character_claim`):

1. Wish ping on a claimable roll (button *or* reaction) → claim
  **immediately** (interrupt the roll loop).
  If the slot is on cooldown and `$rt` is available and `auto_use_rt` is on,
   spend `$rt` and claim.
  **The app's own wishlist counts as a wish ping.** A roll whose character or
   series is on the app-side wishlist (`macro/wishlist.py`, Advisor → Wishlist)
   raises the *same* `code="wish_ping"` interrupt, so it takes this identical
   path — `$rt` included — rather than a parallel one. It is gated on
   `claim_on_wish_ping` like a real ping, and unlike the Mudae-side check it
   also verifies `claimed` / `can_claim` first, since a name match carries no
   guarantee the roll is still claimable. Names match exactly, case- and
   whitespace-insensitively (never substring). A **Global** toggle picks what
   is matched: one list everywhere, or a separate list per (account, channel),
   resolved against the *run target* — not the page's scope bar.
2. Kakera value ≥ `min_kakera`, or claim rank ≤ `max_claim_rank` → claim
  immediately.
3. Otherwise, if `only_final_hour` is on and this is not the final hour →
  skip (save the slot).
4. Eligible leftovers are compared at the **end of the batch**; the best one
  is claimed then.

Already-claimed characters, profile embeds, and rolls whose claim button Mudae
has disabled are skipped. A roll with **no** button is not skipped — that is the
reaction case above.

**A claim is retried while the character is demonstrably still there.**
`_try_claim` used to make exactly one attempt: a failed click returned, and a
reply that did not arrive within 8s logged "Claim timeout" and returned. Neither
sets `claim_available = False`, so the slot stayed open and the end-of-batch
picker spent it — which is how a wish could be paid for with `$rt` and then not
claimed. A wish is claimed a second or two after it spawns, so silence there is a
lost click or a lost reply, not a closed window.

Silence is now resolved by **re-reading the roll** rather than by clicking again
blindly — the same lesson as the paid `$ot` click whose reply went missing:

| Re-read says | Action |
|---|---|
| we own it | the click landed and only the reply was lost — count it, spend the slot |
| someone else owns it | gone; stop |
| button gone, or timer run out | stop |
| still claimable | click again, up to `_CLAIM_ATTEMPTS` |

Retries back off — **1s, 3s, then 5s** (`_CLAIM_RETRY_PAUSES_SEC`, which also
sets the attempt count at four). Whatever swallowed the first attempt is likelier
to have cleared after 3s than after 1s, and backing off beats hammering an
endpoint that is already refusing. The **first** attempt is never delayed: a wish
is claimed the instant it spawns, which is why the roll loop interrupts for it at
all. The ladder cannot overrun the claim window because the re-read between
attempts aborts as soon as the timer is gone.

A `CLAIM_INTERVAL` reply is *not* retried: the server refused, so a second click
hits the same wall. `_refresh_record_fields` is best-effort — a refetch that
fails or returns something unparseable leaves the record alone and is logged,
because a claim must never die on a bad re-read.

**A slot bought with `$rt` belongs to the character it was bought for.**
Reported 2026-09-07: a wish series rolled, the macro spent `$rt` for it, and
then claimed the batch's highest-kakera character instead. Two faults, both in
`macro/post_roll.py`:

- `claim_record` checked `claimed` / `can_claim` / the claim timer **after**
  `_ensure_claim_slot` had already sent `$rt`, so a roll that was already gone
  cost a reset to discover. Those checks now run first, and a reset is refused
  outright when less than `_RT_ROUND_TRIP_FLOOR_SEC` of the claim timer is left,
  because the button will be dead before `$rt` returns. The post-`$rt` re-check
  stays — the roll can be sniped during the round trip, which is the case the
  guard below exists for.
- When the wish claim then failed, `claim_record` returned `False`, so
  `claimed_via_interrupt` stayed false and `claim_best` ran at the end of the
  batch — finding an open slot (the one `$rt` had just bought) and spending it
  on the highest-kakera roll. `AccountState.rt_claim_slot_for` now records who
  the reset was bought for; `claim_best` refuses to spend a reserved slot and
  says so. The slot is not wasted: it keeps until a claim uses it, so the **next
  wish that hour rides it** instead of finding no slot and no `$rt`. The
  reservation is cleared when a claim lands and at the start of each roll
  session, so it can never hold back a later batch.

**`$rt` is confirmed by a tick reaction and nothing else.** Mudae reacts to the
`$rt` command message with a tick, and sends **no reply message at all** — no
"claim timer has been reset" line, nothing. The tick is the whole answer.

Reported 2026-09-07: a wish rolled, the macro sent `$rt`, Mudae ticked it, and
the claim was then cancelled with *"no Mudae response within 12s"* — losing the
wish and the reset together. The macro was waiting for a reply that was never
coming, and no amount of waiting or retrying could have helped. The flow is now:
send `$rt` → wait for the tick → pause `_RT_SETTLE_AFTER_TICK_SEC` → claim.

The pause is **1s** — enough that the claim does not land in the same instant as
the reset, which Mudae can answer as though the reset had not happened, and no
more than that. It is paid on every `$rt`, including the ones that were going to
work, out of a claim window only ~45s wide; when a claim *does* fail, the
escalating retry ladder (`_CLAIM_RETRY_PAUSES_SEC`, 1s → 3s → 5s) is what spends
the time, and only then. `_RT_ROUND_TRIP_FLOOR_SEC` is derived from this pause
plus the pre-send one, so lengthening either also raises the bar for spending a
reset on a roll whose claim timer is nearly up.

**A lost tick is not a failed reset.** A reaction is a gateway event and can go
missing like any other. Since it is the only evidence Mudae offers, a missing
tick falls through to `_confirm_rt_with_tu`, which sends `$tu` and reads whether
the claim slot actually opened. Writing the reset off instead would lose the
claim *and* leave a possibly-spent reset recorded as still available for the
rest of the day.

**"Once per interval" rejection.** If the claim slot's real state has drifted
from what the last `$tu` reported (e.g. connecting mid-window), a claim button
click can come back rejected: *"For this server, you can claim once per
interval of Xh. The next interval begins in **N** min."* — parsed as
`MessageKind.CLAIM_INTERVAL` (`mudae/parsers/claim_interval.py`). This is the
**same slot** `claim_available` / `claim_cooldown_minutes` already track, just
reported through a different message, so `_try_claim`
(`macro/post_roll.py`) syncs it the same way `$tu` parsing does — `wait_for_claim`
recognizes the kind (it used to time out on it, since it only matched
`CLAIM`/`MARRIAGE`) and the handler sets `claim_available = False` /
`set_claim_cooldown(next_interval_minutes)` from the reply. The existing
`claim_available is False` guards (in `claim_best`, and the `$rt`-bypass path
in `claim_record`) then apply immediately, instead of a later roll in the same
batch clicking into the same wall again.

### Force-divorce farming

Two mechanics multiply. A character's kakera value rises with the **keys** on
it, and **Emerald IV** pays out the character's kakera value on *every claim*.
So divorcing the single most valuable character and claiming it again banks that
value, once per claim reset, plus once more per `$rt`.

`$forcedivorce` is used rather than `$divorce` because `$divorce` strips **5% of
the character's keys** — which would erode the very thing the value rests on.
That makes the method admin-only.

What shapes the implementation is not the earning but the **exposure**: between
the divorce and the re-claim the character belongs to nobody, and it is by
definition the most valuable character on the server. Hence the two invariants
in `macro/force_divorce.py`:

* **A claim slot must be in hand before the divorce is sent** — `claim_available`
  or an unspent `$rt`. Divorcing on the hope of a slot can leave the character
  unowned for an hour. (This is also why the `$rt` re-cycle needs no special
  case: a reset in hand simply *is* a slot.)
* **Nothing else is claimed all day.** One slot per reset has to go to the
  target, so wish pings, app-wishlist matches and the end-of-batch best pick are
  all refused while a session runs. `ForceDivorceSession.allows_claim` is the
  gate, and it is passed to `PostRollHandler`, which every claim path in the app
  ends in — including the chaos wish spawn, which reaches its own handler
  outside the roll loop.

**The exchange.** `$forcedivorce <name>` is answered with a confirmation
question, and Mudae acts only on a plain `y`:

```
<@5540…>, **Lucy** belongs to <@5540…>, do you want to force the divorce? (y/n/yes/no)
```

That line is a safety gate, not a formality — the command works on *other
people's* characters, so both the character and the owner mention are checked
against the intended target before `y` is sent. `y` goes out through
`ChannelMonitor.send_text`, which deliberately does **not** claim the
command-pairing slot the way `send_command` does: a confirmation is not a
command. Mudae's reply to the `y` is exactly `Successful divorce...` — the whole
message, with no character name in it. If the result is unreadable, `$mmk=` is
re-read instead: the character being gone from the harem is what proves the
divorce landed.

**Choosing the target.** `$mmk=` prints the harem sorted by kakera value, so the
answer is row 0 of page 1 and no paging is needed. Read once a day; the ordering
does not move while the farm is the only thing claiming.

**Except when one is already out there.** A restart between the divorce and the
claim would otherwise pick a *new* target: the divorced character is not in the
harem — that is what divorced means — so `$mmk=` tops out at somebody else, and
divorcing that one leaves **two** of the account's most valuable characters
unowned at once. `ForceDivorceRecord` is written at both edges of the exposure
window (`owned: false` the moment a divorce lands, `true` the moment the claim
comes back) and lives in the account's daily blob. On the next `$mmk=`, an
outstanding name that is absent from the page means the character is still out
there, and the farm claims it back before starting any new cycle.

**Rolling.** The farm runs the ordinary hourly loop — same refill waits,
minigames, perk 8/9 budgets and notification disconnect — with only the claim
policy changed.

**`$us` hunts whenever the character is out there**, not only in the final hour.
The first design gated it on `is_final_roll_session_before_claim_reset`, on the
reasoning that the claim slot expires at the reset anyway. A live run showed
that is the wrong clock: at `claim reset 60m · rolls reset 55m` the hour is not
the final one, so 39 rolls failed to find the divorced character and the macro
then waited **53 minutes** — with the account's most valuable character sitting
unowned in a channel anyone can roll. The cost being managed is the exposure,
not the claim slot. This cannot burn the stack casually: the hunt is only ever
reached after a divorce the farm chose to make, which it only makes with a
claim slot already in hand.

A missing Mudae tick on the hunt's `$us N` is **not** proof the add failed.
Mudae frequently applies `$us` and reacts late or not at all, so `$tu` is asked
before the add is written off, and the hunt retries up to `_MAX_FAILED_US_ADDS`
(3) times rather than abandoning on one dropped command — the same handshake
`$us` mode uses. A live run gave up on the first unacknowledged `$us 20` and
left the divorced character unowned with 20,534 rolls still stacked, which is
precisely what the hunt exists to prevent. The stack is not the scarce resource
here; the exposure window is.

For the same reason the hunt is tried **before** the hourly-refill wait, not
only after a batch of rolls. A run resumed at `$tu OK · 0 rolls` recognised that
Lucy was still divorced from the previous run and then went straight to a 19
minute wait, because the "no rolls left" branch came first — with a claim slot
in hand and 20k rolls stacked. With no hourly rolls to find the character with,
the stack is the only thing that can close the exposure before the refill.

**Usable `$us` rolls are spent before any are added.** Mudae spends the `$us`
bonus before anything else, and the bonus is wiped at the rolls reset whether or
not it is used, so topping the stack up ahead of it strands rolls that are
already paid for and delays the hunt. A live `$tu` read `0 (+9 $us) rolls` and
the hunt went straight to the stack, leaving those nine to expire. If the target
turns up in the bonus rolls, the stack is never read at all.

**Reading the stack needs a beat and a retry.** The hunt asks for the stack
straight off the back of another command — usually the `$mmk=` that chose the
target — and Mudae simply *ignores* a bare `$us` that lands on top of one: no
reply, no error. A silent `$us` is indistinguishable from an empty stack, and
two consecutive live runs read it that way and logged "nothing on the $us stack
to hunt with" with 20k rolls actually stacked. So the hunt waits
`_FORCE_DIVORCE_STEP_PAUSE_SEC` before asking and retries up to
`_US_STACK_READ_ATTEMPTS` (3) times; only then does it give up, and it says it
got no answer rather than claiming the stack is empty. The GUI's own `$us`
button still asks once — the user is watching it and can press again.

**Every join in the handshake gets a beat.** `$mmk=` reply → `$forcedivorce` →
`y` → first roll are each separated by `_FORCE_DIVORCE_STEP_PAUSE_SEC` (1s).
Mudae answers badly when two actions land in the same instant: a live run sent
`$forcedivorce` in the same second as the `$mmk=` reply and got no confirmation
prompt at all, so nothing was divorced that hour.

**Cycling on `$rt`.** The moment a claim lands, the next cycle starts — not at
the top of the next hour. The rolls left in the current hour are what the new
cycle hunts with, so waiting until they are spent wastes the chance the `$rt`
was worth. There is no time limit before the claim reset (a 30-minute one was
removed 2026-12-29, owner's call): `$rt` is only sent once the character has
rolled, so a hunt that runs into the reset has lost nothing.

**The hunt goes on while the character is out there.** A claim mid-batch starts
the next cycle at once, so a `$us` batch can end claimed *and* divorced again.
Until 2026-12-29 the hunt stopped at the first claim, which left Lucy unowned
for the rest of the hour with the `$rt` unspent. A wrong "already usable" `$us`
count is now settled with `$tu` instead of ending the hunt.

**The hunt ends at the rolls reset** (2026-12-29). It stops just short of it,
waits it out, asks `$tu` and goes on with the new hour's own rolls. It used to
check the minutes from the last `$tu`, which never move, so a hunt begun at
01:57 rolled past 02:00 on `$us 20`s. Batches near the reset are sized to the
time left, and are back to full size after it.

**`$us N` waits after the bare `$us` reply** (`us_read_before_add_delay`, 2 s or
more, as in `$us` mode). Sent in the same second, Mudae usually ignores it.

**Two parsers exist because of this feature, and both fixed live bugs.** The
`$mmk=` page and the `$forcedivorce` prompt were each being misread — the harem
page as a claimable roll worth the account's whole collection, and the prompt as
a claim. See the `$mm` and `$forcedivorce` notes under **Claims** above and
`mudae/parsers/harem.py` / `mudae/parsers/force_divorce.py`.

---



## Kakera

Kakera are gem buttons on a roll. Clicking one pays currency and costs
**reaction power**, except purple.


| Emoji name | Color   | Notes                                            |
| ---------- | ------- | ------------------------------------------------ |
| `kakeraP`  | Purple  | **Free** — no power cost. Always worth clicking. |
| `kakera`   | Blue    | Default cheap kakera                             |
| `kakeraT`  | Teal    |                                                  |
| `kakeraG`  | Green   |                                                  |
| `kakeraY`  | Yellow  |                                                  |
| `kakeraO`  | Orange  |                                                  |
| `kakeraR`  | Red     |                                                  |
| `kakeraW`  | Rainbow | Highest single-color value                       |
| `kakeraL`  | Light   | Splits into several smaller kakera               |
| `kakeraD`  | Dark    |                                                  |
| `kakeraC`  | Chaos   | Highest tier the macro tracks                    |


Typical published value bands (purple/blue/…/rainbow) match older Mudae
guides. Dark and chaos were added later; treat `mudae/constants.py` as
authoritative for **names**, not for exact kakera amounts (those vary with
server bonuses).

**Reaction power:** seeded from `$tu` / `$ku`. Base click cost comes from the
**run channel's** `$bonus.power_cost_per_kakera_button` (fallback **30%**).
Switching account or server reloads that channel's sheet so costs never mix.
A **chaos key** on the character halves the cost; **perk 8** halves it
again. Power regenerates 1% every 3 minutes. `$dk` snaps the bar to
`$bonus.kakera_max_power` (fallback **155**). Most players have a **20h**
`$dk` cooldown (`$bonus.dk_cooldown`; 10h only if the sheet says so).

### What a kakera button pays

Fitted 2026-12-26 on 1,974 of the main's single-colour clicks since 2026-11-11
(all but 2 reproduced to the kakera). `macro/kakera_value.py` is the formula in
code; no rule uses it yet. It also reads the event rate off a purple payout.

```
base × key factor × (1 + $bk + shop 8) × (1 + starwish) × (1 + premium) × server bonus × event
```

| Colour | Base |
| ------ | ---- |
| Purple | 100 |
| Blue / teal | 101–150 / 171–220 |
| Green / yellow | 251–300 / 401–500 |
| Orange / red | 701–800 / 1401–1500 |
| Rainbow | 3001–3100 |
| Chaos | steps of 100 from 800 (mean about 911, from our logs) + `$bonus.kakera_chaos_bonus` |
| Light | the sum of `random_kakera` pieces, each at its own base (mean piece about 174) |
| Dark | turns into one of the other 10 colours, about equally often (105 seen) |

- **Key factor** — purple, red and rainbow only: ×1.75 from 50 keys, ×2.5 from
  200, ×3.5 from 400. It does not apply to the pieces of a light kakera.
- **`$bk`** is `kakera_button_bonus_pct`. Shop perk 8's `kakera_boost_pct` is
  *added to it* on perk-8 buttons.
- **Starwish** is `kakera_button_starwish_bonus_pct`, multiplied in. On perk-8
  buttons of a wished, fully upgraded character that is **not** a starwish,
  shop perk 8 also grants a share of it: 10% per level, 100% at level 10. Those
  rolls carry `<:wlslot:…>` after the series, or 🌠 in the `$setfooter` footer,
  and parse as `starwish_share`. The share itself is `$shop`'s
  `perk8_starwish_share_pct`.
- **Red and rainbow** add `kakera_red_rainbow_bonus` after the starwish step and
  before premium.
- **Server bonus** was ×2 on Key Server 0. Its sheets show +100% twice
  (`$setkakerabonus` and server premium 3), but it only counts once.
- **Shop perk 7** doubles everything a perk-7 chaos kakera gives, except
  character spawns and the discount, and marks the button with a blue
  background (Discord style `primary`). The macro logs it before the click and
  stores `chaos_doubled` on the event. **Not confirmed live:** that the style
  really is `primary`; `data/chaos_log.json` keeps `button_style` to check it.
- **Events** multiply the final value. Christmas 2026 is +50% on kakera buttons,
  25 December 08:00 to 29 December 08:00 (the owner's local time); `$dk` and
  `$bku` are unaffected. No sheet shows it, so it is read off the payouts: a
  purple's base never varies, and a click logged with its roll has only the
  rate left unknown (`kakera_value.rates_now`).
- **Player Premium** is the +15%. When it ran out overnight (2026-12-27), the
  next 16 orange and red clicks fitted only without it. The same payouts show
  it, so `sheet_is_stale` can say the saved `$bonus` is out of date. Each click
  is logged with its `situation` and the `bonuses` stored at the time.

Untested on the alts: the logs held no alt clicks to compare.

### Kakera reaction rules

Source of truth for *what should be clicked*: this subsection, then
`macro/rule_eval.py` (decision) and `macro/kakera_reactor.py` (clicks).
Preset fields live on `KakeraReactionRules`.

**Order on each roll:**

1. Kakera reaction enabled, and at least one enabled kakera button.
2. Optional `require_perk_8` (lifted after 40/40 or insufficient roll pool).
3. Optional min-spheres.
4. **Colour list:** perk-8 characters use `perk_8_types_allowed` whenever
  budget mode is on (empty = any colour). Everyone else uses
   `types_allowed` (or the `$us` override list on `$us` rolls).
5. Low-power override, if enabled and bar is below the threshold — this
  **replaces** the colour list, including on perk-8 characters.
6. Chaos-key gate: without a chaos key, only `require_chaos_key_bypass_types`
  (default purple) may click.
7. Affordability (bar vs cost). Mudae's "can't react for N min" still wins
  if the tracker is wrong.
8. **Saving window** (`perk8_is_saving`): only when **Prioritize perk-8**
  is on (`perk_8_priority`, default on), mode is `active`, and local count
   is under the `$ohu8` cap. Non-perk-8 rolls keep only **bypass** colours
   (`perk_8_budget_bypass_types`, default purple). Perk-8 rolls keep the
   perk-8 list. With priority **off**, perk-8 characters still use the
   perk-8 colours, but other rolls use the main filter as they appear.
9. Optional smart power / `$dk` reserve on paid *non*-perk-8 clicks.
10. Remaining-quota slice: at most N clicks that **count toward the 40**.
  Purple never counts. Bypass colours on a **non**-perk-8 roll do not
    count (they still cost power, except purple). Bypass colours on a
    **perk-8** roll **do** count — they are normal perk-8 kakera.

**Daily 40 (**`$ohu8`**):** only perk-8-character paid clicks use the quota.
Red/rainbow on a perk-8 character count because they are on the perk-8
list. The same colours on a normal character are bypass: still clicked
while saving, not counted. After 40/40, Mudae no longer prints `⚡/2`
(double spheres instead), so those rolls are not perk 8 and use the main
colour list. If a roll still shows `⚡/2` while the local count is already
40 (desync), it keeps the perk-8 list until `$ohu8` catches up.

`$ohu8` **timing:** sent at session start and when the daily refill is due.
Saving is off (`inactive`) until that reply sets `active` / `done`. That
is intentional — the first `$ohu8` of the day is what starts the holdback.
A live `$ohu8` count **overwrites** a stale Run-tab 40/40 (persist from a
spent day or a false catch-up). The local counter is kept only when it is
1–2 clicks ahead of Mudae (a click that has not landed in the `$ohu8`
text yet). After **any wait timeout on a perk-8 click** (first attempt or
retry, success or fail), send `$ohu8` again so a landed-but-unseen click
cannot desync the 40. Non-perk-8 timeouts do not.

`$us`**:** optional narrower `types_allowed` for non-perk-8 `$us` rolls.
Perk-8 characters still use the Reactions perk-8 list. "Don't claim kakera
on `$us` rolls" disables **all** kakera on those rolls, including perk-8.

Implemented in `macro/rule_eval.py` and `macro/kakera_reactor.py`. Caps from
`$bonus` / `$shop` are applied per run channel in `macro/sheet_caps.py`.

**Chaos kakera (**`kakeraC`**) extras:** the `+$k` body can add `+N rolls this hour` (spend them now; they die at the hourly reset), store `$oh`/`$oc`/`$oq`/`$ot`
(logged, not played), spawn `$kl` (logged), grant `N% kakera power discount`
(applied when subtracting tracked power after the click), `+N` omega keys
(`$ok`, key log source `chaos`), spawn an owned character with free kakera
buttons (click all, cost 0), or spawn a wish (claim with wish-ping rules,
`$rt` if `auto_use_rt` is on). `(Shop 5) +1 $ot stored!` can appear on any
kakera react and is not a chaos minigame. Raw windows still go to
`data/chaos_log.json`.

`+N rolls this hour` lands *mid-batch*, so the roll segment's budget grows
with it (`macro/roll_cycle.py::_run_normal_roll_segment`) and the extra
rolls go out inside the batch that won them — before the end-of-batch
claim picker runs, so their cards are candidates like any other. If Mudae's
"N rolls left" countdown had already armed, it is re-armed, because that
countdown was measuring the old pool. Rolling them in a second pass instead
would put them after the claim and after a `$tu` that can omit them.

---



## Spheres and `$oh`

Spheres are a second currency / minigame track. They show up in two places:

1. **Roll react buttons** — a sphere on the character embed (perk 9).
2. `$oh` **minigame** — a 5×5 grid of sphere buttons.

Button emoji names are `sp` + a color letter:


| Emoji | Meaning                                                                                                                |
| ----- | ---------------------------------------------------------------------------------------------------------------------- |
| `spM` | Megasphere — free bonus on a **roll** (always click; splits like light kakera)                                         |
| `spP` | Purple — **free** `$oh` **click** (does not use the daily click allowance)                                             |
| `spB` | Blue — lowest paid; skipped in `$oh` (click a face-down instead)                                                       |
| `spT` | Teal — same as blue in `$oh`                                                                                           |
| `spG` | Green                                                                                                                  |
| `spY` | Yellow                                                                                                                 |
| `spD` | Dark — paid click; may resolve to purple in the reward tracker                                                         |
| `spL` | Light                                                                                                                  |
| `spO` | Orange                                                                                                                 |
| `spR` | Red                                                                                                                    |
| `sp`  | **Red.** Mudae's default sphere emoji when "recognizable sphere buttons" is off. A roll button labelled `:sp:` is red. |
| `spW` | Rainbow — highest paid                                                                                                 |
| `spU` | Hidden / face-down in `$oh`                                                                                            |


**Colour-blind variants:** some servers (or `$settings`) use a second emoji
set with a small letter in the corner. Discord names them with a trailing
digit: `spB2` is still **blue**, `spT2` is still **teal**. The same suffix
can appear on other colours. `canonical_sphere_emoji` /
`normalize_sphere_emoji` strip it, so spawn-rate tables, perk-9 filters,
`$oh` skip-blue/teal, `$oc`/`$oq` solvers, and the sphere-click parser all
treat `spB2` as `spB`. Never log `spB2` as its own colour.

There is no chaos sphere. Rank order for paid `$oh` clicks (low → high):
blue, teal, green, yellow, dark, light, orange, red, rainbow
(`SPHERE_VALUE_RANK`).

`$oh` **strategy** (`macro/sphere_game.py`):

- Always take free purple.
- Never click an already-revealed blue or teal.
- Click random face-down cells (`spU`), hoping for the hidden `$oc`, and keep the
last clicks for the revealed spheres worth more. Details under
[`$oh` — sphere spawn rates](#oh--sphere-spawn-rates).
- The grid is **one message that Mudae edits** after every click — wait for
the edit before the next move.

**Macro on rolls:** `SphereReactionRules` + `SphereReactor` click matching
sphere buttons on the character embed. A filter that includes `spR` also
matches bare `:sp:`.

Artwork: `gui/assets/kakera/Sp*.webp`, labels in `gui/SphereAssets.qml`.
Bare `sp` uses the red (`SpR`) image.

---



## Keys and soulmates

Characters can show **keys** (including a chaos key). Ten chaos keys on one
character is a soulmate. Keys are parsed off the roll embed and stored in
`mudae/key_log.py` / `mudae/soulmate_log.py`.

Chaos keys do **not** change sphere clicks. They only cheapen kakera
reactions (half power cost).

### Key levels

From Mudae's own help page (2026-12-26). Rolling a character you own raises its
key level by 1. Rewards belong to the character and survive a divorce or trade.

| Level | Reward |
| ----- | ------ |
| 1 (Bronze) | `$embedcolor` unlocked |
| 2 | +10% kakera value |
| 3 (Silver) | Teal and green kakera on this character are replaced by orange |
| 4, 5 | +10% kakera value each |
| 6 (Gold) | Rolling it earns its kakera value (`$bku`; 4,500 per 3 h before bonuses) |
| 7, 8, 9 | +10% kakera value each |
| 10 (Chaos) | Kakera buttons cost its owner half the power |
| 11 and above | +5% kakera value each |

**Base kakera value** (added before any other boost): +15 at levels 10 and 15;
+10 at 20, 25 and 30; +5 at 35, 40 … 60; +5 at 70, 80 … 300.

**Second kakera button:** 25% chance from level 25, 50% from 100, 75% from 300,
100% from 500.

**Purple, red and rainbow pay more:** +75% at level 50, +75% more at 200, +100%
more at 400 (×3.5 in all; matches the logs, see
[What a kakera button pays](#what-a-kakera-button-pays)).

Rolling 10 keys for a character yourself puts it on your **soulmate** list;
`$mmy!` shows how many you rolled (soulkeys). `$moreinfokeys` has more.

---



## `$us` — stacked extra rolls

`$us` adds rolls from a stack. They are usable immediately and **wiped on
the next rolls reset**. `$tu` shows them as `(+$N $us)`.

Each `$us N` adds at most **20 + 1% of the stack, up to 100** (since December
2026; it was 20). A bigger `N` is accepted, but only 100 are added. Sending another `$us N` too fast is
ignored, so the macro waits for a tick reaction (or `$tu`) before adding
more. It also refuses to add near the hourly reset (`us_reset_margin_minutes`,
default 2) so a reset does not throw the stack away.

**How many the macro asks for** (`RollCycleEngine._us_request`): the preset's
"most rolls per `$us`" (`us_batch_size`, default 100), Mudae's cap for the
current stack, what the session roll cap still allows, and, above 20, what fits
before the rolls reset at 4 s a roll, whichever is smallest. A power or key-limit
pause can still leave up to 99 added rolls to be wiped at the reset. The
force-divorce hunt asks for the same amount. A claim in the middle of a batch
starts the next cycle on the spot (divorce, then the rest of the batch hunts for
it); after the last cycle the rest of the batch is rolled out normally. If a roll
goes unanswered, the hunt asks `$tu` what is left and finishes that first.

**Macro:** a separate `$us` mode in `RollCycleEngine` that reads the stack,
adds batches, then rolls them down. Kakera on `$us` rolls can follow the
normal rules or a narrower override (`UsRollKakeraRules`). Drain policy lives
on the preset (Presets → `$us`), not the Run page:

- **Keep draining** pauses on the hourly reset (and on power *if* that stop
is on) instead of quitting.
- **Stop on power** is optional; `$dk` and perk-8 “held for tomorrow” count.
  The threshold always assumes the *next* click lands on a chaos key — the
  cheapest a paid click can ever be — using the account's real `$bonus` base
  cost when known (fallback 30%, so 15% under chaos). Deliberate: pricing the
  stop at a plain click's cost (30%, no chaos) would trip the toggle well
  before power is actually exhausted, since a chaos-key click might still be
  affordable. `macro/us_stop.py::_minimum_kakera_cost`.
- **Pause at the hourly key limit** (`us_stop_on_key_limit`, default off) — see
below.
- **Session roll cap** (e.g. 1000) is a hard stop.
- **Local schedule** (`us_schedule_`*) is this computer’s clock, not UTC.
While connected it drains `$us` on its own, like `$p` / `$daily`. Roll `$us`
on the Run page always starts immediately and ignores the window. Auto
drain uses the session cap and other preset stops; leftover `$us` stays on
the stack when the end time hits. If hourly is waiting for a refill, the
schedule pauses it, drains `$us`, then resumes hourly.

### Roll order: the `$us` bonus goes first

The usable pool is `rolls_left + rolls_us_bonus`, and **Mudae spends the
already-added `$us` rolls before the hourly ones**. That is Mudae's rule, not a
macro preference, and every roll obeys it whatever the macro calls the roll.
Two things follow:

- Leftover normal rolls are only reachable once the bonus is spent. `$tu`
reading `1 (+6 $us)` means six `$us` rolls and *then* the hourly one — the `1`
does not move until the bonus is empty.
- The bonus rolls must carry the `$us` kakera rules
(`kakera_rules_for_roll(us_roll=True)`), because they are `$us` rolls.

`_run_us_cycle` therefore rolls the bonus batch first and the leftover normal
rolls after, in both the steady-state path and the reset-margin one. Getting
this backwards is what caused the **`$tu` ↔ one-roll alternation**: the loop
rolled a single "leftover normal" roll, the roll came off the bonus, `$tu`
reported the same `rolls_left`, and it rolled one more — one `$tu` per roll
until the bonus drained.

### Hourly key limit

Mudae grants at most **2,200 keys per hour**. Past that the roll card prints

```
❌ (You reached the limit of 2,200 keys per hour!)
```

in place of the key line. The roll still counts and can still be claimed —
only the key gain is refused — so it is a reason to stop rolling, not a failed
roll. `parse_key_limit` (`mudae/parsers/kakera.py`) reads the number Mudae
names rather than assuming 2,200; `parse_roll` exposes it as `key_limit`, the
Run feed marks the card, and `AccountState.key_limit_hit` holds it until the
hourly rolls reset clears it (the key window shares that boundary).

`us_stop_on_key_limit` turns it into a **pause**: the loop stops rolling on the
capped card, waits out the rest of the hour, then resumes with the stack
untouched (`_wait_for_key_limit_reset`). Unlike the reaction-power pause it is
**not** gated behind keep draining — power may never come back inside a
session, whereas the key cap always lifts at the next reset, which the loop
already waits out for everyone. Enabling the toggle is the opt-in.

The tell that the hour turned is `$tu`'s reset countdown jumping back **up**
(e.g. 30m → 58m); the raw number says nothing on its own. The wait sleeps
through the bulk of the countdown using the known deadline rather than polling
`$tu` at it, and a local schedule window ending still cuts it short.

The toggle lives in the `$us` rules alone — the cap is effectively unreachable
on hourly rolls.

---



## Mudae direct messages

A few Mudae commands answer by **DM** rather than in the channel — `$wlsz+z!z-`
is the one this was built for, since it sends the whole wishlist (with the
sphere upgrades on each character) in one message instead of a paged embed.

The gateway is the whole **account**, not one channel: `discord.py-self`
delivers the account's DMs over the same connection the run channel uses, so
no second connection or login is involved. `ChannelMonitor` nonetheless drops
every DM unless **Settings → Mudae direct messages** is on
(`allow_mudae_dms`, default **off**) — it is the account's private mail, not
the shared channel the user pointed the macro at, so it is opt-in.

With the toggle on, `_handle_mudae_dm` is deliberately the narrowest path in
the reader:

- Only messages with **no guild** (the definition of a DM) and only from
  Mudae's own bot id (`is_mudae_message`) are looked at. Another guild's
  channel is still ignored — the toggle opens DMs, not everything the account
  can see.
- It parses the snapshot and hands it to `on_parsed`, which is what lets
  `DiscordActions.wait_for` match a reply that arrives by mail rather than in
  the channel.
- It does **not** reach the live feed (that mirrors channel text, and a DM is
  not in the channel), does not touch `CommandContextTracker` /
  `ClaimContextTracker` (both keyed to the run channel), and does not cache
  the message for button clicks.
- The flag is read per message, so flipping it off stops the reading
  immediately without a reconnect.

**With the toggle off** the same information has to come from the in-channel
reply, which Mudae pages — the macro clicks through each page and joins them.
That is the slower path and a slow page can truncate a long list, which is the
trade the setting exists to let the user make.

### `$wl` — the wishlist listing

`$wlsz+z!z-` (DM) and `$wlz+z!z-` (channel) return the same body: the account's
wishlist, one line per character.

**The `z-` matters.** `z+` and `z!` are the *sphere* flags — they add the
`· N sp - <roster>` tail to each row — and on their own they **hide every
character with no spheres invested**. A capture taken with only `z+z!` was
silently short by every uninvested wish, which also put the wrong neighbours
beside each row for the perk-1 wrap below. `z-` brings those rows back; they
print without the sphere tail, the way plain `$wl` prints every row. The `s` flag is what redirects a reply to
DMs and works on most commands; it is only worth using where the reply is long
enough to be paged, which is why `$settings` / `$bonus` never need it. Mudae
reacts to the command with a **mailbox** when it sent the DM and an **✕** when
it could not.

```
lukazade234's Wishlist - 160/162 $wl, 16/16 $sw
Rebecca ✅ ⭐ 🔐 +188% · 30,000 sp - Full
Nazuna Nanakusa ✅ 🔐 +125% · 7,000 sp - 5 (x5), 6, 8, 9, 10
Tanya Degurechaff ✅ 🔐 · 7,600 sp - 4 (x2), 5 (x5), 6, 8, 9, 10
Page 1 / 8
```

The header is the **wishlist size** the `$bw` optimum was blocked on until this
capture shipped. `⭐` marks a starwish, and **starwishes are a subset of the
`$wl` count, not extra slots** — 16 starred rows against `16/16 $sw`, and 160
rows over 8 pages of 20 against `160/162 $wl`. `+N%` is the character's **perk-1
spawn bonus** (absent on most rows — see the ouroperk section below for the rule
that reproduces it), the `N sp` figure is spheres invested, and the tail is the
**ouroperk roster** — `Full`, or perk numbers with `(xN)` multiplicity. That
roster is the capture `macro/sphere_upgrades.py` abstains on for perk 1, the
Spheres → Characters page needs, and `Advisor › $bw` weighs each character with.

**Each row also says what kind of wish it is**, from the emoji after the name,
and the parser keeps all of it in Mudae's order:

| Mark | Field | Meaning |
|---|---|---|
| `⭐` | `starwish` | a starwish |
| `🔐` | `locked` | a locked wish (`$wishl`) — not removed by `$wp` / `$wpx` |
| `:kakera:` in the lock's place | `kakera_wish` | a kakera wish (`$wishk`) — +220 instead of +200 with Silver IV, no ping, not a wish for wishprotect. **No sample captured yet**; the parser takes `<:kakera:id>` or `:kakera:` |
| `✅` | `owned` | the account owns the character |
| `🚫 ($serverdisable)` | `server_disabled` | the server has disabled it |

Plain `$wl` (and `$wlu` unclaimed only, `$wlt` details) prints the same rows with
no sphere tail — `**Han Sooyoung** ✅ ⭐ 🔐 +63%` — so a row is recognised by
shape instead: a bold name followed by nothing but those marks. A headerless
DM part made only of such rows counts as a listing only when it has three or
more lines and *every* line is one, so a claim line with a bold name and a ✅
never qualifies. `$wlu` used to parse as a claimable **roll**; `wlu` / `wlt`
are aliased to the wishlist parser now.

Parsed by `mudae/parsers/wishlist.py`, one message at a time; `$wl` bolds
rows inconsistently (and mid-row, `**7,000** sp`), so bold is stripped rather
than trusted. `merge_wishlist_pages` joins the parts and de-duplicates by
name, since paging back and forth revisits rows.

`macro/wishlist_capture.py` drives whichever route the setting allows:

- **DM** — parts arrive back to back with no page footer, so the end is found
  from the header count plus a quiet gap.
- **Pages** — 20 rows at a time, navigated with the **two buttons** on the
  message. They carry Mudae's custom `wleft` / `wright` emoji, so they look
  like reactions but are ordinary components. **They classify as `claim`**:
  their custom ids have the same `<id>p<id>p<id>` shape a claim button has, so
  `classify_button_kind` cannot tell them apart — the forward arrow is found
  by its `wright` emoji, never by button kind. Mudae edits the one message in
  place, which is the same click → wait for the edit → read it loop the
  minigame boards already use. Paging stops when every page number has been
  seen rather than when the forward button goes quiet, since a paginator that
  wraps never runs out.

**A reply the macro asked for is routed by command name, not by shape.**
`parse_mudae_message` pairs a reply with the command just sent and dispatches
on that, returning **before** `classify_message` runs — so the classifier
protects only *unpaired* messages (a hand-typed command, or the edit that
arrives after a page click). `$wl` / `$wlz` / `$wlsz` are therefore aliased to
a `wishlist` parser in `mudae/commands.py`; without that alias the command is
unknown, `resolve_command` falls through to detection, and
`detect_command_from_snapshot` answers **`roll`** for anything with a
roll-shaped embed. That is what made the listing parse as a roll.

Note the consequence for consumers: a paired reply comes back as
`COMMAND_RESPONSE` with `parser_command: "wishlist"`, not as
`MessageKind.WISHLIST` — true of every command, not just this one. Anything
waiting on a listing must accept both, the way
`macro.actions.is_tu_parse_result` does for `$tu`.

**Flags reach the alias table two different ways.** `send_command` records
what the macro sent *verbatim* (`wlz+z!`), while `CommandContextTracker` — which
watches what the **user** types — has already stripped flags to the bare word
(`wlz`). Only the second used to hit the aliases, so the identical message
parsed correctly when typed by hand and as a **roll** when the macro sent it.
`normalize_command` now falls back to the leading command word, with an exact
match still winning so `ohu8` / `ohu9` are untouched.

**Page edits nearly died in the reader.** Every page after the first arrives as
an *edit* of the same message, and `ChannelMonitor._handle_message` drops
edited Mudae messages whose embed looks like a character embed unless they are
ownership confirmations. A listing embed does look like one, so page clicks
were silently discarded before any parser saw them; the reader now lets a
listing through that filter (`_is_listing_page`: `$wl`, `$dl`, `$adl`).

**The channel reply is an embed; the DM is plain text.** The channel form
carries **no message content at all** — the header is the embed's `author`,
the rows its `description`, and `Page 1 / 8` its `footer` — so anything
reading only `content` sees an empty message. `wishlist_text()` reads both
forms. Classifying it matters for a second reason: with claim-shaped buttons
and an author line that reads like a character name, an unclassified listing
page parses as a **roll**, complete with `can_claim: true`.

Either way a listing that lost a part comes back **marked incomplete** rather
than as a short wishlist — both the `$bw` maths and the perk roster are wrong
if rows go missing silently.

#### Ouroperks per character

The roster on each row is what a character carries. **Perks 1–5 have six
levels; perks 6–10 are a single unlock.** At level 0 a perk does nothing.

| # | Levels | What it does | At max |
| - | ------ | ------------ | ------ |
| 1 | 6 | Spawn chance up for the character(s) **next to this one in `$wishlist`** | 125% |
| 2 | 6 | Base kakera value up | 160 |
| 3 | 6 | Chance of **+1 kakera button** under this character | 55% |
| 4 | 6 | Chance of **+1 key** for this character | 30% |
| 5 | 6 | Spheres per kakera button (except purple) you click on a roll of it | 23 |
| 6 | 1 | 2% chance a random wishlist character appears after rolling it — wishprotected if unclaimed, **3 omega keys** if already yours | — |
| 7 | 1 | Kakera buttons can become **chaos kakera** on a roll of it (1% per kakera, not red/light/dark/rainbow) | — |
| 8 | 1 | Spawns **4 kakera buttons** (no purple) at half power on the day's first roll, yours only. Discount covers the day's first 40 clicks; after 40, perk-5 spheres on those buttons are **doubled** | — |
| 9 | 1 | A **sphere button** on the day's first roll of it; 1/7 per click gives a `$oq`. Up to 10 spheres a day, yours only | — |
| 10 | 1 | The day's first `$oh` gives **+20 spheres** and +1% chance of a `$oq`, **per character**, less as more are invested (below) | — |

**Perk 10 shrinks with the number of characters invested in it.** Spheres per
character: 20, then 8 after 100 characters, 4 after 200 and 2 after 300.
`$oq` chance per character: 1%, then 0.5% after 100 and 0 after 500. A `$op`
page shows the rate that applies now, so a "+2" page means 300 or more.

**Costs.** Each level of perks 1–5 costs **200, 400, 600, 800, 1000** and then
**2000** for the sixth — 5,000 to max one. Perks 6–10 cost **1000** each to
unlock. All ten maxed is therefore `5 × 5000 + 5 × 1000 =` **30,000 sp**,
which is exactly what the `Full` rows list.

That ladder is not just reference: `gui/mudae_wishlist_store.py` derives each
character's cost from its roster and shows it against Mudae's own `N sp`
figure. They agree on every real row seen so far — `5 (x5), 6, 8, 9, 10` is
3000 + 4000 = 7,000, `5 (x6), …` is 5000 + 4000 = 9,000, `4 (x2), 5 (x5), …`
is 600 + 3000 + 4000 = 7,600 — so a disagreement means the ladder changed or
the row was misread, and the page flags it rather than hiding it.

**The `+N%` on a row is the character's perk-1 spawn bonus.** It was recorded
here as unexplained; it is not. Perk 1 raises the spawn chance of the characters
**either side of its carrier in wishlist order**, and the `$shop` **OP1** upgrade
feeds a share of that back to the carrier itself:

```
+N% = round_half_up( 125 × neighbours with perk 1 maxed
                   + 125 × own perk 1 × OP1 spawn_share_pct )
```

That reproduces **all 160 rows** of the live capture, on an account with OP1 at
level 5 (`spawn_share_pct` 50). The 16 `Full` characters sit contiguously at the
head of the list, so the 14 interior rows score `250 + 62.5 → 313`, the two ends
`125 + 62.5 → 188`, and the two plain rows just outside the block `125 + 0 → 125`
— which is exactly the 313 / 188 / 125 spread that looked unreproducible. The
last row also scores 125, off the *first* row: **the list wraps**, which is the
piece that was missing. Mudae rounds half up, so 312.5 prints as 313.

Nothing derives it in anger — Mudae reports it per row and
`macro/bw_calc.py::sweep_bw` uses that figure directly. `derive_perk1_pct` exists
to re-derive it as a **freshness check**: buy an OP1 level after capturing `$wl`
and every stored `+N%` is stale, which the `$bw` page reports rather than
silently weighing characters wrong.

**The stored field stays named `sphere_percent`, and that is deliberate.** The
name is a leftover from when this was read as a sphere-value bonus, and renaming
it to `perk1_spawn_pct` was tried and reverted: `data/` is Syncthing-shared
across machines, an instance on an older build round-trips `settings.json`, and
not recognising the new key made it write every row back with the value gone —
all 160 at once, silently, leaving the `$bw` sweep weighing every character as
if perk 1 were absent. Readers accept both names; writers emit the legacy one.
Any future rename of a persisted key needs the old name written alongside the
new one for at least one release, or the same thing happens again.

---



## The lists — `$dl`, `$adl`, `$sdl` (and `$wl`)

`$dl` and `$adl` are per **player per server**; `$sdl` is one list for the whole
server; `$wl` is covered under *Mudae direct messages* above. Mudae notes that characters on the
wishlist and wishserieslist are **not** disabled by the disablelist.

### The list commands — Mudae's reference

From Mudae's own help, confirmed by the account owner. The **short forms** are
what the app copies (and what the macro will send).

**Disablelist**

| Command | Short | Does |
|---|---|---|
| `$disable <series>` | `$d` | Removes from your rolls every character whose **main** series it is. Several: separate with `$` |
| `$disablelist` | `$dl` | Shows the list. Options: `d` details (`$dld`, the form the app fetches), `v` vanilla, `s` by DM |
| `$enable <series>` | — | Removes one series from the disablelist |
| `$enableall` | `$eall` | **Clears** the disablelist |
| `$disabledel` | `$dd` | Like `$disable`, and auto-deletes your message |
| `$disabletag <tag>` | — | Disables characters by tag: child, baby, child-like, animal, anthropomorphic animal, species, character class, spider, triggering content, disturbing imagery, clown, incestuous, fetus, irl |
| `$togglewestern`, `$toggleirl` | — | Whole-category toggles, printed on `$dld` as "… are completely disabled". Each **flips** when sent |

**Gamemode 2:** disabling a series *enables* the same number of disabled
characters, and you cannot go below the limits `$limroul` reports — which is
why `$dld` prints "Pool limit reached" and "Can't be reduced below …".

**Antidisablelist**

| Command | Short | Does |
|---|---|---|
| `$antidisable <character, series or bundle>` | `$ad` | Enables those characters **for your rolls only**, even if disabled by `$disable`, `$disabletag` or `$limroul`. Does **not** bypass `$togglensfw`, `$togglehorror` or `$serverdisable`. Several: separate with `$` |
| `$antidisablelist` | `$adl` | Shows the list |
| `$antienable <…>` | `$ae` | Removes entries from the antidisablelist |
| `$antienableall` | `$aeall` | **Clears** the antidisablelist |
| `$adc` / `$aec` | — | Name a **character** when a series shares its name |
| `$antidisabledel` | `$add` | Like `$ad`, and auto-deletes your message |

**Server disablelist**

One list for the **whole server**, separate from each player's `$dl`. It
disables up to **1,000** more characters and overrides the `$limroul` pool
floor, so the pool can go down to 1,000 instead of 2,000.

| Command | Short | Does |
|---|---|---|
| `$sdl` | — | Shows it, 15 characters a page — up to 67 pages at the cap |
| `$sdls` | — | The same, mailed as several DMs (much quicker to read; Mudae can pause while sending a long one) |
| `$sdc <character>` | — | Disables by **character** name. Several: separate with `$` |
| `$sd <series>` | — | Disables a whole **series** (not used by the app — see below) |
| `$serverenableall` | — | **Clears** it. No short form (`$seall` does not exist). On an **empty** list Mudae gives **no answer at all** — no question, no tick |

```
Disabled characters for this server ($sdl) (1,000/1,000)
1,000 disabled

'Her' 💞 - Veil
Abra - Pokédex
Awesome Face -
Page 1 / 67          (channel only; the DM has no footer and no 💞)
```

An empty list answers `$sdl` with `List empty! ($serverdisable)` in the
channel (parsed as `empty: true`; a `$sdls` fetch takes it from the channel
instead of waiting for a DM).

`💞` only means the character is claimed and is dropped; ` - ` ends the name
and starts the series, and only the **name** is kept (cut at the first ` - `,
since a series can contain one). `mudae/parsers/serverdisablelist.py`.

**Wishlist**

| Command | Short | Does |
|---|---|---|
| `$wish <character>` | — | You are mentioned when it spawns. Spawn rate is like any character, boostable with kakera (`$k`, `$kt`). Several: separate with `$` |
| `$wishlist` | `$wl` | Shows the list; `$wlt` details, and most `$s` flags (the app uses `$wlsz+z!z-`) |
| `$wishremove <character>` | `$wr` | Removes one wish |
| `$wishremoveall` | `$wrall` | **Clears** the wishlist |
| `$wishi <position> $ <characters>` | — | Inserts at a position; or `$wishi <reference character> $ <characters>` to put them after it |
| `$wishpurge` | `$wp` | Removes doubles and already-claimed characters; `$wpx` keeps wishes for characters claimed by yourself |
| `$wishdm` | — | Ping options |
| `$sw…` / `$starwish…` | — | The starwish family, same options (`$swl`, `$swli 9 $hatsune miku`) |

Option letters after `$wish` (and `$sw`) **combine**, e.g. `$wishidlk`:

- `d` — instantly deletes your message;
- `=` — sorts the **whole** wishlist alphabetically;
- `l` — **locks** the wish: not affected by `$wp` / `$wpx`;
- `k` — **kakera wish**: +220 kakera instead of +200 with Silver IV, no
  mention/DM when it spawns, and not a wish for the wishprotect feature;
- `i` — insert (above).

**Clearing asks for confirmation.** Each clear-all answers with a question and
waits for the word `confirm`, then reacts with a **tick on the original clear
command** (not on the `confirm`):

```
$eall
Mudae: Type confirm to confirm the clean of your $disablelist.
confirm            → Mudae ticks the $eall message

$wrall
Mudae: Type confirm to confirm the clean of all YOUR wishes (characters and series).
```

The wording differs per list, so only the shared opening — "Type confirm to
confirm the clean of" — is matched.

`$eall` **does not reset the toggles** — `$togglewestern` / `$toggleirl` stay as
they were and must be flipped by hand.

**A toggle is never ticked.** Mudae answers with a line saying which way it went
— DISABLED means the toggle is now **on**:

```
$togglewestern
Mudae: Western animanga series are now DISABLED for YOUR rolls! ($ima western)
       Use $disable western INSTEAD OF $togglewestern if you want to be able to roll your wished/antidisabled western characters.
$toggleirl
Mudae: Real Life People series are now ENABLED for YOUR rolls!
```

(The IRL toggle's reply says "Real Life People"; `$dld` calls it "IRL series".)

**Adds ask nothing** — `$d`, `$ad`, `$wish…` and `$sw…` are simply ticked —
with one exception: a `$sw` when every starwish slot is used offers to trade
wishlist slots for one more, and ticks the `$sw` once `y` is typed:

```
$sw rebecca
Mudae: You reached your limit of 9 $starwish!
       Would you like to sacrifice 8 wishlist slots to upgrade this limit by +1? (y/n/yes/no)
```

A batch asks for the whole upgrade at once: sending 62 starwishes to a server
with a limit of 29 and a 1,324-slot wishlist gave "sacrifice **1,122** wishlist
slots to upgrade this limit by **+33**" — exactly the 33 missing slots.

These replies are parsed by `mudae/parsers/list_prompts.py`
(`MessageKind.LIST_PROMPT`), recognised even when paired with the command that
caused them, so neither is ever mistaken for a claim.

**Rebuilding a list** — what the app copies and **Send** sends — is always: the
clear command first (`$eall`, `$aeall`, `$serverenableall`, `$wrall`) and its
`confirm`, then the adds (`$sdc` for the server disablelist), then the toggles. See *Copy command* and *Send to Mudae* below.

### `$dl` / `$dld`

```
author:      lukazade234's Disablelist (42/62)
description: **133,775** disabled (45,920 $wa, 47,768 $ha, 30,870 $wg, 25,315 $hg)
             **Pool limits:** 46,309 $wa, 47,739 $ha, 34,887 $wg, 29,960 $hg

             Can't be reduced below **3,052** characters available for $wa/$ha and **2,288** characters for $wg/$hg
             ⚠️ Pool limit reached: **47,739 $ha** (series above this limit are not disabled)

             **Western animanga series are completely disabled** ($togglewestern)

             **Kadokawa Corporation** (13,449 ~ 8,300 $wa, 4,203 $ha, 2,175 $wg, 912 $hg)
             **Shueisha** (10,925 ~ 4,538 $wa, 6,684 $ha, 171 $wg, 555 $hg)
             …
footer:      Page 1 / 3
```

Read by `mudae/parsers/disablelist.py`: the slot count, the **total disabled**
and its split across the four pools, the pool limits, the floor line and any
limit warning — and two kinds of entry, kept apart:

- a **toggle** — "… are completely disabled (`$toggleX`)". A whole category
  switched off by its own command; there can be several, and they are undone
  by that command, not by removing a disable;
- a **disable** — a bundle or series. Only the **name** is kept; the counts
  beside it describe today's pool, not the choice.

Paged 14 rows at a time with the `wleft` / `wright` arrows, like `$wl`. Only
page 1 has been captured so far; later pages are assumed to carry the header
and rows, and the merge does not depend on them repeating the summary.
Whether the `42` counts rows alone or rows plus toggles is not known yet, so
`complete` comes from the **pages read**, and the count is reported separately
as `count_matches`.

### `$adl`

```
author:      lukazade234's Antidisablelist (4/500)
description: **134** antidisabled characters

             **Cyberpunk: Edgerunners**
             **Lord of Mysteries 2: Circle of Inevitability**
             …
```

The header counts **series** (4 of 500); the first line counts the characters
those series bring back (134). Every other line is one series, in order.
`mudae/parsers/antidisablelist.py`; a footer is read if a long list pages.

Without their aliases (`dl`, `dld`, `adl` in `mudae/commands.py`) both replies
parsed as **rolls** — the `$dld` page came out as a character named
"lukazade234's Disablelist (42/62)" — the same failure `$wl` and `$mmk=` had.

### Advisor › Lists

Four tabs, `$dl` / `$adl` / `$sdl` / `$wl`. Each shows **Current on Mudae** — the
scoped pair's latest capture — beside named **presets** saved from earlier
captures (global per list type, each remembering the server it was saved
from; `gui/mudae_lists_store.py`). Fetch clicks through every page
(`macro/listing_capture.py`); `$wl` reuses the wishlist capture, so the same
fetch refreshes `$bw` and Spheres › Characters. **Fetch all three** sends
`$dld`, `$adl`, `$wl` one after another, 1 s apart; `$sdl` is fetched on its
own tab (`$sdls` by DM when Mudae DMs are allowed, else up to 67 pages), since
it can take a while. A listing that lost a page
is stored and shown as **partial**. Copy puts the names on the clipboard joined
with `$`.

The `$dl` tab shows the totals per pool but **not the limits** (pool limits,
the floor line, the limit warning): they differ per server and a list does not
depend on them. They are still parsed and stored.

Presets can also be **made by hand**. **Add new** creates a blank one, and
**Edit** on any saved preset opens it for editing; "Current on Mudae" is never
edited. In edit mode:

- **The Add box** takes plain names (`A$B$C`, or one per line — split on `$`
  and newlines only, since names contain commas) and the commands a user
  already types, one per line (`macro/list_input.py`):
  - `$togglewestern`, `$toggleirl` — tick that toggle (`$dl` only);
  - `$wish…` / `$sw…` / `$starwish…` with Mudae's option letters in any
    combination — `l` locked, `k` kakera wish, `i` insert at a position
    (`$wishli 4$x$y`) or after a reference character (`$wishi Reze$x`), `d`
    ignored. `$swl reze$lucy` adds both as locked starwishes. A name already
    listed is not duplicated: the command's flags are set on it, and `i` moves
    it. A `$` line not understood (`$wishremove …`) is reported, never added.
- **Rows** are reordered by **drag and drop** (the `≡` grip), renamed
  (double-click or *rename*), removed, and on `$wl` each row's **starwish /
  locked / kakera wish** is toggled in place.
- **Counts:** slot counts follow the rows — `$adl` series slots, `$dl` slots,
  `$wl` / `$sw` sizes. The rest are optional and typed by hand: `$adl`
  antidisabled characters, `$dl` total disabled and the four per-pool counts.
  Only Mudae can compute them, so blank is a valid answer.
- **Toggles:** checkboxes for the two Mudae prints today — `Western animanga
  series … ($togglewestern)` and `IRL series … ($toggleirl)`.

A saved preset shows **only its own counts** (`61 $wl`, not `61/64 $wl`): the
maximum is the server's, and a preset can be sent to any server. Current on
Mudae keeps the `x/max` form. A saved `$wl` preset keeps name, order and wish
type only — the ✅ says the character is claimed today, which is not part of
the list.

### Copy command — the commands that rebuild a list

**Copy command** opens the commands that rebuild the list on screen, in the
order they must be sent (`macro/list_commands.py`). These are the commands the
macro will send itself once **Send** lands, so the wishlist plans are tested by
replaying them through a model of Mudae's list (`tests/test_list_commands.py`):
300 random wishlists at three message limits all come out exactly as the
preset, in order, with every wish's type.

The popup — and the macro's send — has three steps, in this order:

1. **Clear** with the short clear-all command: `$eall` (`$dl`), `$aeall`
   (`$adl`), `$wrall` (`$wl`). The adds then land on an empty list, which is
   what makes their order exact.
2. **Add** it back:
   - **`$adl`** — `$ad a$b$c`.
   - **`$dl`** — `$d a$b$c` (`$dl` is `$d` plus the `l` list flag).
   - **`$wl`** — see below.
3. **Toggles** (`$dl` only): the preset's **own** toggles, always shown with a
   copy button each, whatever the stored state says. **A toggle flips**, and
   `$eall` leaves toggles alone, so each says whether it needs sending
   (`send`), against the scoped server's last `$dld`: off there → send; already
   on → shown, but sending would turn it off. With no fetch, each carries a
   warning to send it only if it is off now. Toggles on the server but not on
   the preset are not shown; **Send** flips them off.
**`$wl` adds** — the command carries the wish type: `$sw` for a starwish or
  `$wish`, then `k` kakera, `l` locked, `i` insert (`$swl`, `$wishkl`,
  `$wishli 4$x$y`). Each wish type is one batch. The first is appended to the
  empty list; each later type is inserted into the gaps it belongs in, one
  `…i <position>$names` per gap (a gap at the end is a plain append). The order
  the types are sent in is the one needing the fewest commands. Mudae's help
  describes the behaviour this relies on, but the macro has not yet sent these
  and seen the result: an add without `i` appends to the end (for `$sw` too),
  `i <n>` puts the first name at position *n*, and option letters combine in any
  order.

Discord caps a message at **2,000** characters (**4,000** with Nitro). A batch
over the cap is split, and a split insert continues at the position after the
previous part. When the 2,000-character plan needs more messages than the
Nitro one, the popup shows both side by side; otherwise one column.

### Send to Mudae

**Send to Mudae** (saved presets only, not while editing) asks first — it
replaces the list on a live server — then runs through the scope's route like a
fetch (`macro/list_send.py`, `AppBridge._send_mudae_list_for`).

**Gamemode 2.** Before a `$dl` or `$adl` send to a server whose parsed
`$settings` says `gamemode: 2`, a warning explains that `$disable` /
`$antidisable` work differently there (disabling enables as many characters,
within `$limroul`) and asks whether to proceed; **Proceed anyway** continues to
the normal confirmation. A server whose gamemode has never been read gets no
warning.

**Pacing.** Every message the send makes — command, `confirm`, `n` — waits at
least **1 s** after the previous one *and* after Mudae's answer to it, so two
of the macro's messages never land back to back. Each answer's time is written
to the activity log (`$wish …: ticked after 0.4s`).

The steps:

1. **`$dl` only:** read a fresh `$dld`, because the toggles that must flip
   depend on what is on *now*. If it cannot be read, the send stops — flipping
   blind could turn a toggle the wrong way.
2. **`$sdl` only:** send `$sdl` first. `List empty!` means there is nothing to
   clear, so step 3 is skipped and the send starts with `$sdc` — sending
   `$serverenableall` to an empty list gets no answer and would stall the send.
   A list (or no answer to `$sdl`) means clear as usual.
3. **Clear:** send `$eall` / `$aeall` / `$serverenableall` / `$wrall`, wait for the confirm
   question, type `confirm`, and wait for the tick on the clear command.
   Nothing is added until that tick arrives; a ❌, no answer, or no tick stops
   the send. Mudae ticks the clear almost at once — often while `confirm` is
   still being sent — so the wait for the tick starts **before** `confirm` goes
   out, and the reader also remembers recent Mudae ticks so a wait that starts
   late still sees one. Even so, after `$wrall` the tick event did not arrive
   and only a re-fetch of the message found it, after the full 12 s timeout. So
   every tick wait in a send is now a series of **2 s checks**, each ending in a
   re-fetch: a tick the gateway never delivers costs about 2 s, not 12.
4. **Add** each command in order (the 4,000-character plan if the user ticks
   *Nitro*), waiting for each tick. A ❌ stops the send. When Mudae offers to
   trade wishlist slots for more starwish slots, the macro **accepts if the
   wishlist still has room for every wish in the preset afterwards** (size from
   the server's last `$wl` capture; 1,324 − 1,122 = 202 ≥ 168, so yes) and
   remembers the smaller size in case Mudae asks again. `$wl` prints the size
   *after* slots already traded, and the clear hands them back. So a capture
   read with the trade in place counts those slots back first: its starwish
   slots above the offer's limit, at the offer's rate. On 2026-11-08 the
   capture read 240 / 66 starwish, and the offer was 1,260 for +35 from 31.
   That is 1,500 − 1,260 = 240, so yes. Otherwise — or when the
   size is unknown — it answers `n` and stops, saying why, since a missing
   starwish would shift every later insert. The send dialog warns in advance
   when the preset has more starwishes than the server's limit. An add with no
   tick is noted and the send carries on — step 6 is the real check.
5. **Toggles** (`$dl`): flip on the preset's toggles that are off, and flip off
   any that are on but not on the preset. A toggle is not ticked, so the macro
   waits only for Mudae's "… now DISABLED / ENABLED" reply (up to 5 s, then
   carries on) and checks it went the intended way; the wrong way is reported
   with the result.
6. **Check:** read the list back (`$dld`, `$adl`, or the `$wl` capture) and
   compare it with the preset — names (ignoring case), and for `$wl` the order
   and each wish's type; for `$dl` the toggles. The page shows "matches", or
   exactly what differs.

Progress and the result appear under the list.

---



## `$bw` — rolls traded for wish spawns

`$bw N` locks **N of the hour's rolls** and buys a spawn-chance bonus on
wishlist characters in return, so it has a peak somewhere in the middle. The
sweep lives in `macro/bw_calc.py` and is shown by `Advisor › $bw`. It reads four
sheets: `$bonus`, `$wlsz+z!`, `$shop` and (only when `$bonus` could not resolve
`setrolls` for itself) `$settings`. **The macro never sends `$bw`** — the page is
advisory and prints the command to run by hand.

**Net rolls.** `net(bw) = setrolls + bonus − bw − bk`, which is
`$bonus.rolls_per_hour` with the penalties added back and `$bw` re-subtracted.
The sweep runs `bw` from 0 to where the pool empties, `setrolls + bonus − bk`.

**What `$bw` buys**, in percentage points per roll locked:

| `$bw` range | wish | starwish (**extra**, on top of wish) |
| ----------- | ---- | ------------------------------------ |
| 1–5         | +20  | +10                                  |
| 6–15        | +15  | +10                                  |
| 16–100      | +10  | +10                                  |
| 101–200     | +5   | +5                                   |
| 201+        | +1   | +1                                   |

`$bonus` reports the bonus *at the current `$bw`*, so the sweep strips the `$bw`
part out and keeps the remainder as a fixed offset. That decomposition is
checked, not assumed: at `$bw 19` the wish tiers give 290 against a reported
440, leaving **150**; the 2/2 `$bonus` fixture, captured separately at `$bw 40`,
gives 500 against 650 and leaves the same **150**. If the remainder ever comes
out negative the sweep refuses to draw rather than inventing a curve.

`starwish_spawn_bonus_pct` is the **extra a starwish gets on top of the wish
bonus**, not the total. Mudae closes that bullet with the combined figure —
`(= 1,315%)` on the fixture, matching `650 + 400 + 265` — which the parser now
stores as `starwish_spawn_bonus_total_pct` purely so the two fields can be
checked against Mudae's own sum.

**Spawn chance** is a character's weight over the whole pool's:

```
weight     = 1 + (wish or starwish bonus + the row's perk-1 +N%) / 100
pool       = base pool + Σ (1 + that character's bonus / 100)
p(char)    = weight / pool
```

Note the asymmetry: perk 1 is in the **numerator only**. It raises its carrier's
share of the pool rather than enlarging the pool — it shifts spawn chance toward
the character, it does not add characters to roll against. Counting it in the
denominator as well put the model 25x further from `bwcalc`'s published table
(1.6% mean error against 0.06%), which is how the convention was settled.

**Base pool** is every rollable character *outside* the wishlist. It follows the
server's game mode and disable lists, nothing in the app derives it, and it is a
user input defaulting to 2,000. It matters: across pools from 500 to 20,000 the
optimum moves from `$bw` 12 to 30. It also flattens — on the live wishlist the
current setting of 19 stays within 2.5% of the peak across that whole range, so
the peak is worth more than the absolute keys/hour, exactly as Colblitz says of
their own `bwcalc`.

**Keys per spawn** is three independent chances, so the expectations add:

```
keys = 1                                    guaranteed
     + $bonus.extra_key_wish_chance_pct/100 account-wide
     + perk 4 on that character /100        0, 4, 8, 12, 16, 20, 30
```

**EV** is `Σ_char net(bw) × p(char) × keys(char)`, clipped at the **2,200/hour
key limit** (see *Hourly key limit* above). In practice the cap cannot bind: a
real roll pool tops out near 100 rolls an hour at about 2 keys a spawn, two
orders of magnitude short, so the clip is correctness rather than a live
constraint.

**`$persrare`** is a rarity **multiplier** on characters you already own, worth
`(1 − rᴺ)/(1 − r)` to wish spawn chance where `r` is the claimed share of the
pool. It favours *lower* `$bw`, because a smaller pool makes `r` larger. Its
lowest setting is **1**, which Mudae prints as `none` — multiplying by one
changes nothing, so `none` is a value rather than an absent one, and it is
exactly where the expression above equals 1 and the model is the no-persrare
one. A set value prints as `x2`, `x3`, and so on. N comes from `$ov`; until that
sheet is fetched the page takes a typed default of 1, and when the sheet answers
the typed field goes read-only.

**The base pool comes from `$limroul`.** It is how many *different* characters
the roulette can roll — Mudae's own `Current $limroul: 2,000 $wa, …` — and it
goes into the sweep flat, wishlist included: a wished character is still a member
of that pool. The four roulettes can carry different limits, because setting one
below the server's `$servlimroul` ceiling is itself an unlock, so when they
differ the page asks which roulette is being rolled rather than averaging them.
When they agree there is nothing to choose. This is the input that decides which
`$bw` wins — pools from 500 to 20,000 move the optimum from 12 to 30 — which is
why reading it beats the 2,000 placeholder it replaced.

**The sheet is the default, not a lock.** "Set base pool manually"
(`base_pool_manual`) hands the field back and runs the sweep on the typed
figure even with `$limroul` fetched. `$limroul` reports the server's ceiling as
of the moment it was read, which is not always the pool actually being rolled
against: a read taken before an unlock, a server mid-change, or a deliberate
"what if" comparison all need a number the sheet cannot supply. The typed value
is kept while the sheet is driving, so unticking restores it; the page reports
what is being overridden (`limroul_would_be`) rather than hiding it. A manual
pool also settles the four-roulettes-disagree question, so the page stops asking
for a pick.

**Slash commands are modelled and not applied.** Mudae counts a flat +10% slash
bonus into the wish figure it reports (`source_tags` lists `slash`), but the
macro rolls with the `$` prefix and never receives it, so the sweep takes it back
out — **of the wish figure only**. Slash is a source of the wish line and not of
the starwish line, and a starwish's total is the wish bonus *plus* its own extra,
so it inherits the deduction once; taking it off both offsets docked every
starwish 20 points instead of 10.
`SLASH_ROLL_CAP_PER_HOUR` (1,440/hour, Discord's rate limit, past which
rolls must use `$` and lose the bonus) is defined and unused. If slash rolling is
ever added, both become live in one branch — until then the page says it is not
modelling them. On the live account it moves the optimum by one, `$bw` 18 → 19.

**Three optima, because they peak in different places.** A starwish's bonus grows
faster than a plain wish's, so starwishes stop wanting more `$bw` sooner than the
wishlist as a whole does, and a single selected character sooner still. The page
names all three the way `bwcalc` does — whole wishlist, starwishes, selected
character — rather than picking one and calling it *the* answer.

**Checked against `bwcalc` itself.** Run with slash left on, as Colblitz's own
run was, the model reproduces their published table for the live account to a
mean absolute error of **0.06%** across every column, and lands on all three of
their optima exactly: `$bw` 18 for the whole wishlist (51.7 keys/hour, 33.2% of
net rolls landing on a wishlist character), 15 for starwishes (12.3 keys/hour,
6.8%), 15 for the selected character (0.78 keys/hour, "spawns 1 in 233 rolls").
`tests/test_bw_calc.py` pins that table so a change to the spawn model that
looks plausible but drifts from an independent implementation of the same
published method fails loudly. The residual is a consistent ~0.8 of pool weight
out of ~2,900 — far below the precision of the base-pool guess feeding both.

---



## `$kl` — kakera loots

`$kl N` spends `N` loots of kakera for random rewards; the rarer rewards come
with bigger spends. One loot costs **500** kakera unless the loot value has
been changed, and `N` is capped at **12,000** — so `$kl 12000` spends 6,000,000.
Mudae limits it to one use per **5 s** from `$kl 100` and one per **20 s** from
`$kl 1000`. A bare `$kl` fails; the Kakeraloots profile (rewards so far,
quantity/quality levels, total `$kl` usage) is `$lk`, which the macro does not
read.

The reply is one line per reward:

```
:rollstack: +9,628.8 rolls stacked (Stock: 3,469,817.8)
:morekakera: +1,195,387 kakera
:disablemore: $limroul limits pushed away by 66 $wa, 66 $ha, 44 $wg, 44 $hg
:wishprotect: +5,742 LVL of wish protection!
:bku: +32% bku reset on starwishes
```

Now and then Mudae asks first — `Do you want to spend 6,000,000:kakera:?
(y/n/yes/no)` — and spends only once `y` is sent. A refused attempt (e.g. one
sent inside the cooldown) gets a red ❌ reaction on the command.

`$ku` ends with the account's balance: `Stock: 190,748,290:kakera:`.

**Macro:** the **`$kl`** button in the Run page's Minigames group
(`macro/kakera_loot.py`). The **Kakera loots** card on the preset's Expert page
sets the loot value and the loots per command. It reads the balance with `$ku`,
waits 1 s (see [Spacing commands](#spacing-commands)), then sends `$kl
<batch>` until the next whole batch is unaffordable, keeping the balance locally
as `balance − loot_value × batch + refund`. The refund is the `:morekakera:`
line, about 20% of the spend on average; no other reward is tracked. A smaller
last batch is never sent. Batches are spaced by Mudae's cooldown plus a second.
The confirm prompt is answered `y` only when its amount is the batch cost —
anything else means the preset's loot value is wrong, so it answers `n` and
stops. A ❌ or a missing result re-reads `$ku` (a missed result may still have
spent) and retries once after the cooldown; a second failure in a row stops the
run. Clicking the button again mid-run stops it after the batch in flight.

**Automatic `$kl`.** The preset's Expert › Kakera loots card can run the same
loop without a click (`kakera_loot.auto`), in one of two modes
(`kakera_loot.auto_mode`), each at its own moment
(`RollCycleEngine._maybe_auto_kakera_loot`):

- **Once a day** (`daily`) — the whole balance, once per UTC day, as one of the
  **start-of-day steps**: right after the day's minigames and **before any of
  that day's rolling**. That is the top of the hourly cycle (after `$tu`,
  `$p`/`$daily`, perk 8/9 and minigames, before the force-divorce step and the
  rolls), or the reset wake when the day turns over while the macro waits for
  rolls. It leaves that hour's rolls at least **10 minutes** before the next
  reset (only **90 s** when it runs during the wait, since rolling resumes after
  the reset anyway); a run cut short carries on at the next cycle, still before
  the rolls. "Done today" is kept in the account's daily record
  (`daily_resets › kakera_loot`), so a restart does not spend twice.
- **Every hour** (`hourly`) — after each roll session, just before the wait for
  the next rolls reset, which spends only what came in since the last run: a
  few `$kl` an hour instead of many at the start of the day. Stops 90 s before
  the next reset.

Both run in the **hourly** and **force-divorce** modes (they are the same loop)
and **never in `$us` mode** — the reset wake is shared with `$us` waits, so it
checks. The runner skips a batch whose cooldown and reply would not fit in the
time left, and nothing starts with less than a minute to spare. A wrong loot
value (the confirm prompt asks for a different amount) switches it off for the
rest of the run. While it runs it is the Run page's `$kl`, so that page's stop
works on it.

A loot result is classified **before** `$bonus` and `$us`: `<:morekakera:`
alone satisfied `is_bonus_response`, so a hand-typed `$kl` result used to parse
as a `$bonus` sheet. A chaos claim's loot lines carry `($k)` and stay a kakera
claim.

---



## Minigames

`$ohu` reports daily uses left / stored for `$oh`, `$oc`, `$oq`, `$ot`.
**Play all minigames** queries `$ohu`, then spends `$oh` / `$oc` / `$oq` / `$ot`.
`$ot` also keeps its own **Play $ot** button for an on-demand single play.
Extra `$oq` / `$ot` from perk 10 on the first `$oh` of the day are counted and
play-all spends both.
Playing a game with no uses left gets
`You don't have enough $oh for today. Time to wait before the refill: 3h 08 min.`
(`$oc` / `$oq` / `$ot` in place of `$oh`); the activity log reports
out of minigames instead of a grid timeout.

Each finished `$oh` / `$oc` / `$oq` / `$ot` writes one row to `data/minigame_log.json`
(Statistics → Minigames): the 5×5 after the final reveal, clicks in order,
whether we hit red/rainbow, and **base SP** from `SPHERE_BASE_SP` — not the
chat `+N`, which includes bonuses. `$oq` hunt uses MIXED (`P(purple)+0.1×Gini`).

### `$oh` — sphere spawn rates

Per-cell spawn chance on an `$oh` grid, from Colblitz and **confirmed against
96 logged boards** (2,317 revealed cells). "Logged" is each colour's share of
all 25 cells:


| Colour          | Base SP | Published | Logged | On click                        |
| --------------- | ------- | --------- | ------ | ------------------------------- |
| Rainbow (`spW`) | 500     | 0.04%     | 0.04%  | extremely rare                  |
| Red (`spR`)     | 150     | 0.22%     | 0.21%  |                                 |
| Dark (`spD`)    | ~104    | 1.46%     | 1.17%  | transforms into a random sphere |
| Orange (`spO`)  | 90      | 0.97%     | 0.88%  |                                 |
| Light (`spL`)   | ~76     | 2.96%     | 3.12%  | breaks into component spheres   |
| Yellow (`spY`)  | 55      | 2.57%     | 2.79%  |                                 |
| Green (`spG`)   | 35      | 7.88%     | 7.21%  |                                 |
| Teal (`spT`)    | 20      | 23.48%    | 21.83% | reveals 1 covered cell          |
| Blue (`spB`)    | 10      | 54.49%    | 55.38% | reveals 3 covered cells         |
| Purple (`spP`)  | 5       | 3.93%     | 3.92%  | **free** — always click first   |


The table sums to **98%**. The missing **2% is an** `$oc` **spawn**: it is
indistinguishable from an unclicked cell, so it can only be hit by luck and
stays `spU` on the logged board. That is confirmed — across 94 completed
games the leftover unrevealed cells run at **2.13% per cell**, matching the
2.00% residual. Both the rates and this residual are pinned by
`tests/test_minigame_log_models.py`.

**Reveal mechanic.** Clicking a blue exposes **3** more covered cells and a
teal exposes **1**, and the targets are **uniformly random, not adjacent**
(586 logged unveil events: 26.8% land next to the clicked cell against
24.0% expected by chance). Position therefore does not matter, which is
what licenses a counts-based DP rather than a positional one. The macro
never clicks an already-revealed blue or teal, so it only ever triggers this
via a face-down that turns out to be one.

**How the macro plays it** (`macro/sphere_game.py:choose_oh_click`, changed
2026-12-28):

1. Take any revealed purple; it is free.
2. A covered cell is worth about 24 SP plus its share of the hidden `$oc`: half
   of all boards have one and its game pays 344.7 SP, so 12 more with 15 cells
   covered. Once the `$oc` is found that share is gone.
3. Count the revealed spheres worth more than that. While there are fewer of them
   than clicks left, click a random covered cell. They stay on the grid, and a
   blue or teal found first can unveil something better.
4. Then take them, dearest first, by what they really pay (`_OH_CLICK_VALUE`;
   dark's 104 beats orange's 90, unlike in `SPHERE_VALUE_RANK`).
5. A revealed blue or teal is only clicked when nothing is covered any more.
   `macro/oh_solver.py` shows a covered cell always beats them.

Before that it took every revealed green or better first and never went for the
`$oc`. Both rules on 158 real boards, with random starting cells and 100 plays
each (`scripts/oh_bakeoff.py --from-log data/minigame_log.json`):

| Uncovered at the start | Before | Now | `$oc` found |
| --- | --- | --- | --- |
| 1 (fresh account) | 182.9 | 186.1 | 10% → 12% |
| 5 | 205.1 | 212.3 | 11% → 14% |
| 7 | 215.2 | 225.4 | 12% → 17% |
| 10 (every upgrade) | 231.8 | 251.6 (+19.8, t = 5.3) | 12% → 23% |

The 24 is not sensitive: 16 to 38 all score within 3 SP of each other. Single
games vary more than before, and the spheres alone pay a little less at 10.
A bought upgrade uncovers one more cell at the start; the log line `grid ready`
now says how many were.

**An `$oc` spawn is invisible.** It renders as `spU` even after being unveiled,
so it cannot be aimed at, only made likelier by clicking covered cells.

**The `$oc` grant scales with the `$oh` multiplier.** An `$oh` played as
`$oh 4` spends four uses and multiplies its rewards, the `$oc` grant
included, and Mudae writes the whole amount on one hidden-sphere line:
`<:spU:…> **+4 $oc**`. The number is the count of uses, not spheres — the
same amount slot a coloured line uses for SP, which is why
`total_reward_from_content` skips `spU` lines. `macro/sphere_game.py`
reads it with `oc_grants_from_content` / `new_oc_grants` and passes it to
`classify_oh_click(oc_grants=…)`; play-all then adds it to the `$oc`
budget. Counting the *lines* instead (what the macro did until this was
found) banks one use out of four and silently drops the rest.

### `$oq` — the world model, validated

The 12,650 enumerated purple placements (`macro/oq_worlds.py`) were checked
against 64 logged boards: every board has exactly 4 mines, every non-mine
cell's colour equals its adjacent-mine count (0 mismatches in 1,344 cells),
every real placement appears in the enumeration, and per-cell mine frequency
is consistent with the uniform prior the solver assumes (χ² = 16.7, critical
36.4). The model is exact.

One caveat on its *scoring*: once 3 purples are found Mudae auto-reveals the
4th, and **12.5% of the time it is a rainbow (500 SP), not a red (150 SP)** —
7 of 56 logged auto-reveals. The world model cannot tell which, so the replay
paints it red and `avg_base_sp` understates real SP by ~38/game. Use
`avg_base_sp` to compare two policies (the offset is shared) and
`avg_base_sp_rainbow_adjusted` to compare against live play.

### `$oc` — the geometric model, measured

`$oc` (`macro/oc_solver.py`) hunts red by geometric compatibility and never
enumerates full boards. **On 100 fully-revealed logged boards the geometric
rules hold exactly**: zero violations, the true red always survives
`constraint_red_candidates`, and every board is exactly 1 red / 2 orange /
3 yellow / 4 green with red never at the centre. The long-standing caveat
that the published generator "disagrees with Mudae for some red positions"
did not reproduce — the constraint layer can be trusted.

What is *not* determined by the rules is which eligible cell gets which
colour. Measured over those 100 boards:


| Region (relative to red) | Colour mix                            | True EV |
| ------------------------ | ------------------------------------- | ------- |
| orthogonally adjacent    | orange 63%, **green 22%**, teal 15%   | 67.6 SP |
| on the diagonal          | yellow 64%, teal 36%                  | 42.4 SP |
| same row/column only     | green 68%, teal 32%                   | 30.2 SP |
| everything else          | blue 97%, (centre yellow) 2%, teal 1% | 11.0 SP |


Two things fall out of this. **Greens do sit on orthogonally adjacent
cells** (22%), so the orange and green regions genuinely overlap — a cell
next to red may be orange, green or teal. And the **centre** is an ordinary
cell: yellow 23%, green 16%, orange 8%. It is only special in that red is
never there.

Once red is known the solver spends leftover clicks by
**remaining-need-aware** EV rather than a fixed orange→yellow→green
priority: a region already fully found (e.g. both oranges) stops looking
like it might still pay off. With `clicks_left <= 3` hunting also widens
its "guess red directly" threshold from `≤2` candidates to `clicks_left`,
since brute-forcing that many candidates is guaranteed to land on red
before the budget runs out.

**Honest scale:** replaying the 100 logged boards, this is worth
**+1.25 SP/board (335.80 vs 334.55), t = 1.41 — not significant**, and it
changes the play on only 2 boards in 100. Confirming an effect that small
needs ~200 boards. Score it with
`scripts/oc_bakeoff.py --from-log docs/minigames_to_use.jsonl`, which
replays real boards and reports paired deltas with a t-statistic; the
default synthetic mode is calibrated against the table above but is still
a model, so confirm anything important against the log.

### `$ot` — battleship, and why the fleet is known up front

The grid message states the whole rule set, including the fleet size:

```
You can click 4 times on the buttons below (2 minutes).
All colors are free (they don't consume clicks) except for the blue spheres
Identical colors follow one another on the same row or column. For example,
there is a line or a column having ALL the green spheres following one another.
Spheres to find: teal = 4, green = 3, yellow = 3, rarer spheres = 2.

Number of different colors: 6
```

Ships are straight contiguous runs and may touch. Teal (4), green (3) and
yellow (3) are always present; **`Number of different colors: N` means
`N − 4` length-2 ships** — always orange, plus `N − 5` rares drawn from
light / dark / red / rainbow. Which rares is not stated, only how many.
Every cell pays its usual `SPHERE_BASE_SP`, blue included at 10 SP; light
and dark use their measured means (76 / 104), as in `$oh`.

| `N` | 2-ships | ship cells | blue cells | fleet placements |
| --- | ------- | ---------- | ---------- | ---------------- |
| 6   | 2       | 14         | 11         | 597,408          |
| 7   | 3       | 16         | 9          | 1,890,960        |
| 8   | 4       | 18         | 7          | 3,082,032        |
| 9   | 5       | 20         | 5          | 2,485,616        |

**Only blue costs a click**, and the budget is 4.

#### Extra Chance — the hidden rule

A blue ends the board **only when it is the 4th-or-later blue *and* at least
5 non-blue cells have already been clicked.** Below 5 hits the blue is
granted instead, tagged `(Extra chance)` in the reward line, and play
continues — repeatably. That is why a perfect game is *8* Extra Chances:
11 blues on a 6-colour board, minus the 3 that were never fatal anyway.

Hits are counted at the moment of the blue click. Crossing 5 hits on a ship
cell arms the ending without triggering it; the **next blue** is what ends
the board.

Confirmed by the ten games of 2026-08-30, which split cleanly:

| games | ship hits at the 4th blue | what Mudae did |
| ----- | ------------------------- | -------------- |
| 9     | 6, 8, 10, 10, 12, 13, 14, 16, 16 | locked the grid and revealed the board |
| 1     | **3** | left the grid clickable |

The macro was still stopping itself at 4 blues, so on that tenth board it
walked away from a live game with 18 cells unclicked — which is why that row
in `data/minigame_log.json` is full of `spU`. `macro/ot_solver.ot_game_over`
now owns the rule, `EXTRA_CHANCE` switches it, and the old reading is kept so
`scripts/ot_bakeoff.py` can price the difference.

**This inverts the game.** While hits are under 5 *nothing* can end the
board: blues are free and the four ship hits are the scarce resource. Clear
the blues and every remaining cell is a certain ship, free forever — the
whole 25. The old rule made "click any `P(blue) = 0` cell" strictly
dominant; the new one makes it a mistake while the phase is live, because a
certain ship stays collectable afterwards but the hit token does not come
back.

The solver does not enumerate those millions of placements. A configuration
is a (teal, green, yellow) triple — there are only **5,520** legal ones —
plus a set of disjoint dominoes on what is left, and the dominoes are
*counted* by a memoised DP rather than listed. Per-cell marginals come from
one identity: the configurations that leave cell `c` empty are exactly the
packings of the free region **without** `c`. Exact, and 0.28s from a cold
cache falling to ~0.002s once three cells are known.

#### The policy — two phases

*While Extra Chance is live* (`hunt`): hold the certain ships back and score
`ev(c) + 600·P(blue at c)`, chasing the blues that can never be clicked
safely later.

*Afterwards*: every certain ship is free, so harvest first, then probe by
`ev(c) − 60·P(blue at c)` — the same expression with the opposite sign. Once
the budget is spent but the board is still alive, only certain ships are
safe, so the harvest does all the work and the probe only runs when nothing
is certain at all. Scoring that last probe by what it *unlocks* was tried and
still loses (968.1 vs 971.1 on the real boards), so `lookahead` stays a dead
end everywhere.

The two halves have **different boundaries**, measured on 120 generated
boards per colour count per generator (uniform / sequential, paired t vs the
old solver):

| `N` | blues | deferring only | + blue bonus (600) |
| --- | ----- | -------------- | ------------------ |
| 6   | 11    | +129 (t 3.7) / +142 (t 2.3) | **+176 (t 4.0) / +206 (t 3.9)** |
| 7   |  9    | +109 / −7 | **+219 (t 2.6) / +15** |
| 8   |  7    | +30 / −56 | −46 / −111 (t −2.6) |
| 9   |  5    | −15 / +13 | −118 (t −3.7) / −154 (t −3.9) |

Deferring is on everywhere: a clear win at 6 colours under both generators
and never significantly negative anywhere. The bonus is on only at 6–7
(`OT_BLUE_BONUS_COLORS`), because at 8–9 there are just 5–7 blues, the four
ship hits run out before the hunt lands one, and the budget is better spent
resolving the board — `--sweep-blue-bonus` is negative at every bonus from
150 up on both. Nothing adaptive rescued 8–9 (`K/(5−h)`, `K·(5−h)/5`, and
scaling by blue density all still lost). With the bonus off, 8–9 is a wash —
the two generators do not even agree on its sign — which is exactly why the
switch exists rather than one global setting.

On the **27 real boards**: **915 SP against the 745.5 those boards actually
paid**, **100.2% of the all-ships ceiling** (blues pay too, so a cleared board
lands above it), **7 of them cleared outright** — **+168.9 SP over the old
solver, t = 3.72**. Only **9.6%** of the total board SP is left unclicked, and
none of it is recoverable by the endgame: on every board that lost SP the
endgame collected *everything* that was certain when the hunt ended. Fixing only the end condition
and keeping the old policy changes *nothing* on these 16, because the old
probe always reaches 5 hits before its 4th blue; it would have saved the
10:45 board, which is not in the set precisely because it was abandoned.

#### Three fixes from Colblitz's solver (2026-12-28)

On the 134 logged boards these took the average from 779 to **814 SP a game**
(+35, t = 2.5), and +50 on generated 7-colour boards (t = 2.8). The table and
figures above are from before.

1. **Impossible boards were counted.** Two touching cells of different colours
   (orange beside light) could still be read as one ship. That hid certain ships
   in 10 logged positions, and in 3 of them the solver clicked something else.
2. **Boards are not equally likely.** Mudae places teal, then green, then yellow,
   then the pairs, each at random among the spots still free. On the logged boards
   that order beats "all equally likely" by 12 nats, about 150,000 to 1.
   `placement_weight` applies it.
3. **The end is played out exactly** (`macro/ot_endgame.py`), once 300 boards or
   fewer are possible. Scoring one click at a time preferred a half-found orange
   to a safer teal that opens three more free cells. In 15 of 111 games that
   ended on a blue, a cell at least 5 points safer was there. If it takes more
   than `NODE_BUDGET` positions, the one-click score decides as before.

A certain ship always goes first once a blue can end the game. Before that (under
5 ship hits) they are held back on purpose, and the log line says `hunt`.

**Which rares** a board has depends on its colour count (`OT_RARE_SETS`, from
[`MUDAE_STATS.md`](MUDAE_STATS.md)): with 6 colours only light or dark.

**What Colblitz still does better:** the opening. It looks up the first clicks of
6- and 7-colour games in large tables worked out beforehand, and uses trained
weights after that; ours scores them with one formula. On boards built in Mudae's
order ours earns about 725 / 1,005 / 1,380 on 6 / 7 / 8 colours, theirs
750 / 1,030 / 1,478.

#### What `$ot` actually pays

`base_value` in the minigame log is `SPHERE_BASE_SP`, and that is **not** the
award. `2 × base_value + 36 × clicks` reproduces 5 of the 10 logged rewards
exactly (`+1202`, `+2770`, `+1404`, `+3940`, `+662`) and is within 3% on 4
more. The per-click term matters strategically — one more click is worth ≥ 56
real SP whatever colour it is — but the multiplier is account-scoped (`$oq`
grids print their own `Multiplier: 3x`), so it stays out of the solver and
lives in `ot_replay.OT_CLICK_BONUS_SP` as a reporting figure only.

Validated against real boards in `tests/test_minigame_log_models.py`: every
logged board is straight-line, matches its declared colour count, and is
reachable by the enumerator; blue clicks all cost budget and ship clicks
never do; and a finished game's last blue always satisfies `ot_game_over`
while the unfinished one does not.

Score policies with `scripts/ot_bakeoff.py` (`--known`, `--from-log`,
`--trials`, `--by-colors`, `--sweep-risk`, `--sweep-blue-bonus`). Because the
bonus wins at 6–7 and loses at 8–9, an aggregate mean averages a real effect
against a real regression — use `--by-colors` for anything you act on.

**`$ot` runs in `PLAYABLE_MINIGAMES`**, the same as `$oh` / `$oc` / `$oq`:
play-all spends it and it starts itself after the daily refill. It was
manual-only (Run page **Play $ot** button, `macro/ot_game.py`) while the
solver was tried against real boards; that measured 100.2% of the all-ships
ceiling across 27 real boards under Extra Chance, so it was promoted. The
button still exists for an on-demand single play.


| Command | What it is                 | Engine                 |
| ------- | -------------------------- | ---------------------- |
| `$oh`   | 5×5 sphere grid            | `macro/sphere_game.py` |
| `$oc`   | Color-matching sphere game | `macro/oc_game.py`     |
| `$oq`   | World / path sphere game   | `macro/oq_game.py`     |
| `$ot`   | 5×5 battleship             | `macro/ot_game.py` + `macro/ot_solver.py` |


---



## Perk 6 (wishlist spawn)

Perk 6 is a 2% chance that rolling the carrier spawns a random wishlist
character. The spawn is a **second embed**, not a spent roll: wishprotected
if unclaimed, **3 omega keys** if already yours.

**How the macro sees it:** the spawn description still ends with
`[SPAWNED BY Name]` (often after `<:spG:…>`). That line is the only
detector (`mudae/parsers/roll.py`). `$setfooter` also prints `🟢` on the
spawn's footer — display only; a green circle must not be read as perk 8
or as the spawn flag. `RollCycleEngine` waits for the follow-up and
handles it without decrementing the roll pool.

Only an **owned** character carries perk 6, so the macro does not wait for a
spawn after an unclaimed roll, nor re-fetch that roll for late kakera / sphere
buttons (none on 4,289 unclaimed rolls logged). About 0.5 s a roll, which is
what lets a small account's ~20 rolls fit inside the 45 s claim timer.

**Unclaimed spawn / wishprotect:** the spawn can be an unclaimed wishlist
character. A `$shop` upgrade makes that claim **free once per day**, shown
as a **green** Discord button (`style=success`) with the `:free:` emoji.
That is a claim *button* — click it; do not fall back to a reaction just
because kakera buttons are also on the message. `free_claim` on the parse
means: claim immediately, even on cooldown, and **do not spend** the
ordinary claim slot.

---

## Perk 8 (daily kakera budget)

Perk 8 marks some characters and grants a **daily kakera-click budget**
(40 clicks, `$ohu8`). The flag is consumed after the first roll of the day,
so leftover clicks expire at **UTC midnight**. The macro can enter **budget
mode**: spend those clicks on perk-8 characters first (**Prioritize perk-8**,
`perk_8_priority`, default on). Bypass colours (default purple; often also
red/rainbow) still click on everyone else without using the 40; on a perk-8
character they **do** use a slot. Purple is free power on every roll. Once
the 40 are used or the roll pool is under 10, treat remaining rolls with
the main colour list — after 40 Mudae no longer marks them as perk 8.
With priority **off**, perk-8 colours still apply but other rolls are
not skipped. Full click-order rules:
[Kakera reaction rules](#kakera-reaction-rules).

**How a perk-8 character is recognised:** `$setfooter` must be on, and the
footer must still show `⚡/2` (half power). That is the only active-perk-8
mark; the parser still accepts the old `💎/2` from earlier captures. After
the daily 40, Mudae drops `/2` and shows **double spheres** (doubled perk-5
payout). That character's perk 8 is **spent** — treat the roll as a normal
character (main colour list, full click cost, does not use the 40). A lone
`🟢` is perk 6, not this. Without a footer the roll is treated as a normal
character.

**Smart kakera** (`macro/smart_kakera.py`, Presets › Kakera, off by default)
replaces the colour lists, perk-8 budget, power reserve and low-power override
while it is on. They stay saved.

- Every button is valued with `kakera_value.expected_value` for its own roll, at
  the event and premium the payouts show. A doubled chaos counts twice, and
  chaos gets 8% more for the free kakera it goes on to give.
- **Power has a price per 1%**: the last 4 days' buttons scaled to 72 hours,
  against the bar, regeneration and `$dk` of those 72 hours, less what the
  perk-8 clicks will need. A normal button is clicked when it earns more per 1%.
  Within 3% of the price, it is clicked while the bar is ahead of a straight
  line down to the next `$dk`.
- **Perk-8 clicks** use a table like perk 9's: buttons still to come today (from
  `$ohu8`'s pool and the rolls normally made in the hours left) against clicks
  left. A button is clicked when it is worth more than saving the click.
- **Which days count** (2026-12-28): days with under a quarter of the usual rolls
  (the median day kept, of 15) are skipped, because after short test runs the
  price came out too low and power went too cheaply. Replayed over 17 pairs of
  full days after four short ones: 16.8-19.5M a day before, 21.5M after, the same as
  with no short days. When an account really goes quiet, it earns about 12% less
  until quiet days are the usual. A day already busier than the average raises
  the forecast at once.
- The price itself is right: scaled by 0.6-1.35 it earned less at every pace, and
  planning 1-5 days ahead or from 2-7 days back made at most 3% difference.
- The plan is remade every 30 minutes, and whenever the history has grown by a
  quarter. Until an account has shown 50 buttons, typical colour rates fill in.
- Without `$bonus` nothing can be valued, so the colour lists are used. Without
  perk 8 or `$shop`, those parts do nothing.
- What it leaves for power or a perk-8 click goes to the alts. "Never click"
  colours do not. `$us` keeps its skip and its colour list, except
  that the list doesn't hold on perk-8 rolls (each character has perk 8 once a
  day, so a blocked button there is lost); only the colours
  clicked there count in the forecast, and power costs the same there.

**Power /** `$dk` **reserve** (`macro/perk8_power.py`) is optional on the perk-8
budget panel. Off keeps the old click and `$dk` rules. On keeps enough bar

- `$dk` that a full perk-8 dump is still payable in the first N hours
**after UTC midnight** (the daily reset; default 4h). Unused perk-8 clicks
expire at midnight, so they always get power and `$dk` first — that is not
a separate setting. After 40/40, chaos kakera still click unless *this*
spend would make the next day's post-reset burst fail; `$dk` on those
reacts only if a new use is in hand by midnight (typical cooldown **20h**).
Purple stays free. Costs assume a chaos key (7.5% perk-8, 15% normal).
N hours is a capacity floor, not a cutoff — slow perk-8 keeps rolling
until 40/40 or reset. The Run page shows the live saver state while the
toggle is on.

**The local click count is a stand-in, and Mudae is the authority.** Between
`$ohu8` queries the macro counts its own paid clicks
(`counts_toward_perk8_budget`), which drifts whenever a click's outcome is
uncertain — the click can land even though the wait times out. That forces a
live `$ohu8` resync rather than a guess. Chaos **free kakera** need none: Mudae
does not count them toward the 40 (7 of them on 2026-12-27, none in the three
`$ohu8` readings around them). (The uncertain-click resync
was briefly narrowed to perk-8 characters only, which showed up as the Run page
reading 39/40 against Mudae's 40/40 for a whole day.)

State is persisted on the **channel profile** (`daily_resets.perk8`) so a
restart does not re-query until refill. Minigame uses (`daily_resets.minigames`)
skip `$ohu` / play-all until refill. Perk 9 click counts (`daily_resets.perk9`)
are restored for the Run tab; sphere reacts do not skip at the cap — Mudae
stops spawning those buttons.

**Minigames start themselves at exactly two moments: when the hourly macro is
started, and at the UTC daily reset.** Every other play is the user's to
trigger from the Run page. This is a deliberate limit, not a consequence of
when uses happen to be available: uses accrue all day — a chaos capture grants
a `$oc`, perk 10 grants `$oq` / `$ot` on an `$oh` board — so there is almost
always something spendable, and `RollCycleEngine._maybe_play_daily_minigames`
is reached from every hourly cycle and every scheduled wake. It gates on
`_minigames_played_for_day` so those extra opportunities pass without playing.
Anything left unspent waits for the next reset batch rather than being spent at
the first opportunity that notices it.

There is deliberately **no** hold-off in the closing minutes before the reset.
The daily allowance is use-it-or-lose-it — the refreshing set is forfeited at
midnight, while bonus uses (chaos grants, perk 10) carry over — so a macro
started late in the day should spend as much as it can before the reset rather
than wait for it.

---



### When the perk-8 count goes stale

The macro's perk-8 tally is a **belief**: `$ohu8` sets it, and after that only
the macro's own clicks move it. `macro/rule_eval.py` then *spends* that belief —
while it says clicks remain, every paid non-perk-8 roll is skipped so the slots
are saved for perk-8 characters, which are half price.

Reported 2026-09-07, with this stored record:

```
last_clicked: 38 / 40   clicks_exhausted: false
refill_at: 2026-09-08T00:00Z    updated_at: 2026-09-07T03:01Z
```

Mudae was at 40/40. Two clicks the macro never counted left it holding slots
that no longer existed. `should_query_ohu8_on_refill` re-asks only on
**exhaustion** or a **passed refill** — neither of which a merely wrong count
trips — so it could not learn otherwise for the ~21 hours until midnight. The
default bypass colour (purple) costs no power, so nothing drained the bar: power
pinned at its cap, two `$dk` went unspent, and no paid kakera was clicked all
night. At 20%/hour regen and ~15% a chaos-key click that is roughly 1.3 clicks
an hour thrown away, plus the ~10 clicks' worth standing in a full bar.

**The fix is in two halves, and the first matters more.**

*Fail open.* Hoarding a slot is free only while the bar has room to fill. At the
cap the wait costs regen every minute, and if the belief is wrong nothing will
ever spend it — so a **pinned bar** (within one paid click of the cap) hands the
decision to `_filter_perk8_power_reserve`, which reserves exactly what the
remaining perk-8 clicks need and no more. `macro/perk8_power.bar_is_pinned`.
This makes the failure survivable whatever caused it.

*Ask again.* `macro/perk8_recheck.py` names three things a wrong belief looks
like from inside the macro. Each is a reason to **ask**, never an answer — they
all end in one `$ohu8` and Mudae's number wins:

| Reason | Fires when |
|---|---|
| `final_notice` | Mudae printed `($op 8) … for today` on a kakera claim — its own announcement that the day's last perk-8 click just happened. Checked even at a believed zero, since confirming is how the flag clears |
| `perk8_silence` | No perk-8 character seen for **2 hours** while clicks are still believed left |
| `power_pinned` | The bar has been at its cap for **10 minutes** while clicks are still believed left |

The last two are skipped at a believed zero: that is the safe direction to be
wrong in, because it spends rather than hoards.

**`($op 8)` alone is not the announcement** — that tag rides along on every
perk-8 bonus line. `mudae.parsers.kakera.is_perk8_final_click` anchors on the
tag *together with* "for today", because the sentence between them is custom
emoji that does not survive as text.

## Perk 9 (daily sphere-button budget)

Perk 9 adds **sphere react buttons** on characters you have rolled today.
Each click consumes one slot from a daily budget (shown on `$ohu9` as
`6/20 buttons clicked` in the shared minigame header). The macro tracks
this as **clicks used / cap** on the Run page. The cap is
`10 + perk9_extra_clicks` from the run channel's `$shop` (fallback **20**).

- Query with `$ohu9` — same layout as `$ohu8` / `$ohu`: minigame
counts, refill timer, `buttons clicked`, megasphere stock line, then
`(Perk 9) Rolled today: 44/154` and the list of characters rolled.
- Sphere buttons on those characters are **perk 9 spawns**; after the budget
is used, no more spawn until the daily refill (same window as `$oh` /
sphere stock).
- **Megasphere** (`spM`) on a roll is a free bonus, not a perk 9 click —
the Run counter ignores it.
- The macro increments by one on each confirmed **sphere button click**
(`MessageKind.SPHERE_CLICK`, excluding `spM`). `SphereReactionRules.types_allowed`
still governs which colours to click. After the daily budget is used, Mudae
stops spawning the buttons — the reactor does not add its own skip.
- **The budget belongs to one (account, channel) pair**, like every other daily
allowance, so nothing about it may be counted across scopes. `daily_resets.perk9`
is already stored that way, and the two reads that rebuild the Run panel from
`sphere_log` — `sync_perk9_clicks_from_log` for the counter and
`recent_perk9_click_colours` for the clicked row — filter on
`AccountState.run_channel_id` as well as the recording account. Counting the whole
log made a switch to a fresh server open part-way through a budget it had not
touched. Everything else the panel tracks per channel (spawns seen, spawns at the
last `$ohu9` sync, regular rolls, the pool line, the colour history) is dropped by
`AccountState.clear_perk9_channel_tracking()` on a switch; `perk9_hazard` is not,
because the learned rate describes the account's rolling, not the channel.
- **Dark and light pay out as another colour.** Dark prints
`<:spD:…> turns into <:spW:…>` and then pays on the next line under `spW`;
light prints `:spL: breaks down into :spB: + … => +312`. The sphere that was
clicked — the one that spent the perk-9 slot — is the **source**, so
`parse_sphere_click` takes `sphere_type` from the transform header and records
the outcome separately as `sphere_resolved`. Reading the payout line instead
made the Run panel and the sphere log claim a rainbow was clicked, and the two
disagreed depending on whether the newline survived. `SPHERE_TRANSFORM_EMOJIS`
in `mudae/constants.py` is the set that behaves this way; the same rule already
applied to `$oh` via `classify_oh_click`.



### Adaptive threshold (`perk_9` budget mode)

`SphereReactionRules.budget_aware` (Presets → Sphere reaction, default
**off**) replaces the static colour list with an expected-value decision, so
the same preset is right on a light day and a heavy one. Implemented in
`macro/perk9_threshold.py`; `macro/rule_eval.py` only reads a prebuilt
context, `macro/sphere_reactor.py` builds one per roll.

```
EV(colour) = (base_sp × (1 + double_chance) + additional_spheres) × (1 + shop9)
V(0,c) = V(r,0) = 0
V(r,c) = Σ freq(colour) × max( EV(colour) + V(r-1,c-1),  V(r-1,c) )
click   iff  EV(colour) ≥ V(r-1,c) − V(r-1,c-1)
```

`r` is **perk-9 spawns still expected today**, `c` is clicks left in the
daily cap. `double_chance` / `additional_spheres` come from `$bonus`
(`sphere_double_chance_pct`, `additional_spheres`), `shop9` from `$shop`
(`perk9_sphere_value_pct`) — all via `macro/sheet_caps.py`. The bar falls as
spawns run out and reaches **0** once `r ≤ c`: unused clicks expire at the
UTC reset, so the last ones are worth spending on anything. Megasphere skips
the gate (free, spends no slot).

In budget mode the bar **replaces** `types_allowed` rather than narrowing it,
and the Presets colour list is greyed out to say so. Filtering first is what
made clicks expire: a typical list omits `spB` and `spT`, five spawns in six,
so almost nothing the bar would have cleared at the end of the day ever
reached it. With the toggle off the static list is still the only gate.

Base SP and spawn rates default to Colblitz's published p9calc table
(138,925 observed rolls) and are **editable per colour in the preset**
because the sample is still being re-measured locally:


|         | `spB` | `spT` | `spG` | `spY` | `spL` | `spO` | `spD` | `spR` | `spW` |
| ------- | ----- | ----- | ----- | ----- | ----- | ----- | ----- | ----- | ----- |
| Base SP | 10    | 20    | 35    | 55    | 75.9  | 90    | 104.5 | 150   | 500   |
| Spawn % | 59.58 | 24.10 | 7.88  | 2.67  | 2.98  | 0.99  | 1.45  | 0.31  | 0.04  |


Dark and light have no entry in `SPHERE_BASE_SP` (dark resolves into another
colour, light splits into fragments); the figures above are measured
averages, which is why dark outranks orange here even though
`SPHERE_VALUE_RANK` — which orders `$oh` clicks, not EV — does not.
Frequencies are conditional on a button appearing, so they total 100% and one
unit of `r` is one spawn, not one roll. A preset stores only the colours the
user edited; the rest stay at these defaults. Set a colour to 0 to drop it.

#### Unwished characters hardly turn up (`macro/perk_pool.py`, 2026-12-28)

`$ohu8` and `$ohu9` count every character with the perk, wished or not. The owner
has 169 with 117 wished (69 starwishes). Logged chance per roll of one given
character, since the other 52 were unwished on 10 November:

| | per 1,000 rolls |
| --- | --- |
| a starwish | about 12 |
| another wish | about 2 |
| an unwished one | next to none: 0-4 of the 52 seen a day, even at 7,000 rolls |

So the forecast adds up the three groups, `left x (1 - e^(-rate x rolls))`, for
perk 9 and for smart kakera's perk 8. The rates come from the account's own rolls
(today and the last 4 days with any, in `data/kakera_history.json`), so rolling
without wishes, or wishing different characters, corrects itself. Characters
Mudae counted that the app did not see are taken off the likeliest groups.

Groups come from the saved wishlist (Advisor), so fetch it again after changing
wishes. Before 200 counted rolls, all unwished ones are left out and the pace
below is used. With no saved wishlist, and for alts, the whole pool counts as below.

Replayed on 10-12 November and 26-28 December with random sphere colours: 10 characters
into a day with 110 still to come, the old forecast said 159 and this one 107.
Perk-9 clicks used went from about 13.5 to 18.7 of 20, and SP up 20%. For perk 8
the effect is small (0-2% more kakera), because there the price of power decides,
not the clicks left.

#### How many spawns are still coming (`r`)

`$ohu9`'s `(Perk 9) Rolled today: 44/154` (`parse_perk9_rolled_pool`) gives a
hard ceiling — the pool cannot spawn a character twice — but it is *not* a
forecast: the tail of a pool is effectively unrollable, so `pool − rolled`
plateaus, never falls to `c`, and the "bar → 0 at the end of the day" promise
above never fires. Rolling samples the pool without replacement, so the arrival
rate decays as the pool empties:

```
rolled(k) = pool × (1 − e^{−h₀k/pool})
r         = (pool − rolled) × (1 − e^{−h₀ · rolls_left_today / pool})
h₀        = −(pool / k) × ln( (pool − rolled_to) / (pool − rolled_from) )
```

`h₀` is spawns per roll — what share of the account's roll space its perk-9
pool covers. It is **measured per account, never shipped as a constant**. One
account's logs fit 0.37, but that number moves with upgrades, pool size and how
popular the pooled characters are; an account with the same 154 characters and
a fifth of the reach sees ~23 spawns a day, and handing it 0.37 is barely
better than the bug. Until an account has measured its own rate the forecast
arm is simply absent and the pool ceiling applies exactly as before.

The rate is learned from stretches of ordinary rolling, bounded by `$ohu9`
replies and by `$us` rolls, and accumulated per calendar day
(`record_hazard_interval`), then averaged roll-weighted over the trailing
`PERK9_HAZARD_WINDOW_DAYS` (14) — "the last 2 weeks", so an upgrade is
reflected within about that long instead of lingering for months.

**`$us` rolls are excluded.** They spawn perk-9 buttons like any other roll,
but a drain can clear a large slice of the pool in half an hour, and counting
that as the account's normal pace would inflate the estimate for every later
day. A `$us` roll therefore ends the stretch being measured and the next one
starts from the post-drain `rolled`: the depletion it caused is respected, its
rolls are not counted. (Charging its characters to ordinary rolls instead would
roughly treble the rate — `scripts/perk9_bakeoff.py --with-us-burst`.)

`expected_daily_opportunities` still overrides everything when set. Without any
signal at all the context is `None` and the static filter applies.

`rolled` is day-scoped: the pool refills at the reset, so `rollover_perk9_if_needed`
clears it along with the click and spawn counters, and `rolled_synced_at` records
when `$ohu9` last read the line. That is deliberately **not** `updated_at` —
`$ohu` and `$ohu8` merge into the same record for the click counter and the
refill but carry no perk-9 roll line, and treating their stamp as freshness both
suppressed the `$ohu9` due after the reset and passed yesterday's count off as
today's.

#### The last hour (`PERK9_SPENDDOWN_MINUTES`)

Inside the last 60 minutes before the UTC reset the bar is forced to **0** and
any sphere is worth a leftover click, because a click saved past the reset is
worth nothing. This is deliberately independent of `h₀`, `r` and the value
table — it is the one guarantee that holds no matter how wrong the forecast is.

### `$ohu9` timing (`macro/perk9_runtime.py`)

Same shape as perk-8's `$ohu8` runtime — it is **not** sent every roll
session. `Perk9Runtime` sends it:

- once at session start (and on a refresh deferred while the gateway was down),
- when the refill deadline has passed or the record is from an earlier UTC day,
- after a sphere click whose `SPHERE_CLICK` confirmation timed out — the click
may have landed, so the count could be short,
- once when the local count first reaches the cap, to confirm before standing
down until the refill.

Between those, counts are tracked locally: every paid sphere button on a roll
is one spawn (`record_perk9_spawn`), every confirmed click bumps the used count
and appends its colour (`record_perk9_click_emoji`). A reply re-syncs both —
clicks via `merge_click_count` (catch up when Mudae is ahead, tolerate a 1–2
click lag, rewind a stale local count) and spawns via `merge_spawn_count`
(Mudae's `Rolled today` keeps rising after the budget is spent because it counts
rolled characters, not spawned buttons, so the larger number wins).

`$ohu` / `$ohu8` / `$ohu9` share the availability header, so the wait keys on
the `(Perk 9)` line (`is_ohu9_response`) — otherwise an `$ohu8` reply would
satisfy an `$ohu9` wait. The reply parses through `parse_ohu`.

Every Run page shows the live state under Smart saver, fed by
`adaptive_status`: Classic via `Perk9AdaptiveStatus.qml`, and Haul / Console /
Boxed via `RunModel.perk9Adaptive*` in each shell's own idiom, with the sphere
rows shared through `Perk9SphereRow.qml`. It shows clicks used/cap, spawns seen and `Rolled today`,
spawns left, the current EV bar and which colours clear it, when the set opens
up (fewer spawns left) or tightens (fewer clicks left), and the click history
newest-first. Clicks Mudae counted that this session never saw — connecting
mid-day, or a missed confirmation — render as face-down `spU` rather than
implying the history is complete.

Score it with `scripts/perk9_bakeoff.py` (`--tuned-for N` compares against a
single static filter picked for one volume).

---



## Perk 10 (invested spheres)

Perk 10 pays on the **first** `$oh` **of the UTC day**. The grid message can
include a line like:

```
+2 $oq, +1 $ot and +5,600 :sp: from your invested spheres!
```

Older lines omit `$ot`: `+2 $oq and +5,344 :sp: from your invested spheres!`

- **Flat SP** is logged as sphere source `perk10` (Statistics → Spheres),
not as `$oh` minigame earnings.
- Extra `$oq` **/** `$ot` **uses** are stored on that `$oh` session
(`oq_bonus` / `ot_bonus`). Statistics → Minigames → `$oh` shows the
totals. Play-all spends the extra `$oq` (like bonus `$oc` from hidden
clicks). Extra `$ot` is counted in `$ohu` availability and play-all spends it
like any other minigame use.

---



## `$settings`, `$ov` and `$bonus`

`$settings` is the server's **rule sheet**: prefix, claim/roll timers, sniping,
whether claim/kakera/sphere buttons are “recognizable”, game mode, etc. Each
bullet is `label: value ($command)`. Sending `$command` (with args, or
sometimes bare) changes the live server.

`$ov` is the **player's** half of that pair — the same bullet grammar, the same
`($command)` suffixes, describing the account rather than the server, and it says
so itself in its last two lines ("For your unlocked bonuses, see **$bonus**. For
the server settings, see **$settings**"). It is the same everywhere the account
rolls, but it is stored per `(account, channel)` like `$bonus` and `$shop`,
because that is the shape every sheet fetch already files into.

`$bonus` is a **description sheet**, not a list of commands to send. Lines
say *where a bonus comes from* (`$kt`, `$kl`, `$op`, `$shop`, premium,
spheres clicked). Those suffixes are source tags. Sending them does not
edit the sheet.

**A bonus you don't have is not printed.** Without Player Premium the `$dk`
cooldown, `$mk` and wishseries lines are gone, not zero, so a complete new sheet
replaces the stored one. It comes as two messages: the first has rolls per hour,
the last `$oh daily bonus` / megaspheres. Until the last one arrives, the old
values stay underneath (`ServerProfileStore._bonus_with`). No `$dk` line means
the default 20h.

The GUI fetches `$settings`, `$ov`, `$bonus`, and `$shop` onto a channel profile.
Parsers: `mudae/parsers/settings.py`, `ov.py`, `bonus.py`, `shop.py` (catalogs in
`ov_catalog.py` / `bonus_catalog.py` / `shop_catalog.py`). Frozen dumps:
`tests/mudae_sheet_fixtures.py`.

**Where the fetch buttons are.** Each sheet is fetched from the scope bar of
the page that reads it — `$settings`, `$ov` and `$bonus` on Mudae, `$shop` and
`$wl` on Spheres — because the account/server pickers beside the button are what
the command is sent *as*. A fetch does not need the macro to be connected there,
or connected at all: `AppBridge.fetchForScope` hops or stands up a temporary
connection and puts the session back (see ARCHITECTURE.md → "Temporary
connections"). It refuses only while the macro is busy with something a sheet
is not worth interrupting. `App.fetchSettings` / `fetchBonus` / `fetchShop` /
`fetchMudaeWishlist` still exist and mean "for the Run pair".

**Storage is trusted. Most decisions are not yet.** Field-by-field parse tests
cover every `SETTINGS_FIELD_KEYS` value, the `$bonus` meaning keys
(including part 2: power cap, twice-sphere chance, rolls/hour), and `$shop`
OP1–OP10 (perk 9 extra clicks + SP%). Claim / kakera / roll behaviour still
does not read those fields.
`RollCycleEngine.apply_settings_fields` still only copies `settimer`.
Reaction-power max (`kakera_max_power`) and the perk 9 click cap
(`perk9_click_max`) **are** applied from the run channel's stored sheets.

### `$ov` — the player's settings

Read-only in this app, and **never sent on its own**: Fetch `$ov` on the Mudae
page's scope bar is the only thing that asks for it.

**Why it needs its own parser rather than a flag on `parse_settings`.** Three
different lines end in `($rdmimg)` — random images, GIFs/WebP, and custom images
are three toggles sharing one command name:

```
· Random images for rolls: **disabled** ($rdmimg)
· GIFs and WebP displayed when you roll: **enabled** ($rdmimg)
· Custom images displayed when you roll: **enabled** ($rdmimg)
```

`$settings` can identify a field by the command in its suffix because every
command there appears once. `$ov` cannot. So identity is the **key** in
`mudae/parsers/ov_catalog.py`, resolved from the command when that is unique and
from the printed label when it is not. An unknown label under a shared command
falls back to position — they print in a fixed order — and says in a warning that
it did.

Two other shapes the parser handles: `· Private wishes: **n  n  n** ($wishdm)` is
a row of one flag per wish kind and is kept as a list, and `· Character pool
limits: see $limroul` names its command *in the value* with no `($cmd)` suffix at
all, the same shape `$servlimroul` has on `$settings`.

It was also being **misclassified as a claim** before the parser existed: the
sheet is a wall of bold values, and `is_custom_claim` counts bold names. The
classifier now takes `$ov` ahead of the claim heuristics, next to the wishlist
listing, which fails the same way for the same reason.

**`$persrare` is the one field here with consequences.** It is the `N` the `$bw`
sweep takes (see the `$bw` section above), and it was one of two inputs on that
page a person had to type by hand.

It is a **multiplier**, and its lowest setting is one. Mudae prints one as
`none`, because multiplying by one changes nothing — so `none` means `N = 1`, a
real value and not a missing one. A set value prints with the multiplier sign:

```
· Increased rarity for owned characters: **x2** ($persrare)
```

The parser stores the integer and renders it back to Mudae's wording, so the
panel still reads `none` while the sweep runs at 1. That is also why `$ov` is
*offered* by the `$bw` page rather than required: at `N = 1` the correction is
the identity, so an unfetched `$ov` and a fetched one reading `none` produce the
same curve by different routes. Wording it does not recognise is kept verbatim
and converts to nothing, and `bw_advisory` then keeps the typed value and says
so on the page rather than guessing.

**The other consequential line is `· Character pool limits: see $limroul`**,
which is a pointer rather than a value — see below.

### `$limroul` — the roulette's character pool

The sheet `$ov` points at, and the `$bw` sweep's **base pool**. It is mostly help
text; two lines carry data:

```
$limroul 7000 7000 5000 5000
...
Current $limroul: 2,000 $wa, 2,000 $ha, 2,000 $wg, 2,000 $hg
Less popular characters you can roll:
$topwa #2,000 (Global: #3,405) · $topha #2,000 (Global: #5,111)
$topwg #2,000 (Global: #8,083) · $tophg #2,000 (Global: #11,077)
```

- **`Current $limroul`** is how many different characters each roulette can roll,
  the less popular ones having been disabled. This is the figure the `$bw` sweep
  weighs a wishlist against, and it goes in **flat** — the wishlist is part of
  that pool, not something to take out of it.
- **The example command** is the *server's* ceiling, the same numbers
  `$settings` reports as `servlimroul`. Kept so the two can be checked against
  each other.
- **The `$top…` lines** give the rank of the least popular character each
  roulette still reaches, locally and globally. The gap is the server's own
  disable list: local #2,000 sitting at global #3,405 means 1,405 more popular
  characters are off here.

The four roulettes need not agree — a limit *below* the server ceiling is itself
an unlock ("Only Player Premium and kakeraloots/kakeratowers let you use lower
values") — so `Advisor › $bw` takes the pool automatically when they match and
asks which roulette is being rolled when they do not. Never sent automatically;
Fetch `$limroul` is the only thing that asks for it.

### `$bonus` meaning keys needed later


| Key                              | Type | Typical source tag       | Later use                                         |
| -------------------------------- | ---- | ------------------------ | ------------------------------------------------- |
| `kakera_max_power`               | int  | `$kt`                    | Reaction-power cap (wired)                        |
| `power_cost_per_kakera_button`   | %    | —                        | Kakera react budget                               |
| `additional_spheres`             | int  | clicked + premium        | Perk 9 EV flat SP                                 |
| `sphere_double_chance_pct`       | %    | `$kt`                    | Perk 9 EV double chance                           |
| `rolls_per_hour`                 | dict | `$k`/`$kl`/`$kt`/premium | `net`, `sources`, `penalties.bw` / `penalties.bk` (wired: `$bw` sweep) |
| `wish_spawn_bonus_pct`           | %    | `$k`/`$bw`/slash         | `$bw` sweep — spawn weight (wired)                |
| `starwish_spawn_bonus_pct`       | %    | `$kt`/`$bw`/`$tuto`      | `$bw` sweep — the **extra** on top of wish (wired) |
| `starwish_spawn_bonus_total_pct` | %    | —                        | Mudae's own `(= N%)` sum, checks the two above    |
| `extra_key_wish_chance_pct`      | %    | `$kt`                    | Keys per wish spawn (wired)                       |


One `$bonus` bullet is one field. Multi-number lines (`rolls_per_hour`, `oh_daily`, `megaspheres`, `random_kakera`) stay as a single dict instead of flattened keys. Identity is the meaning key, not the suffix — `$bk` on kakera-buttons is not the `$bk` rolls/hour penalty.

### `$shop`

`$shop` is the **ouroperk upgrade sheet** for the connected account (not
server-wide). Discord sends it as Components V2 (Container / TextDisplay /
Thumbnail): empty `content`, empty classic embeds. discord.py-self 2.1
drops those component types, so `mudae/serialization.py` keeps the raw
payload and flattens every `content` field before parsing.

Ten perks, levels 0–10 (`[MAX]` = 10). Continuation lines without a level
tag belong to the previous perk (OP6 omega-key chance, OP8 starwish share,
OP9 sphere-value %).
Stored on the channel profile like `$bonus`, but **keyed by account id**
(`channel.shop_by_account`, `gui/sheet_store.py`) because both sheets describe
the connected account, not the server — storing one per channel let a second
account on the same channel overwrite the first's power max and perk-9 cap.
A sheet saved before that split is read back for the main account only and
flagged `inferred`. Read-only — do not send `$shoprefund`.


| Key                        | Type | Later use                                |
| -------------------------- | ---- | ---------------------------------------- |
| `perk9_extra_clicks`       | int  | Daily cap `10 + extra` (max 20)          |
| `perk9_click_max`          | int  | Daily cap `10 + extra` (wired)           |
| `perk9_sphere_value_pct`   | %    | p9calc `shop9_bonus` (10% per OP9 level) |
| `perk2_megasphere_rewards` | int  | Megasphere planner                       |
| `perk8_starwish_share_pct` | %    | Kakera value model (missing on sheets read before the update) |
| `perks`                    | dict | Full OP1–OP10 current/next values        |


`$oh` / megasphere *values* on `$bonus` stay on `oh_daily` / `megaspheres`.

Unknown `$settings` / `$bonus` / `$shop` bullets become warnings (not silent drops).

**Dangerous** `$settings` **commands:** 16 are **direct toggles**. A bare send
flips the live server (no help text, no confirm). Capture tooling
(`scripts/document_settings_commands.py`) skips them unless
`--include-toggles`, which sends then immediately sends again to revert.
List: `DIRECT_TOGGLE_FIELDS` in `mudae/settings_commands.py`.

`$toggleslash`, `$toggleclaimrank`, `$togglelikerank`, `$toggleclaimrolls`,
`$togglelikerolls`, `$togglensfw`, `$toggledisturbing`, `$togglechildtag`,
`$removecopylimit`, `$togglekakeratrade`, `$togglekakeraclaim`,
`$togglekakeralike`, `$togglekakerarolls`, `$togglewishprotect`,
`$togglewishfree`, `$togglespheretrade`.

`$togglerolls` is **not** a toggle. It only prints help for the three
independent rank-on-roll flags above.

---



## `$p` and `$daily` (account-global)

Neither command is per server. Sending `$p` or `$daily` on any channel
consumes the cooldown for that Discord account everywhere, so each account
picks **one** designated channel on the Accounts tab.


| Command  | Cooldown                                               | Success                                           | Retry copy                                       |
| -------- | ------------------------------------------------------ | ------------------------------------------------- | ------------------------------------------------ |
| `$daily` | 20 hours from the successful send                      | Mudae **tick** on the user message                | `Next $daily reset in 20h 00 min.`               |
| `$p`     | Fixed 2-hour slots from UTC midnight (00:00, 02:00, …) | Pokemon grid / `You won` — results are not stored | `Remaining time before your next $p: 1h 41 min.` |


**Macro:** `macro/account_dailies.py` (timing) and
`macro/account_daily_runtime.py` (switch / send / restore). While connected,
due commands go out automatically, **before rolls**. The monitor switches to
the designated channel (reconnect + retries if the gateway drops), then
restores the Run target. Several accounts with a channel set are handled
one after another (still one Discord connection). `$tu`'s
`Next $daily reset` line updates the stored cooldown so a mid-cooldown
connect does not resend.

---

`$bonus` capture is read-only (`$bonus` once). Do not iterate `($kt)` /
`($kl)` as live commands.

The verbatim `$settings` command-help capture is
`docs/archive/MUDAE_SETTINGS_COMMANDS.md` (gitignored) and
`data/settings_commands_capture.json`. Re-run with `--skip-help` to dump
only `$settings` + `$bonus` text.

---



## Maintenance and outages

Mudae goes down for a reboot every so often. While it is down it answers
**every** command with the same text instead of the reply that was asked
for — `$tu`, `$wa`, `$oh`, anything:

```
Command under maintenance!
(For 3 minutes, reboot)
```

**It has to be recognised before the reply is paired with the command.**
`mudae/parsers/pipeline.parse_mudae_message` matches a Mudae message to the
command the macro just typed (`mudae.commands.resolve_command`) rather than
to the message's own shape, so without a check ahead of that a maintenance
reply to `$tu` was handed to `parse_tu` and came back as a valid-looking but
empty sheet. The hourly loop read "0 rolls, reset passed", sent `$tu` again,
and did that once every three seconds for the length of the outage. The
check is the first thing `parse_mudae_message` does, and
`mudae/parsers/maintenance.py` owns it (`MessageKind.MAINTENANCE`).

**The backoff is the macro's own, not Mudae's estimate.** The parenthesised
window is parsed and logged, but Mudae keeps printing "(For 3 minutes)"
well past three minutes, so it is advisory. `macro/maintenance.py` holds the
ladder — **5, then 10, then 30 minutes** — and once it is spent the macro
stops, on the grounds that three quarters of an hour is not a reboot. A
command that Mudae answers normally resets the ladder, so a second outage
later starts at five minutes again.

`MaintenanceWatch` lives on `DiscordActions`, which every Mudae message for
that account passes through (`feed`), so the outage is noticed whichever
command hit it and every command shares one ladder — an outage first seen on
`$ohu` and then on a roll keeps counting up instead of restarting.
`RollCycleEngine._maintenance_halt` is what waits: it returns `"retry"`
after the pause, `"stop"` when the ladder is spent or the user pressed Stop,
and `""` when there is no outage, so the caller's ordinary failure handling
still applies. It is checked wherever the loops used to stop outright — a
failed `$tu` and a failed roll, in both the hourly and the `$us` cycle.

**A dropped Discord message is not the end of the session.** `404 Unknown
Message` (error code 10008) is treated like the other transient Discord
errors: reconnect, drain the queue, and send `$tu` again. Notification-mode
reconnects that used to stop the farm on the first failure retry with a short
backoff (15s, then 45s) and stop only after three failures. The scheduled
`$p` / `$daily` / minigame wake still defers on a single failure.

**A kakera click with no reply is re-read before it is clicked again.** If
the button is now disabled or gone, the click landed and is counted. A second
click happens only while the button is still enabled. If the message cannot
be read, the existing retry stands. discord.py also waits up to 12 seconds
for an `interaction_finish` event after the click has already been sent, and
raises when that event never comes. The reward message is often already in
the channel by then, so the macro takes that reward and does not report the
click as failed, and it does not press the button again. `$ohu` is sent up to three times before
play-all gives up. A refused `$oh` / `$oc` / `$oq` click refreshes the grid
and continues, and stops only after three refusals — the same recovery `$ot`
already used. A claim that falls back to a reaction logs the buttons that
were on the roll, and switches to the button if a refresh shows one.

## Several accounts in one channel (alts)

With alts in the main's channel, every account sees every roll and every reply,
and each one could act on any of them. Mudae doesn't stop two accounts from
reaching for the same claim, kakera button or force-divorced character. The
macro does: each trigger has one owner, picked in a fixed turn order (the main,
then the alts in the Alts page's order). See `macro/turns.py`.

**Whose reply is it.** `$tu` opens with the account's name
(`**lukazade234**, you __can__ claim…`), parsed as `tu_user`. When alts are up,
each account accepts only its own `$tu`. Replies that don't name anyone are
kept apart by the command lane instead: after one account sends a command, no
other account sends until that reply has been read, or for at most 4 s.

**`$us` is the main's.** When the main runs out of hourly rolls it moves to
`$us`; alts never do.

**Transfers** (captured live 2026-11-05, `data/alts_log.json`; parser
`mudae/parsers/transfers.py`, exchange `macro/transfers.py`):

| command | Mudae asks | who types `y` | result |
| --- | --- | --- | --- |
| `$give <@main> Anna (PC)` | `<@main>, **lukijade** wants to give you **Anna (PC)**. Do you confirm? (y/n/yes/no)` | the **receiver** | `**Anna (PC)** given to <@main>` |
| `$givek <@main> 1000` | `**lukijade**, do you really want to give **1,000<:kakera:…>**? (y/n/yes/no)` | the **giver** | `<@alt> just gifted **1,000**<:kakera:…>to <@main>` |
| `$givesp <@main> 100` | `**lukijade**, do you really want to give **100 <:sp:…> **? (y/n/yes/no)` | the **giver** | `<@alt> just gifted **100** <:sp:…> to <@main>` |

- `<@main>` must be a real mention (`<@user id>`), not `@name`.
- The prompts name the giver by its Discord **username** (`lukijade`, the
  same name its `$tu` opens with), never its display name ("you guys played
  sekiro?"). The results use ids only.
- With Enhanced multitrade, the `$give` prompt adds a second line,
  `(Enhanced multitrade: this gift is free)` (`free=True`).
- **Confirmed live (2026-11-05):** the macro's own transfers work end to end
  from Alts › Ledger.
- **An empty harem gets no reply.** `$mmk=` from an account with no
  characters gets nothing at all from Mudae, so the Ledger fetch reads 5 s of
  silence as an empty harem.
- **None of these are claims.** The `$give` prompt has two bold runs, which the
  custom-claim check read as "lukijade claimed Anna (PC)". It is classified
  ahead of the claim heuristics now.
- **Each `y` is gated.** It is sent only when the prompt names the requested
  character and receiver id, or the giver's own name and the exact amount.
  Anything else is answered `n`, which closes the question.
- **A bare `y` answers whatever is open**, so an account never has two
  questions open at once. Force divorce, `$kl`, list clears and starwish trades,
  and every transfer (on both accounts), hold that account's open-prompt lock
  for the whole exchange.

**An alt pays full price on the main's rolls.** Its `$tu` says it: "Each
kakera button consumes 30% of your reaction power. Your characters with 10+
keys consume half the power (15%)". The 10+ keys rule is the chaos-key half
price, and it applies only to the reactor's **own** characters. Keys stay on a
character whoever owns it, but they are soulkeys for the owner only. So an
alt clicking kakera on the main's character pays its own `$bonus` base cost.
The main is priced correctly: its rolls show keys only on its own characters
(`$displaykeys` off).

**Sheets don't name their player.** `$bonus`, `$shop`, `$ov` and `$limroul`
replies open with "Player Bonuses", "Player Settings" and so on, never a name.
A sheet is therefore credited to whoever last typed that command in the
channel (`macro/sheet_attribution.py`). An alt's `$bonus` goes to the alt.
Another player's `$bonus` is not stored at all. Before this, both would have
overwritten the main's sheet.

**An alt is used only once its own `$bonus` is read** for the run channel.
It holds the alt's click cost, power max and `$dk` cooldown. Until then the
alt takes no trigger; passing to the main by hand still works.

**Kakera on the main's rolls.** When the main leaves a roll's kakera for
power, the first ready alt in turn order takes each button. "For power" means
out of it, or holding it back: once the day's perk-8 clicks are done, the
perk-8 power save keeps enough for tomorrow's burst and skips every paid
button ("reserving power for perk-8 burst"), and the perk-8 budget skips
non-perk-8 rolls to save clicks. The alt pays from its own bar, so those
buttons are not lost while the main saves. Only buttons the main did not take
are handed on. That alt must
have the colour in its list and afford it at full price. If Mudae refuses the
click, or doesn't answer, the button passes to the next alt. Never on a perk-8
roll, never purple (the main takes it, it's free) and never a sphere button.

**The alt's own `$dk`.** If Kakera › "$dk when power runs out" is on, an
alt that can't afford a button but has a `$dk` (its `$tu` says
`$dk is ready!`) still takes it. It sends `$dk` first, spaced from its last
command, and clicks once its bar is full again. A refusal the alt's bar
didn't predict gets the same treatment: one `$dk`, then one more click. Each
alt sends one `$dk` at a time, so a second button waiting on it finds the bar
already full. The `$dk` payout is added to the alt's kakera stock and to the
ledger (`macro/alt_kakera.py` `_use_dk`).

**Claims on the main's rolls.** Judged by the main's claim rules, as if the
main had a claim. Two cases:

- **Mid-batch, main on cooldown:** a roll the main would claim right away (a
  wish, or its kakera / rank threshold) goes to the first alt in turn order
  that can claim. The main keeps rolling.
- **Batch end:** after the main's own end-of-batch claim, the alts take the
  best eligible rolls left, one each in turn order. When the main claimed the
  best, the alts get the 2nd and 3rd, so their claims aren't wasted. Same
  hours as the main's pick (final roll hour, or every batch when the preset
  claims at any hour), and only rolls still inside the claim timer.

A claim counts only when Mudae's "… are now married" names the alt. Never a
perk-6 free claim (that button is the roller's). An alt needs its own `$tu`
to say it can claim. The characters are `$give`n to the main at the end of
the batch, after the main stops rolling. A give that fails is kept and tried
again at the next batch end.

**The alts' own rolls** (`macro/alt_rolls.py`). An alt whose Whose rolls is
"main's, then own" or "own", with On its own rolls › **first unclaimed**,
rolls after the main's batch, once the main has no rolls left and the spare
claims are made. One alt rolls at a time, in turn order, with the run's roll
command and pacing. It claims the first unclaimed character it rolls, with no
other requirement and in any hour, then stops; the rest of its rolls are left.
With **Spend $rt on one more** on (off by default) it rolls on after that claim,
and once another unclaimed character appears sends `$rt` and claims it too; no
such character, no `$rt` spent. The same goes for an alt that starts without a
claim. It holds the `$rt` only in the last 2 minutes before its claim reset.
With Then › give to main the character goes out with the batch-end gives.
An alt without a claim doesn't roll, and neither does any alt while the
force-divorce farm runs (the divorced target could come up on its roll). The
log says why an alt didn't roll. A roll that shows nothing within 5 s is looked
up in the channel and otherwise sent again, as for the main (0.2% of the main's
rolls needed it, and the resend was nearly always answered within a second).
If that is lost too, `$tu` says how many rolls are left. Under maintenance the
alts stop and keep their rolls. A perk-6 free claim is not taken.

**Passing kakera and spheres automatically.** At the end of the main's batch,
after the claimed characters are given, each alt passes kakera and spheres
per its Transfers setting: end of session (every batch end), once a day
(one of the alt's start-of-day steps, after its minigames, not after a
batch; retried at the next session start until it goes through), or above
reserve (every batch end, and after the alt's minigames). It sends everything above its reserve,
from the stock already known — no `$tu` right before: kakera from the
session-start `$tu` plus what the alt earned since (kakera on the main's
rolls, claim payouts), spheres from the `(Stock: N)` Mudae prints when each
minigame finishes. Each transfer waits 2 s after the alt's last command (a
`$givek` sent straight after `$tu` went unanswered, 2026-11-06). When Mudae
never asks to confirm, nothing was given, so it is tried once more; kakera
and spheres are separate, so one failing doesn't stop the other.

**Alt minigames, once a day.** At the first session start of the UTC day
(after the main's own start-of-day steps, before its first roll), each alt
plays its own `$oh` / `$oc` / `$oq` / `$ot` (those ticked in Spheres ›
Minigames) on its own connection, then does its once-a-day pass. Done is
saved in the ledger, and the alt is not asked `$ohu` again until the next
day: unlike the main, it gains no extra uses through the day. A run that
never reached a decision is retried at the next session start. An alt whose
connection wasn't up yet at the session start does these steps at the end of
that batch instead. The alt
plays while nothing else in the channel does, because the game runner takes
the next board it sees.

**Ledger.** `data/alts_ledger.json` keeps, per alt per UTC day: claims for the
main, kakera earned on the main's rolls, characters given, kakera and spheres
passed; plus every transfer with why it happened, the characters still
waiting to be given (so a restart keeps them), and the day each resource was
last passed.

**Force divorce with an alt.** Keys stay on the character whoever owns it, so
an alt that claims the divorced character earns almost what the main would.
The main's upgrades are the difference. An alt's claim is therefore one more
Emerald IV payout per reset.

**The main can force-divorce a character an alt owns** (2026-11-06). The
prompt then names the alt as the owner:

    @LukaZade, Lucy belongs to @you guys played sekiro?, do you want to force the divorce? (y/n/yes/no)

So the alt doesn't have to give the character back between cycles.

Built (`macro/roll_cycle.py` `_force_divorce_alt_cycle`, `macro/alt_claims.py`
`claim_for_farm`):

- **An alt's claim is a slot.** The main may divorce when it has a claim or an
  `$rt`, *or* when an alt with Claims › Force divorce on has a claim (or a
  usable `$rt`).
- **The main first, then the alts** (2026-12-29; it was the other way round).
  When the target rolls the main claims it, with its claim and then its `$rt`:
  its bonuses pay more (24.7M against 20.4M for the same Lucy), and nobody
  knows how often the target will roll. After that each alt takes one, in turn
  order: alts with a claim in hand, then alts with an `$rt`. If the main's
  claim doesn't land, an alt takes that same roll. A free (🆓) card is the
  main's even with its claim spent, since it uses no slot.
- **Divorced straight from the alt.** If another slot is left after the alt's
  claim (another alt, or its `$rt`), the main sends
  `$forcedivorce <target>` while the alt still owns it. It confirms only if the
  prompt names that alt as the owner (`alt_user_id`). If the prompt names
  anyone else, the macro doesn't confirm and the farm stops. The target is
  then out there again and the hunt goes on, with no `$give` round trip.
- **Given back only at the end.** If no slot is left, the alt `$give`s the
  character to the main (the main answers `y`), so the reset still ends with
  the main holding it. The same happens if the alt's Discord id is unknown,
  since the prompt's owner then can't be checked.
- **Held by alt.** Between the alt's claim and the next step, the record says
  `held_by: <alt>`. A restart then divorces it from the alt, or gives it back,
  before anything else.
- **Unclear outcomes.** If the reply to a divorce from the alt can't be read,
  the alt's `$mmk=` decides: still listed means nothing happened. If a give
  isn't confirmed, the main's `$mmk=` decides.
- **Wish-protected spawns** (`:wishprotect:` beside the series). For the first
  few seconds only the account that rolled it can claim, and Mudae ignores other
  clicks without a word. The alt whose turn it is clicks about once a second
  until Mudae answers, for 25 s at most, then the next alt gets its try. An
  alt's `$rt` is only used after alts with a claim in hand have tried. Holds for
  every claim on a roll the alt didn't make itself (`_claim_protected`).
- **Claims kept for the farm.** While the farm runs, alts with Force divorce
  on take no spare or end-of-batch claims: their claim is an alt cycle.
- **Only replies newer than the roll.** The farm claims and gives the same
  character over and over, so an earlier cycle's claim message or `$give`
  prompt can still be queued. Alt claims, alt kakera clicks and transfers
  only accept a Mudae message whose id is newer than the roll or command it
  answers (2026-11-06: kleinam0n's own claim of Lucy was read as
  lukijade's from the cycle before).
- **"Belongs to <one of our alts>" is not a loss.** A roll of the target
  owned by an alt, or a main claim beaten by one, marks it held by that alt
  and has it given back; the farm only stops for another player. A record
  saying "divorced" with the target missing from the main's harem asks each
  alt's `$mmk=` before hunting.
- **The alts are asked before the farm counts slots** (2026-12-29). Their `$tu`
  used to come only with the hour's first rolls. Started with no hourly rolls
  left, the farm went straight to `$us` with the alts unread, counted no slot
  for them, and stopped after the main's claim. Now any alt not read in the last
  10 minutes, or whose claim reset has passed, sends `$tu` first
  (`AccountPool.read_for_farm`), and the log says what each one has.
- **An alt's own `$rt`** (Claims › "Spend the alt's $rt too"). An alt whose
  claim is spent but whose `$rt` is ready counts as one more slot, once the
  main's claim and `$rt` are spent. No time limit before the reset. When the target
  rolls, the alt sends `$rt`. A tick on the command is Mudae's only answer;
  without it, the alt's `$tu` decides. Then the alt claims and gives the
  character back as usual (`macro/alt_claims.py` `_rt_slot`, `_use_rt`).

## What the macro does not do (yet)

- External sniping of other people's rolls.
- Slash-command rolls. `Advisor › $bw` therefore removes the +10% slash spawn
bonus `$bonus` reports, and leaves the 1,440/hour bonus cap unmodelled; both
become live in one branch if slash rolling is ever added.
- Sending `$bw`. `Advisor › $bw` names a value and prints the command; setting
it is manual on purpose. List commands are sent **only** by `Advisor › Lists ›
Send to Mudae`, after a confirmation, never on their own. `$ov` is *read* on
request (Fetch `$ov` on the Mudae scope bar) and never sent on its own; nothing
this app does edits it.
- Alts following a preset on their own rolls, or clicking kakera / sphere
buttons on them. They roll only for the first unclaimed character.
- Driving claim / kakera / roll from parsed `$settings` / `$bonus` / `$shop`
(parsers are trusted for storage; power max and perk 9 cap are the
exceptions already wired).


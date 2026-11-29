# Risk Wager Contract

## Purpose and scope

This document defines server-authoritative ROOT wagering minigames inside the
"Risk" section (`docs/risk-section-contract.md` holds the container: entry point,
gas unlock, access modes).

The container is already implemented and shipped. This contract covers what
happens **after** the section is unlocked: four games where the player wagers
ROOT, may multiply it over a ladder of steps, and cashes out.

Games in scope for the first vertical:

| `gameType` | Name (ru) | Shape |
|---|---|---|
| `hilo` | Больше / Меньше | card ladder, 13 ranks |
| `dice` | Кости | 2d6 over/under a chosen target |
| `wheel` | Колесо | 25-sector wheel, cumulative |
| `plinko` | Плинко | 8-row binary board, cumulative |

Implementation order is fixed by the product owner: `hilo` first, end to end
(schema, API, ledger, tests, screen), then the remaining three on the same
handler registry.

Playable design previews for all four exist outside the repository and are the
agreed product look. They are **not** a specification of the payment model: they
compute their outcomes in the browser with `Math.random()`. In this contract the
browser never decides an outcome.

Related contracts:

- `docs/risk-section-contract.md` — gated container, gas unlock, access modes;
- `docs/economy-and-root-ledger.md` — immutable ledger, nanoROOT rules;
- `docs/risk-bonus-minigame-contract.md` — the separate "risk your mission
  reward" ladder. **Not this feature.** It wagers an unsettled mission reward
  and remains unimplemented; this document wagers wallet ROOT;
- `docs/system-settings.md` — CMS settings lifecycle;
- `docs/admin-permissions.md`.

## Non-negotiable rules

1. **The server owns every outcome.** The client submits choices only (which bet
   direction, which target, which risk mode). The card, the dice, the sector and
   the plinko path are drawn server-side from a server-held seed. A submission
   that carries an outcome field is rejected, not trusted.
2. **ROOT moves only through immutable `WalletTransaction` entries**, in nanoROOT
   integer units. Floating-point arithmetic is forbidden.
3. **The outcome is reproducible from the seed.** The server can re-derive every
   draw of every round from stored data alone, and does so on suspicion.
4. **No physical deletes.** Rounds and steps are immutable history; lifecycle is
   `active → settled | busted`.
5. **No negative balance, no partial state.** Stake debit and round creation are
   one transaction; payout credit and round settlement are one transaction.
6. **Every game parameter is CMS data**, not a code constant: house edge, stake
   bounds, multiplier cap, step cap, round TTL, feature flag.

## Money model

The stake is debited **once, at round start**, and the round is a claim on that
stake. This mirrors the withdrawal hold pattern in
`docs/economy-and-root-ledger.md`: money leaves the wallet before the outcome is
known, and the outcome only decides what comes back.

| Event | Ledger write | `reference_type` | `reference_id` |
|---|---|---|---|
| Round created | one `debit`, `amount_nano = round.stakeRootNano` | `risk_wager_stake` | round id |
| Cash out | one `credit`, `amount_nano = round.payoutNano` | `risk_wager_payout` | round id |
| Bust | **no write** | — | — |

Consequences, stated explicitly:

- A busted round writes nothing further: the loss is already recorded by the
  stake debit. There is no zero-amount entry (`amount` is always positive, the
  direction lives in `transaction_type`).
- Both writes are protected by the existing unique index
  `(wallet_id, reference_type, reference_id)`, so a replayed start or cash-out
  cannot move ROOT twice.
- `payoutNano` is `round(stakeRootNano × multiplier)` with
  `multiplier` computed in scaled integers (see below). It may be **less than
  the stake** (plinko centre slots — see that section) and it is never negative.
- On bust the stake is not returned in any form. On expiry (see "Round
  lifetime") the player receives the cash-out value at the multiplier reached —
  expiry is player-favourable and is not a bust.

### Scaled arithmetic

Multiplier is stored and compared as an integer with scale `1e6`
(`multiplier_scaled`, `1_000_000` = ×1.00). Every per-step payout ratio is a
rational derived from the game's rule and the snapshot of `houseEdgeBps` on the
round; the product of ratios is computed in integer arithmetic with the same
scale, and only the final payout is rounded, half-up, once:

```text
payoutNano = (stakeRootNano * multiplier_scaled + 500_000) // 1_000_000
```

Rounding once at the end — not once per step — is what keeps the payout equal to
the amount the player was shown on the "ЗАБРАТЬ (N ROOT)" button.

## Provably fair

Per round the server generates `serverSeed` (32 random bytes, stored, never sent
while the round is active) and returns `serverSeedHash` = sha256 hex of it in
the start response.

Every draw is derived deterministically:

```text
draw_i = int(hmac_sha256(serverSeed, f"{roundId}:{nonce}:{stepIndex}"), 16) mod range
```

- `nonce` is stored on the round and never changes; `stepIndex` is the sequential
  index of the step within the round.
- `range` is the game's sample space (13 for `hilo`, 36 for `dice`, 25 for
  `wheel`, 2 per row for `plinko`).
- The seed is revealed in the round payload once the round is `settled` or
  `busted`, so the player can recompute every draw and confirm the house did not
  cheat. During play only the hash is visible — that is the whole point.
- Replay verification is a service function (`verify_round_draws`) that
  re-derives all draws from `serverSeed` + `nonce` + step inputs and compares
  them with the stored outcomes. It is used by tests and is available for
  suspected abuse.

## Game rules and payout math

House edge is `houseEdgeBps` basis points (product decision; the previews used
400 = 4.00%). Per-step payout ratio is `(1 - house) * range / nWin`, where
`nWin` is the number of winning states of that step. Every ratio below was
verified as an exact rational, and each game's one-step return is 0.96 by
construction.

### `hilo` — 13 ranks, tie = loss

13 ranks, each draw uniform over all 13. Winning states:

- `lo` (card strictly lower): `nWin = rank - 1`;
- `hi` (card strictly higher): `nWin = 13 - rank`;
- `same` (same rank again): `nWin = 1`.

A tie is never a push: betting `hi` on an equal card loses. `same` is offered on
**every** card, not only on the edges — it is the fix for the degenerate edge
cases (`lo` on an ace and `hi` on a king have no winning states at all, and a
`×<1.00` "bet" must never be shown). With `same` always available there is no
card, and no state, where the player has no playable bet and cannot cash out.

| Card | `lo` | `same` | `hi` |
|---|---|---|---|
| A | — | 1/13 · 8% · ×12.48 | 12/13 · 92% · ×1.04 |
| 2 | 1/13 · 8% · ×12.48 | 1/13 · 8% · ×12.48 | 11/13 · 85% · ×1.13 |
| 5 | 4/13 · 31% · ×3.12 | 1/13 · 8% · ×12.48 | 8/13 · 62% · ×1.56 |
| 7 | 6/13 · 46% · ×2.08 | 1/13 · 8% · ×12.48 | 6/13 · 46% · ×2.08 |
| Q | 11/13 · 85% · ×1.13 | 1/13 · 8% · ×12.48 | 1/13 · 8% · ×12.48 |
| K | 12/13 · 92% · ×1.04 | 1/13 · 8% · ×12.48 | — |

Reported to the client as exact integer numerators (`nWin`, `nTotal = 13`) plus
the scaled ratio, so the UI never has to reproduce the formula.

### `dice` — 2d6, sum equal to target = loss

36 outcomes. Combination counts: `2:1 3:2 4:3 5:4 6:5 7:6 8:5 9:4 10:3 11:2 12:1`.
Target is the player's choice `3..11` (`2` and `12` are not offered: with the
`MIN_MULT` floor below, a player who picks them has no playable direction).
`lo`: sum strictly below target; `hi`: sum strictly above; a sum equal to the
target loses both.

A direction whose ratio falls below `MIN_MULT = 1.15` is **not offered**
(`×1.047` on 92% is a trap: the player risks a full stake to win 47 nanoROOT).
This closes one direction at targets 3 and 11 and both at targets 2 and 12 —
which is exactly why 2 and 12 are excluded from the target selector.

| Target | `lo` | `hi` |
|---|---|---|
| 3 | 1/36 · 3% · ×34.56 | ⛔ closed (33/36 → ×1.047) |
| 4 | 3/36 · 8% · ×11.52 | 30/36 · 83% · ×1.15 |
| 6 | 10/36 · 28% · ×3.46 | 21/36 · 58% · ×1.65 |
| 7 | 15/36 · 42% · ×2.30 | 15/36 · 42% · ×2.30 |
| 10 | 30/36 · 83% · ×1.15 | 3/36 · 8% · ×11.52 |
| 11 | ⛔ closed (33/36 → ×1.047) | 1/36 · 3% · ×34.56 |

### `wheel` — 25 sectors, cumulative

One draw of 25 sectors: 15 fail (`×0`, stake lost immediately — the round ends
`busted`), 6 sectors `×1.5`, 2 sectors `×2.5`, 2 sectors `×5`. Exact per-spin
return:

```text
EV = (6 × 1.5 + 2 × 2.5 + 2 × 5) / 25 = 24 / 25 = 0.9600
```

The sector layout (which index carries which multiplier) is **CMS data**, not a
code constant, and is snapshotted per round so that editing the layout never
changes a round already in flight. The drawn index is committed per round; the
client animates to it and cannot influence it.

### `plinko` — 8 rows, 9 slots, cumulative

Binary board: 8 rows, each left/right draw uniform, so slot `k` has binomial
probability `C(8,k)/2^8`:

| slot | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
|---|---|---|---|---|---|---|---|---|---|
| p | 0.0039 | 0.0313 | 0.1094 | 0.2188 | 0.2734 | 0.2188 | 0.1094 | 0.0313 | 0.0039 |

Three risk modes. Each mode's raw table is normalised to a 0.96 return:

```text
scale  = 0.96 / Σ p_k · raw_k
pay_k  = raw_k · scale        (rounded half-up to 2 decimals)
```

| mode | payouts (slot 0 → 8) | return |
|---|---|---|
| НИЗКИЙ | 3.67, 1.96, 1.22, 0.86, 0.61, 0.86, 1.22, 1.96, 3.67 | 0.9611 |
| СРЕДНИЙ | 9.59, 3.49, 1.39, 0.61, 0.35, 0.61, 1.39, 3.49, 9.59 | 0.9597 |
| ВЫСОКИЙ | 18.56, 5.57, 1.36, 0.31, 0.12, 0.31, 1.36, 5.57, 18.56 | 0.9591 |

The centre slot has the highest probability and a payout below the stake — that
is the game, not a defect. Consequently **a plinko cash-out can be worth less
than the stake**, and the result card must say so in words ("Забрал меньше
ставки"), not show it as a win. Raw tables and launched slot count are CMS data.

### Cumulative multiplier, cap and step cap

Every step multiplies the running multiplier by that step's ratio (`wheel` and
`plinko` include the drawn multiplier; `×0` on the wheel ends the round as a
bust). The running value is capped at `multiplierCapMilli` (default ×50, i.e.
`50_000`) — an uncapped wheel run reached ×44 494 in simulation, which is a
payout-pool problem, not a game design one. When the cap binds, the step's
applied ratio is clamped and the state reports `capped: true` so the UI can show
"ПРЕДЕЛ".

`maxSteps` (default 50) bounds a round. Reaching it does not auto-cash-out: it
blocks further steps and forces the player to cash out.

### Round lifetime

`roundTtlSeconds` (default 600) bounds an active round. Expiry is evaluated
**lazily** on any request that touches the round — no background job is
introduced by this feature. An expired `active` round is settled as a cash-out
at the multiplier reached before expiry, and the credit is written in that same
transaction. Expiry never reduces what the player had already won.

## Data model

No physical deletion. Both tables carry `TimestampMixin` and are append-only
except for the single state transition of a round.

### `risk_wager_rounds`

| Column | Type | Notes |
|---|---|---|
| `id` | `String(64)` PK | `risk-round-<hex>` |
| `player_id` | FK `game_players.id`, `RESTRICT` | index |
| `game_type` | `String(32)` | `hilo` \| `dice` \| `wheel` \| `plinko` |
| `state` | `String(16)` | `active` \| `settled` \| `busted` |
| `stake_root_nano` | `BigInteger` | `> 0` |
| `multiplier_scaled` | `BigInteger` | scale `1e6`, starts at `1_000_000` |
| `payout_root_nano` | `BigInteger` NULL | set on settle |
| `server_seed` | `String(64)` | 32 bytes hex, never sent while active |
| `nonce` | `Integer` | fixed per round, part of the draw derivation |
| `state_json` | `JSON` | game-specific public state (current card / target / mode / step history) |
| `config_snapshot_json` | `JSON` | `houseEdgeBps`, `multiplierCapMilli`, `maxSteps`, `roundTtlSeconds`, payout table / sector layout as effective for this round |
| `request_id` | `String(64)` | client-supplied, start idempotency |
| `step_count` | `Integer` | number of steps already applied |
| `settled_at` | `DateTime(tz)` NULL | set on settle/bust |

Constraints and indexes:

- unique `(player_id, request_id)` — replayed start returns the same round;
- check `state IN ('active','settled','busted')`;
- check `stake_root_nano > 0`;
- check `multiplier_scaled >= 1_000_000`;
- check `(state = 'active') = (settled_at IS NULL)`;
- partial unique index on `player_id` where `state = 'active'` — at most one
  active round per player, enforced by the database (pattern already used by
  `uq_player_restrictions_active_per_type`), both `postgresql_where` and
  `sqlite_where`.

### `risk_wager_steps`

Immutable: never updated, never deleted.

| Column | Type | Notes |
|---|---|---|
| `id` | `String(64)` PK | `risk-step-<hex>` |
| `round_id` | FK `risk_wager_rounds.id`, `RESTRICT` | index |
| `step_index` | `Integer` | 0-based, sequential |
| `input_json` | `JSON` | the player's choice only |
| `outcome_json` | `JSON` | server-derived draw (card / dice / sector / path) |
| `multiplier_before_scaled` | `BigInteger` | |
| `multiplier_after_scaled` | `BigInteger` | |
| `capped` | `Boolean` | the cap clamped this step |

Unique `(round_id, step_index)` — a replayed step returns the stored result and
does **not** draw again. That is what makes the whole flow idempotent under a
client retry or a double tap.

## Configuration (System Settings)

New keys in the approved catalog (`backend/app/system_settings_catalog.py`),
category `risk`, seeded by the migration:

| Key | Type | Default | Meaning |
|---|---|---|---|
| `risk.wager_enabled` | boolean | `false` | master feature flag for wagering |
| `risk.wager_house_edge_bps` | integer | `400` | house edge, basis points |
| `risk.wager_min_stake_root` | integer | `5` | minimum stake per round |
| `risk.wager_max_stake_root` | integer | `100` | maximum stake per round |
| `risk.wager_multiplier_cap_milli` | integer | `50000` | running multiplier cap (×50) |
| `risk.wager_max_steps` | integer | `50` | steps per round |
| `risk.wager_round_ttl_seconds` | integer | `600` | active round lifetime |
| `risk.wager_max_hilo_multiplier_milli` | integer | `50000` | per-step multiplier ceiling, so no single step can exceed the cap |

Every value is snapshotted into the round at creation. Changing a setting never
rewrites a round already in flight, following the `referral.reward_root`
precedent. `risk.wager_enabled = false` must make every wagering endpoint answer
`403` and hide the games in the client, while leaving the section itself (gas
unlock) untouched. The plinko payout tables and the wheel sector layout are also
CMS-owned; they are added as JSON-valued settings in the same migration or, if
the review prefers, as a dedicated CMS entity in a follow-up — the round
snapshot makes either choice non-breaking.

## API

All routes are player-authenticated (`get_current_player_id`), rate limited, and
answer `403` when `risk.wager_enabled` is false. Access to the section itself is
**not** re-checked here beyond the existing gate: a player without a grant can
already reach no wagering route, because the client cannot render the section.
The server does verify `resolve_state(...) == 'unlocked'` on round start as
defence in depth.

### `GET /api/v1/risk/wager/config`

```json
{
  "enabled": true,
  "games": ["hilo", "dice", "wheel", "plinko"],
  "minStakeRoot": 5,
  "maxStakeRoot": 100,
  "houseEdgeBps": 400,
  "multiplierCapMilli": 50000,
  "maxSteps": 50,
  "roundTtlSeconds": 600,
  "rootBalanceNano": "1500000000"
}
```

### `GET /api/v1/risk/wager/rounds/active`

The player's active round, or `null`. Used to resume after a Mini App restart —
the stake of an active round is already debited, so losing it on reload would be
a real loss.

### `POST /api/v1/risk/wager/rounds`

```json
{ "gameType": "hilo", "stakeRoot": 10, "requestId": "<uuid>",
  "params": { "target": 7, "mode": "medium" } }
```

`params` is validated per game (`hilo`: none; `dice`: `target` 3..11; `plinko`:
`mode` in the CMS mode list). Response:

```json
{
  "roundId": "risk-round-…",
  "gameType": "hilo",
  "state": "active",
  "stakeRootNano": "1000000000",
  "multiplier": "1.000000",
  "serverSeedHash": "…",
  "stepCount": 0,
  "capped": false,
  "betInputs": [ { "input": {"bet": "lo"}, "nWin": 6, "nTotal": 13, "ratio": "2.080000" } ],
  "gameState": { "card": "7" },
  "rootBalanceNano": "500000000",
  "expiresAt": "…"
}
```

`betInputs` is server-computed: the client renders buttons from it and never
computes a probability. This is the reason there is no client-side formula left
to disagree with the ledger.

Errors: `402` insufficient ROOT (nothing written), `409` an active round already
exists / `requestId` reused with different parameters, `422` bad `params`,
`403` feature off.

### `POST /api/v1/risk/wager/rounds/{roundId}/steps`

```json
{ "stepIndex": 0, "input": { "bet": "hi" } }
```

Rejected if `input` carries anything outside the per-game whitelist, including
any outcome-like field. Response:

```json
{
  "roundId": "…", "state": "active", "stepCount": 1,
  "outcome": { "card": "Q", "won": true },
  "multiplier": "1.130000", "capped": false,
  "betInputs": [ … ], "gameState": { "card": "Q" },
  "payoutIfCashOutNano": "1130000000"
}
```

On a losing step the state becomes `busted`, `outcome.won` is false, and no
ledger write happens. `409` for a stale `stepIndex` or a round that is no longer
active.

### `POST /api/v1/risk/wager/rounds/{roundId}/cashout`

No body. Settles the round, writes the immutable credit, and returns the settled
round with `payoutRootNano` and the revealed `serverSeed`. A second call returns
the same settled round and moves nothing (`409`-free by design — cash-out is
idempotent, not an error).

## Anticheat

- The client's input is the only client-supplied value in a step; everything
  else in the request is ignored.
- `stepIndex` must equal `step_count`; a skipped or repeated index is refused
  without drawing.
- `verify_round_draws` re-derives every draw from the stored seed and compares
  with the stored outcomes. A mismatch is recorded as an anticheat event and the
  round is refused for settlement.
- Stake bounds, balance check and the one-active-round index are enforced
  server-side, so a modified client cannot stake more than it holds or run
  concurrent ladders.
- Rate limits: start `10/minute`, step `120/minute`, cash-out `30/minute`.

## Frontend

- Four components under `src/components/risk/`: `HiloGame.tsx`,
  `DiceGame.tsx`, `WheelGame.tsx`, `PlinkoGame.tsx`, ported from the approved
  previews, plus one shared shell (stake control, round counter, move history
  chips, cash-out button, result card, rules panel with the odds table).
- `RiskScreen` replaces the placeholder with the game list when
  `wager.enabled` is true; the gas-unlock states are unchanged.
- The cash-out button label carries the live amount from
  `payoutIfCashOutNano`; at the end of a round it becomes a result card that is
  still clickable to restart (win / loss / "Забрал меньше ставки" for plinko).
- Probabilities and multipliers on the buttons come from `betInputs`, never
  computed in the component.
- An active round found on mount is resumed, not discarded.
- Localization: `ru` final; `en`/`zh` keys added with the Russian text as a
  placeholder, as agreed for the container.

## Explicitly out of scope

- Admin UI for reviewing individual rounds or for editing the plinko tables and
  the wheel layout by hand (a follow-up; the settings exist and are snapshotted).
- Tournament, jackpot or leaderboard mechanics.
- The "risk your mission reward" ladder (`docs/risk-bonus-minigame-contract.md`).
- Any interaction with withdrawals, the fallback shop or mission entry fees.
- Provably-fair client-side verification UI (the seed is revealed and the hash
  published; a verify screen is a later step).

## Open decisions (product owner)

1. **House edge** 4.00% (`400` bps) — confirm or change. The previews used 4%.
2. **Stake bounds** 5..100 ROOT per round. Maximum stake simultaneously limits
   how fast a balance can be lost.
3. **Multiplier cap** ×50 and `maxSteps` 50 — confirm.
4. **Round TTL** 600 s, with lazy cash-out on expiry — confirm that expiry should
   pay out rather than bust.
5. **Legal review** of a wagering product on a withdrawable token before public
   launch. Owned by the product owner, not engineering; the mainnet brief in
   `docs/token-migration-brief.md` raises the same point.

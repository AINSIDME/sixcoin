# Monetary Integrity Report

Written 2026-12-18 in direct response to finding #21's follow-up
requirements, §4 ("perform a complete historical supply reconciliation
from genesis to tip... identify and explain every discrepancy... use
integer arithmetic throughout"). Nothing in this document modifies the
genesis, any mined block, any balance, or any consensus rule — every
number below comes from read-only inspection of the real, live public
mainnet chain (`/home/sixcoin/sixcoin/seed_data/chain.json` on the seed
node `sixcoin-seed-node`, read via `sudo` over SSH) or from the committed
source of `sixcoin/params.py` under the real `mainnet` network profile.
All arithmetic is in base units (the smallest unit, `params.COIN =
100_000_000` base units per whole SIXC — the same scale as Bitcoin's
satoshi), as integers, with no floating-point division anywhere in the
reconciliation itself. SIXC-denominated figures shown alongside are for
readability only, computed by a single final `/ COIN` for display.

## 1. Live chain state at time of this reconciliation

Queried 2026-12-18:

```
tip_height:            6086
total_blocks:          6087   (heights 0..6086 inclusive)
non_coinbase_tx_count: 0      (zero real sends have ever happened on this chain)
distinct coinbase output values observed across all 6087 blocks: {5,000,000,000}
```

Every single coinbase transaction, from genesis through the current tip,
has paid out **exactly** 5,000,000,000 base units (50 SIXC) — no more, no
less, and no variation. This is expected and correct: `HALVING_INTERVAL`
is 210,000 blocks and the chain is at height 6086, far short of the first
halving (height 210,000), and since there has never been a single
non-coinbase transaction on this chain (confirmed: `non_coinbase_tx_count
== 0`), there have never been any transaction fees to add to a coinbase
reward either. `coinbase_total_output_value == subsidy_at_height(height)`
for every block, with zero exceptions — directly observed, not assumed.

## 2. Total authorized issuance (the emission schedule) vs. actual issuance

**Authorized issuance** is what `sixcoin/params.py::subsidy_at_height`
says height `h`'s coinbase is allowed to mint, summed over every height
that has actually been mined:

```
authorized_issuance(0..6086) = sum(subsidy_at_height(h) for h in range(0, 6087))
                              = 6087 * 5,000,000,000   (constant subsidy; no halving yet)
                              = 30,435,000,000,000 base units
                              = 304,350 SIXC
```

**Actual issuance** is the real sum of every coinbase transaction's total
output value, read directly from the live chain file:

```
actual_issuance(0..6086) = 30,435,000,000,000 base units
                          = 304,350 SIXC
```

**Discrepancy: zero.** Authorized and actual issuance match exactly, to
the base unit, at every height checked. This is the expected and correct
result — it is the chain's own consensus validation
(`chainstate.py`'s `coinbase.total_output_value() > expected_subsidy +
total_fees` check, run on every block) that makes this true by
construction, not a coincidence. This reconciliation is the first time
this session actually *computed and compared* both sides independently
across the whole real chain, rather than reasoning about the validation
code in the abstract.

## 3. Total UTXO value vs. actual issuance

Because `non_coinbase_tx_count == 0`, **nothing has ever been spent** on
this chain — every coinbase output ever created is still, right now, an
unspent, un-consolidated UTXO. This makes the usually-separate "replay the
whole chain through a UTXO set" step unnecessary to get an exact answer
(and avoids needing to trust a second implementation's replay to cross a
different, Python-version-sensitive code path — see §6's caveat on that):

```
total_utxo_value = total_coinbase_issuance - total_value_ever_spent
                  = 30,435,000,000,000 - 0
                  = 30,435,000,000,000 base units
                  = 304,350 SIXC
```

This equals actual issuance exactly, as it must, since issuance is the
only source of value on this chain and nothing has ever left circulation
(there is no burn mechanism in this protocol).

## 4. Spendable supply vs. immature mining rewards

`COINBASE_MATURITY = 100` confirmed blocks. At tip height 6086, a coinbase
is mature (spendable) once it has at least 100 confirmations, i.e. its own
height is `<= tip_height - COINBASE_MATURITY = 6086 - 100 = 5986`.

```
mature coinbases:   heights 0..5986 inclusive  = 5,987 blocks
immature coinbases: heights 5987..6086 inclusive = 100 blocks   (sanity: 5987+100 = 6087, matches total_blocks)

spendable_supply = 5,987 * 5,000,000,000 = 29,935,000,000,000 base units = 299,350 SIXC
immature_rewards =   100 * 5,000,000,000 =    500,000,000,000 base units =   5,000 SIXC

spendable_supply + immature_rewards = 29,935,000,000,000 + 500,000,000,000
                                     = 30,435,000,000,000 base units
```

This equals `total_utxo_value` from §3 exactly — every unspent coin is
accounted for as either spendable or immature, with no third bucket and
no discrepancy.

## 5. Max future supply (the emission cap)

Computed directly from `subsidy_at_height`'s halving schedule (integer
right-shift of `INITIAL_SUBSIDY` every `HALVING_INTERVAL` blocks, exactly
mirroring Bitcoin's own integer-halving emission curve), summed until the
subsidy integer-divides down to exactly 0:

```
INITIAL_SUBSIDY  = 5,000,000,000 base units (50 SIXC)
HALVING_INTERVAL = 210,000 blocks
subsidy reaches exactly 0 at epoch 33 (height 33 * 210,000 = 6,930,000)

max_future_supply = sum(subsidy_at_epoch_e * HALVING_INTERVAL for e in 0..32)
                  = 2,099,999,997,690,000 base units
                  = 20,999,999.9769 SIXC
```

This lands just under 21,000,000 SIXC — not a round number, and not a
bug: it is the same integer-rounding-down-at-each-halving effect that
gives Bitcoin its own actual cap of 20,999,999.9769 BTC rather than a
perfectly round 21,000,000. This is the project's real, permanent
monetary ceiling: no code path in `sixcoin/params.py` or
`sixcoin/chainstate.py` mints a coinbase above `subsidy_at_height(h)` for
its height, and this was independently re-confirmed by the fact that
every one of the 6,087 real coinbases observed in §1 matched the
schedule's prediction exactly, with zero exceptions.

Current issuance (304,350 SIXC) represents **0.00145%** of the eventual
20,999,999.9769 SIXC cap — this chain is, by design, extremely early in
its emission curve (height 6,086 of a schedule that runs for 6,930,000
blocks before subsidy reaches zero).

## 6. Summary table (all figures in base units; SIXC in parentheses)

| Quantity | Value | Matches |
|---|---|---|
| Authorized issuance (schedule, heights 0-6086) | 30,435,000,000,000 (304,350) | = actual issuance |
| Actual issuance (sum of real coinbase outputs) | 30,435,000,000,000 (304,350) | = authorized issuance |
| Total UTXO value (nothing ever spent) | 30,435,000,000,000 (304,350) | = actual issuance |
| Spendable supply (mature, ≥100 confirmations) | 29,935,000,000,000 (299,350) | + immature = total UTXO |
| Immature mining rewards (<100 confirmations) | 500,000,000,000 (5,000) | + spendable = total UTXO |
| Max future supply (emission cap, all 33 halving epochs) | 2,099,999,997,690,000 (20,999,999.9769) | current issuance is 0.00145% of this |
| Discrepancy found | **0 (none)** | — |

## 7. What this reconciliation does and does not cover

- **Covers:** the complete, real history of the live public mainnet
  chain, all 6,087 blocks, using the chain's own authoritative data file,
  not a sample or an estimate.
- **Does not require, and deliberately avoids,** replaying the chain
  through a UTXO-set implementation to get an exact total-value answer —
  since zero non-coinbase transactions have ever existed, "every coinbase
  output is still unspent" is a direct, exact fact, not an approximation.
  If and when a real send happens on mainnet (see
  `docs/MAINNET_TRANSACTION_VALIDATION_PLAN.md` for the separate,
  not-yet-authorized plan for that), this report's §3/§4 method stops
  being sufficient on its own and a full UTXO-set replay (already
  exercised safely in the isolated environment by
  `tests/test_mainnet_lifecycle_isolated.py`) will be needed for a future
  update of this document.
- **Does not re-verify** `subsidy_at_height`'s implementation itself
  against an independent, from-scratch reimplementation of the halving
  formula in a third way — it was cross-checked against the real,
  observed per-block coinbase values (§1-2), which is strong evidence
  (every one of 6,087 real blocks matches the formula's prediction
  exactly) but is still the same formula being asked to predict itself.
  The Rust implementation of the same formula (`rust/core/src/params.rs`)
  was not independently re-run against this exact live data in this
  report — Python/Rust parity for `subsidy_at_height` is covered
  separately by existing tests (`tests/test_network_profiles.py`), not
  duplicated here.
- **Does not cover** tokenomics framing (distribution fairness, premine
  size relative to total supply, comparison to other projects) — that
  belongs in `docs/TOKENOMICS_REPORT.md`, not started this session; this
  document is strictly the arithmetic reconciliation §4 of the finding
  #21 follow-up requirements asked for.

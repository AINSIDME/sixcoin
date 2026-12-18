# Monetary Invariants Report

**Status:** 2026-12-18. This is a distinct deliverable from
[`MONETARY_INTEGRITY_REPORT.md`](MONETARY_INTEGRITY_REPORT.md), which
already covers historical supply reconciliation against the real mainnet
chain (authorized vs. actual issuance, spendable vs. immature supply, the
max future supply derivation) with a single, fixed snapshot. This report
covers the newer, explicitly requested work: **property-based** invariant
testing (many randomized cases per property, not a handful of hand-picked
examples), explicit boundary-value tests, and a **genuinely independent**
Python/Rust supply reconciliation -- two separate codebases, run
separately, against the same real chain data, not one language's result
assumed to hold for the other by code-reading alone.

No consensus rule, emission schedule, or historical chain state was
touched to produce this report. Everything here is either a new local
test file or a new read-only diagnostic script/test.

---

## 1. Property-based tests (new: `tests/test_monetary_invariants.py`)

Added `hypothesis` as a pinned, hash-locked dev-only dependency
(`requirements-dev.txt`) -- the project had no property-based testing
library before this. Ten tests, each running many (10-200, see below)
randomized cases:

| Property | What it checks | Examples/run |
|---|---|---|
| Subsidy never negative, never increases across a halving | `subsidy_at_height` for randomized `(INITIAL_SUBSIDY, HALVING_INTERVAL, height)` triples, not just production parameters | 200 |
| Cumulative emission matches a brute-force sum | The closed-form "subsidy-per-epoch × blocks-per-epoch" formula used throughout this project's docs agrees exactly with summing `subsidy_at_height()` one height at a time, for randomized parameter pairs | 100 |
| Max future supply is bounded and finite | Repeated halving under the real mainnet parameters terminates (reaches exactly zero) within a sane number of epochs, and the resulting total is neither zero nor absurdly large | 1 (deterministic) |
| **Fee conservation** | A random sequence of 0-6 real, fee-paying sends (production path: `prepare_send` → `approve_and_sign` → `mempool.accept` → real block mining), with randomized amounts (1-50) and fees (0-20); after **every single block**, total UTXO value must equal the independently-recomputed pure emission schedule (`sum(subsidy_at_height(h) ...)`), regardless of how many fees were paid | 25 |
| **Double-spend prevention (mempool level)** | The same UTXO, spent 2-6 times, is accepted by the mempool exactly once; every other attempt is rejected | 20 |
| **Double-spend prevention (confirmed-block level)** | After a spend is actually mined and confirmed, every subsequent attempt to spend the same UTXO is rejected by the mempool again (not just the first time) | 10 |
| **Reorg accounting** | A randomized (1-3)-block branch A and a (2-6)-block branch B, forked from the same point, with B always 1+ blocks longer; after the reorg, total UTXO value must equal the pure emission schedule for B's final height **only** -- generalizes the single fixed scenario already in `tests/test_consensus.py::test_reorg_switches_to_more_work_and_preserves_balances` | 15 |
| Absurdly large forged coinbase values are always rejected | `10**18, 10**30, 10**100, 2**64, 2**64-1, 2**128` as a claimed coinbase value, each mined into a real block and submitted to real consensus | 6 (sampled, not random) |
| Exact-change boundary | `amount + fee == utxo.value` exactly produces zero change and no change output | 1 (deterministic) |
| Insufficient funds by one base unit | `amount == total available, fee == 1` must be rejected | 1 (deterministic) |

**Result: all 10 pass**, run as part of the full suite (`python -m pytest
-q`): **563 passed, 1 skipped** (the skip is finding #16's POSIX-only
permission test, unrelated to this work), up from 553 before this
session's finding #22 and monetary-invariants work combined. No
regression anywhere else in the suite.

### Reproducibility: pinned seeds and execution times

Every `@given` test above is decorated with an explicit `@seed(...)`
(2026-12-18) -- each one `int(sha256(test_name).hexdigest(), 16) %
2**32`, not a seed that was ever observed to produce a failure, just a
fixed, auditable choice instead of "whatever hypothesis derives today."
A representative run (`pytest tests/test_monetary_invariants.py -v
--durations=0`), this machine, this Python 3.12.6 / hypothesis 6.177.1:

| Test | Seed | Time |
|---|---|---|
| `test_subsidy_is_never_negative_and_never_increases_across_a_halving` | 3647406008 | 0.10s |
| `test_cumulative_emission_matches_a_brute_force_sum_of_subsidy_at_height` | 1388362945 | 0.04s |
| `test_max_future_supply_is_bounded_and_strictly_finite` | (no `@given`) | <0.01s |
| `test_total_supply_always_equals_pure_emission_regardless_of_fees_paid` | 2521218433 | 4.85s |
| `test_the_same_utxo_can_never_be_accepted_twice_by_the_mempool` | 3066479732 | 0.57s |
| `test_the_same_utxo_can_never_be_spent_twice_across_separate_mined_blocks` | 4207988404 | 0.64s |
| `test_reorg_accounting_counts_only_the_winning_branch_exactly_once` | 1055287578 | 0.89s |
| `test_an_absurdly_large_forged_coinbase_value_is_always_rejected` | 1335532215 | 0.08s |
| `test_exact_change_boundary_zero_change_produces_no_change_output` | (no `@given`) | 0.15s |
| `test_insufficient_funds_by_a_single_base_unit_is_rejected` | (no `@given`) | 0.13s |

Total: 8.01s for all 10. The slowest test (fee conservation, 4.85s) is
dominated by real block mining at local-dev difficulty across up to 6
chained sends per example x 25 examples, not by any algorithmic
complexity in the property itself.

### What the overflow property actually demonstrates for Python

Python's `int` is arbitrary-precision -- there is no fixed-width integer
to wrap around, so there is no literal overflow bug to reproduce the way
finding #1 did for Rust's `u64` (see
`rust/core/tests/security_audit_coinbase_overflow.rs`, already fixed and
unchanged by this work). What the absurd-value property test above
confirms instead is that nothing *else* silently accepts an astronomically
large coinbase value by accident -- the rejection comes from the real
`claimed > expected_subsidy + total_fees` consensus check, every time, at
every magnitude tried, not from any accidental overflow protection that
happens not to exist in Python.

---

## 2. Independent Python/Rust supply reconciliation (new)

`docs/MONETARY_INTEGRITY_REPORT.md` already reconciled the real mainnet
chain's supply, but only in Python. This closes that gap: a **second,
completely independent recomputation in Rust**, against a byte-identical
copy of the same real chain data, through Rust's own consensus code
(`sixcoin_core::chainstate::Blockchain::accept_block`) -- not Python's
result trusted to hold for Rust by inspection.

- **Data source:** a fresh, read-only copy of `seed_data/chain.json`
  fetched directly from the live public seed node (`gcloud compute ssh
  ... sudo cat ...`) **at the time this reconciliation below was run**,
  6,101 blocks (genesis through height 6100). An earlier pass this same
  session used a now-superseded snapshot (6,092 blocks, tip height 6091);
  that one is not reported here because it had gone stale by the time
  this report was finalized -- real mainnet mining continued in the
  background throughout this audit. Neither snapshot is committed to the
  repository (a multi-MiB real chain snapshot does not belong in version
  control); each was kept only in the local session's scratch directory
  and discarded afterward.
- **Python side:** new `scripts/reconcile_supply.py` -- loads the real
  `network/mainnet_genesis.json`, replays every stored block through the
  real `Blockchain.accept_block` (not a shortcut that merely trusts the
  file), and reports total coinbase issuance vs. total UTXO value.
- **Rust side:** new `rust/core/tests/security_audit_independent_supply_reconciliation.rs`
  -- `#[ignore]`d by default (it depends on an external file this repo
  does not commit), run explicitly with
  `SIXCOIN_RECONCILE_CHAIN_STORE=<path> cargo test -p sixcoin-core --test
  security_audit_independent_supply_reconciliation -- --ignored
  --nocapture`. Loads the same real genesis and the same chain-store file,
  replays every block through Rust's own `Blockchain::accept_block`, and
  asserts issuance equals UTXO value.
- **Result, both languages, same input file:**

  | | Python | Rust |
  |---|---|---|
  | Tip height | 6100 | 6100 |
  | Tip hash | `00000010ab2b1ddbb2cecedb9a1c48106a312aa620094b3a5737d05136eeaaf1` | `00000010ab2b1ddbb2cecedb9a1c48106a312aa620094b3a5737d05136eeaaf1` (byte-identical) |
  | Total coinbase issuance | 30,505,000,000,000 base units | 30,505,000,000,000 base units |
  | Total UTXO value | 30,505,000,000,000 base units | 30,505,000,000,000 base units |
  | Issuance == UTXO value | true | true |
  | % of max future supply issued | 1.4526% | 1.4526% |

  **Both languages agree exactly, independently, against the real chain.**
  This is a stronger statement than `MONETARY_INTEGRITY_REPORT.md`'s
  original reconciliation, which only ran Python's code path.
- **Not committed to the test suite's normal run:** the Rust test is
  `#[ignore]`d and the Python script is not a pytest test (it is a
  standalone diagnostic tool) precisely because both need an external,
  multi-MiB real chain snapshot this repo does not and should not commit.
  Re-running this reconciliation on demand, against a freshly-fetched copy
  of the live chain, is the intended workflow -- not a permanent CI check
  against a frozen fixture that would silently go stale.

---

## 3. Finding #23: fee/subsidy-ceiling arithmetic, and why saturating was the wrong fix

Code audit (not user-reported) while reviewing every monetary summation
site found two in `rust/core/src/chainstate.rs` using plain, unchecked
`u64` arithmetic: the per-block `total_fees` accumulation, and the
coinbase-value ceiling `expected_subsidy + total_fees` it feeds (two call
sites each, in `_apply_block` and `build_block_template`). Both wrap
silently on overflow in a release build (no `overflow-checks` profile is
configured anywhere in `rust/Cargo.toml`).

**First fix (superseded): `saturating_add`, matching finding #1's own
pattern** (`total_output_value()` in `tx.rs`, already fixed and
unaffected by this section). The reasoning was that saturating a
*ceiling* can only ever make it smaller, so it can only make the
coinbase-value check more conservative, never more permissive.

**That reasoning has a hole, identified directly by the auditor's own
review of this fix, not discovered by any test:** `claimed`
(`coinbase.total_output_value()`) is *also* `saturating_add`, per
finding #1. If `claimed` and `max_allowed` independently overflow u64 --
for different true reasons, by different true amounts -- they both
saturate to the identical representable maximum, and `claimed >
max_allowed` reads `u64::MAX > u64::MAX` = false: a genuine over-claim
would be wrongly **accepted**. Saturating both sides of an inequality can
mask a real violation, because saturation collapses every true value
above u64::MAX down to the same number, destroying the information
needed to tell which true value was actually larger.

### Is this reachable on the real chain?

No -- and this is provable, not merely "not observed":

- `total_fees` summed in any one block is bounded by the total value
  spendable at that height, which is bounded by total circulating
  supply at that height, which is bounded by `max_future_supply_base_units`
  (Sec. 2: **2,099,999,997,690,000**, ~2.1e15).
- `u64::MAX` is 18,446,744,073,709,551,615, ~1.8e19 -- about **8,800x
  larger** than the entire lifetime emission cap of the protocol.
- No sequence of valid `accept_block` calls from genesis, under the real,
  unchanged emission schedule, can ever produce a `total_fees` (or a
  `expected_subsidy + total_fees`) anywhere near large enough to overflow
  u64. Reaching that state, as every test below does, requires directly
  seeding a UTXO via `UtxoSet::add`, bypassing consensus entirely -- the
  same test-setup technique finding #1's own regression test
  (`security_audit_coinbase_overflow.rs`) uses for the `claimed` side.

### Corrected fix: `checked_add` with explicit rejection on the ceiling sites only

Because the overflow branch is provably unreachable on any valid chain,
switching the two ceiling-computation sites (not the `claimed`-side
`total_output_value()`, which stays `saturating_add`, still correct on
its own now that only one side of the comparison can ever be lossy) from
`saturating_add` to `checked_add` with an explicit rejection
(`ConsensusError::FeeCeilingOverflow`, with the existing
snapshot/restore rollback discipline) costs **zero liveness** on the real
chain -- the branch can never actually trigger on a real block -- while
**closing the masking gap outright** as defense-in-depth (a future fork
with a different, much larger emission schedule, or an unrelated future
bug that let an oversized value into the UTXO set, would now fail closed
instead of silently masking an over-claim).

- `rust/core/tests/security_audit_fee_overflow.rs` (rewritten): confirms
  (a) a genuinely-overflowing fee total is now rejected by
  `build_block_template` rather than silently producing a saturated
  template; (b) an ordinary, non-overflowing real fee is still accepted
  exactly as before (no overcorrection); (c) directly reproduces the
  masking scenario -- a forged, overflowing coinbase submitted alongside
  a genuinely-overflowing fee total -- and confirms the corrected design
  rejects it (`FeeCeilingOverflow`, never falling through to the
  now-unreachable `claimed > max_allowed` comparison).
- Python's `chainstate.py` was already exact here (arbitrary-precision
  `int`, no u64 at all) and needed no change; Rust's `checked_add`+reject
  never diverges from it on any reachable value, since the reject branch
  itself is unreachable on any valid chain in either language.
- Verified identical under `cargo test` (debug) and `cargo test
  --release`: all of `security_audit_coinbase_overflow.rs`,
  `security_audit_fee_overflow.rs`, and
  `security_audit_atomic_rejection.rs` (Sec. 4) pass with the same
  accept/reject verdicts in both profiles -- the one place this
  workspace's missing `overflow-checks` profile setting could plausibly
  cause a debug/release behavioral split (an unguarded `+=`/`+`) no
  longer exists at these sites.

## 4. Atomic chainstate validation (item B)

Confirming where `persist_chain()` is called relative to `accept_block()`
(only ever after a successful result, in both languages, both the P2P-
receive and self-mining paths) is necessary but insufficient on its own
-- it only proves a rejected block never reaches disk. It says nothing
about whether a block that fails validation partway through can still
leave partial, in-memory mutations behind.

New file `rust/core/tests/security_audit_atomic_rejection.rs` captures
the complete relevant in-memory state -- the full UTXO set, the active
chain, tip hash/height, and every active block's height -- before
submitting a block engineered to be rejected, and asserts it is
byte-for-byte identical afterward, across six scenarios: structural
validation failure, mid-block transaction-validation failure, the
bad-coinbase-value ceiling check, the finding #23 fee-ceiling-overflow
check, a losing side-branch probe that validates cleanly but loses the
chainwork race, and -- the specific "partially validated blocks" case
item B calls out by name -- a multi-block reconnection where an
**earlier** block in the same `accept_block` call validates and is
provisionally re-applied before a **later** block in the same call
fails, confirming the rollback undoes both, not just the failing one.

A second file, `rust/node/tests/security_audit_atomic_rejection_restart.rs`,
covers crash-recovery / restart consistency directly: a real `Node`
mines two real blocks (auto-persisted), is fed one structurally-invalid
block through the exact path a P2P-received block takes
(`try_accept_block`), and a brand-new `Node` is then built pointed at the
same on-disk chain-store file and told to reload it, simulating a
process restart. Its tip matches a reference that never saw the rejected
block, and the on-disk file itself contains exactly genesis + the two
real blocks -- nothing from the rejected one.

**Result: all 7 new tests pass** (6 in `sixcoin-core`, 1 in
`sixcoin-node`), and pass identically under `cargo test --release`.

---

## 5. What this report does NOT claim

- **Not a mutation/coverage-guided fuzzer.** `hypothesis`'s strategies
  here are still hand-written generators over bounded integer ranges, not
  a campaign that discovers its own edge cases via code coverage feedback
  (no `cargo-fuzz`/AFL equivalent exists for either language in this
  project yet -- see `docs/SECURITY_AUDIT_2026-12-16.md` §6 for the
  existing, separately-tracked gap on this for transaction/script
  validation specifically).
- **Fee-conservation property test uses small, synthetic amounts** (1-50
  base units, kept intentionally tiny so the bounded UTXO pool in the test
  doesn't run dry across up to 6 chained sends) -- it does not exercise
  amounts anywhere near the real chain's actual UTXO value scale
  (5,000,000,000 base units per coinbase).
- **The Rust reconciliation test is not run automatically** by `cargo test
  --workspace` or any CI (no CI exists in this repo at all -- see
  `docs/SECURITY_AUDIT_2026-12-16.md` §7). It must be invoked explicitly
  with the `--ignored` flag and a real chain-store file path. This is
  deliberate (see above), but means nothing currently guards against this
  specific reconciliation silently breaking as the Rust consensus code
  changes, unless someone re-runs it.
- **No property test here targets the P2P/sync layer** -- finding #22's
  periodic reconciliation work (`docs/P2P_SYNCHRONIZATION_SPEC.md`,
  `docs/FINDING_22_RESOLUTION_REPORT.md`) is tested separately and is not
  a monetary-policy concern.
- **Nothing here is deployed.** `tests/test_monetary_invariants.py`,
  `scripts/reconcile_supply.py`, and the new Rust test file are local to
  `security-audit-2026-12-16`, unmerged to `master`, and have no bearing
  on what the live seed node is currently running.
- **The emission schedule itself was not changed, and nothing here implies
  it should be.** Every test in this report exists to confirm the
  *existing* monetary policy is correctly enforced by both
  implementations -- not to propose a different one.
- **A real, separate scalability observation was found but NOT fixed
  here**, classified as a theoretical future risk, not a currently
  exploitable vulnerability: `Blockchain::accept_block` (both languages)
  takes a full O(UTXO-set-size) snapshot clone and an O(chain-height)
  active-chain clone on *every* call, even for a trivially-rejected
  1-block losing probe. Negligible at the real chain's current size
  (thousands of UTXOs/blocks), but a genuine future consideration as the
  chain grows; fixing it would be a non-trivial refactor of consensus-
  critical reorg logic, out of scope here without separate authorization.
- **The slow property-based fuzz test investigated for this audit**
  (`rust/core/tests/fuzz_chainstate.rs`) was confirmed to be slow because
  of real proof-of-work mining in its own test setup (linear in case
  count, ~24.5s/case measured with `PROPTEST_CASES=4`), not because of
  algorithmic complexity in the consensus/reorg logic under test, and its
  input ranges are fixed by the test author, not externally supplied --
  this specific test's runtime is not evidence of a DoS risk from
  adversarial input.

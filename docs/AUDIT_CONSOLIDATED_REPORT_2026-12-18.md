# Consolidated monetary-integrity audit report — 2026-12-18

**Scope:** this session's final verification pass, requested explicitly
as a consolidated report covering confirmed vulnerabilities and their
resolution, defensive hardening, exact test results, remaining risks,
consensus compatibility, commit hashes, mainnet supply reconciliation,
and recommended next steps before independent external auditing. It
supersedes nothing in `docs/SECURITY_AUDIT_2026-12-16.md` (the master
audit document, findings #1-#23) or `docs/RISK_REGISTER.md` -- it is a
focused summary of this session's work, with pointers back to the
detailed sections there.

**Branch:** `security-audit-2026-12-16`, purely local -- confirmed via
`git branch -vv` showing no tracking remote. Nothing described here is
merged to `master` or deployed to the public seed node
(`35.253.143.175`) or any other node, except finding #20 (a prior
session's work, deployed 2026-12-18 via a standalone hotfix, unrelated
to this report -- see `docs/MAINNET_UPGRADE_PLAN.md`).

---

## 1. Confirmed vulnerabilities and their resolution

### Finding #23 -- fee/subsidy-ceiling arithmetic, Rust only

- **What:** `rust/core/src/chainstate.rs`'s `total_fees` accumulation and
  the `expected_subsidy + total_fees` coinbase-value ceiling used
  unguarded `u64` arithmetic (two call sites each, `_apply_block` and
  `build_block_template`) -- silently wraps on overflow in a release
  build (no `overflow-checks` profile configured anywhere in
  `rust/Cargo.toml`).
- **First fix, superseded:** `saturating_add` at all four sites, matching
  finding #1's established pattern.
- **The gap, found during review of that same fix:** `claimed`
  (`coinbase.total_output_value()`, finding #1) is *also*
  `saturating_add`. If `claimed` and the ceiling independently overflow
  u64 for different true reasons, both saturate to the identical
  representable maximum, and `claimed > max_allowed` reads
  `u64::MAX > u64::MAX` = false -- a genuine over-claim would be wrongly
  **accepted**. Saturating both sides of an inequality can mask a real
  violation.
- **Resolution:** the two ceiling sites (not the claimed-side
  `total_output_value()`, which stays `saturating_add` and is correct on
  its own now) switched to `checked_add` with explicit rejection
  (`ConsensusError::FeeCeilingOverflow`), using the existing
  snapshot/restore rollback discipline.
- **Proven unreachable on any valid chain, not just "not observed":**
  `total_fees` in a block is bounded by total circulating supply at that
  height, bounded by `max_future_supply_base_units` = 2,099,999,997,690,000
  (~2.1e15), ~8,800x smaller than `u64::MAX` (~1.8e19). No sequence of
  valid `accept_block` calls from genesis can make this overflow;
  reaching it requires directly seeding a UTXO, bypassing consensus.
  **Zero liveness cost** to the fix: the branch it guards can never
  trigger on a real block.
- **Directly reproduced and closed:** a new test
  (`a_forged_overflowing_coinbase_can_no_longer_be_masked_by_an_also_overflowing_fee_ceiling`,
  `rust/core/tests/security_audit_fee_overflow.rs`) constructs the exact
  masking scenario (a forged, overflowing coinbase alongside a
  genuinely-overflowing fee total, both via consensus-bypassing test
  setup) and confirms the corrected design rejects it with
  `FeeCeilingOverflow`, never reaching the comparison where masking would
  occur.
- **Python unaffected:** `sixcoin/chainstate.py` already uses
  arbitrary-precision `int`; no change needed.

See `docs/SECURITY_AUDIT_2026-12-16.md` §3 (#23) and
`docs/MONETARY_INVARIANTS_REPORT.md` §3 for full detail.

### Atomicity of block rejection (audit item, not a numbered finding -- confirmed sound, with new regression coverage)

Confirming `persist_chain()`/`_persist_chain()` is only ever called after
a successful `accept_block` (true in both languages, both the P2P-receive
and self-mining paths) is necessary but was not previously backed by
in-memory-state regression tests. New tests confirm a rejected block
leaves the full UTXO set, active chain, tip, and block index
byte-for-byte unchanged across six scenarios (structural failure,
mid-block tx-validation failure, bad-coinbase-value, the new
fee-ceiling-overflow, a losing side-branch probe, and a multi-block
reconnection where an earlier block provisionally applies before a later
one fails) plus a real process-restart consistency test. No bug was
found here -- this closes a **verification gap**, not a vulnerability.

---

## 2. Defensive hardening changes (this session, beyond finding #23 itself)

- `rust/core/src/tx.rs`: `Transaction::verify`'s final fee downcast
  (`(total_in - total_out) as u64`) hardened to
  `.min(u64::MAX as u128) as u64` -- the fee-conservation comparison
  itself was already exact (full `u128`), but the *returned* fee value's
  downcast could theoretically truncate for an unreachably-large
  `total_in`. Defense-in-depth, not a fix for an observed path.
- `rust/wallet/src/lib.rs`: three client-side-only sums
  (`prepare_send`'s target/UTXO-selection totals, `human_summary()`'s
  display sum) switched to `saturating_add`/`fold` -- never touch
  consensus, always backstopped by the server-side `u128` check
  regardless; purely local-wallet robustness.
- `tests/test_monetary_invariants.py` (new, 10 tests): property-based
  (via `hypothesis`) monetary invariants -- subsidy monotonicity,
  cumulative-emission closed-form equivalence, max-future-supply
  boundedness, fee conservation under randomized real sends, double-spend
  prevention (mempool and confirmed-block level), generalized reorg
  accounting, absurd forged-coinbase rejection, and two deterministic
  boundary cases. Every `@given` test is pinned with an explicit `@seed`
  for reproducibility (see `MONETARY_INVARIANTS_REPORT.md` for the exact
  seeds and timings).

---

## 3. Exact test results

All commands run from a clean state (no stray processes, confirmed via
`Get-CimInstance`/`ps aux` before each run).

| Suite | Command | Result |
|---|---|---|
| Full Python suite | `python -m pytest -q` | 563 passed, 1 skipped (finding #16's POSIX-only test) |
| Monetary invariants (seeded) | `pytest tests/test_monetary_invariants.py -v --durations=0` | 10 passed, 8.01s total |
| `sixcoin-core` (debug, post-fix) | `cargo test -p sixcoin-core` | all passed, incl. the 3 rewritten `security_audit_fee_overflow.rs` tests and the 6 new `security_audit_atomic_rejection.rs` tests (see below for the full-workspace confirmation) |
| Boundary-value tests, release | `cargo test -p sixcoin-core --release --test security_audit_coinbase_overflow --test security_audit_fee_overflow --test security_audit_atomic_rejection` | 11/11 passed, **identical accept/reject verdicts to debug** |
| Independent supply reconciliation, Python | `python scripts/reconcile_supply.py <fresh snapshot>` | tip height 6100, hash `00000010ab2b1ddbb2cecedb9a1c48106a312aa620094b3a5737d05136eeaaf1`, issuance == UTXO value == 30,505,000,000,000 base units |
| Independent supply reconciliation, Rust | `SIXCOIN_RECONCILE_CHAIN_STORE=<same file> cargo test -p sixcoin-core --test security_audit_independent_supply_reconciliation -- --ignored --nocapture` | identical tip height/hash/issuance/UTXO value to Python, byte-for-byte |
| Full workspace (final confirmation, post finding #23 redesign) | `cargo test --workspace` | **29/29 test binaries `ok`, 0 failed, 0 panicked** (includes `fuzz_chainstate.rs`'s real-PoW property tests and every security-audit regression test across all four crates) |

---

## 4. Consensus compatibility assessment

- **Debug vs. release:** empirically verified identical for every
  boundary-value test this session touched (`security_audit_coinbase_overflow.rs`,
  `security_audit_fee_overflow.rs`, `security_audit_atomic_rejection.rs`)
  under both `cargo test` and `cargo test --release`. The one place this
  workspace's missing `overflow-checks` profile could plausibly cause a
  debug/release split at a monetary site (an unguarded `+=`/`+`) no
  longer exists after finding #23's fix.
- **Python vs. Rust:** finding #23's `checked_add`+reject never diverges
  from Python's arbitrary-precision arithmetic on any reachable value,
  because the branch it guards is itself unreachable in both languages.
  The independent supply reconciliation (Sec. 3) confirms byte-identical
  consensus outcomes (tip height, tip hash, issuance, UTXO value) across
  6,100 real, live-mainnet blocks, replayed independently through each
  language's own `accept_block`.
- **No consensus rule, emission schedule, or historical chain state was
  changed.** Every change this session either hardens an
  already-unreachable-on-valid-chains arithmetic path (finding #23) or
  adds read-only verification (the reconciliation scripts/tests, the
  atomic-rejection regression tests). None of it alters what a
  currently-deployed node would accept or reject on the real chain as it
  exists today.

---

## 5. Remaining security risks (not fixed this session, explicitly not overstated as resolved)

- **No coverage-guided/mutation fuzzer** exists for transaction/script
  validation in either language (tracked since `SECURITY_AUDIT_2026-12-16.md`
  §6, unchanged this session).
- **A real, separate scalability observation, not fixed:**
  `Blockchain::accept_block` (both languages) takes a full
  O(UTXO-set-size) snapshot clone and an O(chain-height) active-chain
  clone on every call, even for a trivially-rejected losing probe.
  Negligible at the real chain's current size; a genuine future
  consideration as the chain grows. Fixing it is a non-trivial
  consensus-logic refactor, out of scope without separate authorization.
- **Finding #22's P2P reconciliation fix is not deployed**, and still
  lacks an RPC-exposed monitoring route, a dedicated adversarial-peer
  load test, a multi-node partition simulation, and a sustained-load
  resource measurement (`docs/RISK_REGISTER.md` R-25).
- **No external, independent review has occurred** for any finding in
  this repository, this session's work included.
- **Finding #23 and its regression tests are local and unmerged**; the
  live public seed node still runs the pre-#23 code (which, per the
  reachability proof above, has never actually been exploitable on the
  real chain -- but the hardening and its tests are not yet protecting
  that node either).

---

## 6. Mainnet supply reconciliation (fresh snapshot, not reused from an earlier pass)

Fetched directly from the live public seed node
(`gcloud compute ssh sixcoin-seed-node ... sudo cat
/home/sixcoin/sixcoin/seed_data/chain.json`) at verification time:

| | Value |
|---|---|
| Blocks | 6,101 (genesis through height 6,100) |
| Tip hash | `00000010ab2b1ddbb2cecedb9a1c48106a312aa620094b3a5737d05136eeaaf1` |
| Total coinbase issuance | 30,505,000,000,000 base units |
| Total UTXO value | 30,505,000,000,000 base units (exact match) |
| Max future supply (emission cap) | 2,099,999,997,690,000 base units (20,999,999.9769 SIXC) |
| % of max future supply issued | 1.4526% |

Confirmed independently and identically in Python (`scripts/reconcile_supply.py`)
and Rust (`security_audit_independent_supply_reconciliation.rs`), each
replaying the full chain through its own, separate `accept_block`
implementation. This snapshot is 9 blocks newer than an earlier one
fetched the same session, which was deliberately not reused, per
instruction to reconcile against a fresh copy rather than a stale one.

---

## 7. Commit hashes

Already on the branch before this session's work (not part of this
report's new work, listed for reference):

| Commit | Scope |
|---|---|
| `648c47e` | Finding #22, full fix (periodic P2P sync reconciliation) |
| `e0c03eb` | Finding #22, live cross-language test |
| `007530e` | Finding #22, spec + resolution report |
| `b21f837` | Finding #22, audit/risk-register/readiness doc updates |

New commits from this session's monetary-integrity verification pass
(separated per the request that monetary-integrity and P2P-reliability
work land as distinct commits -- P2P reliability is entirely the #22
commits above, already landed), immediately following this report's own
commit in `git log` on `security-audit-2026-12-16`:

1. Test/tooling infrastructure, no behavior change: `requirements-dev.txt`,
   `tests/test_monetary_invariants.py`, `scripts/reconcile_supply.py`,
   `rust/core/tests/security_audit_independent_supply_reconciliation.rs`.
2. Finding #23's fix, its proof tests, the atomic-rejection regression
   tests, and all documentation updates (this report included):
   `rust/core/src/chainstate.rs`, `rust/core/src/tx.rs`,
   `rust/wallet/src/lib.rs`, `rust/core/tests/security_audit_fee_overflow.rs`,
   `rust/core/tests/security_audit_atomic_rejection.rs`,
   `rust/node/tests/security_audit_atomic_rejection_restart.rs`,
   `docs/MONETARY_INVARIANTS_REPORT.md`, `docs/SECURITY_AUDIT_2026-12-16.md`,
   `docs/RISK_REGISTER.md`, `docs/PRODUCTION_READINESS_REPORT.md`,
   `docs/AUDIT_CONSOLIDATED_REPORT_2026-12-18.md`.

Run `git log --oneline -3` on this branch for the exact hashes.

---

## 8. Recommended next steps before independent external auditing

1. Merge the finding #23 fix (and its regression tests) to a reviewable
   state and have at least one other person independently re-derive the
   reachability proof in Sec. 1 before treating it as settled -- it is a
   mathematical argument, not just a passing test suite, and deserves a
   second set of eyes.
2. Add a coverage-guided fuzzer (`cargo-fuzz` or equivalent) for
   transaction/script parsing in Rust, and an AFL/Atheris-style
   equivalent for Python's parser, specifically targeting the
   differential-corpus infrastructure already in place
   (`tests/test_differential_fuzz_corpus.py`) so a future divergence is
   found by a campaign, not by manual code review.
3. Address the O(UTXO-set-size) snapshot-clone cost in `accept_block`
   before the real chain grows large enough for it to matter -- today it
   is free, but it is a standing architectural decision worth revisiting
   deliberately rather than discovering under load.
4. Deploy finding #22's full fix (and, once reviewed, finding #23's) to
   the public seed node, with the same explicit-authorization and
   verified-rollback discipline used for finding #20's hotfix.
5. Commission actual independent external review -- nothing in this
   repository, including this report, is a substitute for that.
6. Continue running the independent supply reconciliation periodically
   (not just at audit time) against a live snapshot, ideally automated
   on a schedule rather than manually triggered each session.

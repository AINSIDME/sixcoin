# Production readiness report

Status 2026-12-18. Scored against the acceptance conditions this session's
own request set, honestly — including where the answer is "not yet," which
is most of them. This report does not declare SIXC 100% secure or production
ready, and no scorecard here should be read that way.

## Acceptance conditions, checked one by one

**"No existan vulnerabilidades críticas o altas conocidas sin resolver."**
**Partially met.** Finding #20 (critical, direct fund theft) — the only
critical finding — **was deployed to the live public seed node on
2026-12-18**, as a standalone hotfix, authorized and verified live against
production (see `docs/MAINNET_UPGRADE_PLAN.md`'s "Executed" section). The
git-committed fix (`6732fb0`) itself is still unmerged; what's actually
running on the server is a separately hand-written, functionally-equivalent
patch, because the server's code predated the refactor `6732fb0` depends on.
Findings #6–#19 (various, lower severities) remain unmerged and undeployed.

**"La interoperabilidad de wallets esté demostrada."**
**Partially met, for CLI ↔ browser specifically.** Demonstrated with a real
cross-implementation test (CLI-exported wallet opened in an actual browser,
and vice versa) — see `docs/WALLET_FORMAT_SPEC.md` and
`docs/WALLET_TEST_REPORT.md`. **Not demonstrated**: Windows/Linux/macOS
(the CLI is the same Python code on all three, but this was only actually
run on Windows this session), Android, or any mobile browser — those
platform claims from the original request are not backed by any test run
here and are not claimed as done.

**"La recuperación de fondos haya sido probada."**
**Partially met.** Recovery via the encrypted-file-plus-password path and
the raw-key path were both exercised in a real browser and in Python (see
`WALLET_TEST_REPORT.md`). **Not met**: a genuine cross-device recovery test
(the specific test the original request named) has not been performed.

**"Las pruebas obligatorias estén aprobadas."**
**Partially met.** What exists: 541 Python unit/integration tests passing,
a differential Python/Rust fuzz corpus (pre-existing), dependency scanning
(`pip-audit`/`cargo audit`, clean), and the scripted real-browser passes in
`WALLET_TEST_REPORT.md`. **Not met**: no mutation-guided fuzzing, no
property-based testing of the new wallet code specifically, no chaos/network-
partition/reorg testing this session, no CI coverage of the browser wallet
code at all (R-23 in `RISK_REGISTER.md`).

**"Las limitaciones estén documentadas."**
**Met**, to the extent this session could find and state them —
`docs/KNOWN_LIMITATIONS.md`, `docs/RISK_REGISTER.md`,
`docs/WALLET_THREAT_MODEL.md`, and `docs/WALLET_TEST_REPORT.md` all state
real, specific gaps rather than vague caveats. A document saying "all
limitations are documented" can never be fully verified true (an unknown
limitation is, by definition, not in it) — met here means "every limitation
this session's own work surfaced is written down," not "there are no more
limitations."

**"La actualización de mainnet esté coordinada."**
**Not met.** `docs/MAINNET_UPGRADE_PLAN.md` exists and analyzes the
deployment carefully, but describes a plan, not an executed, authorized
coordination. No maintenance window has been scheduled; no deployment has
happened as part of this session.

**"El despliegue haya sido verificado."**
**Partially met.** The finding #20 hotfix's deployment *was* verified: tip
height/hash unchanged across the restart, both services `active`, and a
live `/submit_tx` call against production confirming the fix actually
rejects the attack. The CLI interop code and the new `wallet.html`
encryption have **not** been deployed anywhere (no live site change, no
`master` merge) — only finding #20 was authorized and deployed this
session.

**"La política monetaria esté verificada" (added 2026-12-18, finding #21's follow-up, §4).**
**Met.** A complete historical supply reconciliation against the real live
chain (all 6,087 blocks) found authorized issuance, actual issuance, and
total UTXO value all equal to the base unit, zero discrepancy — see
`docs/MONETARY_INTEGRITY_REPORT.md`. The max future supply (the 21M-style
cap) was independently derived from the halving schedule and confirmed
against every real coinbase value observed, not just reasoned about.

**"El consenso sea determinista" (finding #21, genesis reproducibility).**
**Met for what was actually tested.** The real mainnet genesis was
independently reproduced three ways without trusting the live node's own
self-report (a from-scratch `genesis-init` re-run, an independent hash
recomputation, and Rust's own pre-existing pinning test) — see
`docs/GENESIS_REPRODUCIBILITY_REPORT.md`. Finding #21 itself (the coinbase
`network` field quirk) is confirmed harmless to consensus and deliberately
left unfixed, since "fixing" it would itself break determinism relative to
the chain already on disk.

**"Disponibilidad ante compañeros P2P reales" (finding #22, fixed locally,
NOT deployed).**
**Fixed in code, not yet met in production.** The original gap — an
already-connected peer could fall permanently behind the chain tip with no
symptom and no self-healing once `inv_block` gossip was lost — now has a
complete, gossip-independent fix in both languages: a periodic
reconciliation loop (`sixcoin/node.py::_sync_reconcile_loop`,
`rust/node/src/node.rs::sync_reconcile_loop`) that pings peers for their
current height on a fixed timer and proactively requests missing blocks,
independent of whether any `inv_block` ever arrives — see
`docs/P2P_SYNCHRONIZATION_SPEC.md`, `docs/FINDING_22_RESOLUTION_REPORT.md`,
and `docs/RISK_REGISTER.md` R-25 (now `Fixed (local, unmerged)`). Verified
to recover even under a total, permanent `inv_block` blackout, and verified
cross-language over a real live Python↔Rust P2P connection in both
directions. Still local to `security-audit-2026-12-16`, unmerged, not
deployed to the live seed node (see `docs/DEPLOYMENT_VERSION_MATRIX.md`);
and still missing a dedicated adversarial-peer load test, a multi-node
partition simulation, and a sustained-load resource measurement — tracked
for the pending network stress test report.

**"Integridad monetaria bajo condiciones adversariales y de límite"
(added 2026-12-18, final monetary-integrity verification pass, finding
#23).**
**Met for what was tested, with remaining gaps documented, not hidden.**
A code-audit finding (#23: unguarded `u64` fee/subsidy-ceiling arithmetic
in Rust, and a real logical gap in the first `saturating_add` fix, caught
during review) was corrected to `checked_add` with explicit rejection,
proven mathematically unreachable on any valid chain under the real
emission schedule, and verified identical in debug and release builds —
see `docs/MONETARY_INVARIANTS_REPORT.md` §3. Atomic-rejection regression
tests (item B: 6 new Rust tests plus 1 restart-consistency test) confirm
a rejected block leaves UTXO state, chain tip, block indexes, and
persistent storage byte-for-byte unchanged, including the specific
partially-validated-multi-block-batch scenario. Supply reconciliation was
re-run against a freshly-fetched mainnet snapshot (6,101 blocks, tip
height 6100 — 9 blocks newer than the session's earlier snapshot),
independently in Python and Rust, with identical results. **Not fully
exhaustive**: no coverage-guided/mutation fuzzer exists for either
language yet; a real, separate O(UTXO-set-size) scalability observation
in `accept_block`'s snapshot/backup was found and documented, not fixed
(non-trivial consensus refactor, out of scope without authorization).

**"Se haya realizado una revisión independiente antes de recomendar el uso
con fondos reales."**
**Not met, explicitly.** No external party has reviewed any of this —
neither the original 20 security-audit findings nor this session's wallet
encryption work. Do not read anything in this repository as a substitute
for that.

## Overall

**Still not production ready**, by the acceptance bar this session's own
request set — but the single most urgent item (finding #20, direct fund
theft, the only critical finding) is now actually closed in production, not
just in a local branch: deployed 2026-12-18 with explicit authorization,
verified live against the real `/submit_tx` endpoint, with the real chain
confirmed to hold zero already-stolen UTXOs of this kind. `docs/wallet.html`
also went from "shows a cleartext private key" to "encrypts client-side
with a password, self-verifies the backup, and now interoperates with the
CLI's own wallet format" — a real, tested improvement, not deployed anywhere
public yet. Neither closes the full gap to production readiness: 19 of 20
findings remain unmerged/undeployed, and the project still has zero
independent external review.

## What would need to happen next, roughly in order

1. ~~Explicit authorization to merge and deploy at least finding #20's fix~~
   — **done, 2026-12-18** (see `MAINNET_UPGRADE_PLAN.md`). Next: decide
   whether/when to also merge the committed `6732fb0` to `master`, so the
   git history and the live server agree on what's actually running there.
2. A real external security review, even a limited-scope one, before any
   claim of fund-custody readiness.
3. CI coverage for the browser wallet code (currently zero).
4. A genuine cross-device/cross-platform recovery test.
5. The remaining findings (#6–#19) merged and deployed, with the
   maintenance-window coordination `docs/SECURITY_AUDIT_2026-12-16.md` §8
   already describes for the behavior-changing ones.
6. ~~Finding #22's real fix~~ — **done, local/unmerged** (periodic
   gossip-independent reconciliation loop, both languages; see
   `docs/P2P_SYNCHRONIZATION_SPEC.md` and
   `docs/FINDING_22_RESOLUTION_REPORT.md`). Next: a dedicated
   adversarial-peer load test, a multi-node partition simulation, a
   sustained-load CPU/RAM/bandwidth measurement, and merging/deploying it
   to the live seed node (currently still running the old logic).
7. The separately-authorized, controlled real-mainnet transaction
   validation described in `docs/MAINNET_TRANSACTION_VALIDATION_PLAN.md`
   — the first real non-coinbase transaction this chain would ever see,
   not run this session.

# Production readiness report

Status 2026-12-18. Scored against the acceptance conditions this session's
own request set, honestly — including where the answer is "not yet," which
is most of them. This report does not declare SIXC 100% secure or production
ready, and no scorecard here should be read that way.

## Acceptance conditions, checked one by one

**"No existan vulnerabilidades críticas o altas conocidas sin resolver."**
**Not met.** Finding #20 (critical, direct fund theft) has a fix committed
and tested on `security-audit-2026-12-16` but **is not merged to `master`
or deployed to the public seed node**. Until it is, the live mainnet runs
unpatched code. See `docs/MAINNET_UPGRADE_PLAN.md`. Findings #6–#19 (various
severities) are in the same unmerged/undeployed state.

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
**Not applicable / not met** — nothing from this session (the finding #20
fix, the CLI interop code, or the new wallet.html encryption) has been
deployed to the live public seed node or pushed to `master`. The *previous*
session's block-explorer deployment was verified (see this repo's commit
history around 2026-12-17/18) but that is unrelated to this session's work.

**"Se haya realizado una revisión independiente antes de recomendar el uso
con fondos reales."**
**Not met, explicitly.** No external party has reviewed any of this —
neither the original 20 security-audit findings nor this session's wallet
encryption work. Do not read anything in this repository as a substitute
for that.

## Overall

**Not production ready**, by the acceptance bar this session's own request
set. What changed concretely this session: finding #20 is understood more
thoroughly (real-chain scan confirms no existing stolen funds, mempool/block
paths both confirmed to reject it, a deployment plan exists), and
`docs/wallet.html` went from "shows a cleartext private key" to "encrypts
client-side with a password, self-verifies the backup, and now
interoperates with the CLI's own wallet format" — a real, tested
improvement, not a cosmetic one. Neither of those closes the gap to
production readiness by itself; both still require explicit authorization
to deploy, and the project still has zero independent external review.

## What would need to happen next, roughly in order

1. Explicit authorization to merge and deploy at least finding #20's fix
   (highest urgency, lowest risk — see `MAINNET_UPGRADE_PLAN.md`).
2. A real external security review, even a limited-scope one, before any
   claim of fund-custody readiness.
3. CI coverage for the browser wallet code (currently zero).
4. A genuine cross-device/cross-platform recovery test.
5. The remaining findings (#6–#19) merged and deployed, with the
   maintenance-window coordination `docs/SECURITY_AUDIT_2026-12-16.md` §8
   already describes for the behavior-changing ones.

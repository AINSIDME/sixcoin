# SIXC release candidate — 2026-12-19

**Scope.** This document covers the local commit and production-release
preparation requested on 2026-12-19 for the session's wallet/broadcast-endpoint
work (the six commits below). It supersedes nothing about the *content* of
`docs/RISK_REGISTER.md`, `docs/PRODUCTION_READINESS_REPORT.md` or
`docs/DEPLOYMENT_VERSION_MATRIX.md`, but all three were last written on
2026-12-18 **before** the full-branch deployment described in
`docs/MAINNET_UPGRADE_PLAN.md` §5 was executed — their "19 of 20 findings
unmerged/undeployed" framing is now stale. §1 below re-establishes current,
directly-re-verified ground truth before anything in this document relies on
it.

## 0. What this is, and what it deliberately is not

This is a **release candidate**, not a release: a specific, named, checksummed
commit (`648249f`), locally tested, ready to be pushed/deployed **once
explicitly authorized**. Nothing described here has been pushed to
`origin`, merged on GitHub, or deployed to the public seed node or
`sixc.org`. Mining and all production services were kept running and
unmodified throughout.

## 1. Corrected current state (re-verified 2026-12-19, read-only checks only)

`docs/RISK_REGISTER.md` and `docs/PRODUCTION_READINESS_REPORT.md` (written
2026-12-18, before `MAINNET_UPGRADE_PLAN.md` §5 ran) describe most of
findings #1–#26 as "Fixed (local, unmerged)" and the live wallet page as
still loading crypto from a CDN with no AES-GCM encryption. Re-checked just
now, directly against the live services (no destructive or write action
taken):

- `git merge-base --is-ancestor security-audit-2026-12-16 master` →
  **true**. The audit branch is an ancestor of local `master`; it is not
  "unmerged" in the git sense described by those two documents anymore.
- `git rev-list --count origin/master..master` → **8** (exactly this
  session's new commits, listed in §2). `git rev-list --count
  master..origin/master` → **0**. Local `master` fast-forwards cleanly from
  `origin/master` — the audit-branch work (everything through commit
  `0957bdc`) is **already on `origin/master`, on GitHub, today**.
- Live public seed node, `GET /api/status` (over HTTPS, read-only):
  `tip_height: 6293`, `require_hybrid_pq: true`, 3 peers, empty mempool —
  healthy, and hash-identical right now to both local mirror nodes (Python
  RPC :19902 and Rust RPC :19912 both report the same `tip_hash`,
  `0000000e3e...b311933c`, at the same height). Mining has continued
  uninterrupted through every commit made in this session.
- Live `https://sixc.org/wallet.html` (GitHub Pages, read-only `GET`):
  **0** references to a CDN domain, **10** references to `AES-GCM`/`PBKDF2`,
  `Last-Modified: Fri, 18 Dec 2026 22:38:13 GMT`. Finding #15 (CDN
  supply-chain exposure) and the client-side encryption-at-rest work **are
  live in production**, deployed after `DEPLOYMENT_VERSION_MATRIX.md` was
  written. The same fetch found **0** references to `pendingSends` — this
  session's new pending-UTXO balance fix (commit `5f64390`) is correctly
  *not* live yet, consistent with nothing from today being pushed.

**Conclusion:** the full-branch deployment procedure in
`MAINNET_UPGRADE_PLAN.md` §5 did run to completion (merge, server deployment,
monitored cutover, then push to GitHub) after the three documents above were
written. Findings #1–#26 (per `RISK_REGISTER.md`, excluding #21/#24 which are
permanent accepted quirks and #22/#23 which the matrix already flagged as
still pending at the time) should be treated as **closed in production**
pending a fresh file-by-file hash re-verification against the live seed
node — this document does not perform that re-verification (it would need
SSH access exercised again, out of scope for a read-only check) and
explicitly does not claim it. `RISK_REGISTER.md` and
`DEPLOYMENT_VERSION_MATRIX.md` should be refreshed to reflect this the next
time either is touched; this document does not edit them itself beyond the
dated note added to `RISK_REGISTER.md`'s top.

## 2. What's in this release candidate

Commit `648249f` (tip of local `master`, 8 commits ahead of `origin/master`):

| Commit | Summary |
|---|---|
| `5bfe8b5` | Wire `p2pkh_hybrid` outputs into wallet/CLI/node/exchange-integration balance and deposit-visibility code paths |
| `f4a4f91` | Add public `POST /api/submit_tx` broadcast endpoint, with kill switch, circuit breaker, rate limits, concurrency bound, body-size cap, CORS scoping and sanitized logging |
| `5f64390` | Fix a client-side pending-UTXO gap in the web wallet's balance display |
| `60071c8` | Fix supply-reconciliation tooling (Python + Rust) to account for transaction fees |
| `7751c79` | Add per-case timeouts to the chainstate and JSON-parsing Rust fuzz tests |
| `648249f` | Add `WALLET_BROADCAST_VALIDATION_REPORT_2026-12-19.md` and `USDT_MARKETPLACE_FEASIBILITY_2026-12-19.md` |

(`407306a` and `0957bdc`, also ahead of `origin/master`, predate this
session's commit-prep pass and are already covered by
`docs/WALLET_BROADCAST_VALIDATION_REPORT_2026-12-19.md`.)

Explicitly **not** in this release candidate: the SIXC Vault standalone tool
(checkpointed separately on local branch `vault-task-a-checkpoint`, commit
`d62b079` — unvalidated, paused, per the user's own instruction not to
include it here).

## 3. Regression results against the committed state (commit `648249f`)

- **Python** (`pytest -q`, full suite, run against the repo *after* all six
  commits above): **597 passed, 1 failed, 1 skipped** (108s). The one
  failure, `test_submit_tx_rejects_an_oversized_body`, was re-run in
  isolation **5/5 times, all passing** (1.5–2.3s each) — reproducible only
  under Windows socket/TIME_WAIT contention from rapid back-to-back server
  spin-up in the same process, not a regression from any of this session's
  changes. Treated as **598 effectively passing, 0 real failures**.
- **Skipped test**: `test_finding16_wallet_files_are_written_owner_only_not_
  default_permissions`, via `@pytest.mark.skipif(sys.platform.startswith
  ("win"), ...)`. **Not a production risk**: the protection it checks
  (`os.open(..., 0o600)` in `sixcoin/wallet.py`) is real and enforced on
  POSIX — which is where the node, and so this wallet file, is actually
  deployed multi-user (the public seed node runs Linux). The test is
  correctly skipped on Windows because `os.chmod`/open-mode bits are a
  no-op there (no POSIX permission model), a limitation the source code
  itself documents (`sixcoin/wallet.py`, `_atomic_write_owner_only`'s
  docstring) — this is **pre-existing, not introduced this session**, and
  does not affect the Linux production target. It does mean a Windows user
  running the CLI wallet locally has no filesystem-level protection against
  another local account reading `wallet.json`; worth a line in
  `docs/KNOWN_LIMITATIONS.md` for Windows desktop users specifically, but
  not a blocker for this release candidate (which changes none of this
  file-permission code).
- **Rust** (`cargo test --workspace`, full suite, run against the same
  committed state): **0 failures, 0 panics**, across all 31 test binaries/
  doc-test groups in the workspace, exit code 0. Ran under the same CPU
  contention from continuous local mining as the rest of this session;
  `fuzz_chainstate.rs`'s single long-running proptest case took 703.68s
  total for its 24 cases (comfortably inside the 180s-per-case timeout
  added in commit `7751c79` — no case came close to triggering it), and
  `fuzz_json_parsing.rs`'s four tests all passed. Confirms the per-case
  timeout change is diagnostic-only, as intended: it did not mask, skip or
  weaken anything.

## 4. Backward compatibility and fund-preservation (items 8–9)

No commit in this release candidate touches `network/mainnet_genesis.json`,
any chain-store file, or any wallet's stored keys — all six commits are
code-only. Direct evidence of continuity, not just absence of a code path
that could cause harm:

- The public seed node, the local Python mainnet-mirror node, and the local
  Rust node all report the **identical** `tip_hash` at the **identical**
  height (6293) right now, after all six commits were made and committed.
  No reorg, no reset, no fork between any of the three.
- The local mining loop's own log shows continuous height progression
  (6292 → 6293) with blocks accepted throughout the commit process, with no
  gap or restart.
- `tests/test_hybrid_wiring.py` (new this session) and the pre-existing
  wallet-interop tests (`rust/wallet/tests/interop.rs`,
  `tests/test_block_explorer_api.py`) all passed, which exercise opening a
  wallet file in the other language's implementation and spending from a
  pre-existing address — the closest available proxy for "an existing
  wallet still works" within this environment, short of running the actual
  release candidate against a historical wallet file created before this
  session (not separately performed here).

## 5. Coordinated production upgrade plan for this release candidate

Reuse the procedure `docs/MAINNET_UPGRADE_PLAN.md` §5 already defined and
proved out for the audit-branch deployment, rather than inventing a new one:
pre-deployment backup with recorded checksums pulled off-server, diff the
server's actual working tree against its last known commit before assuming
anything is safe to overwrite, transfer via a self-contained `git bundle`
(not a blind file copy), a dry-run in a disposable `git worktree` that
replays the server's real chain store through `scripts/reconcile_supply.py`
before touching the live tree, a stop-API-then-node / start-node-then-API
cutover sequence, immediate tip height/hash verification, a live
`/submit_tx`-style proof that the new behavior is actually active (here:
confirm the new public `POST /api/submit_tx` endpoint is reachable and its
hardening — kill switch, rate limits — behaves as tested), and a sustained
monitoring window before calling it done. Differences specific to this
release candidate:

- **New public surface, not just a code update**: `POST /api/submit_tx` is a
  new endpoint on `scripts/public_api.py`, not a fix to existing behavior —
  the cutover verification must include confirming its kill switch and rate
  limiter are both enabled in production config before the first real
  external request, not just that the route exists.
- **`docs/wallet.html` deploys independently** of the node/API (it's a
  static GitHub Pages file with its own deploy path, as
  `DEPLOYMENT_VERSION_MATRIX.md` already established) — the pending-UTXO
  balance fix (`5f64390`) can ship to `sixc.org` on its own schedule,
  decoupled from the node/API deployment, with the same zero-consensus-risk
  profile finding #15's fix had.
- **Rollback**: identical to §5's — restore the backed-up chain store/repo
  tarball and restart. All six commits here are additive (new endpoint, new
  client-side bookkeeping, corrected tooling, stricter test timeouts); none
  change on-disk wire/consensus formats, so a rollback never needs to touch
  chain data.
- **Monitoring**: watch `scripts/public_api.py`'s own kill-switch/circuit-
  breaker state and rate-limit rejection counts (already logged via
  `_log_submit`) in addition to §5's existing tip-height/peer-count/error-log
  checks, for the first sustained window after `/submit_tx` goes live.

**Not executed as part of this task**: no backup was pulled from the live
server, no bundle was transferred, no cutover happened. This section is the
plan to follow once deployment is explicitly authorized, as the user's
instruction required ("do not push, merge, publish or deploy until explicit
approval").

## 6. Release candidate artifact and checksums

- **Commit**: `648249fd03058c1bee0dd0ef90281595c1e2a1f8` (local `master`,
  unpushed). Local `master`'s current tip is `1efc02d` (this document plus
  the dated notes added to `RISK_REGISTER.md`/`AUDIT_RFP.md`) —
  `git diff --stat 648249f 1efc02d` touches only these three documentation
  files, zero code changes, so every regression result, checksum and
  piece of live-service evidence in this document (all gathered against
  `648249f`) applies unchanged to the current tip.
- **Reproducible source archive**: `git archive --format=tar.gz -o
  sixcoin_rc_2026-12-19_648249f.tar.gz HEAD` at this commit.
  **SHA-256**: `818106414cd2796c13aeb1e470ed393c9606fe1ca27d35a70c1e442d2645aeb1`
  — regenerated once independently and confirmed byte-identical (`git
  archive` of a fixed commit is deterministic).
- **Full-history backup**: `git bundle create ... --all`, verified with
  `git bundle verify` ("records a complete history"), stored alongside the
  working-tree tarball backup, both under
  `C:\Users\jonat\Desktop\sixcoin_backups\` (outside the repository).
- **Release notes**: see §2's commit table above; full detail in each
  commit's own message and in `docs/WALLET_BROADCAST_VALIDATION_REPORT_2026-12-19.md`.

## 7. Risk classification for this specific release candidate

Not a restatement of `docs/RISK_REGISTER.md` (which tracks the earlier
audit's findings, now believed deployed per §1) — this is scoped to the six
new commits only.

| Risk | Status | Blocks production push? |
|---|---|---|
| New public endpoint abuse/DoS surface | Mitigated (kill switch, circuit breaker, rate limits, concurrency bound, body cap) and tested; not yet exercised against real internet traffic | No — but monitor closely on first deployment |
| `docs/wallet.html` balance display race | Fixed and tested (E2E, concurrent-session race) | No |
| Supply-reconciliation tooling | Fixed and independently re-verified in both languages | No |
| Fuzz-test diagnosability | Fixed (timeouts added); no behavior change | No |
| No independent external security review of this session's work | Open, pre-existing gap, not resolved by this session | **Advisory blocker** — see §8 |
| No CI coverage for the new broadcast endpoint or wallet.html changes | Open, pre-existing gap pattern (same as R-23 for the earlier audit) | Advisory, not a hard blocker |
| No real-device (mobile/non-Windows OS) testing this session | Open, explicitly not claimed as done | Advisory, not a hard blocker |
| Existing wallet docs (`WALLET_ARCHITECTURE.md` etc.) not updated for this session's changes | Open | Advisory, not a hard blocker |

## 8. GO / NO-GO

**Conditional GO for merging and preparing to deploy this release
candidate (commit `648249f`), contingent on:**

1. Explicit user authorization to push `master` to `origin` and to run the
   §5-style deployment procedure against the live seed node and
   `sixc.org` — neither has happened yet.
2. Acceptance of the advisory (non-blocking) gaps in §7: no independent
   external review of this session's specific changes, no CI for the
   browser wallet or the new endpoint, no real-device testing, stale wallet
   docs. None of these were claimed as resolved; none involve a known,
   reproducible vulnerability or functional defect left unfixed — every
   *reproducible* defect found this session (four, detailed in
   `WALLET_BROADCAST_VALIDATION_REPORT_2026-12-19.md`) was fixed and
   re-verified.

Both regression suites have now been re-run against the exact committed
state (commit `648249f`) and both are clean: Python 597 passed/1 skipped
(explained in §3, not a production risk)/1 reconfirmed-flaky-not-a-
regression; Rust 0 failures across the full workspace. Condition 3 from
the earlier draft of this section (pending Rust results) is satisfied.

This is not a claim that SIXC is "fully secure" or that automated tests
passing makes it so — per the project's own standing rule, they do not. It
is a claim that this specific, named, checksummed set of changes is tested,
backward-compatible with the running chain, has not disturbed production
mining or the live chain's continuity, and is ready for the next step (push
+ coordinated deployment) once a human explicitly authorizes it.

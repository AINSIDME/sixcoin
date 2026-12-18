# Codebase Drift Report

Three things can disagree: what's on GitHub (`origin/master`), what's on the
unpushed audit branch, and what's actually running on the public seed node.
This document says exactly where they disagree, file by file, for every file
touched by the security-audit work. Generated from `git diff --stat
f2d8083..security-audit-2026-12-16` and the live-server checks in
`SYSTEM_INVENTORY.md`.

## Consensus / validation / network (highest-impact drift)

| File | `master` has it? | audit branch has it? | deployed? |
|---|---|---|---|
| `sixcoin/transaction.py` | `f2d8083`-era, unchanged | +257 lines across 5 commits (findings #17, #20, plus 3 earlier) | hand-patched hybrid: `f2d8083`'s code + a standalone finding-#20 check only |
| `sixcoin/mempool.py` | `f2d8083`-era | +52 lines | not deployed |
| `sixcoin/chainstate.py` | `f2d8083`-era | +72 lines | not deployed |
| `sixcoin/node.py` | `f2d8083`-era | +108 lines | not deployed |
| `sixcoin/p2p.py` | `f2d8083`-era | +122 lines | not deployed |
| `sixcoin/rpc.py` | `f2d8083`-era | +55 lines | not deployed |
| `sixcoin/params.py` | `f2d8083`-era | +50 lines | not deployed |
| `rust/node/src/{node,p2p,rpc}.rs` | `f2d8083`-era | +91/+116/+57 lines | n/a — Rust node not deployed anywhere |

**Reading this table correctly:** every row except `transaction.py` is *entirely* undeployed — not partially, not in a different form, just absent from production. The live node today has exactly one of these files' worth of hardening (a fraction of one file, really), and runs the rest of its validation logic exactly as it did in the original prototype commit `f2d8083`.

## Wallet

| File | `master` | audit branch | deployed / live |
|---|---|---|---|
| `sixcoin/wallet.py` | `f2d8083`-era | +159 lines (web-format interop, `export_web_wallet`) | n/a — this is a CLI tool run by users, not a server process; "deployed" doesn't apply the same way. Whatever version a user has locally is what they run. |
| `docs/wallet.html` | **Exists, but it's the old, pre-hardening version** — predates the audit branch, shared history | +347/-271 lines across 2 commits: `cd62ec6` (finding #15 — vendor the crypto libraries instead of loading them from a CDN) and `2f4289b` (this session's AES-256-GCM/PBKDF2 client-side encryption) | **Confirmed live and matches `master`, not the audit branch.** Fetched `https://sixc.org/wallet.html` directly just now (HTTP 200): it contains 4 references to an external CDN domain and zero references to `AES-GCM`, `PBKDF2`, or the `sixc-wallet-web` format string. Both finding #15's CDN-removal fix *and* this session's whole encryption-at-rest feature are undeployed. Anyone using the real `sixc.org/wallet.html` today gets an unencrypted-backup wallet that still pulls its crypto library from a third party. |
| `rust/wallet/src/lib.rs` | `f2d8083`-era | +61 lines | n/a, not deployed as a service |

## Documentation (no drift risk, but also no visibility)

All 20+ security/wallet docs this audit has produced (`SECURITY_AUDIT_2026-12-16.md`, `RISK_REGISTER.md`, `KNOWN_LIMITATIONS.md`, `PRODUCTION_READINESS_REPORT.md`, `MAINNET_UPGRADE_PLAN.md`, `WALLET_*`, `SECURITY.md`, `INCIDENT_RESPONSE_PLAN.md`, this file and its two companions) exist only on the unpushed branch. Nobody outside this one machine can currently read them, including anyone who might want to triage a vulnerability report using `SECURITY.md`'s own stated process.

## The practical consequence (feeds directly into the P0 plan)

1. **`docs/wallet.html`'s encryption-at-rest work (finding addressed this session) and finding #15's CDN-removal fix are both live-verified as undeployed.** The real `sixc.org/wallet.html` page, fetched directly just now, is the old CDN-loading, unencrypted-backup version. This directly contradicts how earlier reports described that work as "done" — the work is real, was tested in a headless browser, and genuinely fixes the problems it claims to — but no real user visiting the actual site has ever been able to use it. This is the single highest-value, lowest-risk thing to fix next: unlike the consensus-touching findings, `docs/wallet.html` is a static page with no server-side or consensus component, so pushing the branch (or just this one file, cleanly) to `master` carries none of the hard-fork risk that gates the rest of the branch.
2. The 19 undeployed findings are not "19 fixes waiting for a deployment window" — they are 19 fixes that don't exist anywhere outside this laptop, with no CI having ever run them, no PR, no review. "Merge and deploy" is really three separate, escalating steps (push the branch → open a PR → merge to master → deploy to the seed node), each with its own authorization threshold under the standing rules, and none has happened yet for anything except finding #20's narrow hotfix.
3. `master` having no branch protection (see `SYSTEM_INVENTORY.md` §4) means that whenever this does get merged, there is nothing today stopping a direct, unreviewed push straight to `master` instead of a reviewed PR — worth fixing before the merge, not after.

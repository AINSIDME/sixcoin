# System Inventory

Generated 2026-12-18, by direct inspection (git, GitHub API, SSH to the live
seed node) — not restated from memory or from earlier reports. Where this
disagrees with an earlier document, this file is the newer measurement.

## 1. Git state

| Item | Value |
|---|---|
| Local branches | `master`, `security-audit-2026-12-16` (current), `explorer-2026-12-16`, `explorer-publish` |
| Remote (`origin`) | `https://github.com/AINSIDME/sixcoin.git` — public |
| `master` local vs `origin/master` | identical (`79a3a2d`), fully in sync |
| `security-audit-2026-12-16` pushed to origin? | **No.** `git ls-remote --heads origin security-audit-2026-12-16` returns nothing. This entire audit branch — all 26 commits, every finding fix, every new test, every doc — exists only on this one local machine. |
| `explorer-2026-12-16` / `explorer-publish` pushed to origin? | **No**, same check, both empty. |
| HEAD of `security-audit-2026-12-16` | `57988d8` |
| Merge base of `master` and `security-audit-2026-12-16` | `25fd5b3` |
| Commits on `security-audit-2026-12-16` not on `master` | 26 |
| Commits on `master` not on `security-audit-2026-12-16` | 10 — all post-dating the audit branch: the public block explorer (3 commits), branding/ticker consistency, homepage 3D-coin animation, mining-dashboard localization/English controls, Hebrew first-time-miner guide, homepage redesign, `CNAME`, and an "Acerca de" page. None of these touch consensus, wallet, or transaction-validation code. |

**Consequence:** nothing in this audit's work is visible on GitHub today. "Published" in any earlier report meant "committed on this local branch," not "pushed," unless explicitly qualified otherwise. Section 17 of the master prompt asks this to be resolved deliberately, not by an indiscriminate merge — see `CODEBASE_DRIFT_REPORT.md` and the P0 plan below for how.

## 2. Production (live seed node)

Host: `sixcoin-seed-node`, GCP project `still-life-generator`, zone `us-central1-a`, reached via `gcloud compute ssh`. Re-verified live just now, not assumed from the 2026-12-18 deployment record:

| Item | Value |
|---|---|
| `sixcoin-seed.service` | active (running) |
| `sixcoin-public-api.service` | active (running) |
| `sixcoin/transaction.py` SHA-256 | `f9b3c538f774870997c4ff4970f0dfd1af08c50b7701d2c521831eee6bd90da9` |
| Matches local record? | **Yes**, byte-identical to `docs/deployed-hotfixes/transaction.py.seed-node-2026-12-18.py` |
| Matches any git commit? | **No.** See `DEPLOYMENT_VERSION_MATRIX.md`. |
| Chain height (server's own `seed_data/chain.json`, read via `sudo`) | 6077 (up from 6074 at the last check two days ago — the chain is advancing normally through real mining, not stalled) |
| Backup of pre-hotfix file | present at `/home/sixcoin/sixcoin/sixcoin/transaction.py.pre-finding20-backup` |

The file is only readable by the `sixcoin` service user; the SSH login user (`jonat`) needed `sudo` to read `seed_data/chain.json`. This is correct, restrictive permissioning — noted here as a fact, not a finding.

## 3. CI/CD

`.github/workflows/ci.yml` (on `master`, so this is what actually runs):
- `python-tests`: `pip install --require-hashes` then `pytest tests/ -q`.
- `python-dependency-audit`: `pip-audit` against both requirement files.
- `rust-tests`: `cargo test --workspace`.
- `rust-dependency-audit`: `rustsec/audit-check`.
- Triggers: push/PR to `master` only.

Since `security-audit-2026-12-16` has never been pushed, **none of this session's or prior sessions' security-audit work has ever actually run in CI.** Every "541 passed" or "cargo test" result in this project's documentation is a local run on one machine, not a CI-verified one.

## 4. GitHub repository security posture (checked via `gh api`, not assumed)

| Feature | Status |
|---|---|
| Branch protection on `master` | **None.** `GET /branches/master/protection` → 404 "Branch not protected." Anyone with push access can push directly to `master`, force-push, or delete it; there is no required review, no required status check. |
| Dependabot vulnerability alerts (the GitHub-side feature toggle) | **Disabled on GitHub.** `GET /vulnerability-alerts` → 404 "Vulnerability alerts are disabled." This is a repo setting, separate from the file below, and nothing in this repo can flip it without pushing something and then toggling it in GitHub's settings. |
| `.github/dependabot.yml` (the version-update config file) | **Already exists locally** on this branch (added in an earlier session, per `RISK_REGISTER.md` R-OPS-1) — pip, cargo, and github-actions ecosystems, weekly. Like everything else on this branch, it has no effect until pushed: Dependabot only reads this file from whatever's on GitHub. |
| Code scanning (CodeQL or other) | **No analysis has ever run.** `GET /code-scanning/alerts` → 404 "no analysis found." |
| Secret scanning alerts | Query succeeded with an empty list (`[]`) — either enabled with nothing found, or returning empty because the feature isn't on; this token's scope wasn't enough to query the enablement setting itself, only alerts. Not resolved further without additional scope. |
| Repository visibility | Public. |

**This is a real, current gap, independent of the code-level findings:** the dependency-audit CI job (`pip-audit`, `rustsec/audit-check`) only runs *on push/PR to master*, and even then nothing enforces that a vulnerable dependency blocks a merge, because there is no branch protection requiring it to pass.

## 5. Dependencies

- Python: `requirements.txt` is hash-locked (`--require-hashes`), covering `coincurve`, `pqcrypto`, `cryptography` (added for the passphrase-encrypted wallet format), `cffi`, `pycparser` — with hashes recorded per-platform/per-CPython-version after an earlier fix for a Windows-only-hash bug (documented in the file's own header comment).
- Rust: five workspace crates (`rust/core`, `rust/crypto`, `rust/node`, `rust/wallet`, plus the top-level `rust/Cargo.toml`).

## 6. Untracked / local-only files present (left untouched, not part of this audit)

`chain-web-mainnet.json`, `local_mainnet_rust/` (a running local Rust node's own chain/wallet/logs), `scripts/iniciar_panel_wallet.vbs`, `scripts/ver_clave_rust.py`, and modifications in `docs/mine.html`. These are the user's own working files, confirmed present at session start and not created by this audit; none were read, modified, or committed.

## 7. What this inventory does *not* cover yet

Explorer/wallet-web live behavior, DNS/HTTPS header state (already measured once, in `WALLET_THREAT_MODEL.md` T3 — not re-measured here), and the Rust workspace's own test results (running in the background as this is written — see `DEPLOYMENT_VERSION_MATRIX.md` for the result once available).

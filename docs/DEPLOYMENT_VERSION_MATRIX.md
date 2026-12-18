# Deployment Version Matrix

What code is actually running where, as of 2026-12-18, re-verified directly
(SSH to the live host, `git` ancestry queries) rather than assumed from
earlier reports. Updated again 2026-12-18 (same day, later pass) per finding
#21's follow-up requirements §5/§6: added the file-by-file hash comparison
for every deployed Python module (not just `transaction.py`), the real
status of `docs/wallet.html`, and findings #21/#22's deployment status.

## `sixcoin/transaction.py` — the file at the center of finding #20

| Location | State |
|---|---|
| `origin/master` (GitHub, public) | Matches commit `f2d8083` exactly — an old prototype-era version. `git log f2d8083..master -- sixcoin/transaction.py` is empty: master has never touched this file since. No `p2ms_hybrid`, no `validate_script_shape`, no finding-#20 fix. |
| `security-audit-2026-12-16` (local only, unpushed) | 5 commits ahead of `f2d8083` on this file: `9d068ed`, `3d9d27d`, `17ec5d8`, `e2b183f` (finding #17's `validate_script_shape` refactor), `6732fb0` (finding #20's real fix, built on top of that refactor). |
| Live seed node (`/home/sixcoin/sixcoin/sixcoin/transaction.py`) | SHA-256 `f9b3c53…90da9`. **Matches neither of the above.** It is `f2d8083`'s file (the same one `master` still has) plus one hand-written function, `_validate_p2ms_shape`, inserted directly — a standalone patch built *because* `6732fb0` depends on the finding-#17 refactor, which was never authorized for deployment. Confirmed byte-identical to the file kept in this repo at `docs/deployed-hotfixes/transaction.py.seed-node-2026-12-18.py`. |

**In plain terms:** the live server is running `master`'s own code for this file, with one extra, narrowly-scoped security check bolted on by hand. It is not running the audit branch. It is not running the officially fixed version of this file either, in the sense of matching those bytes — it reproduces the same validation outcome through different code.

## Every other deployed Python module, file-by-file (corrected: not all frozen at `f2d8083`)

An earlier draft of this inventory assumed every deployed file matched
`f2d8083` just because `transaction.py` does. That was wrong, and was
caught by directly hashing every deployed file (`sha256sum`) against
`git show master:<file> | sha256sum` and `git show f2d8083:<file> | sha256sum`:

| File | Deployed matches |
|---|---|
| `sixcoin/transaction.py` | `f2d8083` + hand-written finding-#20 hotfix (see above) — **not** current `master` |
| `sixcoin/mempool.py` | Both `master` and `f2d8083` (file unchanged between them; no divergence yet) |
| `sixcoin/chainstate.py` | Both `master` and `f2d8083` (same reason) |
| `sixcoin/node.py` | Current `master` exactly |
| `sixcoin/rpc.py` | Current `master` exactly |
| `sixcoin/params.py` | Current `master` exactly |
| `sixcoin/cli.py` | Current `master` exactly |
| `sixcoin/wallet.py` | Current `master` exactly |
| `sixcoin/p2p.py` | **Neither** — matches commit `27704f2` ("Add P2P resilience tests, adversarial reorg demo, emission immutability and fuzzing"), one commit behind `master`'s current `p2p.py` (missing `aa1c74f`'s outbound-redial-persistence fix). Pre-existing, low-severity staleness — not introduced this session, not related to findings #21/#22. |

**In plain terms:** the live server runs current `master`'s code for
most files, `f2d8083`-plus-hotfix for `transaction.py` specifically, and
one commit behind `master` for `p2p.py`. It does **not** run the
`security-audit-2026-12-16` branch for any file.

## `docs/wallet.html`

Live-fetched from `https://sixc.org/wallet.html` 2026-12-18 (HTTP 200):
4 references to an external CDN domain, 0 references to `AES-GCM`/`PBKDF2`.
This confirms the real public wallet page is the **old** version — it has
neither finding #15's fix (vendoring crypto libraries instead of loading
them from a third-party CDN, commit `cd62ec6`) nor this session's
AES-256-GCM/PBKDF2 encryption-at-rest work (commit `2f4289b`). It matches
`master`'s current `docs/wallet.html` exactly (confirmed: `master` has
neither of those two audit-branch commits either). This remains, as
flagged in `docs/SYSTEM_INVENTORY.md`, the single highest-value,
lowest-risk thing to deploy next — a static page, zero consensus risk —
but deploying it has not been authorized and was not done this session.

## Findings #21 and #22's deployment status

- **Finding #21** (genesis/coinbase `network` field quirk): not a code
  change at all — the live chain already has this behavior baked into
  every block since the actual mainnet launch, permanently, by
  definition (see `docs/SECURITY_AUDIT_2026-12-16.md` §3,
  `docs/GENESIS_REPRODUCIBILITY_REPORT.md`). The only artifacts are
  explanatory code comments and a pinning test (`a6f680f`), both **local,
  unmerged, undeployed** — there is nothing to "deploy" for this finding
  beyond documentation; deploying the comments changes no behavior.
- **Finding #22** (P2P `inv_block` gossip reliability): the partial
  mitigation (`be75a4b`, Python `sixcoin/node.py` and Rust
  `rust/node/src/node.rs`) is **local, unmerged, undeployed**. The live
  seed node currently runs the old, un-mitigated `_on_inv_block` (it
  matches current `master`, per the table above, and `master` does not
  have this session's fix). This is a real, if low-probability-in-
  practice (see `docs/RISK_REGISTER.md` R-25), availability gap on the
  live node today, not yet addressed in production.

## Everything else touched on `security-audit-2026-12-16`

28 commits as of this update, touching (per `git diff --stat f2d8083..security-audit-2026-12-16`, restricted to non-test files): `sixcoin/transaction.py`, `sixcoin/wallet.py`, `sixcoin/mempool.py`, `sixcoin/chainstate.py`, `sixcoin/node.py`, `sixcoin/p2p.py`, `sixcoin/rpc.py`, `sixcoin/params.py`, `sixcoin/cli.py`, the Rust equivalents (`rust/node/src/{node,p2p,rpc}.rs`, `rust/wallet/src/lib.rs`), `docs/wallet.html`, and 15+ documentation files.

**None of this — except the one hand-patched function in `transaction.py` above — is deployed anywhere.** It is also not merged to `master`, and `master` is not pushed-then-forgotten here either: `master` genuinely has none of it, on GitHub, right now. The `security-audit-2026-12-16` branch itself remains entirely unpushed to `origin` — confirmed again this pass via `git ls-remote --heads origin security-audit-2026-12-16` (empty).

## Rust node

Not currently deployed anywhere public (the seed node runs the Python implementation — confirmed by the file paths found during this inventory, `/home/sixcoin/sixcoin/sixcoin/...`, not a Rust binary path). The Rust workspace is developed and tested locally/in CI only. `rust/node/src/{node,p2p,rpc}.rs` and `rust/wallet/src/lib.rs` also diverge between `master` and `security-audit-2026-12-16` (91/116/57/61 changed lines respectively per `git diff --stat`), meaning the Rust side has the same "19 findings not deployed" status, trivially, since it has never been deployed at all.

## Explorer (`docs/explorer.html`)

Lives on `master` (commits `b6c7225`, `73ed652`, `79a3a2d`) and is therefore the one piece of recent work that *is* both committed and live on GitHub Pages (`sixc.org`, per `docs/CNAME`). It predates and is independent of the security-audit branch; nothing in that branch modifies it. Not security-reviewed as part of this pass — flagged here for Phase 2/Section 16 scope, not examined further in this document.

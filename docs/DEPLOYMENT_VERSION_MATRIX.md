# Deployment Version Matrix

What code is actually running where, as of 2026-12-18, re-verified directly
(SSH to the live host, `git` ancestry queries) rather than assumed from
earlier reports.

## `sixcoin/transaction.py` — the file at the center of finding #20

| Location | State |
|---|---|
| `origin/master` (GitHub, public) | Matches commit `f2d8083` exactly — an old prototype-era version. `git log f2d8083..master -- sixcoin/transaction.py` is empty: master has never touched this file since. No `p2ms_hybrid`, no `validate_script_shape`, no finding-#20 fix. |
| `security-audit-2026-12-16` (local only, unpushed) | 5 commits ahead of `f2d8083` on this file: `9d068ed`, `3d9d27d`, `17ec5d8`, `e2b183f` (finding #17's `validate_script_shape` refactor), `6732fb0` (finding #20's real fix, built on top of that refactor). |
| Live seed node (`/home/sixcoin/sixcoin/sixcoin/transaction.py`) | SHA-256 `f9b3c53…90da9`. **Matches neither of the above.** It is `f2d8083`'s file (the same one `master` still has) plus one hand-written function, `_validate_p2ms_shape`, inserted directly — a standalone patch built *because* `6732fb0` depends on the finding-#17 refactor, which was never authorized for deployment. Confirmed byte-identical to the file kept in this repo at `docs/deployed-hotfixes/transaction.py.seed-node-2026-12-18.py`. |

**In plain terms:** the live server is running `master`'s own code for this file, with one extra, narrowly-scoped security check bolted on by hand. It is not running the audit branch. It is not running the officially fixed version of this file either, in the sense of matching those bytes — it reproduces the same validation outcome through different code.

## Everything else touched on `security-audit-2026-12-16`

26 commits, touching (per `git diff --stat f2d8083..security-audit-2026-12-16`, restricted to non-test files): `sixcoin/transaction.py`, `sixcoin/wallet.py`, `sixcoin/mempool.py`, `sixcoin/chainstate.py`, `sixcoin/node.py`, `sixcoin/p2p.py`, `sixcoin/rpc.py`, `sixcoin/params.py`, `sixcoin/cli.py`, the Rust equivalents (`rust/node/src/{node,p2p,rpc}.rs`, `rust/wallet/src/lib.rs`), `docs/wallet.html`, and 13+ new documentation files.

**None of this — except the one hand-patched function above — is deployed anywhere.** It is also not merged to `master`, and `master` is not pushed-then-forgotten here either: `master` genuinely has none of it, on GitHub, right now.

## Rust node

Not currently deployed anywhere public (the seed node runs the Python implementation — confirmed by the file paths found during this inventory, `/home/sixcoin/sixcoin/sixcoin/...`, not a Rust binary path). The Rust workspace is developed and tested locally/in CI only. `rust/node/src/{node,p2p,rpc}.rs` and `rust/wallet/src/lib.rs` also diverge between `master` and `security-audit-2026-12-16` (91/116/57/61 changed lines respectively per `git diff --stat`), meaning the Rust side has the same "19 findings not deployed" status, trivially, since it has never been deployed at all.

## Explorer (`docs/explorer.html`)

Lives on `master` (commits `b6c7225`, `73ed652`, `79a3a2d`) and is therefore the one piece of recent work that *is* both committed and live on GitHub Pages (`sixc.org`, per `docs/CNAME`). It predates and is independent of the security-audit branch; nothing in that branch modifies it. Not security-reviewed as part of this pass — flagged here for Phase 2/Section 16 scope, not examined further in this document.

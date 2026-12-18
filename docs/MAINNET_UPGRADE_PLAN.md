# Mainnet upgrade plan: deploying the `security-audit-2026-12-16` branch

Status as of 2026-12-18. **Finding #20's fix was deployed to the live
public seed node on 2026-12-18**, with explicit authorization, as a
standalone hotfix — see "Executed: finding #20 hotfix" below for exactly
what that means and does not mean. Everything else in this plan (findings
#6–#19, merging this branch to `master`) **has not been executed** — it
still describes what deploying the rest would require, not something
already done. Cross-check against `docs/EXCHANGE_LISTING_STATUS.md` and
`docs/RISK_REGISTER.md` for current deployment state before relying on any
claim here.

## Executed: finding #20 hotfix (2026-12-18)

**What was actually deployed is not the git-committed fix (`6732fb0`).**
That commit's `validate_script_shape` depends on a refactor
(finding #17, `e2b183f`) the live seed node did not have — its deployed
`sixcoin/transaction.py` turned out to match commit `f2d8083`, a much
older version of the file, predating `p2ms_hybrid`, `validate_script_shape`,
and several other audit-branch commits entirely. Deploying `6732fb0`'s
actual diff as-is was not possible without also pulling in that refactor
(and whatever *it* depends on), which was not authorized today — only
finding #20 was.

Instead, a **hand-written, functionally-equivalent minimal patch** was
built directly against the server's actual deployed file: a new
`_validate_p2ms_shape` function (same `1 <= m <= len(pubkeys)` check, same
rejection of a `bool` `m` and an empty `pubkeys` list) called from
`verify_transaction` right after the existing output-value check — the
exact chokepoint this older file already uses for every other
output/input check, so it inherits the same `TxValidationError` →
`MempoolRejectError`/`ConsensusError` handling every other rejection here
already has, with no new unhandled-exception path. The complete patch is
saved at `docs/deployed-hotfixes/transaction.py.seed-node-2026-12-18.py`
(the full file as deployed, for the record — this is not importable
package code, just a saved copy) and the diff is reproduced in full below.

**Verification performed before touching the server:**
1. Re-scanned both local chain copies (6074 blocks) immediately before
   deploying — still zero `p2ms`/`p2ms_hybrid` outputs, confirmed again
   directly against the server's own `seed_data/chain.json` via SSH (6075
   blocks including genesis, tip height 6074, zero `p2ms` outputs, zero
   out-of-range).
2. Built the exact same file state in a disposable `git worktree` at
   `f2d8083` (confirmed byte-identical to the server's real file, modulo
   line endings, via `diff --strip-trailing-cr`), applied the patch there,
   and ran the full finding #20 theft reproduction: confirmed the exploit
   succeeds against the unpatched file (`fee=10`, stolen) and is rejected
   against the patched one, through **three** separate call paths —
   `verify_transaction` directly, `Mempool.accept()`, and
   `Blockchain.accept_block()` fed a hand-built block that bypassed the
   mempool entirely (the same three-path coverage this session added to
   the committed regression test).
3. Ran that commit's own existing test suite (40 tests) against the
   patched file — all pass, no regressions.

**Deployment steps actually taken:**
1. `gcloud compute scp` the patched file to the server's `/tmp`.
2. Diffed it against the server's live file over SSH — confirmed the diff
   was exactly the intended ~35 lines, nothing else.
3. Backed up the live file in place
   (`sixcoin/transaction.py.pre-finding20-backup`, owned `sixcoin:sixcoin`,
   same directory) before overwriting it.
4. Copied the patched file into place, fixed ownership
   (`sixcoin:sixcoin`)/permissions (`644`), verified it parses
   (`ast.parse`) and imports cleanly as `sixcoin.transaction` under the
   server's own venv, before restarting anything.
5. `sudo systemctl restart sixcoin-seed.service`, confirmed `active`,
   then the same for `sixcoin-public-api.service` (both import this
   module; restarted both for consistency, per this plan's original §3
   item 4).
6. Confirmed the tip was unchanged across the restart: height 6074, hash
   `00000005c90eebcd...`, identical before and after — no reorg, no
   resync-from-scratch, nothing lost.
7. **Verified the fix live, without touching any real funds**: submitted a
   transaction with a fabricated, never-real input (an all-zero
   `prev_txid` that is never looked up, since the finding #20 check runs
   on outputs before any input lookup) and a `p2ms` output with `m=0` to
   the node's own `/submit_tx` RPC endpoint. Response: `HTTP 400
   {"error": "p2ms output has an out-of-range multisig threshold: m=0 for
   1 pubkeys"}` — the live production node, right now, rejects this exact
   attack.
8. Cleaned up all temporary files from `/tmp` on the server afterward.

**Rollback, if ever needed:** `sudo cp
sixcoin/transaction.py.pre-finding20-backup sixcoin/transaction.py &&
sudo systemctl restart sixcoin-seed.service
sixcoin-public-api.service` restores the exact pre-hotfix file. Not
exercised (the deploy succeeded), but the backup is still in place on the
server as of this writing.

**What this hotfix does not do:** it does not merge anything to `master`
or to this git branch's history — the live server now runs code that
exists nowhere in this repository's git history (only in
`docs/deployed-hotfixes/`). It does not deploy findings #6–#19. It does
not cover a malicious *coinbase* output with an out-of-range `m` (a much
lower-severity, self-inflicted variant — see finding #20's own writeup in
`docs/SECURITY_AUDIT_2026-12-16.md`). The server's `transaction.py` is now
in a state that matches no single commit in this repository: old baseline
(`f2d8083`) plus this one hotfix — whoever eventually merges and deploys
the rest of this branch needs to know that starting point, not assume the
server is still running unmodified `f2d8083` code.

### The exact deployed diff

```diff
--- sixcoin/transaction.py (f2d8083, as the server ran it before 2026-12-18)
+++ sixcoin/transaction.py (as deployed 2026-12-18)
@@ -37,6 +37,37 @@
     return {"type": "p2ms", "m": m, "pubkeys": sorted(pubkeys)}
 
 
+def _validate_p2ms_shape(script: dict) -> None:
+    """Security hotfix (finding #20, deployed 2026-12-18): ...
+    [full docstring in docs/deployed-hotfixes/transaction.py.seed-node-2026-12-18.py]"""
+    if script.get("type") != "p2ms":
+        return
+    m = script.get("m")
+    pubkeys = script.get("pubkeys")
+    if not isinstance(pubkeys, list) or not pubkeys:
+        raise TxValidationError("p2ms output has no pubkeys")
+    if not isinstance(m, int) or isinstance(m, bool) or not (1 <= m <= len(pubkeys)):
+        raise TxValidationError(f"p2ms output has an out-of-range multisig threshold: m={m!r} for {len(pubkeys)} pubkeys")
+
+
 @dataclass
 class TxOut:
     value: int
@@ -240,6 +271,8 @@
         raise TxValidationError("transaction too large")
     if any(o.value <= 0 for o in tx.outputs):
         raise TxValidationError("output value must be positive")
+    for o in tx.outputs:  # finding #20 hotfix -- see _validate_p2ms_shape's docstring
+        _validate_p2ms_shape(o.script)
 
     seen_outpoints = set()
     total_in = 0
```

## 0. The one finding that changes the urgency calculus: #20

Finding #20 (`docs/SECURITY_AUDIT_2026-12-16.md` §3) is a direct fund-theft
bug, not an availability or robustness gap. Everything below is written with
that asymmetry in mind: the other 19 findings can reasonably wait for a
coordinated window; #20 cannot, without accepting that any `p2ms`/
`p2ms_hybrid` output created on an unpatched node today is stealable by
anyone, forever, once mined.

**New this session (2026-12-18): checked whether that theft has already
happened on the real chain.** Both locally-held copies of the live mainnet
chain present on this machine — `chain-web-mainnet.json` (Python node state,
untracked, not part of this repo) and `local_mainnet_rust/chain.json` (Rust
node state, same origin) — were scanned read-only, output by output, for any
`p2ms`/`p2ms_hybrid` script with `m` outside `1..=len(pubkeys)`:

```
num blocks: 6062 (both files, consistent with each other)
total p2ms/p2ms_hybrid outputs found: 0
out-of-range m instances: 0
```

**No one has ever created a `p2ms`/`p2ms_hybrid` output on this chain at
all**, let alone a malicious one. This matters directly for deployment
safety: it means upgrading a node to the fixed validation code cannot reject
any block already in the real chain's history (there is nothing for the
stricter check to retroactively disagree with), and it means there is no
already-stolen or already-stealable UTXO sitting in the live chain today that
would need separate remediation. This check was read-only; neither file was
modified. It does not cover any node this machine has not synced from, and it
is a point-in-time check — anyone could still create such an output against
an unpatched node after this check was run and before the fix is deployed.

## 1. Is this a consensus hard-fork / does it need a coordinated protocol upgrade?

**No**, per the analysis already in `docs/SECURITY_AUDIT_2026-12-16.md` §8,
confirmed again here: the fix only makes `validate_script_shape` (Python) /
`Script::from_json` (Rust) **reject some inputs a pre-fix node would have
accepted** — it does not make any node accept anything new. A node running
the fix validates a **strict subset** of what a pre-fix node validates. This
is the same shape as findings #6 and #13 (also non-consensus-breaking
tightenings, per that same section): no genesis change, no monetary-rule
change, no change to how an *honest* transaction (one no wallet in this
codebase has ever produced, since the wallet's own constructors always
enforced the range — see finding #20's "mechanism exacto") is validated.

**The theoretical fork scenario** (for completeness, not because evidence
suggests it has happened): if a pre-fix node mines a block containing an
out-of-range-`m` output *after* some but not all nodes have upgraded, the
upgraded nodes would reject that block while non-upgraded nodes accept it —
a real chain split, caused by the deployment gap itself, not by the fix.
This is the standard risk of any "tighten validation" change and is why
deployment coordination still matters even though this is not a traditional
hard fork requiring new consensus rules. Given finding #0's check above
(zero such outputs have ever been mined) and the current network having one
known operator (the public seed node — see `docs/EXCHANGE_LISTING_STATUS.md`
§4 item 2, "no verified second independent operator"), this specific
scenario has essentially no attack surface *today*, beyond that single node's
own upgrade. It becomes a real coordination question only once a second
independent operator exists.

## 2. Old-node vs. new-node consequences

| | Pre-fix node | Post-fix node |
|---|---|---|
| Honest `p2ms`/`p2ms_hybrid` output (via wallet code) | Accepts | Accepts (wallet code already enforces the range; nothing changes for it) |
| Hand-crafted out-of-range-`m` output | Accepts (the bug) | Rejects at creation |
| Historical chain (6062 blocks, checked above) | Valid | Still valid — no rejection, since no such output exists in it |
| A block containing a hand-crafted bad output, mined by *another* node | Accepts it (stays in sync) | Rejects it (forks away from a chain built on top of it) |

A node upgrading from pre-fix to post-fix never loses sync with the real
chain as it stands today. It only diverges from a hypothetical future chain
that includes a block a pre-fix peer mined containing the specific malicious
pattern this fix rejects — which is exactly the behavior wanted.

## 3. Deployment sequence (not yet executed)

This repeats and tightens the general sequence already used earlier this
session to deploy the block-explorer backend (`gcloud compute ssh
sixcoin-seed-node --project=still-life-generator --zone=us-central1-a`),
which proved out the mechanics of safely isolating one feature's diff from
the rest of this branch without bundling unrelated changes:

1. **Isolate finding #20's diff specifically** — `sixcoin/transaction.py`'s
   `validate_script_shape` change from commit `6732fb0`, and nothing else
   from this branch (not findings #6–#19, which either change observable
   P2P/RPC behavior and need their own maintenance-window coordination per
   §8 of the audit report, or are lower urgency). Do this the same way the
   explorer deploy did: diff against the server's actual current file
   content (confirmed via `gcloud compute scp` + `diff` against a known
   commit), not a blind `git apply`, since the server's live file may have
   drifted from any single commit on this branch.
2. **Dry-run against a disposable worktree** (`git worktree add --detach`)
   with the exact reconstructed file, running `tests/test_security_audit.py
   -k finding20` (all three tests, including the new end-to-end one added
   2026-12-18) against it before touching the real server.
3. **Re-run the specific real-chain scan from §0 once more, immediately
   before deploying** — not just once during planning — since time will have
   passed and new blocks may have been mined in the interim.
4. **Deploy during low-traffic hours; restart only what's necessary.** This
   fix lives in `sixcoin/transaction.py`, which both the node process and
   the public API process import — both need restarting for the fix to take
   effect everywhere it matters (mempool admission happens in the node
   process; nothing in the read-only public API path calls
   `validate_script_shape`, so the API technically doesn't need it, but
   restarting both keeps the deployed code consistent and avoids having to
   reason about which process has which version).
5. **Rollback plan**: keep the pre-upgrade `sixcoin/transaction.py` (and the
   systemd unit state) available; if the post-upgrade node fails to resync
   or rejects any real historical block (contradicting §0's check — would
   indicate the check above missed something, e.g. a node this machine
   hasn't synced from), stop the service, restore the prior file, restart,
   and investigate before retrying. Nothing about this fix touches the
   on-disk chain-store format, so a rollback cannot corrupt existing data.
6. **Verify after deploying**: confirm the node resyncs/continues at the
   same tip height as before the restart (no unexpected reorg), and that the
   block-explorer/public API continue answering (same smoke test used after
   the earlier explorer deployment this session).

## 4. What this plan deliberately does not decide

Whether to merge the rest of the branch (findings #6–#19) at the same time,
whether to merge to `master` before or after the seed-node deploy, and the
actual maintenance-window scheduling are **not** decided here — those need
explicit authorization per the standing instruction governing this work
("nunca desplegar cambios de consenso sin autorización explícita"). This
document exists so that authorization, when given, is an informed decision
rather than a blind "yes, deploy it."

## 5. Executed: full-branch deployment (2026-12-18/19) — supersedes the §0 hotfix

Status: **done**, with explicit authorization, after the `security-audit-
2026-12-16` branch was merged with `origin/master` (commit `b9d70a7`) and
fully retested. This section is the formal deployment procedure referenced
by `docs/CODEBASE_DRIFT_REPORT.md` and `docs/INCIDENT_RESPONSE_PLAN.md` —
future deployments to this node should follow it rather than hand-patching
files over SSH the way finding #20's hotfix (§0 above) had to, for lack of
this procedure at the time.

**Why a hand-patch was needed in the first place:** the live server's
`sixcoin/transaction.py` had drifted to a commit (`f2d8083`) nobody could
`git pull` their way back from, because the branch with the real fix
depended on refactors never pushed anywhere the server could reach. The
procedure below closes that gap structurally: it gets the server onto an
*exact, named commit* that fully exists in this repository's own history,
not a file patched in place against whatever the server happened to be
running.

**Procedure:**
1. **Pre-deployment protection** (on the workstation, before touching the
   server): record the server's current tip height/hash/peer count via its
   read-only `/info` RPC (localhost-only, reached over SSH). Back up, as the
   `sixcoin` user, the chain store, genesis file, and a tarball of the
   server's entire current repo working tree (code only — `--exclude=
   .venv --exclude=seed_data`) to `/home/sixcoin/pre-upgrade-backups/`,
   each with a recorded SHA-256. Pull a copy of all three off the server
   entirely (a second machine's disk), and verify its checksums match
   before trusting it as a real backup.
2. **Diff the server's actual working tree against its last known commit**
   before assuming `git reset --hard` is safe — a prior session's
   hand-patches (like finding #20's) may have added real, undocumented
   fixes that the incoming commit must already a superset of. Confirm this
   file-by-file (we found three: `scripts/public_api.py`, already
   byte-identical to the incoming commit; `sixcoin/rpc.py`/`node.py`, a
   strict subset of the incoming commit's P2P/RPC hardening; `sixcoin/
   transaction.py`, a hand-rolled version of the exact fix the incoming
   commit already has in full, built on a refactor the server never had).
   If anything in the server's working tree is NOT a subset of the incoming
   commit, stop and reconcile it first — do not silently discard it.
3. **Transfer the target commit via a self-contained git bundle**, not a
   `git pull` (the server has no network path to an unpushed branch) and
   not a blind file copy (loses history, breaks `git log`/`git blame` on
   the server forever): `git bundle create out.bundle <branch-or-commit>`
   locally, `gcloud compute scp` it over, verify its SHA-256 survived the
   transfer, `git bundle verify` it on the server, then `git fetch
   <bundle> <ref>:refs/heads/incoming-<short-hash>` into the server's
   existing repo (a bundle built this way "records a complete history",
   so no prior shared history is required on the server side).
4. **Dry-run in a disposable `git worktree`** checked out to the incoming
   commit, *before touching the live working tree*: confirm every changed
   module still parses (`ast.parse`) and imports cleanly under the
   server's actual venv, then replay the server's real, current chain
   store through the new code's own consensus validation (`scripts/
   reconcile_supply.py <chain-store>`, not a synthetic test fixture) and
   confirm it reaches the same tip with issuance still equal to UTXO
   value. This is the direct, most convincing proof of consensus
   compatibility there is: not an argument about the diff, but the new
   code actually re-validating every real block that exists.
5. **Cut over**: stop both services (public API first, since it depends on
   the node's RPC — order matters less going down than coming back up),
   remove the now-redundant worktree, `git reset --hard` the main checkout
   to the incoming commit (this only touches *tracked* files — `seed_data/`
   is untracked and is never touched by this step), delete the temporary
   branch ref, re-verify parse/import *in place*, then restart the node
   service first and the public API second (reverse order from shutdown,
   since the API depends on the node's RPC being up).
6. **Verify immediately after cutover**: tip height and hash identical to
   the pre-deployment recording (no reorg, no resync-from-scratch). Re-run
   the independent supply reconciliation against a *fresh* post-deploy copy
   of the chain store, in both Python and Rust, and confirm they agree with
   each other and with the pre-deploy numbers modulo whatever new blocks
   arrived in between. Check `journalctl` for both services since the
   restart for any error/exception/traceback line — there should be none.
7. **Prove the fixes are actually active in production, not just present
   in the diff**: for a validation-tightening fix (finding #20), submit the
   exact attack payload to the node's own `/submit_tx` RPC (localhost-only,
   zero external exposure, and structurally incapable of touching real
   state since the rejecting check runs before any UTXO lookup) and confirm
   it is rejected. For a background-behavior fix (finding #22's
   reconciliation loop), a live thread count is necessary but not
   sufficient evidence — what actually proves it is **a second, disposable
   node, connected to the live server as an ordinary peer, with its own
   copy of `_on_inv_block` deliberately disabled**, catching up to a real
   new block anyway. If it does, gossip could not have been the mechanism;
   only the timer-driven reconciliation loop could have.
8. **Monitor for a sustained window (this deployment: 60 minutes) before
   calling it done**, watching for tip-height stalls, peer-count drops,
   resource exhaustion, or any error in the logs — not just a single
   point-in-time check immediately after cutover.
9. **Only then** merge/push the now-production-proven commit to the public
   GitHub repository, so the published code and the running code are
   always the same named, auditable commit — never "the branch, plus
   whatever got hand-patched on the server since."

**What this procedure deliberately does not cover:** a *coordinated*
upgrade across multiple independent operators (moot today — see §0's note
that this node is still the only known public operator) and automatic
rollback (this deployment's rollback plan, like §0's, remained "restore the
backed-up chain store/repo tarball and restart," manual and only ever
needed if a verification step failed — none did).

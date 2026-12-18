# Mainnet upgrade plan: deploying the `security-audit-2026-12-16` branch

Status as of 2026-12-18. This plan has **not been executed** — it describes
what deploying this branch to the live public seed node would require, so
that doing so is a deliberate, authorized decision, not an improvisation.
Nothing in this document should be read as "already deployed"; cross-check
against `docs/EXCHANGE_LISTING_STATUS.md` and `docs/RISK_REGISTER.md` for
current deployment state before relying on any claim here.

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

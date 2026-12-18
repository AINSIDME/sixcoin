# Genesis Reproducibility Report

Written 2026-12-18 in direct response to finding #21
(`docs/SECURITY_AUDIT_2026-12-16.md` §3, `docs/RISK_REGISTER.md` R-24).
Nothing in this document modifies the genesis block, any mined block, any
balance, or any consensus rule — every check below is read-only against
either the already-committed `network/mainnet_genesis.json` or a
freshly-generated file in a scratch location, never the live chain.

## 1. What's being reproduced, and why it matters

SixCoin's real mainnet genesis coinbase transaction carries
`network: "sixcoin-local-testnet-1"` instead of `"sixcoin-mainnet"` — a bug
(root cause: a Python dataclass default evaluated once at import time, see
finding #21), present since the actual mainnet launch on 2026-12-15, not
introduced afterward. Anyone trying to independently verify this chain's
genesis needs to know, in advance, that re-deriving a genesis under the
*documented* mainnet profile will **not** byte-match the real one — and
needs a way to confirm that the real one is exactly what this quirk
predicts, not something else entirely (e.g., a secretly different premine,
a tampered coinbase amount, or a different address).

## 2. The official mainnet genesis file

`network/mainnet_genesis.json`, committed to this repository, SHA-256
`56eda7e438f8267711cc4cb8d015c45d0cb35146322cffabbe3f3d04794dea15`:

```json
{
  "genesis": {
    "height": 0,
    "prev_hash": "0000...0000",
    "timestamp": 1797120000,
    "target": 55213970774324510299478046898216203619608871777363092441300193790394367,
    "nonce": 0,
    "txs": [{
      "network": "sixcoin-local-testnet-1",
      "locktime": 0,
      "inputs": [{"prev_txid": "0000...0000", "prev_index": -1,
                  "witness": {"height": 0, "extra": "genesis"}}],
      "outputs": [{"value": 5000000000,
                   "script": {"type": "p2pkh",
                              "hash160": "4e64607682a77cd04e20a9e096cfd81dc0dab1c5"}}]
    }]
  },
  "network_profile": "mainnet"
}
```

Block hash: **`b5aa3c64a32e283f86747c6803d8eb5ba9fc5e82b16233948c3e42c4ad63834a`**.

Note the top-level `"network_profile": "mainnet"` field is correct — this
is what a node actually reads (`sixcoin/cli.py::cmd_node`) to call
`apply_network_profile("mainnet")`, which correctly sets every *other*
runtime parameter (subsidy, halving interval, address version byte,
coinbase maturity, and the live `NETWORK_MAGIC` used to validate every
real, non-coinbase transaction). The bug is scoped to exactly one field,
nested two levels deeper, inside the coinbase transaction's own
serialization.

## 3. Reproduction, three independent ways

### 3.1 Re-running the actual `genesis-init` command

The coinbase address corresponding to the genesis output's `hash160`
(`4e64607682a77cd04e20a9e096cfd81dc0dab1c5`), encoded under mainnet's
address version byte (`0x1e`), is `DCHbVXMQDcSxwByyKKujEscDG1kaBPuTtM`.
Running, from a clean checkout, the exact command
`docs/MAINNET_JOIN_GUIDE.md` tells everyone never to re-run (reproduced
here only to verify, into a scratch file, never overwriting the real one):

```
python -m sixcoin.cli genesis-init \
  --address DCHbVXMQDcSxwByyKKujEscDG1kaBPuTtM \
  --out /tmp/repro_genesis.json \
  --network-profile mainnet
```

Output: `genesis hash: b5aa3c64a32e283f86747c6803d8eb5ba9fc5e82b16233948c3e42c4ad63834a`.
`diff` against the committed file: **byte-for-byte identical** (confirmed
both with a textual diff and with matching SHA-256 hashes on both files).
This works today, unmodified, specifically *because* finding #21's root
cause (the stale dataclass default) was deliberately left as-is rather
than "fixed" — a correct, from-scratch genesis-init run reproduces the
same quirk a correct, from-scratch run always would have.

### 3.2 An independent code path (not `genesis-init` itself)

Loading the committed file and recomputing its hash via a different
function (`Block.from_dict(...).block_hash()`, not the construction path
`genesis-init` uses) gives the same hash. This is the same two-path
methodology `docs/MAINNET_READINESS.md` §4 used for its pre-launch
rehearsal — now run for real, against the real file.

### 3.3 Independently in Rust

`rust/core/src/block.rs`'s existing test
`real_mainnet_genesis_hash_matches_published_value` already does exactly
this (it predates this session) — loads `network/mainnet_genesis.json`
directly and asserts the hash equals
`b5aa3c64a32e283f86747c6803d8eb5ba9fc5e82b16233948c3e42c4ad63834a`. This
session added the Python-side equivalent,
`test_real_mainnet_genesis_hash_matches_published_value`
(`tests/test_security_audit.py`), so both implementations now carry a
permanent, golden-vector regression test pinned to this exact file and
hash — if either implementation's parsing/hashing ever changed in a way
that altered this result, a test fails immediately.

### 3.4 Against the live, running node — least trustworthy, checked anyway

The live seed node's own RPC (`GET /api/block?height=0`) reports
`"hash": "b5aa3c64a32e283f86747c6803d8eb5ba9fc5e82b16233948c3e42c4ad63834a"`
for its actual height-0 block — matching all three of the above. This is
listed last deliberately: an auditor should never need to trust the
server's self-report, and 3.1–3.3 above don't. This is included only as a
fourth, consistent data point, not as part of the proof.

## 4. Clearly separating "historical coinbase metadata" from "network identity"

To avoid this being misread as "SixCoin mainnet doesn't actually know
what network it's on": the chain's **actual, enforced network identity**
is `"sixcoin-mainnet"` (`NETWORK_MAGIC`), confirmed independently via:
- The node's own `/info` RPC response: `"network_magic": "sixcoin-mainnet"`.
- The P2P `hello` handshake's own declared `network_magic`.
- Live, direct proof that real (non-coinbase) transactions are validated
  against exactly this value: a submitted transaction tagged
  `"sixcoin-mainnet"` passes the network check; the same transaction
  tagged `"sixcoin-local-testnet-1"` (the value baked into every
  historical coinbase) is rejected as `"wrong network magic"`.

The wrong value exists **only** inside each coinbase transaction's own
`network` field — a piece of historical metadata that happens to be
wrong, not a statement the protocol relies on or re-checks for anything.
No other part of the system treats this chain as anything other than
mainnet.

## 5. Could future coinbase transactions use the correct identifier?

Investigated, **not implemented** — this is explicitly gated on a separate
authorization per the master audit's own instruction.

**Compatibility analysis:** `verify_transaction` excludes coinbase
transactions from the network-magic check entirely (confirmed by reading
the code — `is_coinbase()` short-circuits before that check ever runs).
So a future node that stamped new coinbase transactions with
`network="sixcoin-mainnet"` instead of the current stale default would
produce blocks that validate identically under **both** old and new node
software — nothing anywhere checks a coinbase's `network` field for
*any* purpose, acceptance or otherwise. This is a backward/forward
*compatible* change at the validation layer: it needs no flag day, no
coordinated activation height, and old nodes would keep accepting blocks
mined by new nodes (and vice versa) without any special-casing, because
neither version ever inspects this field for a coinbase.

**What would still need deciding before doing this, regardless of the
compatibility finding above:**
1. It creates a permanent split in the historical record: blocks before
   some height carry the old (wrong) value, blocks after carry the
   correct one, forever, with no way to make the chain visually/
   programmatically consistent after the fact (the past can't be
   rewritten). Anyone reconciling the chain needs to know this split
   exists and isn't itself a sign of tampering — this document, and
   whatever activation note would accompany the actual change, would need
   to state the exact height where it happened.
2. `rust/core/src/tx.rs`'s `new_coinbase` would need the equivalent change,
   simultaneously, with its own existing test
   (`coinbase_txid_matches_network_quirk`) updated to stop asserting the
   old value and gain a *new* test asserting the old value is still what
   every historical block (below the activation height) has.
3. This is "safe to activate" in the narrow sense of "won't fork or break
   old nodes" — it is still a change to what every future block's
   coinbase actually contains, on a live public chain with real (if
   currently unspent) value already mined under the old behavior, which
   is exactly the category of change the standing rules reserve for
   explicit, separate authorization, not something to activate as a side
   effect of documenting it.

**Recommendation, not a decision:** given it's genuinely zero-risk to
consensus, this would be a reasonable thing to fix prospectively once
authorized — but nothing about today's work implements or schedules it.

## 6. Corrected documentation

- `docs/ROADMAP_PENDING.md`: added the "Quirk conocido y aceptado" section
  (previously referenced by Rust's comment but not written).
- `docs/SECURITY_AUDIT_2026-12-16.md` finding #21 and `docs/RISK_REGISTER.md`
  R-24: the primary record of this issue.
- This document is the one to point to for "how do I independently verify
  the genesis" — linked from finding #21 and R-24.

## 7. What this report does NOT cover

- A real *second machine*, run by someone other than this session,
  independently reproducing this — everything above is still "one
  machine, multiple code paths," not "two independent parties." That
  distinction matters for Phase 16/19's external-audit goals and is
  flagged there, not resolved here.
- Whether any *other* field of the genesis or any other block has a
  similar undiscovered discrepancy — this report is scoped to the one
  finding (#21) that prompted it, not a general re-audit of every byte of
  every historical block (that's Phase 3/9's scope, tracked separately).

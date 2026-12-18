# Mainnet transaction validation plan (NOT executed, NOT authorized)

Written 2026-12-18 in direct response to finding #21's follow-up
requirements, §3 ("prepare a controlled mainnet validation plan using
dedicated test wallets and a minimal amount of legitimately mined SIXC...
obtain explicit authorization before broadcasting any real mainnet
transaction"). **Nothing in this document has been executed.** No real
mainnet transaction has been broadcast, no dedicated test wallet has been
created against the real chain, and no real SIXC has moved. This is a
plan for a future, separately-authorized action — see
`docs/MAINNET_TRANSACTION_VALIDATION_PLAN.md`'s own §5 for exactly what
authorization would need to cover before any of this runs for real.

## 0. Why this is needed at all

The real, live public mainnet chain has had **zero non-coinbase
transactions in its entire history** (confirmed 2026-12-18 by scanning
all 6,087 blocks — see `docs/MONETARY_INTEGRITY_REPORT.md` §1). Every
piece of transaction-handling code that matters for a real user —
mempool acceptance, fee handling, propagation, confirmation, wallet
balance computation, explorer display — has *never actually run* against
real funds on the real network. It has been exercised thoroughly in
isolation (`tests/test_mainnet_lifecycle_isolated.py`, using the exact
same module code under the real mainnet profile, a fresh disposable
chain) and that reproduction passed cleanly end-to-end. But an isolated
reproduction, however faithful, is not the same claim as "this has been
proven to work on the real network, with real peers, real latency, and
the real already-mined chain state" — and this project's own standing
rule is not to declare something solved without that distinction made
explicit.

## 1. What has already been done (prerequisite, completed)

- **Isolated lifecycle reproduction:** `tests/test_mainnet_lifecycle_isolated.py`
  passed repeatedly (5 consecutive clean runs, no flakiness) under the
  real mainnet profile (`COINBASE_MATURITY=100`, `HALVING_INTERVAL=210_000`,
  `ADDRESS_VERSION_BYTE=0x1E`, `NETWORK_MAGIC="sixcoin-mainnet"`,
  `require_hybrid_pq=True`), covering: encrypted wallet creation and
  round-trip, coinbase maturity, hybrid-PQ signing, mempool acceptance via
  the real `/submit_tx` RPC, block inclusion, confirmation tracking, exact
  integer balance conservation, independent second-node verification via
  real (loopback) P2P, explorer-accuracy reads (`/tx`, `/block`), and
  persistence across a simulated restart.
- **Finding #21 (network-magic quirk) is understood and does not block
  this:** the real send path (`wallet.py`'s `build_signing_request`/
  `approve_and_sign`) builds `network=` fresh from the live profile at
  call time and is confirmed unaffected by the coinbase-only quirk — see
  `docs/CROSS_NETWORK_ISOLATION_REPORT.md`.
- **Finding #22 (P2P gossip reliability) is understood and does not
  block a single real transaction:** it only affects block-height
  *announcement* during unusually large mining bursts, not transaction
  submission, mempool acceptance, or a normal, one-block-at-a-time
  confirmation flow — a real send followed by one real mined block is far
  below any threshold where finding #22 would matter.

## 2. What this plan would do, if and when authorized

A minimal, deliberately small real-network validation, using **dedicated,
newly-created test wallets** holding **only legitimately mined SIXC**
(mined by solving real proof-of-work against the live chain's real
current difficulty, via the real public seed node or a cooperating miner
— never minted, never taken from an existing balance, never someone
else's funds):

1. Generate two fresh wallets with the real, unmodified `sixcoin.wallet`
   CLI/module (encrypted at rest, same code path as production), on a
   machine never previously associated with any existing SixCoin balance.
2. Mine a small number of real blocks to one of these wallets' addresses,
   through the real public seed node's mining path (or a disclosed,
   authorized cooperating miner), waiting the real `COINBASE_MATURITY`
   (100 confirmations, i.e. real wall-clock time at mainnet's real block
   rate — not shortened, unlike the isolated test) for the coinbase to
   mature.
3. Build and sign one real, minimal-amount send from the first wallet to
   the second, using `use_hybrid_pq=True` (matching the live node's
   `require_hybrid_pq=True`), with a small, explicit, pre-agreed fee.
4. Submit it to the real public seed node's real `/submit_tx` endpoint.
5. Observe, for real: mempool acceptance, propagation to any other real
   peer visible to the seed node, inclusion in the next real-mined block,
   confirmation count advancing normally, both wallets' balances via the
   real RPC/explorer path, and persistence of the result after the seed
   node's own next routine restart (if one occurs naturally — not
   triggered for this test).
6. Document every observed value against its expected value, the same
   way `tests/test_mainnet_lifecycle_isolated.py` already does in
   isolation, in a follow-up report.

## 3. What this plan explicitly will NOT do

- **Never broadcast an intentionally malicious or malformed transaction
  to the public network** — any adversarial testing (double-spend
  attempts, malformed scripts, wrong network magic, etc.) stays confined
  to the isolated environment, exactly as already done in
  `tests/test_cross_network_isolation.py` and `tests/test_security_audit.py`.
- **Never touch any existing balance or any wallet not created
  specifically for this plan.**
- **Never request or use funds from the user, an exchange, or any third
  party.** The SIXC spent in step 2 is newly mined, not sourced from
  anywhere else.
- **Never skip the maturity wait or shortcut the real difficulty/timing**
  the way the isolated test does for speed — the entire point of this
  plan is to validate against real-network conditions, not to repeat the
  isolated reproduction with extra steps.

## 4. Risks, honestly stated

- **Real, if small, fee cost** and real wall-clock time (coinbase
  maturity under real mainnet block timing is on the order of
  100 blocks × ~10 minutes ≈ 16-17 hours of waiting, not instantaneous).
- **Real, if minimal, funds at risk:** once mined, the SIXC used is real
  mainnet SIXC, subject to the same risks as any other mainnet balance
  (loss of wallet file/passphrase, host compromise during the test, etc.)
  — mitigated by using a dedicated, isolated test machine/wallet holding
  nothing beyond what this plan mines for itself.
- **Visibility:** this would be the first non-coinbase transaction in the
  real chain's history, publicly visible to anyone watching the explorer
  or scanning the chain — not a secret or reversible action once
  broadcast and confirmed.
- **No consensus or protocol risk:** this plan uses only existing,
  already-validated transaction types and the existing, unmodified
  verification path — it does not exercise any new rule, activation, or
  code change, and does not require or imply any change to
  `sixcoin/transaction.py`, `sixcoin/chainstate.py`, or their Rust
  equivalents.

## 5. What authorization would need to cover before this runs

Per this project's own standing rule ("never touch real funds... obtain
explicit authorization before broadcasting any real mainnet
transaction"), proceeding with this plan requires the user's explicit,
separate go-ahead, covering at minimum:

- Confirmation that mining the small amount of SIXC used in step 2 (via
  the public seed node or a specific, named cooperating miner) is
  acceptable.
- Confirmation of which machine/environment will hold the dedicated test
  wallets, and that it is understood to be disposable/test-only, not a
  production wallet.
- Acknowledgment that this will create the chain's first-ever real,
  public, irreversible non-coinbase transaction, visible to anyone.
- Any constraint on timing (this plan's step 2 takes real hours to
  mature; the user may prefer a specific window).

**No part of this plan executes until that authorization is given.** This
document exists to make the request for that authorization concrete and
reviewable, not to presume it.

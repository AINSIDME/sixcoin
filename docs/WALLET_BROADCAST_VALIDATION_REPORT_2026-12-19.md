# Wallet + Public Broadcast Endpoint — Validation Report (2026-12-19)

## Scope

This report covers the work completed in this session:

1. A rewritten `docs/wallet.html` — browser-based SIXC wallet with hybrid
   (classical + post-quantum) key generation on by default, custom wallet
   naming, generated/custom passwords, hybrid receive descriptors,
   client-side transaction construction/signing/broadcasting, a classical-
   to-hybrid migration path, and real on-chain balance/protection
   verification.
2. A new `POST /api/submit_tx` route on `scripts/public_api.py` — the
   first public, internet-facing write endpoint this project has ever
   exposed — with edge-layer hardening (kill switch, circuit breaker,
   per-IP and global rate limits, a concurrency bound, a body-size cap,
   CORS restricted to this route only, sanitized logging).
3. A robustness fix in `sixcoin/rpc.py`'s existing local `/submit_tx`
   (malformed-payload handling), now reachable indirectly by anonymous
   internet input for the first time via (2).
4. A client-side correctness fix in `docs/wallet.html` (unconfirmed-spend
   tracking), found during this session's own end-to-end testing.
5. Two fixes to this project's existing independent supply-reconciliation
   tooling (`scripts/reconcile_supply.py` and
   `rust/core/tests/security_audit_independent_supply_reconciliation.rs`),
   found during this session's own use of that tooling.
6. A diagnosability fix for a Rust property-test suite that appeared to
   hang.

This report does not re-audit the pre-existing consensus/mempool/P2P code
base; that is covered by the project's existing `docs/THREAT_MODEL.md`,
`docs/SECURITY_AUDIT_2026-12-16.md`, `docs/RISK_REGISTER.md` and the ~40
`security_audit_*` test files already in the suite. Where this session's
new code exercises that existing code (e.g. through the new endpoint),
this report calls that out explicitly rather than re-deriving it.

**Nothing in this session changed consensus rules, monetary issuance,
genesis, or existing balances.** The new endpoint only forwards an
already-built, already-signed transaction to the node's existing
`node.accept_transaction` path; it builds, signs and validates nothing
itself.

**Nothing from this session has been committed, pushed, merged, or
deployed.** See "Authorization needed before any of that" at the end.

---

## Test results, with exact counts

| Suite | Result |
|---|---|
| Python (`pytest tests/`) | **594 passed, 1 skipped** (two independent full runs; a third run's single transient failure, `test_submit_tx_rejects_an_oversized_body`, did not reproduce in isolation or in two subsequent full runs — a `ConnectionAbortedError` consistent with this machine's general load at that moment, not a defect) |
| Rust (`cargo test --workspace`, from `rust/`) | **0 failures**, every crate, including a previously-slow fuzz test (now completes in ~10 min with the fix below, no false timeout) |
| New downgrade-attack tests (`tests/test_block_explorer_api.py`) | **4/4 passed** — see "Hybrid downgrade-attack resistance" below |
| Isolated-environment end-to-end browser test (full send/receive/migration flow) | **Passed**, all steps, zero console errors, zero failed requests — see below |
| Concurrent multi-session same-wallet test | **Passed** — see below |
| Independent supply reconciliation (Python, real local chain, 6,287 blocks) | **Passed**: `pure_emission_equals_utxo_value: true` |
| Independent supply reconciliation (Rust, same chain, same blocks) | **Passed**, matching Python exactly: `pure_emission_equals_utxo_value: true` |

---

## Vulnerabilities / defects discovered and corrected this session

1. **`sixcoin/rpc.py`'s local `/submit_tx` crashed uncaught on a
   structurally malformed transaction** (missing/wrong-typed
   `inputs`/`outputs`) — previously harmless (only the trusted local CLI
   called it), now reachable from the internet via the new public
   endpoint. Fixed: widened the exception handling to return a clean
   `400`. Covered by new and existing tests.

2. **`docs/wallet.html` had no tracking of its own unconfirmed sends.** A
   second send attempted before the first confirmed could try to reuse
   the same already-spent inputs, since the public status API only
   reflects confirmed on-chain state, not the mempool. The *node* always
   correctly rejected the resulting double-spend attempt — this was a
   wallet UX/correctness defect, not a security hole — but it would have
   made back-to-back sends from the same session unreliable. Fixed: the
   wallet now tracks its own pending spends and synthesizes its own
   pending change output locally until each send's own change becomes
   visible from the server (i.e., confirmed).

3. **Independent supply-reconciliation tooling had a latent correctness
   bug**: it compared raw coinbase issuance to UTXO-set value directly,
   silently assuming the chain would never carry a single fee-paying
   transaction. The first time a real transaction with a real fee
   appeared on the local-mainnet-mirror chain used to exercise this
   tooling, it reported a false "supply mismatch" (2000 base units,
   traced precisely to two transactions' 1000-unit fees each). This would
   eventually have produced a false alarm against the real production
   mainnet too. Fixed in both the Python script and the Rust test to
   correctly compute `issuance − fees == UTXO value`; re-verified against
   the same real chain data in both languages independently, both now
   correctly report no mismatch.

4. **A Rust property test appeared to hang** (looked indistinguishable
   from a deadlock for ~20+ minutes). Investigated with timing
   instrumentation (since reverted): `build_block_template` and
   `accept_block` were both sub-millisecond; all the time was genuine
   proof-of-work at `local_dev`'s difficulty (bits=16, not literally
   "trivial"), worsened by heavy, legitimate CPU contention from an
   unrelated long-running local node/miner process on the same machine.
   Not a code defect. Fixed the *diagnosability* gap: added a generous
   (180s) per-case `proptest` timeout to both fuzz tests, so a genuine
   future deadlock fails fast with a clear message instead of an
   indefinite, unexplained hang, without false-failing under ordinary
   contention.

No other reproducible defects were found in this session's own new code.
Pre-existing code paths exercised through the new endpoint (crypto
verification, mempool double-spend/duplicate checks, query-parameter
validation before RPC forwarding) were reviewed and found to already be
defensively written — see "Endpoint abuse/injection/info-leak audit"
below.

---

## Independent verification evidence

### Hybrid downgrade-attack resistance

Four new tests in `tests/test_block_explorer_api.py` build adversarial
transactions directly (bypassing `sixcoin.wallet` entirely, the same way
a malicious client talking straight to the public endpoint would) against
a node with `require_hybrid_pq=False` — proving the protection comes from
the **output type's own unconditional requirement** (`p2pkh_hybrid`), not
from any node-level flag or wallet-side politeness:

- Spending a hybrid UTXO with a classical signature alone → **rejected**.
- Spending it with an attacker-substituted PQ public key (not matching
  the output's committed hash) → **rejected**.
- Spending it with a tampered PQ signature → **rejected**.
- A correctly hybrid-signed spend (sanity control, proving the fixture
  itself is valid) → **accepted**.

### Isolated end-to-end browser test

Run against a real, throwaway local node (`require_hybrid_pq=True`,
matching the real mainnet's policy), with `docs/wallet.html` completely
unmodified by the test itself — only its hardcoded production API host
was transparently redirected to the local test node. All of the
following passed in one run, with zero console errors and zero failed
requests:

- Hybrid-by-default wallet creation, with a custom name, producing a real
  hybrid receive descriptor and a backup containing genuine PQ key
  material.
- Funding, and a real on-chain balance/protection check that correctly
  distinguishes total vs. spendable (immature coinbase) and correctly
  reports whether held funds are actually `p2pkh_hybrid`-bound or not.
- A send to a plain classical address: correct pre-send preview (amount,
  fee, total, change), a real broadcast, a real txid, and confirmation
  tracking that picks up a mined block.
- A send to a **second, independent wallet's own real hybrid
  descriptor**: the second wallet's own balance check, run independently,
  confirms it received a genuinely `p2pkh_hybrid`-protected UTXO — not
  merely that the sender's page claimed success.
- Two negative cases (an oversized amount, a malformed destination) both
  caught client-side before any network call.
- The full classical-only-wallet migration path: risk notice shown,
  sending correctly disabled with an explanatory message (since this node
  requires hybrid signatures to spend at all), balance still visible;
  after `add-pq-key`, the address is **provably unchanged** while a real
  hybrid descriptor now exists and sending now works.

### Full wallet recovery in a completely isolated browser context

A second test created a wallet, downloaded its real encrypted backup, and
recovered it in a **brand-new browser context** (separate storage/cookies
entirely — the closest a single machine can get to "a different device")
using only the backup file and its password. The recovered session's
address matched exactly, its hybrid descriptor was present, and its
balance was independently visible.

### Concurrent same-wallet, same-UTXO race across two independent sessions

The same recovered session and the original session — which share **no**
client-side state with each other, by design — were made to race to
spend the single available UTXO at the same moment, to the same
destination. Exactly one succeeded with a real txid; the other was
cleanly rejected (the node's own "already in mempool" response, forwarded
through to the UI) with no crash on either side. This is the scenario
where only the node's consensus-level protection — not any client-side
bookkeeping — can be the real guarantee, and it held.

### Independent Python + Rust monetary-supply reconciliation

Both languages independently replayed the same real 6,287-block local
chain through their own real consensus path (`Blockchain.accept_block`)
and summed coinbase issuance, transaction fees, and UTXO-set value from
scratch. Both reported the identical result: `pure_emission_base_units:
31440000000000`, exactly matching `total_utxo_value_base_units`. (See
item 3 under "Vulnerabilities" above for why this needed a fix to be
meaningful once real transactions existed on that chain.)

---

## Endpoint abuse/injection/info-leak audit

Reviewed directly (not just tested):

- Every query parameter accepted by a GET route (`address`, `before`,
  `limit`, `height`, `hash`, `txid`) is validated against a fixed regex
  **before** being interpolated into the backend RPC request URL — an
  existing, already-documented mitigation, confirmed still correct and
  unaffected by this session's changes.
- `crypto.ecdsa_verify` and `crypto.pq_verify` both already wrap the
  underlying library calls in a blanket exception handler, so a
  malformed-but-correctly-sized public key or signature cannot raise an
  uncaught, unanticipated exception type — confirmed by direct reading of
  both functions.
- `scripts/public_api.py`'s error responses forward only curated,
  already-user-facing validation strings from `sixcoin/rpc.py`/
  `sixcoin/mempool.py` (e.g. "already in mempool"), never raw exception
  text, stack traces, or internal paths.
- `_log_submit` only ever logs the caller's IP, a short status tag, and a
  txid or curated error string — never the transaction body, witness
  data, or any secret.
- No code path in `docs/wallet.html` constructs a request containing the
  wallet password or an unencrypted private key; the only two network
  calls it makes are a `GET status?address=` (a public address) and a
  `POST /api/submit_tx` (an already-signed transaction, whose witness
  contains only public signature material).

No new findings. Pre-existing hardening (rate limits, circuit breaker,
kill switch, concurrency bound, size cap, CORS, double-spend/duplicate/
mempool-saturation protection) was tested and holds — see the existing
~34-test battery in `tests/test_block_explorer_api.py`.

---

## Wallet security assessment

- Keys generated with `crypto.getRandomValues` (confirmed by reading the
  vendored RNG helper), never `Math.random`.
- AES-256-GCM + PBKDF2-HMAC-SHA256 (600k iterations) for the encrypted
  backup; the password itself is never included in that backup and the
  UI shows an explicit warning before offering to save it.
- PQ keys (ML-DSA-44 / FIPS 204, via vendored `@noble/post-quantum@0.4.1`,
  pinned for compatibility with the already-pinned `@noble/hashes@1.8.0`)
  genuinely participate in every send whenever the wallet holds one — not
  cosmetically attached: confirmed by direct code reading and by the
  end-to-end test's real hybrid-descriptor receipt.
- No private key or password ever leaves the browser (see audit above).

## Consensus security assessment

- Unchanged this session. The new endpoint is a narrow forward to the
  existing, already-validated `node.accept_transaction`; it adds no new
  validation logic and bypasses none.
- The `p2pkh_hybrid` output type's unconditional PQ requirement — the
  real backstop against a classical-signature-only theft of hybrid funds
  — was independently re-confirmed this session via adversarial tests
  that bypass the wallet entirely (see above).

## Monetary integrity assessment

- Re-confirmed, independently, in both Python and Rust, against real
  chain data that now includes real fee-paying transactions: issuance
  minus fees equals UTXO-set value, exactly, to the base unit (see
  above). The tooling bug that would have hidden a real problem (or
  cried wolf on a non-problem) is fixed.

## Deployment and rollback plan (prepared, not executed)

1. **Pre-deploy**: run the full Python and Rust suites one more time
   immediately before deploying (not just this session's runs); confirm
   `git status` shows exactly the intended file set.
2. **Deploy order**: the `sixcoin/rpc.py` fix first (purely defensive,
   zero behavior change for any existing caller), then
   `scripts/public_api.py` (adds the new route; the existing read routes'
   behavior and CORS are unchanged), then `docs/wallet.html` (static
   file; safe to deploy independently of the above, but functionally
   depends on the new endpoint existing).
3. **Rollback**: every change this session is additive (`sixcoin/rpc.py`:
   a wider except clause; `scripts/public_api.py`: a new route plus new
   module-level state the existing routes don't touch;
   `docs/wallet.html`: a self-contained static file). Rolling back any of
   the three to its previous committed version requires no data migration
   and cannot corrupt chain state, since the new endpoint never writes
   anything the node's own `accept_transaction` wouldn't already have
   accepted from the local CLI.
4. **Post-deploy monitoring**: watch `_log_submit`'s sanitized stderr
   output (IP, outcome tag, txid/curated error — no secrets) for an
   unexpected spike in `rejected`/`node-unreachable` entries; the kill
   switch (`KILL_SWITCH_PATH`) can disable the new route instantly with
   no restart if anything looks wrong.
5. **Emergency disable**: create the kill-switch sentinel file; this
   returns `503` on `/api/submit_tx` immediately while leaving every
   existing read route and the CLI's own local broadcast path untouched.

## Known limitations

- i18n: the many new UI strings in `docs/wallet.html` were not translated
  into the page's other languages (Hebrew, etc.) — Spanish/English-only
  for now.
- HTTPS and monitoring for the new route are inherited from the existing
  reverse-proxy/alerting infrastructure already in front of
  `scripts/public_api.py` in production; nothing new was built for this
  route specifically, since it runs on the same process/port as the
  existing, already-TLS-terminated read routes.
- Real device/OS testing (Android, iOS, Windows, macOS, Linux browsers)
  was **not** performed — this session has no access to physical devices.
  Playwright's Chromium-based emulation exercises responsive layout and
  JS behavior, not real mobile OS/browser engines. See
  `docs/CROSS_MACHINE_TEST_PLAN.md` for the project's existing plan for
  real-device testing, and recommend extending it to cover this new send
  flow specifically before a wide rollout.
- Cross-checking against a genuinely independent, third-party node
  implementation was not performed — only this project's own Python and
  Rust implementations were compared against each other and against the
  real local-mainnet-mirror chain.
- The project's existing wallet-focused docs (`WALLET_ARCHITECTURE.md`,
  `WALLET_SECURITY.md`, `WALLET_THREAT_MODEL.md`, `WALLET_RECOVERY_GUIDE.md`,
  `WALLET_MIGRATION_GUIDE.md`, `WALLET_TEST_REPORT.md`) were not updated
  to reflect this session's new capabilities; recommend doing so before
  treating them as current.
- A pre-existing, unrelated set of leftover test-peer processes from an
  earlier session (observed on ports 29901/29902, PIDs that have since
  changed across restarts) was noticed but not cleaned up this session —
  flagged for the user to decide, not acted on.
- `/mine` on the Rust node has no cooperative-cancellation mechanism: once
  a call starts mining, there is no RPC to stop it mid-block short of
  restarting the node process. Not exercised by the public endpoint this
  session added, but worth fixing if automated mining control is ever
  needed again.

## GO / NO-GO recommendation

**Conditional GO** for deploying this session's changes to production,
**conditioned on your explicit authorization** (see below) and on first
addressing, or consciously accepting, the limitations above — in
particular, real-device testing has not been done, and the existing
wallet documentation has not been updated to match.

All consensus-adjacent code this session exercised was pre-existing and
already validated before this session began; nothing here is a new
consensus rule or a change to monetary policy. The new attack surface
(the public write endpoint) has layered, tested defenses and no
known-unfixed defect. The one genuine monetary-integrity question this
session raised (the reconciliation tooling's fee-handling bug) has been
resolved and independently re-verified in both languages.

## Authorization needed before any of that

Nothing from this session has been committed, pushed, merged, or
deployed. Local mining was paused during this validation work at your
instruction (only the `continuous_mine.py` loop — node processes
themselves were left running) and will be resumed with reconnection
verified, as a separate step. Before any commit, push, or production
deployment of the changes described in this report, I will ask for your
explicit go-ahead on that specific action.

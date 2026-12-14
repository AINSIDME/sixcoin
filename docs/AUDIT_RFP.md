# SixCoin — Security Review Request for Quote (DRAFT, NOT SENT)

**Status: draft only.** Nothing on this page has been sent to any firm.
Sending it, choosing a firm, and paying for a review all require the
project owner's separate explicit approval. This document exists so that
decision can be made with a concrete scope and real candidate firms in
hand, not from scratch.

## 1. What we are asking you to review

SixCoin is an open-source, from-scratch UTXO/proof-of-work blockchain
prototype written in Python (not a fork of Bitcoin Core). It exists today
only as a local-network prototype — **no public network, no funds with
real value, no prior audit.** We are requesting a quote for an independent
security review before any public testnet or mainnet launch.

- **Commit to review:** pin to the exact commit hash at the time the
  engagement starts (see `docs/PUBLISH_REVIEW.md` section 5 for how the
  current snapshot is identified — commit, file hashes, dependency SBOM).
- **Language/stack:** Python 3.12+, ~800 lines of consensus-critical code
  (`sixcoin/chainstate.py`, `block.py`, `transaction.py`, `utxo.py`,
  `params.py`), plus P2P networking (`p2p.py`, `node.py`), wallet
  (`wallet.py`), and an HTTP RPC (`rpc.py`).
- **Cryptography:** ECDSA/secp256k1 via `coincurve` (libsecp256k1
  bindings), SHA-256d/RIPEMD-160 (via Python's OpenSSL bindings), optional
  hybrid post-quantum signatures (ECDSA + ML-DSA-44 / NIST FIPS 204 via
  `pqcrypto`).
- **Existing evidence available to the reviewer up front** (so the
  engagement starts from what's already known, not from zero):
  `docs/SECURITY_COMPARISON.md`, `docs/THREAT_MODEL.md`,
  `docs/INDEPENDENT_REVIEW_CHECKLIST.md` (single entry point, organized by
  area, each claim pointing at the exact test that backs it),
  `docs/TEST_RESULTS.md`, `docs/ROADMAP_PENDING.md` (everything
  deliberately not yet done, listed without disguise).

## 2. Scope — areas to cover

1. **Consensus & emission** — block/header validation, fork choice by
   cumulative chainwork, coinbase maturity, emission schedule immutability,
   timestamp/size limit checks, reorg handling (including an adversarial
   reorg scenario already demonstrated in `tests/test_adversarial_reorg.py`
   — reviewers should try to find a worse one).
2. **Proof-of-work & difficulty adjustment** — retargeting algorithm,
   clamp bounds, behavior under sudden hashrate swings (see
   `docs/MAINNET_READINESS.md` for what's modeled today and what isn't).
3. **Reorganizations** — depth limits (none currently enforced — flag if
   that's a problem), deepest-reorg handling, UTXO-set consistency after a
   reorg.
4. **P2P sync** — message parsing (already fuzz-tested,
   `tests/test_fuzz_parsers.py`), DoS resistance (`tests/test_dos_resilience.py`),
   network-magic isolation, partition/reconnection behavior (3- and
   5-node partition tests already exist — reviewers should attempt a
   coordinated multi-party partition attack beyond what's tested).
5. **Storage/persistence** — chain persistence across restart
   (`tests/test_persistence.py`), what happens to a corrupted or truncated
   chain-store file (not yet tested — flag as a likely finding).
6. **Wallet** — two-phase sign flow, passphrase-encrypted storage
   (AES-256-GCM + scrypt), key handling, what happens if the process is
   killed mid-sign.
7. **Signatures & key management** — ECDSA implementation correctness
   (via `coincurve`, not a custom implementation), the hybrid post-quantum
   path, and anywhere a private key or signature nonce could leak via
   logging, RPC responses, or error messages.

## 3. What we are asking for in the quote

Please include:
- **Price** (fixed-fee preferred; hourly accepted with a not-to-exceed cap).
- **Timeline** (start date availability + duration).
- **Deliverables**: a written report classifying findings by severity,
  with reproduction steps and remediation guidance.
- **A second review pass after remediation**, scoped and priced
  separately — to confirm fixes actually close the findings, not just
  that a new report was written.
- Whether the engagement can be scoped to **Python/consensus-engine
  review specifically** (most of these firms' marketing targets Solidity/
  EVM smart contracts; we need to confirm scope fit before committing).

## 4. Two scope options, for budget planning

| | Minimal scope | Full scope |
|---|---|---|
| Covers | Consensus & emission (1), P2P sync (4) — the two areas where a bug directly creates or destroys coins, or partitions the network | All seven areas in section 2, plus a second remediation-verification pass |
| Rationale | Cheapest way to get independent sign-off on the properties a public testnet absolutely cannot launch without | Appropriate before any mainnet genesis or exchange submission — matches what Kraken/Coinbase evaluators would expect to see referenced |
| Indicative cost | **[PENDIENTE de cotizar]** — not publicly published by any of the candidate firms below; smaller boutique/freelance reviews of comparable-sized codebases have been reported in the low-to-mid five figures (USD), but treat that as a rough industry signal, not a quote | **[PENDIENTE de cotizar]** — larger scope, plus a second pass, typically scales from there; get an actual number from each firm before deciding |

No cost number here should be treated as a quote. Get real numbers from
the firms below before budgeting.

## 5. Candidate firms (2026-12-14 web research, not yet contacted)

Researched specifically for experience with **consensus-layer / protocol
code**, not generic Solidity smart-contract auditing, since this codebase
has no smart contracts at all.

1. **Trail of Bits** — broad research-driven security firm with a track
   record of consensus-mechanism and cross-chain infrastructure reviews,
   beyond smart-contract auditing. Contact: via their public website's
   contact form (`trailofbits.com`) — verify current intake process
   before sending anything, since publicly-listed "contact us" forms
   change over time.
2. **Sigma Prime** — maintains the Lighthouse Ethereum consensus client,
   giving them direct, hands-on experience with a real PoW/PoS
   consensus-engine codebase rather than only application-layer contracts.
   Contact: via their public website's contact channel
   (`sigmaprime.io`) — same caveat, verify current intake process.
3. **Hacken** — lists blockchain infrastructure audits explicitly covering
   cryptography, consensus mechanisms, network security, and architecture
   (not only smart contracts). Contact: via their public website's
   services/contact page (`hacken.io`).

**None of these three has been contacted.** Their public marketing material
emphasizes smart-contract/DeFi auditing more than from-scratch L1 consensus
review, so the first real step with any of them should be a short scoping
call to confirm they actually do this kind of engagement and roughly what
it would cost — before sending this full RFP. A fourth option worth
asking any of the three about: whether they can recommend an independent
reviewer or boutique firm that specializes specifically in from-scratch
consensus codebases, since that specialization is narrower than the
general "crypto audit firm" market this research otherwise surfaced.

## 6. Messages ready to send (held for your review — not sent)

> Subject: Scoping question — security review of a from-scratch PoW
> blockchain (Python, no smart contracts)
>
> Hi [firm name] team,
>
> We're a small, pre-launch project building SixCoin, an open-source,
> from-scratch UTXO/proof-of-work blockchain written in Python (not a
> fork of Bitcoin Core, no smart contracts — the review surface is the
> consensus engine, P2P networking, and wallet code itself). Before we
> send a full RFP, we wanted to check: does your team take on
> engagements scoped to a consensus-layer/protocol codebase like this
> (as opposed to Solidity/EVM smart-contract audits), and if so, could
> you give us a rough sense of cost and lead time for a ~800-line
> consensus engine plus P2P and wallet code (full repository available
> for review)?
>
> Happy to share the repository and our own existing test/security
> documentation once we've confirmed scope fit.
>
> Thanks,
> [sender]

This same template applies to all three firms with the name substituted.
**Do not send until the project owner explicitly approves sending it, and
picks which firm(s) to contact.**

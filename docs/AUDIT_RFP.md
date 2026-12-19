# SixCoin — Security Review Request for Quote (DRAFT, NOT SENT)

**Status: draft only.** Nothing on this page has been sent to any firm.
Sending it, choosing a firm, and paying for a review all require the
project owner's separate explicit approval. This document exists so that
decision can be made with a concrete scope and real candidate firms in
hand, not from scratch.

**2026-12-19 note:** this draft predates mainnet launch (2026-12-15) and
the Rust reimplementation, and describes the project as "no public
network, no funds with real value" — no longer true. Before this RFP is
actually sent, its scope (§2 below) needs extending to cover: the Rust
workspace (`rust/core`, `rust/node`, `rust/wallet`, `rust/crypto`) as a
second, independent consensus implementation that must agree with the
Python one; the new public `POST /api/submit_tx` broadcast endpoint
(`scripts/public_api.py`) and its edge hardening; and the hybrid
classical+post-quantum wallet work in `docs/wallet.html` and
`sixcoin/wallet.py`. `docs/WALLET_BROADCAST_VALIDATION_REPORT_2026-12-19.md`
is the current evidence package for that last set of changes specifically,
to be handed to a reviewer alongside the documents §1 already lists.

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

Please include, for **each** of the two price tiers in section 4:
- **Price** (fixed-fee preferred; hourly accepted with a not-to-exceed cap).
- **Timeline** (start date availability + duration).
- **Deliverables**: a written report classifying findings by severity,
  with reproduction steps and remediation guidance.
- **A second review pass after remediation**, priced separately as its
  own line item — to confirm fixes actually close the findings, not just
  that a new report was written.
- Whether the engagement can be scoped to **Python/consensus-engine
  review specifically** (most of these firms' marketing targets Solidity/
  EVM smart contracts; we need to confirm scope fit before committing).

## 4. Two price tiers requested, for budget planning

| | Tier A — core | Tier B — full |
|---|---|---|
| Covers | Section 2 items 1-4 (consensus & emission, proof-of-work & difficulty, reorganizations, P2P sync) — the areas where a bug directly creates/destroys coins or partitions the network | Everything in Tier A, **plus** section 2 items 5-7 (storage/persistence, wallet, signatures & key management), and the pre-mainnet-launch checklist in `docs/MAINNET_READINESS.md` section 4 |
| Rationale | Cheapest way to get independent sign-off on the properties a public testnet cannot launch without | Appropriate before any mainnet genesis or exchange submission |
| Price requested | A number, plus the separate second-pass price | A number, plus the separate second-pass price |

No cost number is assumed here — both are asked as open questions in the
drafts below, not guessed at.

## 5. Candidate firms — verified official contact channel (2026-12-14, not yet contacted)

Researched specifically for experience with **consensus-layer / protocol
code**, not generic Solidity smart-contract auditing, since this codebase
has no smart contracts at all. Contact channel for each verified directly
against the firm's own site today (not a third-party directory):

1. **Trail of Bits** — broad research-driven security firm with a track
   record of consensus-mechanism and cross-chain infrastructure reviews,
   beyond smart-contract auditing. **Official contact:**
   [trailofbits.com/contact](https://trailofbits.com/contact) — general
   contact form; the page itself states secure communication should go
   through SendSafely or PGP for anything sensitive. No separate
   audit-request form exists; this is the official route.
2. **Sigma Prime** — maintains the Lighthouse Ethereum consensus client,
   giving them direct, hands-on experience with a real PoW/PoS
   consensus-engine codebase rather than only application-layer contracts.
   **Official contact:**
   [sigmaprime.io/contact](https://sigmaprime.io/contact/). Their service
   pages (e.g. the Zero-Knowledge Audit page) describe intake via a
   "Request a scoping call" button with a stated 2-business-day response
   time, which is the more specific audit-intake path if available on the
   consensus/infrastructure-review service page.
3. **Hacken** — lists blockchain infrastructure audits explicitly covering
   cryptography, consensus mechanisms, network security, and architecture
   (not only smart contracts). **Official contact:**
   [hacken.io](https://hacken.io/) — the "Request a Quote" / "Request an
   audit" button on the homepage and on individual audit-service pages is
   the official intake route; no separate form URL is published
   independently of that button.

**None of these three has been contacted.** Their public marketing material
emphasizes smart-contract/DeFi auditing more than from-scratch L1 consensus
review, so the first real step with any of them should be the short
scoping message below (not the full RFP) to confirm they actually do this
kind of engagement before committing to the full two-tier quote request.

## 6. Three messages ready to send (held for your review — not sent)

**Decision 2026-12-14: send to Trail of Bits first**, one at a time, not
all three in parallel — only send to Sigma Prime and Hacken afterward if
a price comparison is wanted once Trail of Bits responds. Each shares
only the technical summary below (project description, tech stack, scope
areas, two-tier ask) — **not repository access**. Repository access would
only be shared after scope fit is confirmed and you separately approve
giving code access to a third party. **Not sent yet — ready to copy into
[trailofbits.com/contact](https://trailofbits.com/contact) whenever you
decide to send it; this assistant has no way to submit that form itself.**

> Subject: Scoping question — security review of a from-scratch PoW
> blockchain (Python, no smart contracts)
>
> Hi [Trail of Bits / Sigma Prime / Hacken] team,
>
> We're a small, pre-launch project building SixCoin: an open-source,
> from-scratch UTXO/proof-of-work blockchain written in Python (not a
> fork of Bitcoin Core, no smart contracts at all — the review surface is
> the consensus engine, P2P networking, and wallet code itself, roughly
> 800 lines of consensus-critical code plus networking and wallet
> modules). It uses SHA-256d PoW and ECDSA/secp256k1 (via `coincurve`),
> with an optional hybrid post-quantum signature mode. No public network
> exists yet; this would be the first external review before a closed
> pilot and, much later, any public launch.
>
> Before sending a full scope document, we wanted to check: does your
> team take on engagements scoped to a consensus-layer/protocol codebase
> like this (as opposed to Solidity/EVM smart-contract audits)? If so,
> could you give us a rough sense of cost and lead time for two tiers —
> (A) consensus, emission, proof-of-work/difficulty, and P2P networking
> only, and (B) the above plus storage, wallet, and key management — and
> whether a second review pass after remediation is priced separately?
>
> Happy to share our existing test/security documentation (not the
> repository itself yet) once we've confirmed scope fit.
>
> Thanks,
> [sender]

This same template applies to all three firms with the bracketed name
substituted. **Do not send until the project owner explicitly approves
sending it, and picks which firm(s) to contact.**

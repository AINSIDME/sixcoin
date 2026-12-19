# Non-custodial SIXC/USDT marketplace — technical feasibility report (2026-12-19)

**What this is:** a technical feasibility assessment, written to inform a
decision, not a design-and-build plan and not a pitch. It does not
simulate liquidity, fabricate trading volume or prices, or assume
regulatory questions away. Where something is a genuine blocker, this
report says so plainly rather than proposing a workaround that quietly
reintroduces custody or legal risk.

**Scope asked for:** let users mine SIXC, receive/store/send it (already
built — see `docs/WALLET_BROADCAST_VALIDATION_REPORT_2026-12-19.md`),
create buy/sell orders, buy SIXC with USDT, sell SIXC for USDT, and
withdraw purchased SIXC to their own wallet — all non-custodially.

---

## 1. The central technical constraint: SixCoin's script language has no
   hash-lock/timelock-per-output primitive

A genuinely non-custodial, atomic cross-chain swap (the standard
mechanism: a Hash Time-Locked Contract, HTLC) requires **both** chains
involved to support a script condition of the form "spendable by anyone
who reveals a preimage matching a committed hash, before a deadline;
refundable to the original sender after that deadline." This is what
makes the swap atomic: either both sides complete, or both sides
refund — never one without the other.

Checked directly against `sixcoin/transaction.py`: SixCoin's script
system currently supports exactly four output types — `p2pkh`,
`p2pkh_hybrid`, `p2ms` (multisig), `p2ms_hybrid`. There is a
transaction-level `locktime` field, but **no per-output hash-lock or
`CHECKLOCKTIMEVERIFY`-style condition exists**. USDT's side (ERC-20 on
Ethereum or TRC-20 on Tron, the two dominant deployments) has no such
limitation — both chains support arbitrary smart contracts, so an HTLC
there is straightforward.

**Consequence: a trustless, atomic SIXC↔USDT swap is not possible with
SixCoin's script language as it exists today.** Building one would
require adding a new script type (a hash-lock/timelock output condition)
and the validation logic for it — a **consensus-level change**, which per
this project's own standing rule must be presented as a separately
documented, explicitly-approved coordinated upgrade before any
deployment, not bundled into a marketplace feature. This report does not
propose making that change; it only identifies that it is the
prerequisite for true atomicity.

## 2. What is feasible today, without any consensus change: escrow, not
   atomicity

`p2ms_hybrid` (2-of-3 multisig, already implemented and tested) does
support a workable **escrow** model:

- Buyer and seller each hold one key; a neutral third party (the
  marketplace operator, or a separate arbiter) holds the third.
- SIXC is locked into a 2-of-3 output when an order is matched; it
  releases automatically once both buyer and seller sign (the normal
  path), or on a 2-of-3 decision involving the arbiter if one side
  disappears or disputes (the exception path).
- USDT settlement happens on its own chain, coordinated to the SIXC-side
  escrow by the marketplace's own order-matching logic, not by any
  on-chain cryptographic link between the two legs.

This is **not atomic** — it is "escrow-custodial," not non-custodial in
the strict sense the scope describes, because it requires trusting the
arbiter not to collude with one side, and because the two legs (SIXC
escrow release, USDT transfer) are not cryptographically bound to each
other, only coordinated by off-chain logic that itself must be correct
and honest. It is a meaningfully smaller trust requirement than a fully
custodial exchange (the operator never unilaterally controls user funds;
2-of-3 means the operator alone cannot move anyone's SIXC), but it is a
real, named trust assumption, not "non-custodial" as usually defined.

**If the scope's "non-custodial" requirement is strict, the honest
answer is: not achievable today without the consensus change in §1.** If
"significantly reduced custody, multisig-mediated" is an acceptable
interim characterization, §2's design is buildable now, with the
limitations named above disclosed to users up front, not glossed over.

## 3. Settlement verification

Whichever model is used, the marketplace needs to independently verify
both legs before releasing anything:

- SIXC leg: confirmations on SixCoin's own chain (already exposed via
  `/api/tx`'s `confirmations` field, built this session). A sensible
  minimum confirmation count should scale with trade size and with
  SixCoin's current real-world reorg depth, which has not been
  characterized under genuine adversarial mining pressure (the existing
  Rust fuzz test covers *synthetic* reorg shapes, not an empirical
  distribution from the live network's actual history) — this needs its
  own data-gathering before a number is picked, not a guess.
- USDT leg: confirmations on the chosen chain (Ethereum/Tron), using that
  chain's own established finality norms — not something this project
  controls or can modify.
- The marketplace must never release the SIXC leg before the USDT leg is
  irreversible, and vice versa; in the escrow model, this is an
  operational rule enforced by the marketplace's own matching logic, not
  a cryptographic guarantee — another reason this is not true atomicity.

## 4. Liquidity requirements

This report does not estimate volume, depth, or likely prices — doing so
would be exactly the kind of unsupported claim the scope rules out. What
can be said structurally:

- Real liquidity means real counterparties genuinely willing to hold
  inventory in both assets and be matched against. The marketplace itself
  must never generate synthetic counter-orders, "seed" an order book with
  fabricated bids/asks, or otherwise simulate depth that doesn't exist —
  doing so would be a form of market manipulation in most jurisdictions,
  independent of this project's current lack of a legal entity.
- Without genuine market makers, the order book will be thin to empty,
  and the first real sell order may find no real buyer. That is not a bug
  in the design; it is the actual state of a brand-new market with no
  track record, and should be communicated to users as such rather than
  hidden behind a UI that implies deeper liquidity than exists.
- A market-maker program (real capital, real risk, genuine two-sided
  quoting) is how real exchanges solve this; sourcing one is a business
  problem, not a coding problem, and is outside what this report can
  solve.

## 5. Fraud prevention

- Order-matching logic must be auditable and must not allow the operator
  (or anyone with 1-of-3 in the escrow model) to unilaterally move funds.
- Dispute resolution for the arbiter path needs a defined, published
  process — "the operator decides" with no stated criteria is itself a
  fraud vector against users, not a mitigation.
- The same abuse-resistance work already done for `/api/submit_tx` this
  session (rate limits, circuit breaker, kill switch, sanitized logging)
  generalizes directly to any new order-submission endpoint.
- Know-your-counterparty is a separate question from know-your-customer
  (§6): even a fully legal, licensed marketplace needs anti-fraud logic
  independent of AML/KYC compliance (e.g., chargeback-style abuse isn't
  possible with on-chain settlement, but front-running a visible,
  unmatched order, or Sybil-ing an arbiter vote in the escrow model, both
  need explicit design attention this report does not attempt to solve).

## 6. Regulatory obligations — the largest actual blocker

This is a bigger obstacle than any of the technical gaps above, and it is
not something code can resolve:

- Per `docs/LEGAL_BRIEFING_ISRAEL.md`, **this project currently has no
  legal entity of any kind**, and no coin has ever been sold or had a
  claimed monetary value assigned by the project. A SIXC/USDT marketplace
  where users buy SIXC *with* USDT is a fundamentally different act than
  anything the project has done so far: it is operating a venue for
  exchanging one asset for another, which is the core activity that
  triggers virtual-asset-service-provider / money-transmission regulation
  in essentially every jurisdiction with developed crypto rules (Israel's
  own ISA/Bank of Israel framework for virtual asset service providers
  almost certainly applies if operated from or targeted at Israel; the EU's
  MiCA framework requires CASP authorization for exactly this activity;
  US state-by-state money-transmitter licensing plus federal FinCEN MSB
  registration apply if any US users are served).
- This typically requires: a licensed legal entity, a KYC/AML program
  (identity verification, sanctions-list screening, suspicious-activity
  monitoring and reporting), and often a local banking/payment
  relationship for any fiat-adjacent flow — USDT itself, as a stablecoin,
  also carries its own issuer-side terms of service and reserve-backing
  considerations that a marketplace built on top of it does not control.
- **Recommendation: treat this as a legal/business-formation
  prerequisite, not a follow-on task after the code is built.** Building
  the marketplace first and seeking authorization after the fact inverts
  the correct order and risks building something that cannot legally
  launch as designed. The existing legal-consultation briefing is the
  right next step to extend to this specific activity, before any
  further engineering investment here.

## 7. Cross-chain security considerations

- Whichever USDT chain is chosen, that chain's own security model becomes
  part of this system's trust base (e.g., Tron's smaller validator set and
  different finality characteristics than Ethereum's). This project has
  no ability to influence or verify that chain's own consensus security;
  it can only consume its public state.
- A bridge or escrow contract on the USDT side is itself new code, with
  its own audit requirements, independent of everything audited this
  session on the SixCoin side. The long, public history of cross-chain
  bridge exploits in the broader industry is directly relevant risk
  context here, not a hypothetical.
- Key management for whichever address holds the marketplace's side of
  USDT custody (even in an escrow model, something on the USDT chain must
  hold funds in flight) needs its own, separate threat model — this
  report does not design that system, since it depends on which chain
  and which bridging approach are chosen, a decision this report
  deliberately does not make.

## 8. Summary

| Requirement | Status |
|---|---|
| Mine, receive, send SIXC non-custodially | **Already built and validated** (see the companion report) |
| True atomic SIXC/USDT swap | **Not feasible today** — needs a new, consensus-level script primitive; not proposed here |
| Escrow-mediated (not strictly non-custodial) buy/sell | **Technically buildable now** with existing `p2ms_hybrid`, with disclosed trust assumptions |
| Settlement verification | Buildable; confirmation-depth policy needs real data, not a guess |
| Liquidity | Not something engineering can create; needs real market-maker commitment |
| Fraud prevention | Needs explicit design for the escrow/arbiter path; abuse-resistance patterns from this session generalize |
| Regulatory authorization | **Not in place**; the largest real blocker; recommend legal engagement before further build-out |

**Recommendation: do not build the USDT-facing marketplace next.** The
non-custodial wallet work (mining, receiving, sending SIXC) is validated
and ready for your authorization decision on deployment. The marketplace
sits behind both an unresolved protocol-design question (§1–2) and an
unresolved legal/regulatory one (§6) that is larger than the protocol
question. If you want to pursue it, the recommended order is: legal
consultation on the specific buy/sell activity first, a decision on
atomic-vs-escrow architecture second (with the consensus-upgrade proposal
for atomicity presented separately for your explicit authorization if
that's the direction chosen), engineering last.

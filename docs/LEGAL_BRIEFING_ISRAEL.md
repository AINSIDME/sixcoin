# SixCoin (SixC Coin / SIXC) — one-page briefing for an initial legal consultation (Israel)

**Purpose of this document:** background for a first meeting with an
Israeli lawyer, so that meeting starts from an accurate picture of what
exists and what doesn't, rather than from a pitch. It is not legal advice,
not a filing, and not shared with anyone outside this process yet.

**Updated 2026-12-18 — two facts below changed since this was first written
(2026-12-14) and are corrected here so a lawyer is never briefed on a
picture that is no longer true:** the source code is now public, and a
real public mainnet now exists and is running. Both changes are noted
explicitly, not silently — see the struck-through original claims for
exactly what was true as of 2026-12-14.

## 1. What this is, today

SixCoin (publicly branded "SixC Coin", ticker SIXC) is a from-scratch,
open-source cryptocurrency/blockchain (UTXO model, proof-of-work, ported
to both Python and Rust) built by one individual as a personal/technical
project. As of today:

- **No company, foundation, or legal entity exists.** The project has no
  legal form at all — it is one person's codebase.
- **A public network now exists and is running** (mainnet launched
  2026-12-15; a public seed node is reachable over the open internet).
  ~~No public network exists. Everything so far has run on the owner's own
  machines (a local test network, and — as of 2026-12-14 — a real test
  between two physically separate personal devices over a home Wi-Fi
  network; never over the open internet, never a network anyone outside
  the project has joined).~~ *(true as of 2026-12-14, no longer true)*
- **No coins have been sold, allocated, airdropped, or promised to
  anyone.** This remains true after the mainnet launch: every coin that
  exists was mined by proof-of-work, with no pre-mine and no founder
  allocation (see §2). No claimed monetary value has been assigned by the
  project to any coin.
- **No money has changed hands** in connection with the project in any
  direction.
- **The source code is now published publicly** (GitHub,
  `github.com/AINSIDME/sixcoin`). ~~The source code is not yet published
  anywhere public. It exists only in a private local repository.~~ *(true
  as of 2026-12-14, no longer true)*
- **No external security audit has occurred.** An internal security
  self-audit (not independent, not a substitute for one) has found and
  fixed 20 issues as of 2026-12-17; see `SECURITY_AUDIT_2026-12-16.md`.
  The fixes found there are not yet deployed to the live public network —
  that network is currently running the pre-audit code.

## 2. How issuance and mining actually work (so the lawyer isn't guessing)

- New coins are created only as a **mining reward** paid automatically by
  the software to whoever finds a valid proof-of-work block — a fixed,
  halving subsidy schedule identical in mechanism to Bitcoin's (50 coins
  per block initially, halving every 210,000 blocks, max supply
  ≈21,000,000 SIXC — the mainnet parameter set now actually running).
  There is no other way for a unit of the asset to come into existence.
- **There is no pre-mine, founder allocation, or reserved balance of any
  kind in the code.** Nothing in the software gives the project owner, or
  anyone, a special claim on future coins beyond mining like anyone else
  would.
- **There is no admin key, upgrade key, or override mechanism.** No
  message type in the network protocol can change the subsidy, the max
  supply, or any other consensus rule from outside the software itself —
  changing a rule requires changing and redistributing the code, which
  every independent node operator would have to separately choose to run.
- **A real mainnet has been launched** (2026-12-15) and is running today,
  with a public seed node reachable over the open internet. Mining
  currently happens on the owner's own hardware; nothing in the protocol
  prevents anyone else from running a node and mining too, and that is
  the intended design, not merely a theoretical possibility. ~~Mining
  today happens only on the owner's own hardware against test networks
  with no monetary value. No real mainnet has ever been launched — the
  parameters for one exist in code but a genesis block has deliberately
  not been created.~~ *(true as of 2026-12-14, no longer true)*

## 3. What the lawyer needs to help decide

Organized from "already true today" to "only relevant if things proceed
further," since the legal exposure is genuinely different at each stage.
**Stages A and B below are no longer hypothetical as of 2026-12-15/18 —
both have already happened** (source published, mainnet launched). They
are kept as questions, not retracted, because the legal analysis for them
is still exactly as needed now as it would have been beforehand — the
only thing that has changed is urgency, not relevance.

**A. The project has published the software's source code publicly
(GitHub), and has launched a public network ("mainnet") that anyone can
join and mine on. The project itself has never sold, custodied, or
facilitated trading of the asset:**
- Does publishing open-source software that *could* be used to run a
  cryptocurrency network, by itself, create any regulatory exposure under
  Israeli law (securities, payment services, anti-money-laundering)? Our
  working assumption is no — this is functionally similar to publishing
  any other open-source project — but we want that assumption checked, not
  assumed.
- Does *launching* a decentralized network, without the project selling or
  promoting coins, trigger any licensing requirement (e.g., under
  Israel's Supervision of Financial Services Law, AML/CFT obligations, or
  ISA — Israel Securities Authority — guidance on digital assets)? This is
  the most time-sensitive question in this document, since it describes
  the project's actual, current, live state — not a future scenario.
- Does mining by the project's own operator (on hardware they own, same as
  any other participant) create any different exposure than a third party
  mining on the same network?

**B. (Kept for structure; now covered by A above.)**

**C. If, beyond (B), the project (or the individual behind it) sells,
exchanges, or otherwise distributes coins to third parties for value:**
- At what point does this become a "securities offering" or equivalent
  regulated activity under Israeli law, and what would be required to do
  it lawfully (disclosure, registration, a licensed intermediary)?
- Is incorporating a legal entity (and if so, what kind — company,
  foundation, other) a prerequisite before this step, or only recommended
  for liability/tax reasons?

**D. If, beyond (B), the project or its operator holds coins in custody on
behalf of others, or acts as an intermediary between buyers and sellers:**
- What licensing (e.g., as a Virtual Asset Service Provider under current
  Israeli AML regulation) would that require, and what would the
  compliance program need to include (KYC, transaction monitoring,
  reporting)?

**E. If, further down the line, the project pursues a listing on an
exchange such as Kraken:**
- Kraken's own public process requires, for listings sold within the
  EEA, a MiCA-compliant whitepaper submitted to a national regulator at
  least 20 business days before listing, in iXBRL format (per Kraken's
  current public guidance, verified 2026-12-14). Does an Israel-based
  project/entity face any parallel obligation toward an Israeli regulator
  before or alongside that EEA process, and does Israeli law have any
  independent requirement that would apply regardless of where the
  exchange itself is based?
- What would the appropriate legal entity and structure be for the entity
  that signs a listing/market-making agreement with an exchange, and does
  that choice depend on whether coins are also being sold at that stage?

**F. Taxation**, at whichever stage becomes relevant: how are
self-mined coins taxed on receipt vs. on eventual sale under current
Israeli tax guidance (Israel Tax Authority treats cryptocurrency as an
asset for capital-gains purposes, per existing public guidance — please
confirm current applicability and whether anything changes if an entity
rather than an individual is the one mining/holding).

## 4. What we are explicitly not asking the lawyer to decide today

Whether to launch a public network, sell any coins, or seek any listing at
all are the project owner's own decisions, made separately and later, each
requiring their own explicit approval before being acted on. This meeting
is to understand the legal landscape **before** any of those decisions are
made, not to get a green light for all of them at once.

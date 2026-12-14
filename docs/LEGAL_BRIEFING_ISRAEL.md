# SixCoin — one-page briefing for an initial legal consultation (Israel)

**Purpose of this document:** background for a first meeting with an
Israeli lawyer, so that meeting starts from an accurate picture of what
exists and what doesn't, rather than from a pitch. It is not legal advice,
not a filing, and not shared with anyone outside this process yet.

## 1. What this is, today

SixCoin is a from-scratch, open-source cryptocurrency/blockchain prototype
(UTXO model, proof-of-work, written in Python) built by one individual as
a personal/technical project. As of today:

- **No company, foundation, or legal entity exists.** The project has no
  legal form at all — it is one person's local codebase.
- **No public network exists.** Everything so far has run on the owner's
  own machines (a local test network, and — as of 2026-12-14 — a real test
  between two physically separate personal devices over a home Wi-Fi
  network; never over the open internet, never a network anyone outside
  the project has joined).
- **No coins have been sold, allocated, airdropped, or promised to
  anyone.** All "coins" mined so far are test-network units with no
  claimed monetary value, held only in the owner's own test wallets.
- **No money has changed hands** in connection with the project in any
  direction.
- **The source code is not yet published anywhere public.** It exists
  only in a private local repository.
- **No external security audit has occurred.**

## 2. How issuance and mining actually work (so the lawyer isn't guessing)

- New coins are created only as a **mining reward** paid automatically by
  the software to whoever finds a valid proof-of-work block — a fixed,
  halving subsidy schedule identical in mechanism to Bitcoin's (50 coins
  per block initially, halving every 210,000 blocks on the mainnet
  parameter set that exists in code but has never been activated). There
  is no other way for a unit of the asset to come into existence.
- **There is no pre-mine, founder allocation, or reserved balance of any
  kind in the code.** Nothing in the software gives the project owner, or
  anyone, a special claim on future coins beyond mining like anyone else
  would.
- **There is no admin key, upgrade key, or override mechanism.** No
  message type in the network protocol can change the subsidy, the max
  supply, or any other consensus rule from outside the software itself —
  changing a rule requires changing and redistributing the code, which
  every independent node operator would have to separately choose to run.
- Mining today happens only on the owner's own hardware against test
  networks with no monetary value. **No real mainnet has ever been
  launched** — the parameters for one exist in code but a genesis block
  has deliberately not been created.

## 3. What the lawyer needs to help decide

Organized from "already true today" to "only relevant if things proceed
further," since the legal exposure is genuinely different at each stage:

**A. If the project does nothing more than publish the software's source
code publicly (e.g., on GitHub), with no network launch:**
- Does publishing open-source software that *could* be used to run a
  cryptocurrency network, by itself, create any regulatory exposure under
  Israeli law (securities, payment services, anti-money-laundering)? Our
  working assumption is no — this is functionally similar to publishing
  any other open-source project — but we want that assumption checked, not
  assumed.

**B. If the project launches a public network ("mainnet") that anyone can
join, mine on, and hold coins from, but the project itself never sells,
custodies, or facilitates trading of the asset:**
- Does merely *launching* a decentralized network, without the project
  selling or promoting coins, trigger any licensing requirement (e.g.,
  under Israel's Supervision of Financial Services Law, AML/CFT
  obligations, or ISA — Israel Securities Authority — guidance on digital
  assets)?
- Does mining by the project's own operator (on hardware they own, same as
  any other participant) create any different exposure than a third party
  mining on the same network?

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

# Security policy

SixC Coin (SIXC) is an open-source project. This file states how to report a
vulnerability and what to expect — it does not claim the project has had an
independent external security audit (it has not; see
`docs/EXCHANGE_LISTING_STATUS.md` and `docs/RISK_REGISTER.md` for current
status).

## Reporting a vulnerability

**Do not open a public GitHub issue for a security vulnerability.** Public
issues are the right channel for bugs that are not security-sensitive (a
crash, a wrong error message, a UI glitch); a vulnerability report filed
publicly gives anyone who reads it a head start on exploiting it before a fix
ships.

Instead:

1. Use GitHub's private vulnerability reporting for this repository
   (`github.com/AINSIDME/sixcoin` → Security → Report a vulnerability), if
   enabled for this repository at the time you read this; or
2. If that is not available, open a GitHub issue that states only "I found a
   security issue and will not post details publicly — please tell me a
   private channel to use," without describing the vulnerability itself.

Please include, as applicable: which component is affected (consensus/
validation code, the CLI wallet, `docs/wallet.html`, the P2P layer, the
public API/explorer), a way to reproduce it, and what you believe the impact
is (fund theft, denial of service, information disclosure, etc.). A minimal
reproduction is more useful than a long description — see
`docs/SECURITY_AUDIT_2026-12-16.md` for the level of concrete, reproducible
evidence this project tries to hold itself to internally.

## Scope

In scope: this repository's own code (`sixcoin/`, `rust/`, `docs/*.html`,
`scripts/`). Findings about a specific deployed node's configuration (e.g.
the public seed node's own hardening) are also welcome, but are a smaller
part of what this policy covers than the code itself.

Out of scope: anything that requires attacking a third party (the public
seed node's hosting provider, GitHub, a CDN) rather than this project's own
code or a node you run yourself. See the standing rule this project's own
internal audits are held to: never attack public infrastructure to
demonstrate a finding — reproduce locally first (see
`docs/SECURITY_AUDIT_2026-12-16.md`'s methodology for what that looks like
in practice).

## What to expect

This is presently a small, non-funded open-source project with no dedicated
security team and no bug bounty program. A report will be read and
acknowledged as soon as someone available can do so; there is no guaranteed
response-time SLA to promise today, and stating one would be dishonest given
the project's current size. Severity is judged the same way this project's
own internal audit does (`docs/SECURITY_AUDIT_2026-12-16.md`): impact on
funds and consensus first, then availability, then robustness/hardening.

## Known, already-documented gaps

Before reporting, it may be worth checking whether the issue is already
known and tracked: `docs/RISK_REGISTER.md`, `docs/KNOWN_LIMITATIONS.md`, and
`docs/WALLET_THREAT_MODEL.md` (for `docs/wallet.html` specifically) list
real, open gaps this project already knows about and has not yet fixed —
reporting one of these again is still useful (it signals real-world
interest/urgency) but will not surprise anyone.

## Coordinated disclosure

Given this project's current stage (recently launched mainnet, no external
audit, no known second independent node operator — see
`docs/EXCHANGE_LISTING_STATUS.md`), please allow a reasonable period to
develop and verify a fix before any public disclosure, especially for a
finding that could lead to fund theft on the live network. This project does
not have the resources today to coordinate a disclosure across multiple
independent operators the way a larger, more decentralized network would —
that gap is itself tracked (see `docs/RISK_REGISTER.md`), not hidden.

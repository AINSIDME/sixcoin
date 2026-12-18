# Incident response plan

Status 2026-12-18. Written for SIXC's actual current size: one known
operator (the public seed node), no dedicated security team, no 24/7
on-call. A plan that assumed otherwise would be fiction, not readiness — see
`docs/SECURITY.md` and `docs/EXCHANGE_LISTING_STATUS.md` for the same honesty
about current scale. This plan should be revisited as the network grows.

## What counts as an incident here

- A fund-theft or fund-freezing bug being actively exploited on the live
  mainnet (finding #20's class of bug is the canonical example — see
  `docs/MAINNET_UPGRADE_PLAN.md` §0 for how that specific one was checked).
- The public seed node compromised, taken offline, or behaving maliciously.
- A reported vulnerability (via `SECURITY.md`) confirmed real and not yet
  fixed on the live node.
- A chain split / reorg deeper than expected, or disagreement between this
  machine's two local chain copies and what the public seed node reports.

## Immediate response (the first hour)

1. **Do not panic-fix in production.** Reproduce the issue locally first —
   this project's own standing audit discipline (see
   `docs/SECURITY_AUDIT_2026-12-16.md`'s methodology) applies doubly during
   an incident: a rushed fix deployed without a regression test proving it
   actually closes the hole can make things worse.
2. **Assess fund impact first**, consensus/availability second, per the same
   priority order this project's audits already use.
3. **If actively exploitable and fund-impacting**: consider whether the
   single public seed node should be taken offline temporarily while a fix
   is prepared. This is a real trade-off (users lose service) that needs
   the same explicit-authorization bar as any other production change — not
   something to decide unilaterally mid-incident if there is time to ask.
4. **Do not regenerate genesis, rewrite history, or move funds** as an
   incident response, ever — this project's standing rule applies with no
   incident-shaped exception.

## Fixing it

Follow the same process `docs/SECURITY_AUDIT_2026-12-16.md` and
`docs/MAINNET_UPGRADE_PLAN.md` already model: reproduce in isolation, write
a regression test, confirm it fails against the unpatched code, fix, confirm
it passes, re-run the full suite, then follow the deployment sequence in
`MAINNET_UPGRADE_PLAN.md` (or write an equivalent one for a different kind of
change) before touching the live node.

## Disclosure

If the incident involved a vulnerability a third party could also have
found or used: follow `SECURITY.md`'s coordinated-disclosure section. Given
there is currently no known second independent operator to coordinate with
(see `docs/EXCHANGE_LISTING_STATUS.md` §4), "coordination" today mostly
means "fix it, deploy it to the one node that matters, and only then discuss
it publicly" — a limitation of the network's current centralization, not a
policy choice to hide things.

## After the incident

Write it up honestly: what happened, what was and wasn't known beforehand,
what the fix was, and what, if anything, in the audit/testing process should
have caught it earlier. Add it to `docs/RISK_REGISTER.md` if it reveals a
risk category not already tracked there.

## What this plan does not cover (because it would be fabricated)

- A specific communications/PR process for a public incident — no users or
  value is currently known to be at stake beyond what's already described in
  `docs/EXCHANGE_LISTING_STATUS.md`, so writing a detailed external comms
  plan now would be inventing a scenario, not planning for a real one.
- Any on-call rotation, escalation contacts, or SLA — none exist, and
  stating one would misrepresent the project's actual current staffing.

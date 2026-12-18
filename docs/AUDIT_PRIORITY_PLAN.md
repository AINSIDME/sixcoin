# SIXC Audit — Priority Plan (P0–P3)

Written after `SYSTEM_INVENTORY.md`, `DEPLOYMENT_VERSION_MATRIX.md`, and
`CODEBASE_DRIFT_REPORT.md` — i.e. after re-verifying actual current state,
not the figures the master prompt itself flagged as possibly stale.
Ordering follows the mandated priority: **SECURITY > CONSENSUS > MONETARY
INTEGRITY > RELIABILITY > DECENTRALIZATION > PERFORMANCE > UX > MARKETING.**

Honesty note up front: the master prompt's full scope (Phases 1–17, 16 final
reports, 50-node chaos clusters, FIPS 205 vector suites, external audit-firm
engagement, exchange-integration docs) is institutional-scale work spanning
weeks for a full team. This plan separates what's genuinely achievable
locally and autonomously, from what needs your authorization because it
touches production/funds/consensus, from what's outside this session's reach
entirely (external firms, hardware labs, multi-machine clusters) — rather
than producing 16 documents of uneven, partly-fabricated rigor to look
complete.

## P0 — do now, autonomously, safe and local

- [x] Phase 1 inventory (`SYSTEM_INVENTORY.md`, `DEPLOYMENT_VERSION_MATRIX.md`, `CODEBASE_DRIFT_REPORT.md`) — done, this pass.
- [x] Re-confirm the full Python test suite is still green post-inventory (541 passed, 1 skipped) — done.
- [ ] Re-confirm the full Rust workspace test suite — running now (background).
- [ ] Phase 2: re-validate each of the 20 findings' *current* status against the code as it stands today (not restated from memory) — in progress, next.
- [ ] Phase 4: monetary policy / supply math audit (`MONETARY_POLICY_SPEC.md`, `SUPPLY_AUDIT.md`) — pure code+arithmetic, no production risk, high value. Next after Phase 2.
- [ ] Phase 3: consensus specification, drafted from the actual validation code (`CONSENSUS_SPECIFICATION.md`) — large but tractable from reading code; no production risk to write it.
- [x] `.github/dependabot.yml` already existed locally from an earlier session (corrected in `SYSTEM_INVENTORY.md`, which initially said it didn't) — nothing to add; it just has no effect until the branch is pushed.
- [ ] Phase 5: cryptographic review of what's actually implemented (SLH-DSA usage, key/address derivation, signature verification) using the existing code and any bundled test vectors — no external vector sourcing beyond what's already vendored.

## P1 — needs your explicit authorization before acting, but is otherwise ready

- **Deploy `docs/wallet.html`'s two pending fixes (CDN removal / finding #15, and AES-256-GCM encryption-at-rest) to the live `sixc.org` site.** This is the single highest-value, lowest-risk production change available: a static page, no consensus or server component, already tested. It is still a live-production, publicly-visible change, so — consistent with how finding #20's deployment was handled — I will not push this to `master`/GitHub Pages without you saying so explicitly. Recommend doing this before anything else in P1.
- **Push `security-audit-2026-12-16` to `origin`** (the branch itself, as a backup/visibility step, not yet a merge to `master`). Makes the work reviewable and recoverable off this one laptop. Low risk — it's a new remote branch, not a change to `master` — but it is a change visible to anyone watching the public repo, so I'll ask first rather than assume "lo más inteligente" extends to a GitHub push, the same way it didn't automatically extend to the seed-node deploy.
- **Enabling GitHub Dependabot security alerts and basic branch protection on `master`** (require PR review, no direct pushes) — repository-policy changes, reversible, no fund/consensus risk, but they're shared-state changes affecting how anyone (including you, day to day) pushes to this repo, so flagging rather than silently flipping them.
- **Merging any of the 19 still-undeployed findings, or `6732fb0` itself, to `master` and then to the seed node** — explicitly gated by the standing rule on consensus changes needing an approved activation plan. Not proposed for this pass; `MAINNET_UPGRADE_PLAN.md` already covers what that would take once you're ready.

## P2 — real, valuable, but needs resources this session doesn't have

- Phase 8's 3/10/25/50-node network-partition and Sybil/eclipse simulations: doable at small scale (a handful of local processes) but not at the scale specified, and not without a noticeable time/compute budget. Will attempt a reduced-scale version (3–5 local nodes) as a P2 item if time allows, explicitly labeled as not the full scope requested.
- Phase 12 benchmarks (p50/p95/p99 latency, throughput, sync time) — achievable locally at small scale; will attempt a basic pass, clearly labeled "measured on one laptop, not representative infrastructure."
- Phase 5's FIPS 205 official test vectors — only usable if `pqcrypto`'s SLH-DSA implementation already ships them or they're separately available offline; will check what's actually available rather than fabricate coverage.

## P3 — out of reach for this session; will be documented as a limitation, not faked

- Phase 16: engaging Trail of Bits, NCC Group, Least Authority, or any other external audit firm — I cannot contact or contract a third party on your behalf. I can prepare the scope-of-audit package they'd need (threat model, architecture, exact commit, test suite, known issues) so you can send it, if asked.
- Real cross-device testing (actual Android/iOS/macOS hardware, multiple browsers) — this session has one Windows machine and one headless-Chromium automation tool. Anything claimed beyond that will say so explicitly, as `WALLET_TEST_REPORT.md` already does.
- Phase 15/18 exchange outreach (e.g., Kraken) and institutional/legal readiness requiring actual legal or compliance counsel — can document what's generically required; cannot represent having fulfilled it.
- A genuine independent security review — same limitation as above; nothing in this project should claim one has happened.

## What happens if you don't answer the P1 items

Per the standing autonomy rule, I'll keep working through P0 and P2/P3 documentation without waiting, and will surface the P1 decisions again in the final report rather than stall on them.

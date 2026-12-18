# SIXC — Risk Register

**Status:** living document, derived entirely from evidence already produced in [`SECURITY_AUDIT_2026-12-16.md`](SECURITY_AUDIT_2026-12-16.md) and the state of the `security-audit-2026-12-16` branch as of 2026-12-18. Every risk below links to where the evidence actually lives — no risk here is asserted without a pointer to code, a test, or a specific audit section. This document does not re-score or re-litigate findings; it exists to keep a single, current list of what remains open and who/what it affects.

**Scope note:** this register covers technical/operational risk only. Legal, exchange-integration and institutional-readiness risk are tracked separately in `LEGAL_BRIEFING_ISRAEL.md` and `EXCHANGE_INTEGRATION_GUIDE.md` and are out of scope here.

## How to read this table

- **Likelihood** and **Impact** are qualitative (Low/Medium/High/Critical), not probabilistic estimates — no incident data exists yet to compute real probabilities, and inventing numbers would violate this project's own standing rule against fabricated metrics.
- **Status** is one of: `Fixed (local, unmerged)`, `Fixed (deployed)`, `Open — not evaluated`, `Open — evaluated, not fixed`, `Accepted (by design)`.
- A risk marked `Fixed (local, unmerged)` means the code fix exists and is tested on `security-audit-2026-12-16`, but has **not** been merged to `master` or deployed to the public seed node — the underlying exposure is still live in production until that happens.

## Fund-impacting risks (highest priority)

| ID | Risk | Likelihood | Impact | Status | Evidence |
|---|---|---|---|---|---|
| R-20 | `p2ms`/`p2ms_hybrid` output with out-of-range `m` (incl. `m=0`) could be created and then stolen with zero signatures by anyone | Was High (trivial to construct, no special access needed) | Critical — direct, confirmed end-to-end fund theft | **Fixed (deployed) 2026-12-18**, via a standalone hand-written hotfix (not the git-committed `6732fb0`, which depends on a refactor the live node didn't have) — verified live on the public seed node with a real `/submit_tx` call rejecting the exact attack, no real funds touched. The commit on `security-audit-2026-12-16` itself is still unmerged. | Finding #20, `SECURITY_AUDIT_2026-12-16.md` §3; `docs/MAINNET_UPGRADE_PLAN.md`'s "Executed: finding #20 hotfix" section for full deployment evidence. Real chain scan (`chain-web-mainnet.json`, `local_mainnet_rust/chain.json`, and the server's own `seed_data/chain.json`, 6074-6075 blocks each) found zero `p2ms` outputs anywhere — nothing was ever actually stolen by this bug |
| R-17 | A script with an extra/unknown JSON field hashes differently in Python vs. Rust — a genuine cross-client consensus fork, not cosmetic | Was High (any script, including a well-intentioned future protocol extension, could trigger it) | High — chain split between heterogeneous clients | Fixed (local, unmerged) | Finding #17, §3. Not separately re-verified against the real chain snapshots the way #20 was (§8, closing note) |
| R-13 | Block-template selection had no byte-size budget, only a tx-count cap — a normal (non-malicious) mempool state could produce an oversized block, mined and rejected in an infinite loop until manual restart | Medium under normal load | High — availability (wasted mining work, stuck node) | Fixed (local, unmerged) | Finding #13, §3 |
| R-12 | Mempool accepted a spend of an immature coinbase, which is always rejected at block-acceptance time — wasted mining work, a tx permanently stuck blocking everything behind it in selection order, propagable to other nodes by gossip | Medium | High — availability | Fixed (local, unmerged) | Finding #12, §3 |

## Network / availability risks

| ID | Risk | Likelihood | Impact | Status | Evidence |
|---|---|---|---|---|---|
| R-18 | Shared inbound/outbound connection cap with no handshake timeout let an attacker open N silent TCP connections and starve the node's own outbound connections, including to its configured seed — eclipse precursor | Was High (near-zero attacker cost) | High | Fixed (local, unmerged) | Finding #18, §3. **Not measured:** actual CPU/memory/thread cost *during* a sustained flood (only recovery was verified); a legitimate-but-slow peer that completes the handshake and then goes quiet is *not* covered by this fix, by design |
| R-9/10/11 | P2P handshake was not actually enforced; a peer could get answered without ever sending `hello` | Was High | High — breaks the network/genesis isolation the handshake is supposed to provide | Fixed (local, unmerged) | Findings #9/#10/#11, §3 |
| R-14 | RPC only checked the `Origin` header against POST; DNS rebinding bypasses that entirely (browser sends no `Origin` when it believes the request is same-origin), and GET endpoints had no defense at all | Was High | High — could redirect a node's own mining rewards, or leak `/info`/`/balance`/`/log` | Fixed (local, unmerged) | Finding #14, §3 |
| R-8 | Orphan blocks were stored with no bound, before any PoW check — near-zero-cost memory DoS | Was High | High | Fixed (local, unmerged) | Finding #8, §3 |

## Robustness / integrity risks

| ID | Risk | Likelihood | Impact | Status | Evidence |
|---|---|---|---|---|---|
| R-7 | `_persist_chain`/`persist_chain` released the lock before writing to disk — two threads (P2P-received block vs. local miner) could race and interleave writes | Low (needs near-simultaneous block acceptance) | Medium — chain-store corruption/regression after a crash | Fixed (local, unmerged) | Finding #7, §3 |
| R-19 | An I/O error persisting the chain (full disk, revoked permission) silently skipped P2P broadcast and orphan resolution in Python; Rust was already robust here | Low (environmental trigger, not attacker-driven) | Medium — availability/robustness gap | Fixed (local, unmerged) | Finding #19, §3 |
| R-6 | `verify_transaction` accepted `bool`/`float` as an output's `value` in Python (Rust already rejected it) | Low | Medium — type/parity gap; no fund-creation exploit was demonstrated | Fixed (local, unmerged) | Finding #6, §3 |

## Wallet / web risks

| ID | Risk | Likelihood | Impact | Status | Evidence |
|---|---|---|---|---|---|
| R-15 | `docs/wallet.html` loaded its crypto libraries live from a third-party CDN on the same page that handles the private key — supply-chain exposure, no Subresource Integrity possible for dynamic `import()` | Low (requires CDN compromise) | Medium-High if it ever happened | Fixed (local, unmerged); the fix *is* on this branch, not yet deployed to the live GitHub Pages site unless separately pushed — verify before relying on this | Finding #15, §3 |
| R-16 | Wallet files (and `migrate_to_encrypted`'s cleartext backup) were written with the process's default permissions (commonly 0644 on POSIX) | Medium on a shared POSIX host | Medium — any other local user could read a cleartext wallet or brute-force an encrypted one offline | Fixed (local, unmerged). **No-op on Windows** — `os.chmod` does nothing there; real protection only on POSIX hosts (e.g. the public seed node). Not retroactive: an existing `wallet.json` keeps old permissions until explicitly re-saved | Finding #16, §3; also discussed directly with the user 2026-12-17/18 re: `wallet-encrypt` |
| R-21 | `docs/wallet.html`'s new client-side encryption uses PBKDF2-SHA256 (600,000 iterations), not scrypt/Argon2id, specifically because Web Crypto has no native memory-hard KDF — a deliberate trade-off, not an oversight | Low-Medium (only matters if a user also picks a weak custom password) | Medium — a stolen `sixc-wallet-web` file with a weak password is more brute-forceable offline than an equivalent scrypt/Argon2id-protected file | Accepted (by design), documented | `docs/WALLET_SECURITY.md` KDF section |
| R-22 | `sixc.org` sends no `Strict-Transport-Security`, `X-Frame-Options`/`frame-ancestors`, `X-Content-Type-Options`, `Referrer-Policy`, or `Permissions-Policy` header on any response (confirmed 2026-12-18 via `curl -sI` against the live site, not assumed) | Low | Medium if ever exploited — includes clickjacking and first-visit HTTPS-downgrade exposure | Open — cannot be fixed from inside this repository; GitHub Pages does not let a repo configure response headers. Would need a different host (e.g. one supporting a `_headers` file) or a reverse proxy in front of it | `docs/WALLET_THREAT_MODEL.md` T3 |
| R-23 | `docs/wallet.html`'s new client-side encryption code has no CI coverage at all — `.github/workflows/ci.yml` runs `pytest`/`cargo test`/dependency audits, none of which touch this JavaScript; the real-browser verification done 2026-12-18 was a manual scripted pass, not a job that runs on every push | Medium (a future change could silently break browser-side wallet encryption with nothing to catch it) | Medium — would surface as a broken wallet page, not a fund-theft bug, but still real user impact | Open — not evaluated for a CI fix (would need a headless-browser job added to the workflow) | `docs/WALLET_TEST_REPORT.md` "Known gaps in the testing process itself" |

## Operational / tooling risks

| ID | Risk | Likelihood | Impact | Status | Evidence |
|---|---|---|---|---|---|
| R-OPS-1 | No automated dependency-vulnerability scanning existed (no `pip-audit`, no `cargo audit`, no Dependabot, no CI at all) | High (a future advisory on any pinned dependency would go unnoticed) | Medium | **Fixed 2026-12-18**: `pip-audit`/`cargo audit` run manually found and fixed one real issue (pytest CVE-2025-71176, dev-only); `.github/workflows/ci.yml` and `.github/dependabot.yml` added to automate this going forward. Not yet merged to `master` — CI only runs once committed there | This session |
| R-OPS-2 | Differential Python/Rust fuzzing corpus is directed (~30 hand-picked cases), not mutation/coverage-guided; already found two real cross-client bugs (#17, #20) on its first two meaningful expansions | High that more exist | Varies — found Critical (#20) and High (#17) so far | Open — not evaluated further this session | §6, closing note of `SECURITY_AUDIT_2026-12-16.md` |
| R-OPS-3 | No real fault-injection testing exists (literally killing a process mid-`write()`) — current evidence for crash-safety is based on reasoning about `os.replace`/`fs::rename` atomicity, not an actual kill test | Unknown — reasoning is sound but unverified empirically | Medium if wrong | Open — not evaluated | §6, "Fault-injection de estado" |
| R-OPS-4 | Mempool revalidation after a reorg, and mining/RPC/receipt concurrency, were not re-audited beyond confirming existing locks still cover the same cases | Unknown | Unknown | Open — not evaluated (time-prioritized against fund/consensus/availability risks instead) | §6 |

## The single biggest standing risk

**19 of the 20 findings are still not merged to `master` or deployed to the public seed node.** Every remaining "Fixed (local, unmerged)" row above describes a fix that exists and is tested, but has zero effect on any real, currently-running SIXC node until someone explicitly authorizes the merge/deploy. This is a deliberate, standing constraint (per the project's own audit rules: no consensus change ships without explicit authorization), not an oversight — but it means the risk register's "Fixed" status is about the code, not about what any real user is currently protected by.

**Finding #20 is the one exception**, deployed 2026-12-18 with explicit authorization as a standalone hotfix (see its row above and `docs/MAINNET_UPGRADE_PLAN.md`) — but note it is *not* the git-committed fix, and the live server's `sixcoin/transaction.py` now matches no single commit in this repository's history. Anyone merging/deploying the rest of this branch later needs to account for that starting state, not assume the server is still on unmodified `f2d8083`.

# SIXC — Known Limitations

**Status:** as of 2026-12-18. This document states plainly what SIXC does **not** currently do, or does not do completely, so nobody — including its own maintainer — relies on a guarantee that was never actually verified. It draws only on evidence already produced in [`SECURITY_AUDIT_2026-12-16.md`](SECURITY_AUDIT_2026-12-16.md) and direct inspection of the current code; nothing here is extrapolated or assumed.

## Deployment status (the limitation that overrides all others)

The `security-audit-2026-12-16` branch — 20 security findings, all fixed and tested locally — is **not merged to `master`**. 19 of the 20 fixes are also **not deployed** to the public seed node (`35.253.143.175`); every limitation below that says "fixed" for one of those means fixed *in that unmerged branch*, not in what is actually running in production today. **Finding #20 is the exception**: deployed to the live seed node on 2026-12-18 as a standalone hand-written hotfix (not the git-committed `6732fb0` itself — see `docs/MAINNET_UPGRADE_PLAN.md`'s "Executed" section for why and exactly what is running there now), with the deployed fix verified live against the production `/submit_tx` endpoint. Separately, the public block explorer (`docs/explorer.html`) and its backend routes **are** deployed and live, pushed directly to `master` on 2026-12-17/18 — that work was scoped independently of the security-audit branch specifically so it would not carry any unauthorized consensus change along with it.

## Consensus & protocol

- **No mutation/coverage-guided fuzzing exists** for either client (no cargo-fuzz, no AFL). The differential Python/Rust corpus that does exist is hand-directed (~30 cases), not generated. It has already found two real cross-client bugs on its only two real uses so far (findings #17 and #20) — that is evidence it works, not evidence the remaining surface is clean.
- **No real fault-injection testing.** Crash-safety of chain persistence rests on reasoning about `os.replace`/`fs::rename` atomicity, not on an actual test that kills the process mid-`write()`.
- **Reorg-time mempool revalidation and mining/RPC/receipt concurrency were not re-audited** beyond confirming the existing locks still cover the same cases as before this session.
- **Difficulty adjustment, timestamp manipulation, and mining concentration were not evaluated at all** in the latest audit session.
- Finding #17's fix (script field-shape validation) was **not separately re-verified** against the real chain snapshots present in the working tree (`chain-web-mainnet.json`, `local_mainnet_rust/chain.json`) the way finding #20 was. Finding #20 was: zero `p2ms`/`p2ms_hybrid` outputs exist on either chain today.

## Cryptography

- Plain `p2pkh` and plain `p2ms` scripts **do not bind to a specific post-quantum key** even when `require_hybrid_pq` is enabled — the node only checks that *some* valid ML-DSA signature exists, not that it belongs to the address being spent from. This is a known, documented, deliberate gap (findings #2 and #4): the fix is to use `p2pkh_hybrid`/`p2ms_hybrid` instead, which do bind the PQ key; plain types were left unprotected rather than given a false sense of protection.
- No independent, third-party cryptographic audit has occurred. "SIXC uses post-quantum signatures" describes the mechanism that exists in code (ML-DSA via hybrid script types) — it is not a claim that this implementation has been reviewed by a cryptography specialist outside this project.

## Wallet & key custody

- **The owner-only file-permission hardening (finding #16) is a no-op on Windows** — `os.chmod` has no effect there, by design of the Windows filesystem permission model, not a bug in this code. It is real protection only on POSIX hosts (e.g. the public seed node's own OS).
- **Not retroactive:** an existing `wallet.json` created before finding #16's fix keeps its old (wider) permissions until something explicitly triggers a re-save (e.g. `wallet-newaddress`).
- **There is no "change passphrase" command.** `wallet-encrypt` only encrypts a wallet that is currently plaintext; it refuses outright if the wallet is already encrypted. Rotating a passphrase on an already-encrypted wallet is not supported by any command in this codebase today.
- **No access-control layer exists beyond the filesystem.** Anyone with read/write access to a `wallet.json` path controls that wallet directly — there is no account system, no second factor, nothing this code adds beyond whatever the OS's own file permissions already provide.
- `docs/wallet.html`'s known-answer self-test protects against a compromised crypto library returning a **wrong** result; it does nothing against one that returns the **correct** result while exfiltrating the key through a side channel the page's CSP doesn't block (a top-level `window.location` navigation, specifically).
- **As of 2026-12-18, `docs/wallet.html` encrypts wallets client-side (AES-256-GCM + PBKDF2-SHA256 via Web Crypto, format `sixc-wallet-web` v1)** — see `docs/WALLET_SECURITY.md`, `docs/WALLET_FORMAT_SPEC.md`, `docs/WALLET_THREAT_MODEL.md`, `docs/WALLET_ARCHITECTURE.md`, `docs/WALLET_RECOVERY_GUIDE.md`, `docs/WALLET_MIGRATION_GUIDE.md`, `docs/WALLET_TEST_REPORT.md`. No seed-phrase/mnemonic recovery exists or is implied anywhere on this page (investigated and confirmed absent from the whole codebase, not merely undocumented).
- **Also as of 2026-12-18: the CLI can now read and write this same `sixc-wallet-web` format** (`sixcoin.wallet.export_web_wallet`/`Wallet(path=...)`'s auto-detection), verified as real cross-implementation interop in an actual browser, not just matching field names — see `docs/WALLET_FORMAT_SPEC.md`. Not yet wired into `cli.py`'s argparse (a short Python script today, not a documented CLI flag), and `Wallet.save()` deliberately refuses on a web-format-loaded wallet rather than silently re-encoding it.
- **No cross-device recovery test, fuzz/mutation test suite, or independent review of this new code has been performed yet** — see `docs/WALLET_TEST_REPORT.md` for the exact list of what was and wasn't verified.
- **`sixc.org` (GitHub Pages) sends no `Strict-Transport-Security`, `X-Frame-Options`/`frame-ancestors`, `X-Content-Type-Options`, `Referrer-Policy`, or `Permissions-Policy` header on any response** (confirmed 2026-12-18 via `curl -sI https://sixc.org/wallet.html`, not assumed). HTTP→HTTPS redirect is enforced, but none of the above can be fixed from inside this repository — GitHub Pages does not let a repository configure response headers; see `docs/WALLET_THREAT_MODEL.md` T3.

## Network / P2P

- Finding #18's connection-slot fix was verified to **recover** after a flood, but actual resource consumption (CPU/memory/threads) **during** a sustained flood was never measured — only its existence as a precursor, not its cost, was quantified.
- A peer that completes the handshake normally and then goes silent is **not** evicted by finding #18's timeout — that mechanism only catches a connection that never sends anything at all. This is by design, not an oversight, but it means "slow-but-legitimate vs. silently malicious" peers past the handshake are still unhandled.
- No DNS-seed infrastructure, IPv6 testing, or behind-NAT testing has been performed.

## Explorer & public API

- `scripts/public_api.py`'s new routes (`/api/blocks`, `/api/block`, `/api/tx`) are deployed and reachable from the public internet, but `sixcoin/rpc.py`'s own CSRF/DNS-rebinding hardening (finding #14, Host-header validation) is **not deployed** on the production seed node's private RPC — it currently runs the pre-finding-14 code. This matters less there than it would for an internet-facing service specifically because that RPC is bound to `127.0.0.1` only, but it is not zero risk on a machine where anything else untrusted ever runs a browser.
- The explorer page intentionally has no client-side hashing library; it depends entirely on the backend including a precomputed `txid` per transaction. If that ever regresses, the page's transaction-detail links silently break rather than computing a wrong value (verified behavior, not assumed).

## Testing & tooling

- Test counts (534 passed / 1 skipped in Python as of 2026-12-18; the skip is finding #16's POSIX-only permission check on this Windows dev machine) describe this session's own runs, not an independently reproduced result.
- Dependency-vulnerability scanning (`pip-audit`, `cargo audit`) and basic CI (`.github/workflows/ci.yml`) were added 2026-12-18 — before that, zero automated tooling existed to catch a future advisory on any pinned dependency.
- No cross-platform testing beyond this Windows development machine and whatever POSIX testing the public seed node itself represents. No Android/Termux or ARM64 testing has been performed.

## What this document deliberately does not claim

This is not a security certification, an independent audit result, or a statement that SIXC is "production ready," "institutionally ready," or any other maturity label. It is a list of gaps known from direct inspection, as of the date above. Closing one of these does not imply the others are also closed.

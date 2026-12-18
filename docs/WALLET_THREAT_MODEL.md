# Browser wallet threat model (`docs/wallet.html`)

Status as of 2026-12-18. Companion to `docs/WALLET_SECURITY.md` (design
reasoning) and `docs/WALLET_FORMAT_SPEC.md` (file format). This document
lists concrete threats and states, for each, whether it is mitigated today,
partially mitigated, or explicitly out of scope — it does not claim a
completed independent security audit (none has happened; see
`docs/KNOWN_LIMITATIONS.md`).

## In scope: what this page actually does

Generates or imports a secp256k1 private key in the browser, encrypts it
with a password using AES-256-GCM/PBKDF2-SHA256 (both via native Web
Crypto), and lets the user download the encrypted result. Never sends
anything to a server (CSP is `default-src 'none'` plus a small allow-list for
the Google Translate widget only — no `connect-src` back to this site at
all for wallet data).

## Threats considered

**T1 — Malicious or compromised dependency (supply chain).**
The page imports three local files: `vendor/noble-secp256k1.js`,
`vendor/noble-hashes-sha256.js`, `vendor/noble-hashes-ripemd160.js`. These
are vendored and pinned (finding #15, `docs/SECURITY_AUDIT_2026-12-16.md`),
not loaded from a CDN, so a compromised third-party host cannot silently
change the code this page runs. The new encryption code added this revision
introduces **zero** new JS dependencies (Web Crypto is part of the browser
itself). *Mitigated.*

**T2 — Cross-site scripting (XSS) on this page or a page that shares its
origin.** CSP blocks inline event-handler-style attack vectors other than
the `script-src 'unsafe-inline'` already required by this page's existing
inline `<script>` blocks (a pre-existing, not newly introduced, CSP
loosening). `base-uri 'none'` and `form-action 'none'` block common
exfiltration patterns (base tag hijack, rogue form submission). No user input
is ever interpolated into HTML (`innerHTML`); all user-provided or
secret-derived values are set via `.value`/`.textContent`. *Partially
mitigated* — `'unsafe-inline'` is strictly weaker than a strict CSP with a
nonce or hash per script block; migrating to that is a known, undone
improvement (see Known limitations).

**T3 — Clickjacking, and missing HTTP security headers generally.**
Measured directly against the live site 2026-12-18 (`curl -sI
https://sixc.org/wallet.html`): GitHub Pages (behind Fastly/Varnish, serving
this repo's `docs/CNAME` custom domain) sends no
`Strict-Transport-Security`, no `X-Frame-Options`/`frame-ancestors`, no
`X-Content-Type-Options`, no `Referrer-Policy`, and no `Permissions-Policy`
header on any response. Plain HTTP *is* redirected to HTTPS (confirmed: `curl
-sI http://sixc.org/wallet.html` → `301` to the `https://` URL — GitHub
Pages' "Enforce HTTPS" is on), but without an HSTS header a browser that has
never visited before can still be downgrade-attacked on that very first
request, and a `<meta>`-tag CSP cannot set `frame-ancestors` at all (that
directive is HTTP-header-only by spec). *Not mitigated* at the page level —
none of this can be fixed by changing `docs/wallet.html` or any other file
in this repo; it needs either a response header GitHub Pages does not let a
repository configure, or moving hosting to a provider that does (e.g.
Cloudflare Pages' `_headers` file, or a reverse proxy in front of GitHub
Pages). This is a real, outstanding infrastructure gap, not something this
session's work could close from inside the repository.

**T4 — Wrong password / tampered or corrupted wallet file.** AES-GCM's
authentication tag makes both cases cryptographically indistinguishable from
"reject with a generic error," which is what the page does
(`decryptWalletPayload` throws a single message for both). *Mitigated* —
and deliberately not more specific, since confirming "the password was wrong"
vs. "the file was tampered with" to an attacker trying passwords against a
stolen file would leak information for no user benefit.

**T5 — Shoulder-surfing / shared-device exposure of an unlocked wallet.**
Auto-lock on tab-hidden or 5 minutes idle (see `WALLET_SECURITY.md`) reduces
the exposure window. *Partially mitigated* — there is no PIN-based
"re-lock immediately" button independent of the timer, and the private key
reveal (`<details id="backup-details">`) does not itself auto-collapse
before the whole-page lock fires.

**T6 — Weak user-chosen password.** A strength heuristic blocks the
page from proceeding below ~70 bits of estimated entropy or a common
password; a 32-character generated password is offered as the recommended
default specifically to make this the easy path rather than the one a user
has to get right unaided. *Mitigated for the common case, not a hard
guarantee* — the entropy estimate is heuristic (see `WALLET_SECURITY.md`),
and nothing stops a user from deliberately choosing a weak password that
happens to pass the charset-based estimate (e.g. a long but guessable
passphrase built from dictionary words in one character class).

**T7 — Fake/phishing copy of this page.** Out of scope for this document —
covered by the existing anti-phishing design in `sixcoin/wallet.py`'s module
docstring (signing-request/approval split) and
`docs/SECURITY_COMPARISON.md`. Nothing added this revision changes that
threat's status.

**T8 — Loss of the only password copy.** By design, nothing in this format
can recover a lost password (see `WALLET_FORMAT_SPEC.md` — no hint, no
recovery key embedded). This is a stated, deliberate trade-off: a backdoor
or recovery mechanism would itself be the far larger risk. Mitigated only by
UX nudges (the "store it separately, e.g. a password manager" notice, the
automatic backup-verification step) — not by any technical recovery path.

## Explicitly out of scope / not implemented (do not claim otherwise)

- No deterministic seed-phrase / mnemonic recovery — investigated and found
  not to exist anywhere in SIXC's current key scheme; see
  `WALLET_SECURITY.md`'s dedicated section. Not faked.
- No multisig, hardware-wallet, watch-only, address-book, offline-signing,
  or cold-wallet support in this page.
- No cross-device recovery test has been performed as part of this work
  (the mega-prompt that requested this work explicitly asked for one, using
  only the backups a user would actually have — that test has not been run
  and should not be assumed passing).
- No fuzz/mutation/adversarial-input test suite exists yet for this page's
  JavaScript; the only verification performed so far is a scripted
  browser-automation pass (create → verify → change password → lock →
  unlock → wrong-password rejection → legacy raw-key import), described in
  this session's work, not a formal `WALLET_TEST_REPORT.md` (not yet
  written).
- No independent/external security review of this page or its crypto has
  happened. Per the standing instruction governing this work: do not treat
  this page as ready to custody real funds without one.

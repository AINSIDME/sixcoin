# Browser wallet security design (`docs/wallet.html`)

Status as of 2026-12-18. Scope: the in-browser wallet page only. The CLI
wallet (`sixcoin/wallet.py`) has its own, older, separately-documented
encryption path (module docstring in that file, and
`docs/SECURITY_AUDIT_2026-12-16.md`); this document does not re-describe it
except where the two are compared.

## What changed and why

Before this revision, `docs/wallet.html` generated or imported a raw
secp256k1 private key and displayed it **in cleartext** — both as a hex
string and as a plaintext CLI-format JSON blob — with a note telling the
user to encrypt it themselves later via the CLI's `wallet-encrypt` command.
That is a real gap: a user who only ever uses the browser has no actual
encryption step unless they separately install Python and run a CLI command,
and nothing on the page enforces or even checks that they did. The page now
encrypts the private key with a password **before** it is ever written to a
downloadable file, using only the browser's own `crypto.subtle` (Web Crypto)
API — no new JavaScript dependency was added. See `docs/WALLET_FORMAT_SPEC.md`
for the exact file format this produces.

## Cryptographic choices and the reasoning behind each

**Cipher: AES-256-GCM.** Authenticated encryption — a wrong password or any
tampering with the ciphertext is detected and rejected
(`crypto.subtle.decrypt` throws), never silently "decrypted" into garbage
key bytes that could be mistaken for a real key. This matches the CLI
format's choice.

**KDF: PBKDF2-HMAC-SHA256, 600,000 iterations, not scrypt or Argon2id.**
This is the one deliberate divergence from the CLI format, and from what an
earlier planning document (`docs/ROADMAP_PENDING.md`) had suggested
(Argon2id or scrypt). Reasoning: PBKDF2 is the only password-based KDF
built natively into Web Crypto. Scrypt and Argon2id are not, in any browser,
today. Adding either in the browser means vendoring a WASM or pure-JS
implementation and auditing it the same way the existing vendored
`noble-secp256k1`/`noble-hashes` libraries were audited (pinned, reviewed,
hash-checked — see finding #15 in `docs/SECURITY_AUDIT_2026-12-16.md`). For
a page whose entire purpose is holding private keys, adding a new
third-party cryptographic dependency is a larger real risk than PBKDF2's
comparatively weaker memory-hardness. 600,000 iterations is OWASP's current
(2023+) minimum recommendation for PBKDF2-HMAC-SHA256, chosen over a lower
count specifically to raise the cost of offline password guessing against a
stolen wallet file. This is a real, acknowledged trade-off, not a
corner-cut: scrypt/Argon2id resist GPU/ASIC brute force better than PBKDF2
at equal wall-clock cost, so a stolen `sixc-wallet-web` file with a weak
password is more guessable than an equivalent CLI-format file. The mitigation
is making sure the password itself is strong (see below), not the KDF alone.

**No self-developed cryptographic primitive anywhere.** Key generation
(`secp256k1.utils.randomPrivateKey()`), hashing (`sha256`, `ripemd160` for
the address), AES-GCM and PBKDF2 are all either the existing vendored,
hash-pinned `noble-*` libraries or the browser engine's own native
implementation. No AES, GCM, or PBKDF2 code was written from scratch.

## Password handling

- **Generated passwords**: 32 characters, drawn from a fixed charset (upper/
  lower/digit/symbol, excluding visually ambiguous characters) using
  `crypto.getRandomValues` with rejection sampling (values that would bias
  the modulo are discarded, not wrapped) — avoids the classic biased
  "`randomByte % charsetLength`" mistake.
- **Custom passwords**: rejected below 15 characters or if they match a
  short built-in list of known-common passwords; an entropy estimate (based
  on the character classes actually used) must be approximately 70+ bits
  before the page allows proceeding. This is a heuristic, not a real
  password-strength model (e.g. it does not check dictionary words beyond
  the small blocklist) — stated here so it is not overstated elsewhere.
- The password is **never** sent anywhere, never logged, and is not stored
  in the wallet JSON in any form (see `WALLET_FORMAT_SPEC.md`). "Download
  password" writes it to a separate `.txt` file, with an on-screen warning
  not to store it alongside the wallet file.

## Backup verification

Every time a wallet is created or re-encrypted, the page immediately
decrypts the envelope it just built, in memory, with the same password, and
compares the recovered key against the original — before telling the user
the wallet is ready. This catches an implementation bug (e.g. wrong IV
handling) at creation time rather than leaving a user to discover, during an
actual recovery attempt, that their only backup never worked. It is an
automatic self-check of the exact bytes about to be downloaded, not a
substitute for the user separately opening the downloaded file later; the
page does not prompt for that second check today (see Known limitations in
`WALLET_THREAT_MODEL.md`).

## Memory hygiene / auto-lock

The decrypted private key, the chosen password, and all related form fields
are wiped (`Uint8Array.fill(0)` for key bytes, `.value = ''` for form
fields) when: the tab becomes hidden (`visibilitychange`), 5 minutes pass
with no click/keypress/input anywhere on the page, or the user clicks
"Limpiar esta pantalla". This is a browser page, not a long-running process
with a true secure-memory story — JavaScript cannot guarantee the garbage
collector has actually freed the old string/array backing memory, and a
memory-dumping attacker with that level of local access has already won by
other means. The auto-lock is a real mitigation against the common case
(someone else glances at or uses the same unlocked browser shortly after),
not a formal memory-safety guarantee.

## Does SIXC support seed-phrase (BIP39-style) recovery?

Investigated directly in `sixcoin/wallet.py`, `sixcoin/crypto.py`, and
`sixcoin/cli.py` (grep for `mnemonic`/`bip32`/`bip39`/`seed_phrase`/`HDKey`/
`derivation_path`: no matches anywhere in the codebase). **No.** Every SIXC
key is an independently random secp256k1 scalar
(`secp256k1.utils.randomPrivateKey()` in the browser,
`os.urandom`-equivalent on the CLI side); there is no master seed and no
deterministic derivation path from which a 12/24-word mnemonic could
regenerate a wallet's keys. Implementing a real BIP32/BIP39-equivalent
scheme would be a consensus-adjacent, signature-scheme-adjacent change (new
key-derivation code whose output must still produce valid secp256k1
keypairs the existing signature and address code accepts) that the standing
instruction for this work explicitly requires a separate, formal
compatibility and security review before touching — it has not been done,
and `docs/wallet.html` does not show, mention, or imply any such mnemonic
feature. The only backup mechanisms that exist today are: the encrypted
`sixc-wallet-web` JSON file plus its password, or the raw private key itself
("Mostrar clave de recuperación").

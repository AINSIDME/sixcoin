# SIXC browser wallet file format (`sixc-wallet-web` v1)

Status: **implemented**, shipping in `docs/wallet.html` as of 2026-12-18.
This spec describes exactly what that page produces and reads — nothing
aspirational.

## Why a new format instead of reusing the CLI's

`sixcoin/wallet.py` already has an encrypted wallet format
(`WALLET_FORMAT_VERSION = 2`): AES-256-GCM over a scrypt-derived key. The
browser wallet (`docs/wallet.html`) does **not** reuse it, because scrypt has
no native Web Crypto implementation — using it in the browser would mean
vendoring and auditing a new WASM or pure-JS scrypt library (a new
supply-chain dependency on a page whose whole job is holding private keys).
The browser format instead uses only what `window.crypto.subtle` already
provides natively in every evergreen browser: AES-256-GCM and PBKDF2-HMAC-SHA256.
See `docs/WALLET_SECURITY.md` for the full reasoning.

The two formats are **interoperable at the plaintext-payload layer**: both
wrap the exact same inner JSON (`{"keys":[...],"pq_keys":{...}}`, the shape
`sixcoin/wallet.py`'s cleartext `Wallet.save()` has always used). A wallet
decrypted in the browser can be saved as a CLI `wallet.json` and vice versa.
**Update, 2026-12-18: the CLI now reads and writes this format too.**
`sixcoin/wallet.py` gained `_decrypt_web_wallet_payload` (so `Wallet(path,
passphrase=...)` transparently opens a `sixc-wallet-web` file, detected via
its `format` field, the same way it already auto-detects its own cleartext
vs. scrypt-encrypted formats) and `export_web_wallet(path, new_passphrase,
...)` (so any existing CLI wallet — cleartext or scrypt-encrypted — can be
written out as a `sixc-wallet-web` file a browser can open). Both use
`cryptography`'s `PBKDF2HMAC`, already available in the same library the CLI
already depends on for scrypt and AES-GCM — no new dependency. This was
verified as *real* cross-implementation interop, not just "the same field
names in both languages": a wallet created by the Python CLI, exported with
`export_web_wallet`, was opened successfully by `docs/wallet.html` running in
an actual browser (Playwright/Chromium), recovering the identical private
key and, once both sides were configured for the same network (see the
caveat immediately below), the identical address. The reverse direction (a
browser-created wallet opened by the CLI) was verified the same way in the
opposite order. See `tests/test_wallet_encryption.py`'s
`test_export_web_wallet_*`/`test_web_wallet_file_*` tests for the
Python-side half of this; the browser-side half was a manual scripted
browser-automation pass, not yet an automated test in CI.

**Caveat found while verifying this, worth knowing before relying on the
`address` field:** the exported envelope's `address` is computed using
whichever network profile is active in the Python process at export time
(`params.ACTIVE_NETWORK_PROFILE`, which sets `params.ADDRESS_VERSION_BYTE`).
`docs/wallet.html` always assumes mainnet's version byte (`0x1e`) when it
independently recomputes an address from a decrypted key. Export a wallet
without first calling `params.apply_network_profile("mainnet")` (the CLI's
own default profile is `local-dev`, version byte `0x3f`) and the `address`
field in the file will not match what the browser shows after unlocking it
— even though the underlying private key is byte-identical and fully
functional either way, since `address` is purely informational (see "What
this field is for" above) and the browser never trusts it for anything
beyond display. Any script or operator exporting a real wallet for mainnet
use must apply the mainnet profile first.

They are **not** interoperable for every operation yet: `Wallet.save()`
refuses outright (raising `WalletError`) if the currently-loaded wallet came
from a `sixc-wallet-web` file — saving would otherwise silently convert it
to this module's own scrypt format, which the module's existing design
philosophy (every other format transition is explicit, never silent)
forbids. A CLI operator who wants to keep working with a browser-created
wallet via commands that call `.save()` internally (e.g. `wallet-newaddress`,
which adds a key) must first decide explicitly to convert it — there is no
command for that today; see Known limitations below.

## Envelope shape

```json
{
  "format": "sixc-wallet-web",
  "version": 1,
  "wallet_id": "a1b2c3d4e5f6a7b8",
  "network_id": "mainnet",
  "address": "DC1r4x11TUzEnx8CgbY8DaqQCmEGNfz7Px",
  "created_at": "2026-12-18T00:00:00.000Z",
  "kdf": {
    "algorithm": "PBKDF2-SHA256",
    "iterations": 600000,
    "salt": "<32 hex chars, 16 random bytes>"
  },
  "cipher": {
    "algorithm": "AES-256-GCM",
    "iv": "<24 hex chars, 12 random bytes>"
  },
  "ciphertext": "<hex, AES-GCM output: ciphertext || 16-byte auth tag>"
}
```

Field notes:

- `wallet_id`: 8 random bytes, hex-encoded. Used only to build the suggested
  download filename (`sixc-wallet-<date>-<wallet_id>.json`) and to match a
  password file to its wallet file; it is not secret and carries no key
  material.
- `network_id`: always `"mainnet"` today — the page has no testnet mode.
- `address`: the public SIXC address this file's key controls, included so a
  user (or a script) can tell wallet files apart without decrypting them.
  Never used to *authorize* anything; only the decrypted private key can
  sign.
- `kdf.salt`: fresh `crypto.getRandomValues(new Uint8Array(16))` per
  encryption (including every "change password" re-encryption).
  `kdf.iterations` is `600000` today (OWASP's current floor for
  PBKDF2-HMAC-SHA256); stored per-file, not hardcoded on the read side, so
  raising it later does not break opening older files.
- `cipher.iv`: fresh `crypto.getRandomValues(new Uint8Array(12))` per
  encryption, as AES-GCM requires (a reused nonce under the same key breaks
  confidentiality and authentication both).
- `ciphertext`: the output of `crypto.subtle.encrypt({name:'AES-GCM', iv,
  additionalData}, key, plaintext)`, which already appends the 16-byte GCM
  authentication tag — there is no separate `tag` field. `additionalData`
  is the fixed ASCII string `sixc-wallet-web-v1` (binds a file to this exact
  format name+version; a file edited to claim a different version, or
  spliced from a different format, fails authentication and is rejected,
  never silently misread).
- The decrypted plaintext is exactly `{"keys":[{"label":"web-generada",
  "secret_hex":"<64 hex chars>"}],"pq_keys":{}}` — today always a single
  classical secp256k1 key, no PQ key (the browser page has never generated
  PQ keys; `pq_keys` is kept as an empty object for shape-compatibility with
  the CLI format, not because anything populates it).

## What is never written to this file

The password is never included in the envelope, in any form — not hashed,
not as a hint. Losing the password with no other copy means the funds are
unrecoverable; nothing in this format can be used to brute-force or recover
it (that is the point of PBKDF2 at 600,000 iterations).

## Known limitations of this spec (2026-12-18)

- No CLI command exposes `export_web_wallet`/the new read path yet — they
  exist as library functions in `sixcoin/wallet.py`, callable from a Python
  shell or a future `cli.py` subcommand, but `sixcoin/cli.py`'s argparse
  surface has not been extended with e.g. `wallet-export-web` or taught to
  accept a `sixc-wallet-web` file for existing commands like `wallet-send`
  without the caller constructing a `Wallet` object directly.
- No key-stretching parameter negotiation beyond iteration count — algorithm
  is fixed to PBKDF2-SHA256; there is no fallback to Argon2id or scrypt if a
  future audit decides PBKDF2 is no longer adequate. Bumping `iterations` for
  new files is a one-line change; it does not require a new format version
  since `iterations` is already read from the file, not hardcoded.
- No multi-key / multi-address support: `keys` is always a single-element
  array. The underlying CLI format already supports more than one key per
  wallet file; the browser page has no UI for it.

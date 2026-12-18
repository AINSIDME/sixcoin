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
They are **not** interoperable at the outer envelope layer: the CLI's
`wallet-encrypt` output cannot be opened by `wallet.html` today, and a
browser-wallet `.json` file cannot be opened by the CLI's `wallet-decrypt`
path today. Teaching the CLI to also read `format: "sixc-wallet-web"` is
straightforward (same primitives, no new dependency for the Python side
either — `cryptography`'s `PBKDF2HMAC` already exists there) but has not been
done; see Known limitations below.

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

- No cross-format reader: see above.
- No key-stretching parameter negotiation beyond iteration count — algorithm
  is fixed to PBKDF2-SHA256; there is no fallback to Argon2id or scrypt if a
  future audit decides PBKDF2 is no longer adequate. Bumping `iterations` for
  new files is a one-line change; it does not require a new format version
  since `iterations` is already read from the file, not hardcoded.
- No multi-key / multi-address support: `keys` is always a single-element
  array. The underlying CLI format already supports more than one key per
  wallet file; the browser page has no UI for it.

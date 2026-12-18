# SIXC wallet architecture

Status 2026-12-18. An overview tying together the documents below — read
those for detail; this file is the map, not the territory.

## The two wallet implementations

```
                    secp256k1 private key (32 bytes, random)
                              |
             +----------------+----------------+
             |                                  |
     sixcoin/wallet.py (CLI, Python)    docs/wallet.html (browser, JS)
             |                                  |
    cleartext or scrypt-encrypted        sixc-wallet-web v1
    wallet.json (WALLET_FORMAT_          (AES-256-GCM + PBKDF2-SHA256,
    VERSION=2, AES-256-GCM + scrypt)     via native Web Crypto)
             |                                  |
             +--------------<------------------+
              export_web_wallet() / Wallet(path=...)
              (sixcoin/wallet.py, since 2026-12-18 --
               see WALLET_FORMAT_SPEC.md)
```

Both implementations derive addresses and sign transactions identically
(same secp256k1 curve, same hashing, same script/address encoding — see
`sixcoin/crypto.py` for the Python side and `docs/wallet.html`'s own
`makeAddress`/`noble-secp256k1` for the browser side, kept in sync via a
known-answer self-test described in `WALLET_THREAT_MODEL.md` T1). They do
**not** share a KDF: see `WALLET_SECURITY.md` for why PBKDF2 was chosen for
the browser over scrypt, and `WALLET_FORMAT_SPEC.md` for the reasoning
behind keeping the two outer encryption formats separate rather than forcing
one to imitate the other.

## Where things live

| Concern | File(s) |
|---|---|
| CLI key storage, encryption, signing-request flow | `sixcoin/wallet.py` |
| CLI commands (`wallet-newaddress`, `wallet-encrypt`, `wallet-send`, ...) | `sixcoin/cli.py` |
| Browser wallet UI + crypto | `docs/wallet.html` |
| Vendored browser crypto (secp256k1, sha256, ripemd160) | `docs/vendor/noble-*.js` |
| File format specs | `docs/WALLET_FORMAT_SPEC.md` |
| Security design/reasoning | `docs/WALLET_SECURITY.md` |
| Threats considered | `docs/WALLET_THREAT_MODEL.md` |
| How to recover / migrate a wallet | `docs/WALLET_RECOVERY_GUIDE.md`, `docs/WALLET_MIGRATION_GUIDE.md` |
| What was and wasn't tested | `docs/WALLET_TEST_REPORT.md` |

## What a "wallet" is, structurally

Not an account with a server-side identity — a `keys: [{label, secret_hex}]`
list (plus an optional `pq_keys` map for post-quantum keys the CLI can
attach, see `Wallet.add_pq_key`), encrypted or not, stored entirely on
whatever device holds the file. There is no login, no username, no central
registry of which address belongs to which person. Possessing the file (and
its password, if encrypted) *is* owning the funds at its address(es) — see
`docs/KNOWN_LIMITATIONS.md`'s "No access-control layer exists beyond the
filesystem."

## The transaction-signing split (why there's no single "sign()" call)

Both implementations follow the same two-phase design described in
`sixcoin/wallet.py`'s own module docstring: building a `SigningRequest`
(plain data — destination, amount, fee, inputs) is a separate step from
signing it, specifically so that what a human approves is structurally
guaranteed to be what gets signed, closing off social-engineering paths that
rely on changing a transaction after approval. `docs/wallet.html` does not
yet have a transaction-sending UI of its own (sending happens via
`mine.html`'s balance/send flow or the CLI's `wallet-send`) — seeing this
split in the UI is on `mine.html`, not `wallet.html`.

## What does NOT exist (so it is not assumed elsewhere by mistake)

- No HD/BIP32 derivation, no BIP39 seed phrase — every key is independently
  random (verified by code search, not merely "undocumented"; see
  `WALLET_SECURITY.md`).
- No multisig-aware wallet UX in either implementation (the underlying
  `p2ms`/`p2ms_hybrid` script types exist at the protocol level — see
  `docs/SECURITY_AUDIT_2026-12-16.md` finding #20 — but neither
  `sixcoin/wallet.py` nor `docs/wallet.html` has a UI/API for *constructing*
  or *co-signing* one).
- No hardware-wallet, watch-only, or cold-wallet support.
- No dashboard (balance/history/QR/send) inside `docs/wallet.html` itself —
  that functionality lives on `docs/mine.html` today, as a separate page.

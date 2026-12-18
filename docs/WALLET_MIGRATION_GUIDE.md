# Migrating a SIXC wallet between formats

Status 2026-12-18. Three wallet file shapes exist in this codebase today;
this guide says how to move a wallet from one to another. None of these
operations change the underlying key or address — migrating never requires
moving funds to a new address, only re-encoding how the same key is stored.

| Format | Where it's used | Encryption |
|---|---|---|
| Cleartext `wallet.json` | CLI, `sixcoin/wallet.py`'s original/default | None — `secret_hex` in plain JSON |
| Scrypt-encrypted `wallet.json` (`WALLET_FORMAT_VERSION=2`) | CLI, via `wallet-encrypt` | AES-256-GCM + scrypt |
| `sixc-wallet-web` v1 | Browser (`docs/wallet.html`), and CLI since 2026-12-18 | AES-256-GCM + PBKDF2-SHA256 |

See `docs/WALLET_FORMAT_SPEC.md` for the exact shape of each.

## Cleartext CLI wallet → scrypt-encrypted CLI wallet

```
wallet-encrypt --wallet wallet.json --passphrase-env SIXCOIN_NEW_PASSPHRASE
```

Writes `wallet.json.cleartext.bak` first (unless `--no-backup`), then
overwrites `wallet.json` in place as encrypted. **Delete the `.bak` file
securely once you've confirmed the new encrypted file actually opens** — it
is, by definition, a second cleartext copy of your keys sitting on disk.
Refuses outright if `wallet.json` is already encrypted (no "change
passphrase" path exists for this format today — see
`docs/KNOWN_LIMITATIONS.md`).

## Any CLI wallet (cleartext or scrypt-encrypted) → `sixc-wallet-web`

New since 2026-12-18 (`sixcoin/wallet.py`'s `export_web_wallet`). Not yet
wired into `cli.py`'s argparse, so this is a short Python script today:

```python
from sixcoin import params
params.apply_network_profile("mainnet")  # IMPORTANT -- see the caveat below

from sixcoin.wallet import export_web_wallet

export_web_wallet(
    "wallet.json",
    new_passphrase="a brand-new password for the exported file",
    source_passphrase=None,     # set this if wallet.json is itself scrypt-encrypted
    # address="D...",           # required only if wallet.json holds more than one address
)
```

Writes `sixc-wallet-web-<address>.json` next to `wallet.json`. This file can
now be opened directly by `docs/wallet.html`'s "Recuperar una wallet" →
upload the `.json` file + the `new_passphrase` you chose.

**Always call `params.apply_network_profile("mainnet")` first if this wallet
is for the real network.** The exported file's `address` field is computed
from whatever network profile is active when you export (the CLI's own
default is `local-dev`, a different address-version byte than mainnet's).
Skipping this doesn't lose or corrupt the key — the private key exported is
identical either way — but the `address` shown in the file (and the one the
browser independently recomputes after unlocking it) won't match unless both
sides agree on the network. See `WALLET_FORMAT_SPEC.md`'s interop section
for how this was actually caught and verified.

**The source `wallet.json` is never modified or deleted by this.** It stays
exactly as it was; `export_web_wallet` only reads it.

## `sixc-wallet-web` (browser-created) → CLI wallet

Also new since 2026-12-18, also not yet a dedicated CLI subcommand:

```python
from sixcoin.wallet import Wallet

w = Wallet("sixc-wallet-web-D....json", passphrase="the browser password")
print(w.addresses())          # confirms it opened
print(w.keypair_for(w.addresses()[0]).secret_hex)   # the raw key, if you need it directly
```

**`w.save()` will refuse** if called on a `Wallet` opened this way — by
design, so a web-format file is never silently rewritten into the CLI's
scrypt format without you deciding to. If you want a "real" CLI-format
wallet file instead (e.g. to use `wallet-newaddress` to add more keys to the
same file), create a fresh `wallet.json` and copy the key in by hand:

```python
from sixcoin.wallet import Wallet, StoredKey

web_wallet = Wallet("sixc-wallet-web-D....json", passphrase="the browser password")
new_cli_wallet = Wallet("new-wallet.json", passphrase="a passphrase for the new CLI file")
new_cli_wallet.keys = [StoredKey(label="migrated-from-web", secret_hex=web_wallet.keys[0].secret_hex)]
new_cli_wallet.save()
```

## Verify before you trust any migration

After any of the above, open the *new* file (not the object still in memory
from the migration script) with its new password/passphrase and confirm the
address matches what you expected, before deleting or discarding the
original. `docs/wallet.html`'s own creation flow does an automatic version of
this check (see `WALLET_SECURITY.md`); a manual migration script does not do
it for you.

## What this guide does not cover

- Migrating a multisig (`p2ms`/`p2ms_hybrid`) wallet specifically — nothing
  above is multisig-aware; it moves a single classical secp256k1 key.
- Migrating a PQ (`pq_keys`) key pair into or out of `sixc-wallet-web` — the
  browser format has no slot for one (`docs/wallet.html` has never generated
  a PQ key); exporting a wallet that has one silently drops it (not a bug —
  `export_web_wallet`'s docstring says so explicitly), so an address that
  needs its PQ key for `p2pkh_hybrid` spending should not be migrated to the
  web format as its only copy.
- An automated migration command in `cli.py` — see
  `docs/WALLET_FORMAT_SPEC.md`'s Known limitations.

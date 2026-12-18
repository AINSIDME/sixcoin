# Recovering a SIXC wallet

Status 2026-12-18. Covers only what actually exists today. If a step below
doesn't match what you see in `docs/wallet.html` or the CLI, the page/CLI is
the source of truth — this guide describes them, not the other way around.

## There is no seed phrase. Read this before you need it.

SIXC does not have a 12/24-word recovery phrase (BIP39-style mnemonic) or
any master-seed derivation scheme. Every key is independently random. This
was checked directly against the codebase, not assumed (see
`docs/WALLET_SECURITY.md`'s dedicated section). **The only things that can
recover a wallet are:**

1. The encrypted wallet file (`sixc-wallet-web-*.json` from the browser, or
   a CLI `wallet.json`) **and** its password, together; or
2. The raw private key itself (64 hex characters), with no password needed.

If you have neither, the funds at that address are gone. There is no
"forgot password" flow, no support team that can reset it, and no backdoor —
by design (see `docs/WALLET_THREAT_MODEL.md`, T8).

## Recovering from the browser-encrypted file (`sixc-wallet-web`)

1. Open `docs/wallet.html` (or `https://sixc.org/wallet.html`).
2. Open "Recuperar una wallet."
3. Choose the `.json` file you downloaded when you created or last
   re-encrypted the wallet.
4. Enter the password. If you generated it, this is the string you were
   shown (and, if you clicked "Descargar," the `.txt` file you saved
   separately) at creation time — not anything you typed yourself.
5. Click "Desbloquear." A wrong password or a corrupted/tampered file is
   rejected with a single generic error (deliberately not more specific —
   see `WALLET_THREAT_MODEL.md` T4); it does not "almost work" or partially
   recover anything.
6. On success, the page shows the address and offers the same actions
   (download, change password, reveal recovery key) as right after creation.

## Recovering from a raw private key (no password, "avanzado")

Under "Recuperar una wallet," open the nested "Avanzado: importar una clave
privada sin cifrar" section and paste the 64 hex characters. This is the
same key format `docs/wallet.html` showed you under "Mostrar clave de
recuperación" when the wallet was created, and the same `secret_hex` a CLI
`wallet.json` stores. There is no password here because there is nothing to
decrypt — the key itself is the only secret. Importing it this way displays
it in cleartext again; use "Cambiar contraseña" afterward if you want it
encrypted on this device too.

## Recovering a CLI wallet

There is no separate "decrypt" command — any CLI command that takes
`--wallet` (e.g. `wallet-send`) opens an encrypted `wallet.json` the same
way, via `--passphrase-env` (an environment variable holding the passphrase)
or, if that flag is left unset, an interactive non-echoing prompt:

```
wallet-send --wallet wallet.json --passphrase-env SIXCOIN_PASSPHRASE --rpc http://127.0.0.1:19902 \
            --frm <your address> --to <destination> --amount 100000000
```

If instead you have a `sixc-wallet-web` file (created by the browser, or
exported from another CLI wallet — see `WALLET_MIGRATION_GUIDE.md`) and want
to use it from the CLI: as of 2026-12-18, `sixcoin/wallet.py`'s `Wallet`
class opens it transparently —

```python
from sixcoin.wallet import Wallet
w = Wallet("sixc-wallet-web-D....json", passphrase="...")
print(w.addresses())
```

— there is no dedicated CLI subcommand for this yet (see
`WALLET_FORMAT_SPEC.md`'s Known limitations); using it today means a short
Python script like the one above, not a documented CLI flag.

## Testing a backup before you need it (do this, not "I'm sure it's fine")

`docs/wallet.html` already does an automatic self-check every time it
creates or re-encrypts a wallet (decrypts its own output in memory and
compares the key — see `WALLET_SECURITY.md`'s "Backup verification"
section), which is shown to you as "Respaldo verificado" or an explicit
failure. That check proves the exact bytes about to be downloaded decrypt
correctly *in that same browser session* — it does not prove the file you
actually saved survived being downloaded, moved, or copied somewhere else
intact. The only way to be sure of that is to actually do steps 1–6 above,
later, with the real downloaded file, ideally from a different browser
profile or device than the one that created it. **This specific cross-device
test has not been performed as part of this session's work** — see
`WALLET_THREAT_MODEL.md`'s "Explicitly out of scope" section and
`WALLET_TEST_REPORT.md` for exactly what was and was not verified.

## If you have an old, cleartext wallet file from before encryption existed

See `WALLET_MIGRATION_GUIDE.md`.

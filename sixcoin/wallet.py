"""Wallet: key storage plus a two-phase "isolated signer" transaction flow.

Anti-phishing / anti-deepfake design (see docs/SECURITY_COMPARISON.md section
on wallet security): building and signing a transaction is split into two
steps that can never be merged into one so that "approve" always means
approving the exact object that gets signed.

  1. prepare_send(...) selects inputs and builds a SigningRequest containing
     only plain data: destination address, amount, fee, network id, the
     inputs it will spend, and any change. This is what a caller displays to
     a human for approval -- in the CLI, verbatim, before anything is signed.
  2. approve_and_sign(request) builds the Transaction from exactly those
     fields (never from any other channel) and signs it. The signature
     covers the transaction's sighash, which is computed from the network,
     the exact inputs-by-outpoint, and the exact outputs (destination +
     amount) -- see Transaction.sighash_preimage. There is structurally no
     way to change the destination, amount, fee or network after a human
     approved the SigningRequest and have the old approval still produce a
     valid signature: the bytes being signed are derived from those fields.
     tests/test_wallet_security.py demonstrates this by tampering with a
     signed transaction's output and showing verification then fails.

A voice call, a video, or a support chat message is not a channel this
wallet accepts input from at all -- there is no code path from "a string
someone said" to "funds move". Recovery (restoring access to a wallet file)
means having the secret keys or passphrase; nothing here can be socially
engineered into moving funds without a valid signature.

Key storage: a wallet.json file can be either cleartext (this project's
original, still-default format, adequate only for a local test network
holding worthless test coins) or passphrase-encrypted (new in this
revision -- see ENCRYPTED WALLET FORMAT below). Encryption is opt-in,
never silently forced, so every existing cleartext wallet and every
script that never passes a passphrase keeps working unchanged.

ENCRYPTED WALLET FORMAT: authenticated encryption (AES-256-GCM) over the
same plain-JSON key list this module always used, via `cryptography`
(pyca/cryptography -- the actively maintained Python binding to OpenSSL
that this project did not previously depend on; chosen over hand-rolling
AES/GCM with stdlib primitives, which has none, and over a second
dependency when one maintained library already covers both the AEAD
cipher and the KDF). The encryption key is derived from the passphrase
with scrypt (RFC 7914; `docs/ROADMAP_PENDING.md` had named Argon2id or
scrypt as acceptable -- scrypt was picked here specifically because it
ships inside `cryptography` itself, so encrypting a wallet adds zero new
dependencies beyond the one). AES-GCM is authenticated: a wrong passphrase
or any tampering with the file is detected and rejected (WalletError),
never silently "decrypted" into garbage keys. See migrate_to_encrypted()
for converting an existing cleartext wallet, and
tests/test_wallet_encryption.py for the behavior this claims: wrong
passphrase rejected, tampered ciphertext rejected, round-trip migration
of a real wallet file, and a backup/recovery cycle.

A passphrase is a secret with the same blast radius as a private key: the
CLI (sixcoin/cli.py) never accepts one as a bare command-line argument
(visible in shell history and to anyone who can list this process's
arguments) -- only via an environment variable name (--passphrase-env) or
an interactive, non-echoing prompt (getpass). Neither this module nor
cli.py ever prints, logs, or returns a passphrase or a decrypted
secret_hex/sec_hex value in any user-facing output.
"""
from __future__ import annotations

import getpass
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from . import crypto, params
from .transaction import Transaction, TxIn, TxOut

HYBRID_DESCRIPTOR_PREFIX = "sixc-hybrid:1:"


def parse_hybrid_descriptor(descriptor: str) -> tuple[str, bytes]:
    """Inverse of Wallet.hybrid_receive_descriptor. Raises WalletError on
    anything that doesn't look like a well-formed descriptor -- this is
    parsing attacker-reachable input (whatever a sender pastes into
    wallet-send/wallet.html), not a trusted internal value."""
    if not descriptor.startswith(HYBRID_DESCRIPTOR_PREFIX):
        raise WalletError(f"not a hybrid receive descriptor (expected prefix {HYBRID_DESCRIPTOR_PREFIX!r})")
    rest = descriptor[len(HYBRID_DESCRIPTOR_PREFIX):]
    parts = rest.split(":")
    if len(parts) != 2:
        raise WalletError("malformed hybrid receive descriptor")
    address, pq_pub_hex = parts
    if not address:
        raise WalletError("malformed hybrid receive descriptor: empty address")
    try:
        pq_pubkey = bytes.fromhex(pq_pub_hex)
    except ValueError as exc:
        raise WalletError("malformed hybrid receive descriptor: PQ public key is not valid hex") from exc
    if len(pq_pubkey) != 1312:  # ML-DSA-44 (FIPS 204) public key size
        raise WalletError(
            f"malformed hybrid receive descriptor: PQ public key is {len(pq_pubkey)} bytes, expected 1312"
        )
    try:
        crypto.address_to_hash160(address)
    except Exception as exc:
        raise WalletError(f"malformed hybrid receive descriptor: invalid address {address!r}") from exc
    return address, pq_pubkey


def _write_owner_only(path: Path, text: str) -> None:
    """Writes `text` to `path`, readable/writable by its owner only.

    Security audit finding #16 (2026-12-17): Wallet.save() and
    migrate_to_encrypted()'s cleartext backup both used to write with
    whatever the process's default umask left the file at -- commonly
    world-readable (0644) on a POSIX system. On a shared or multi-user
    host, any other local user could then simply read a cleartext
    wallet.json's plaintext secret_hex/sec_hex values directly, or an
    encrypted one's ciphertext for offline passphrase brute-forcing --
    with no filesystem-level barrier at all, regardless of how strong the
    scrypt/AES-GCM encryption itself is. This is exactly the gap Bitcoin
    Core and essentially every serious wallet explicitly guards against by
    setting the wallet file's permissions to owner-only on creation.
    Opens with O_CREAT|O_EXCL-less low-level `os.open` passing the mode
    directly, so the file is created already owner-only -- no window
    where a default-permission file briefly exists before being
    tightened. `os.chmod` is a no-op for an existing file's owner/group/
    other bits on Windows (no POSIX permission model), so this is a
    real hardening only on POSIX hosts -- which is where a node (and so
    this wallet file) is actually deployed multi-user, e.g. the public
    seed node. See tests/test_security_audit.py::test_finding16_....
    """
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    if sys.platform.startswith("win"):
        _restrict_to_current_user_windows(path)


def _restrict_to_current_user_windows(path: Path) -> None:
    """Best-effort Windows-native equivalent of the 0o600 restriction
    above, using `icacls` (present on every supported Windows release --
    no new dependency): strips inherited permissions from the file and
    grants Full Control to the current user only, so another local
    account genuinely cannot read it (the POSIX `0o600` mode bits
    `_write_owner_only` already passes to `os.open` are a documented
    no-op on Windows -- see that function's docstring and finding #16).

    Deliberately best-effort: a failure here (e.g. a non-NTFS volume, or
    `icacls` missing/blocked in some locked-down environment) does not
    raise -- the wallet file has already been written successfully, and
    refusing to proceed because the *extra* hardening step failed would
    turn a defense-in-depth measure into an availability bug. Verified
    by tests/test_security_audit.py::
    test_finding16_wallet_files_get_windows_acl_protection_on_windows,
    which checks `icacls`'s own output names exactly one account with
    access, not just that the call didn't raise.
    """
    user = f"{os.environ.get('USERDOMAIN', '')}\\{getpass.getuser()}" if os.environ.get("USERDOMAIN") else getpass.getuser()
    try:
        subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(F)"],
            capture_output=True, check=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        pass

WALLET_FORMAT_VERSION = 2
# scrypt cost parameters at RFC 7914's "interactive login" strength
# (N=2**14, r=8, p=1): deliberately not the memory-hardest setting
# available, so opening a wallet stays fast on ordinary hardware; still
# far beyond what a GPU/ASIC passphrase-guessing attack can brute-force
# casually compared to no KDF at all.
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2 ** 14, 8, 1
_AEAD_ASSOCIATED_DATA = b"sixcoin-wallet-v2"


class WalletError(Exception):
    pass


def _derive_key(passphrase: str, salt: bytes, n: int = _SCRYPT_N, r: int = _SCRYPT_R, p: int = _SCRYPT_P) -> bytes:
    return Scrypt(salt=salt, length=32, n=n, r=r, p=p).derive(passphrase.encode("utf-8"))


def _encrypt_payload(data: dict, passphrase: str) -> dict:
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = _derive_key(passphrase, salt)
    ciphertext = AESGCM(key).encrypt(nonce, json.dumps(data).encode("utf-8"), _AEAD_ASSOCIATED_DATA)
    return {
        "version": WALLET_FORMAT_VERSION,
        "encrypted": True,
        "kdf": {"algorithm": "scrypt", "n": _SCRYPT_N, "r": _SCRYPT_R, "p": _SCRYPT_P, "salt": salt.hex()},
        "nonce": nonce.hex(),
        "ciphertext": ciphertext.hex(),
    }


def _decrypt_payload(raw: dict, passphrase: str) -> dict:
    kdf = raw["kdf"]
    key = _derive_key(passphrase, bytes.fromhex(kdf["salt"]), kdf["n"], kdf["r"], kdf["p"])
    try:
        plaintext = AESGCM(key).decrypt(bytes.fromhex(raw["nonce"]), bytes.fromhex(raw["ciphertext"]), _AEAD_ASSOCIATED_DATA)
    except Exception as e:  # AEAD tag mismatch: wrong passphrase or tampered file -- never return partial/garbage data
        raise WalletError("wrong passphrase, or the wallet file is corrupted/tampered") from e
    return json.loads(plaintext)


# ---------------------------------------------------------------------------
# Interop with docs/wallet.html's own encrypted format ("sixc-wallet-web" v1,
# see docs/WALLET_FORMAT_SPEC.md). That page uses AES-256-GCM + PBKDF2-SHA256
# via the browser's native Web Crypto API instead of this module's scrypt,
# specifically because scrypt has no native Web Crypto implementation (see
# docs/WALLET_SECURITY.md's KDF section for the full reasoning -- this is a
# deliberate difference, not a bug in either format). The two formats share
# the same inner plaintext payload shape, so interop only requires an
# outer-envelope translation, implemented here: _decrypt_web_wallet_payload
# lets the CLI *open* a browser-created wallet file; export_web_wallet lets
# it *produce* one a browser can open. Neither touches this module's own
# WALLET_FORMAT_VERSION=2 scrypt format, which is unchanged.
_WEB_FORMAT_NAME = "sixc-wallet-web"
_WEB_FORMAT_VERSION = 1
_WEB_AAD = b"sixc-wallet-web-v1"
_WEB_PBKDF2_ITERATIONS = 600_000  # must match docs/wallet.html's PBKDF2_ITERATIONS when *writing*; reads honor whatever the file itself specifies


def _derive_web_key(passphrase: str, salt: bytes, iterations: int) -> bytes:
    return PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=iterations).derive(passphrase.encode("utf-8"))


def _decrypt_web_wallet_payload(raw: dict, passphrase: str) -> dict:
    if raw.get("format") != _WEB_FORMAT_NAME or raw.get("version") != _WEB_FORMAT_VERSION:
        raise WalletError(f"not a recognized {_WEB_FORMAT_NAME} v{_WEB_FORMAT_VERSION} file")
    kdf = raw["kdf"]
    if kdf.get("algorithm") != "PBKDF2-SHA256":
        raise WalletError(f"unsupported KDF algorithm in web wallet file: {kdf.get('algorithm')!r}")
    key = _derive_web_key(passphrase, bytes.fromhex(kdf["salt"]), kdf["iterations"])
    try:
        plaintext = AESGCM(key).decrypt(bytes.fromhex(raw["cipher"]["iv"]), bytes.fromhex(raw["ciphertext"]), _WEB_AAD)
    except Exception as e:
        raise WalletError("wrong passphrase, or the web wallet file is corrupted/tampered") from e
    return json.loads(plaintext)


def export_web_wallet(
    path: str,
    new_passphrase: str,
    source_passphrase: Optional[str] = None,
    address: Optional[str] = None,
    network_id: Optional[str] = None,
) -> Path:
    """Writes a `.json` file next to `path` in docs/wallet.html's own
    encrypted format, so a browser can import a wallet this CLI created.
    Only ever reads `path` -- never mutates the CLI wallet itself. Exports
    exactly one key (the web format's `keys` array is read by the browser
    as a single-element list; see WALLET_FORMAT_SPEC.md): `address` picks
    which one for a multi-key wallet, and is required unless the wallet
    holds exactly one address. PQ keys are not carried over -- the browser
    page has never generated or displayed one (see WALLET_SECURITY.md).

    `source_passphrase` opens `path` if it is itself already encrypted
    (this module's own scrypt format, or even an already-exported web
    file); `new_passphrase` is always the password the *new* exported file
    gets encrypted with, deliberately a separate argument so a passphrase
    is never silently reused across two different files."""
    w = Wallet(path, passphrase=source_passphrase)
    addresses = w.addresses()
    if address is None:
        if len(addresses) != 1:
            raise WalletError(f"{path} holds {len(addresses)} addresses; pass address= to pick which one to export")
        address = addresses[0]
    key = w.keypair_for(address)
    payload = {"keys": [{"label": "cli-exported", "secret_hex": key.secret_hex}], "pq_keys": {}}

    salt = os.urandom(16)
    nonce = os.urandom(12)
    derived = _derive_web_key(new_passphrase, salt, _WEB_PBKDF2_ITERATIONS)
    ciphertext = AESGCM(derived).encrypt(nonce, json.dumps(payload).encode("utf-8"), _WEB_AAD)
    envelope = {
        "format": _WEB_FORMAT_NAME,
        "version": _WEB_FORMAT_VERSION,
        "wallet_id": os.urandom(8).hex(),
        "network_id": network_id or params.ACTIVE_NETWORK_PROFILE,
        "address": address,
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
        "kdf": {"algorithm": "PBKDF2-SHA256", "iterations": _WEB_PBKDF2_ITERATIONS, "salt": salt.hex()},
        "cipher": {"algorithm": "AES-256-GCM", "iv": nonce.hex()},
        "ciphertext": ciphertext.hex(),
    }
    out_path = Path(path).with_name(f"sixc-wallet-web-{address}.json")
    _write_owner_only(out_path, json.dumps(envelope, indent=2))
    return out_path


@dataclass
class StoredKey:
    label: str
    secret_hex: str

    @property
    def keypair(self) -> crypto.KeyPair:
        return crypto.KeyPair.from_secret(bytes.fromhex(self.secret_hex))


@dataclass
class StoredPQKey:
    label: str
    pub_hex: str
    sec_hex: str


class Wallet:
    def __init__(self, path: str, passphrase: Optional[str] = None) -> None:
        self.path = Path(path)
        self.keys: list[StoredKey] = []
        self.pq_keys: dict[str, StoredPQKey] = {}  # keyed by the classical address it's paired with
        # Kept only in memory for this Wallet object's lifetime; never
        # written to disk, logged, or included in any to_dict()-style output.
        self._passphrase = passphrase
        self.is_encrypted = False
        self._loaded_format = "cleartext"  # or "scrypt" (this module's own v2) or "web" (docs/wallet.html's)
        if self.path.exists():
            self._load()

    def _load(self) -> None:
        raw = json.loads(self.path.read_text())
        if raw.get("format") == _WEB_FORMAT_NAME:
            if self._passphrase is None:
                raise WalletError(f"{self.path} is a passphrase-encrypted web wallet file; a passphrase is required to open it")
            data = _decrypt_web_wallet_payload(raw, self._passphrase)
            self.is_encrypted = True
            self._loaded_format = "web"
        elif raw.get("encrypted"):
            if self._passphrase is None:
                raise WalletError(f"{self.path} is passphrase-encrypted; a passphrase is required to open it")
            data = _decrypt_payload(raw, self._passphrase)
            self.is_encrypted = True
        else:
            data = raw
            self.is_encrypted = False
        self.keys = [StoredKey(**k) for k in data.get("keys", [])]
        self.pq_keys = {addr: StoredPQKey(**k) for addr, k in data.get("pq_keys", {}).items()}

    def save(self) -> None:
        if self._loaded_format == "web":
            raise WalletError(
                f"{self.path} was loaded from docs/wallet.html's own format (sixc-wallet-web) -- "
                "saving here would silently convert it to this module's scrypt-based format instead. "
                "Use export_web_wallet() to write back a sixc-wallet-web file explicitly, or move the "
                "key to a new plain wallet.json path if you want this module's own format on purpose."
            )
        data = {
            "keys": [{"label": k.label, "secret_hex": k.secret_hex} for k in self.keys],
            "pq_keys": {addr: {"label": k.label, "pub_hex": k.pub_hex, "sec_hex": k.sec_hex}
                        for addr, k in self.pq_keys.items()},
        }
        # Encrypts iff a passphrase is set on this object -- a wallet never
        # silently switches format: it stays cleartext unless a passphrase
        # was explicitly provided when constructing or migrating it.
        payload = _encrypt_payload(data, self._passphrase) if self._passphrase is not None else data
        self.is_encrypted = self._passphrase is not None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        _write_owner_only(tmp, json.dumps(payload, indent=2))
        os.replace(tmp, self.path)

    def new_address(self, label: str = "", with_pq: bool = False) -> str:
        kp = crypto.KeyPair.generate()
        self.keys.append(StoredKey(label=label, secret_hex=kp.secret_hex))
        if with_pq:
            pub, sec = crypto.pq_generate_keypair()
            self.pq_keys[kp.address] = StoredPQKey(label=label, pub_hex=pub.hex(), sec_hex=sec.hex())
        self.save()
        return kp.address

    def add_pq_key(self, address: str, label: str = "", force: bool = False) -> None:
        """Generates and attaches a fresh ML-DSA keypair to an address this
        wallet already holds the classical key for -- the only way an
        address imported from elsewhere (e.g. docs/wallet.html's generator,
        which creates a classical-only key with an empty pq_keys) can ever
        satisfy a node's require_hybrid_pq check. Security audit finding #5
        (2026-12-17): without this, such an address could NEVER send funds
        again once hybrid PQ is enforced (the actual default for every node
        launched via docs/sixcoin-web.py), because nothing in this codebase
        offered a way to add a PQ key to an address after the fact.

        This does NOT by itself close security audit finding #2 (plain
        "p2pkh" plus require_hybrid_pq accepts *any* valid ML-DSA signature,
        not specifically this one) -- it only restores the ability to send
        at all. Real post-quantum binding requires receiving funds at a
        "p2pkh_hybrid" output in the first place (see
        TxOut.to_hybrid_address, hybrid_receive_descriptor below, and
        approve_and_sign's to_pq_pubkey handling), which commits to
        whichever PQ key is attached *at receipt time*.

        Overwriting an address's PQ key (force=True) is refused by default:
        if that address ever received a "p2pkh_hybrid" output committed to
        the *old* key, overwriting it would make that specific UTXO
        permanently unspendable (the new key can never produce a signature
        matching the old commitment). This wallet has no way to check the
        chain for such a UTXO on its own, so the safe default is to refuse
        and let the caller confirm explicitly."""
        if address not in self.addresses():
            raise WalletError(f"{address} is not one of this wallet's own addresses")
        if address in self.pq_keys and not force:
            raise WalletError(
                f"{address} already has a PQ key attached. Overwriting it risks permanently "
                "losing the ability to spend any 'p2pkh_hybrid' funds already received under "
                "the old key -- pass force=True (CLI: --force) only once you've confirmed no "
                "such funds exist, or after moving them out first."
            )
        pub, sec = crypto.pq_generate_keypair()
        self.pq_keys[address] = StoredPQKey(label=label, pub_hex=pub.hex(), sec_hex=sec.hex())
        self.save()

    def hybrid_receive_descriptor(self, address: str) -> str:
        """A compact string this address's owner shares with a sender so the
        sender can build a genuinely post-quantum-bound 'p2pkh_hybrid'
        output (see TxOut.to_hybrid_address) instead of a plain one. Format:
        "sixc-hybrid:1:<address>:<pq_pubkey_hex>" -- plain, versioned,
        colon-delimited; parsed back by parse_hybrid_descriptor. This is a
        client-side convenience encoding only: it is never written to the
        chain and changing it would not be a consensus change."""
        pq = self.pq_keypair_for(address)
        if pq is None:
            raise WalletError(f"{address} has no PQ key attached yet -- run wallet-addpq for it first")
        pub, _sec = pq
        return f"{HYBRID_DESCRIPTOR_PREFIX}{address}:{pub.hex()}"

    def addresses(self) -> list[str]:
        return [k.keypair.address for k in self.keys]

    def keypair_for(self, address: str) -> crypto.KeyPair:
        for k in self.keys:
            if k.keypair.address == address:
                return k.keypair
        raise WalletError(f"no key for address {address} in this wallet")

    def pq_keypair_for(self, address: str) -> Optional[tuple[bytes, bytes]]:
        stored = self.pq_keys.get(address)
        if stored is None:
            return None
        return bytes.fromhex(stored.pub_hex), bytes.fromhex(stored.sec_hex)


def migrate_to_encrypted(path: str, passphrase: str, keep_cleartext_backup: bool = True) -> Optional[Path]:
    """Converts an existing cleartext wallet.json to the passphrase-encrypted
    format in place. Returns the path of the cleartext backup written before
    the conversion (so a lost/mistyped passphrase during this operation can
    never destroy the original keys), or None if keep_cleartext_backup is
    False. The backup is itself cleartext -- it exists only to make this one
    operation safe, and should be deleted (securely, not just unlinked) once
    the operator has confirmed the new encrypted file opens correctly."""
    p = Path(path)
    if not p.exists():
        raise WalletError(f"no wallet file at {path} to migrate")
    raw = json.loads(p.read_text())
    if raw.get("encrypted"):
        raise WalletError(f"{path} is already encrypted")

    backup_path: Optional[Path] = None
    if keep_cleartext_backup:
        backup_path = p.with_name(p.name + ".cleartext.bak")
        _write_owner_only(backup_path, p.read_text())

    w = Wallet(path, passphrase=passphrase)  # loads the still-cleartext file normally
    w.save()  # now encrypts, because self._passphrase is set
    return backup_path


def resolve_passphrase(passphrase_env: Optional[str], prompt: str = "Wallet passphrase: ") -> Optional[str]:
    """Reads a passphrase from an environment variable (for scripted/test
    use) or, if none was named, interactively via getpass (no echo, never
    appears in shell history or this process's argument list the way a
    --passphrase=... flag would). Returns None only if passphrase_env names
    a variable that is unset -- callers decide whether that is an error."""
    if passphrase_env:
        return os.environ.get(passphrase_env)
    return getpass.getpass(prompt)


@dataclass
class SpendableUTXO:
    txid: str
    index: int
    value: int
    address: str
    script_type: str = "p2pkh"  # "p2pkh" or "p2pkh_hybrid" -- see /utxos' "type" field


@dataclass
class SigningRequest:
    """Everything a human must see and approve before anything is signed.
    Display this verbatim -- do not reformat values away from what will
    actually be signed."""
    to_address: str
    amount: int
    fee: int
    network: str
    inputs: list[SpendableUTXO]
    change_address: Optional[str]
    change_amount: int
    to_pq_pubkey: Optional[bytes] = None  # set => output is genuinely PQ-bound ("p2pkh_hybrid")

    def requires_hybrid_pq_signing(self) -> bool:
        """True if ANY input being spent is itself a 'p2pkh_hybrid' UTXO --
        verify_non_coinbase_input requires a matching PQ signature for those
        unconditionally, regardless of the node's require_hybrid_pq setting,
        so signing must attach one even if the caller didn't ask for it."""
        return any(u.script_type == "p2pkh_hybrid" for u in self.inputs)

    def human_summary(self) -> str:
        dest_note = " (p2pkh_hybrid -- genuine post-quantum binding)" if self.to_pq_pubkey else ""
        lines = [
            f"Network:     {self.network}",
            f"Destination: {self.to_address}{dest_note}",
            f"Amount:      {self.amount} ({self.amount / params.COIN:.8f} coins)",
            f"Fee:         {self.fee} ({self.fee / params.COIN:.8f} coins)",
            f"Inputs:      {len(self.inputs)} UTXO(s) totalling {sum(u.value for u in self.inputs)}",
        ]
        if self.requires_hybrid_pq_signing():
            lines.append("Note:        at least one input is a p2pkh_hybrid UTXO -- a matching "
                          "ML-DSA signature will be attached automatically, it is not optional.")
        if self.change_address:
            lines.append(f"Change:      {self.change_amount} back to {self.change_address}")
        return "\n".join(lines)


def prepare_send(
    available_utxos: list[SpendableUTXO],
    to_address: str,
    amount: int,
    fee: int,
    change_address: str,
    to_pq_pubkey: Optional[bytes] = None,
) -> SigningRequest:
    if amount <= 0:
        raise WalletError("amount must be positive")
    if to_pq_pubkey is not None and len(to_pq_pubkey) != 1312:
        raise WalletError(f"to_pq_pubkey must be a 1312-byte ML-DSA-44 public key, got {len(to_pq_pubkey)}")
    target = amount + fee
    chosen: list[SpendableUTXO] = []
    total = 0
    for u in sorted(available_utxos, key=lambda u: -u.value):
        if total >= target:
            break
        chosen.append(u)
        total += u.value
    if total < target:
        raise WalletError(f"insufficient funds: have {total}, need {target}")
    change = total - target
    return SigningRequest(
        to_address=to_address,
        amount=amount,
        fee=fee,
        network=params.NETWORK_MAGIC,
        inputs=chosen,
        change_address=change_address if change > 0 else None,
        change_amount=change,
        to_pq_pubkey=to_pq_pubkey,
    )


def approve_and_sign(request: SigningRequest, wallet: Wallet, use_hybrid_pq: bool = False) -> Transaction:
    """Builds the transaction from exactly `request`'s fields and signs it.
    Never reads amount/destination/fee from anywhere else.

    use_hybrid_pq is a request, not the final word: if any spent input is
    itself a 'p2pkh_hybrid' UTXO, a matching PQ signature is attached
    regardless, because verify_non_coinbase_input requires one for that
    script type unconditionally (see SigningRequest.requires_hybrid_pq_signing)."""
    if request.to_pq_pubkey is not None:
        outputs = [TxOut.to_hybrid_address(request.amount, request.to_address, request.to_pq_pubkey)]
    else:
        outputs = [TxOut.to_address(request.amount, request.to_address)]
    if request.change_address and request.change_amount > 0:
        outputs.append(TxOut.to_address(request.change_amount, request.change_address))

    tx = Transaction(
        inputs=[TxIn(u.txid, u.index) for u in request.inputs],
        outputs=outputs,
        network=request.network,
    )
    needs_pq = use_hybrid_pq or request.requires_hybrid_pq_signing()
    for i, u in enumerate(request.inputs):
        keypair = wallet.keypair_for(u.address)
        pq_kp = wallet.pq_keypair_for(u.address) if needs_pq else None
        if needs_pq and pq_kp is None:
            raise WalletError(
                f"input {i} ({u.address}) needs a PQ signature but this wallet has no PQ key for "
                "it -- run wallet-addpq for that address first"
            )
        tx.sign_input_p2pkh(i, keypair, pq_keypair=pq_kp)
    return tx

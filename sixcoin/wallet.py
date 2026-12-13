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

Known limitation, documented rather than hidden: wallet.json below stores
private keys in cleartext on disk. That is adequate for a local test
network holding worthless test coins and is explicitly NOT adequate for
real funds. docs/ROADMAP_PENDING.md lists OS-keychain/HSM-backed storage
and passphrase-encrypted key files as required before any real deployment.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from . import crypto, params
from .transaction import Transaction, TxIn, TxOut


class WalletError(Exception):
    pass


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
    def __init__(self, path: str) -> None:
        self.path = Path(path)
        self.keys: list[StoredKey] = []
        self.pq_keys: dict[str, StoredPQKey] = {}  # keyed by the classical address it's paired with
        if self.path.exists():
            self._load()

    def _load(self) -> None:
        data = json.loads(self.path.read_text())
        self.keys = [StoredKey(**k) for k in data.get("keys", [])]
        self.pq_keys = {addr: StoredPQKey(**k) for addr, k in data.get("pq_keys", {}).items()}

    def save(self) -> None:
        data = {
            "keys": [{"label": k.label, "secret_hex": k.secret_hex} for k in self.keys],
            "pq_keys": {addr: {"label": k.label, "pub_hex": k.pub_hex, "sec_hex": k.sec_hex}
                        for addr, k in self.pq_keys.items()},
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2))
        os.replace(tmp, self.path)

    def new_address(self, label: str = "", with_pq: bool = False) -> str:
        kp = crypto.KeyPair.generate()
        self.keys.append(StoredKey(label=label, secret_hex=kp.secret_hex))
        if with_pq:
            pub, sec = crypto.pq_generate_keypair()
            self.pq_keys[kp.address] = StoredPQKey(label=label, pub_hex=pub.hex(), sec_hex=sec.hex())
        self.save()
        return kp.address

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


@dataclass
class SpendableUTXO:
    txid: str
    index: int
    value: int
    address: str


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

    def human_summary(self) -> str:
        lines = [
            f"Network:     {self.network}",
            f"Destination: {self.to_address}",
            f"Amount:      {self.amount} ({self.amount / params.COIN:.8f} coins)",
            f"Fee:         {self.fee} ({self.fee / params.COIN:.8f} coins)",
            f"Inputs:      {len(self.inputs)} UTXO(s) totalling {sum(u.value for u in self.inputs)}",
        ]
        if self.change_address:
            lines.append(f"Change:      {self.change_amount} back to {self.change_address}")
        return "\n".join(lines)


def prepare_send(
    available_utxos: list[SpendableUTXO],
    to_address: str,
    amount: int,
    fee: int,
    change_address: str,
) -> SigningRequest:
    if amount <= 0:
        raise WalletError("amount must be positive")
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
    )


def approve_and_sign(request: SigningRequest, wallet: Wallet, use_hybrid_pq: bool = False) -> Transaction:
    """Builds the transaction from exactly `request`'s fields and signs it.
    Never reads amount/destination/fee from anywhere else."""
    outputs = [TxOut.to_address(request.amount, request.to_address)]
    if request.change_address and request.change_amount > 0:
        outputs.append(TxOut.to_address(request.change_amount, request.change_address))

    tx = Transaction(
        inputs=[TxIn(u.txid, u.index) for u in request.inputs],
        outputs=outputs,
        network=request.network,
    )
    for i, u in enumerate(request.inputs):
        keypair = wallet.keypair_for(u.address)
        pq_kp = wallet.pq_keypair_for(u.address) if use_hybrid_pq else None
        tx.sign_input_p2pkh(i, keypair, pq_keypair=pq_kp)
    return tx

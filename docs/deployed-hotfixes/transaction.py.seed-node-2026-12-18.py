"""Transaction model: a simplified Bitcoin-style UTXO transaction.

Output script types supported:
  - "p2pkh": pay to a single address (hash160 of a compressed secp256k1 pubkey)
  - "p2ms":  m-of-n multisig, for the high-value-account requirement

Known, documented simplification vs Bitcoin: txid is the hash of the *entire*
serialized transaction, including witness/signature data (no segwit-style
txid/wtxid split). This means third-party signature malleability (re-encoding
a DER signature to a different valid byte string) can change a tx's id before
confirmation, exactly as it could in pre-segwit Bitcoin. It does not enable
double-spending or fund theft: the signature still must be valid for the
exact locked inputs/outputs, and once a tx is mined its outputs are referenced
by (txid, index) of the *confirmed* transaction, which is immutable history.
This is tracked in docs/ROADMAP_PENDING.md as a pending improvement, not a
discovered-and-ignored vulnerability.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from . import crypto, params
from .serialize import canonical_bytes

COINBASE_PREV_TXID = "0" * 64
COINBASE_PREV_INDEX = -1


def _p2pkh_script(address: str) -> dict:
    return {"type": "p2pkh", "hash160": crypto.address_to_hash160(address).hex()}


def _p2ms_script(m: int, pubkeys: list[str]) -> dict:
    if not (1 <= m <= len(pubkeys)):
        raise ValueError("invalid m-of-n multisig parameters")
    return {"type": "p2ms", "m": m, "pubkeys": sorted(pubkeys)}


def _validate_p2ms_shape(script: dict) -> None:
    """Security hotfix (finding #20, deployed 2026-12-18): the m-of-n range
    check above only ever ran inside _p2ms_script, the convenience
    constructor TxOut.to_multisig calls -- never on the path a "p2ms"
    output actually takes when a transaction is parsed from untrusted JSON
    (TxOut.from_dict, and so every transaction verify_transaction, below,
    is ever called on). A hand-built output with m=0 (or negative, or
    greater than len(pubkeys)) passed straight through unchecked; once
    mined, the spend-side check `len(valid_pubkeys_used) < script["m"]` is
    `0 < 0` for m=0 -- false -- so a spend with zero signatures, from
    nobody's key, was accepted. Called from verify_transaction (below),
    the same chokepoint that already validates everything else about an
    output/input -- so it is covered by the exact same TxValidationError
    handling mempool.accept() and the block-connection path already have,
    with no new unhandled-exception surface. This is a minimal, surgical
    patch for this specific deployed version (which predates this
    project's later validate_script_shape refactor) -- it does not change
    anything else, and does not cover a malicious coinbase output (a much
    lower-severity, self-inflicted variant -- see
    docs/MAINNET_UPGRADE_PLAN.md). See docs/SECURITY_AUDIT_2026-12-16.md
    finding #20 for the full analysis."""
    if script.get("type") != "p2ms":
        return
    m = script.get("m")
    pubkeys = script.get("pubkeys")
    if not isinstance(pubkeys, list) or not pubkeys:
        raise TxValidationError("p2ms output has no pubkeys")
    if not isinstance(m, int) or isinstance(m, bool) or not (1 <= m <= len(pubkeys)):
        raise TxValidationError(f"p2ms output has an out-of-range multisig threshold: m={m!r} for {len(pubkeys)} pubkeys")


@dataclass
class TxOut:
    value: int
    script: dict

    @classmethod
    def to_address(cls, value: int, address: str) -> "TxOut":
        return cls(value=value, script=_p2pkh_script(address))

    @classmethod
    def to_multisig(cls, value: int, m: int, pubkeys: list[str]) -> "TxOut":
        return cls(value=value, script=_p2ms_script(m, pubkeys))

    def to_dict(self) -> dict:
        return {"value": self.value, "script": self.script}

    @classmethod
    def from_dict(cls, d: dict) -> "TxOut":
        return cls(value=d["value"], script=d["script"])


@dataclass
class TxIn:
    prev_txid: str
    prev_index: int
    witness: dict = field(default_factory=dict)

    def outpoint(self) -> tuple[str, int]:
        return (self.prev_txid, self.prev_index)

    def to_dict(self) -> dict:
        return {"prev_txid": self.prev_txid, "prev_index": self.prev_index, "witness": self.witness}

    @classmethod
    def from_dict(cls, d: dict) -> "TxIn":
        return cls(prev_txid=d["prev_txid"], prev_index=d["prev_index"], witness=dict(d.get("witness", {})))


@dataclass
class Transaction:
    inputs: list[TxIn]
    outputs: list[TxOut]
    locktime: int = 0
    network: str = params.NETWORK_MAGIC

    def is_coinbase(self) -> bool:
        return (
            len(self.inputs) == 1
            and self.inputs[0].prev_txid == COINBASE_PREV_TXID
            and self.inputs[0].prev_index == COINBASE_PREV_INDEX
        )

    @classmethod
    def new_coinbase(cls, height: int, reward_address: str, total_value: int, extra: str = "") -> "Transaction":
        txin = TxIn(
            prev_txid=COINBASE_PREV_TXID,
            prev_index=COINBASE_PREV_INDEX,
            witness={"height": height, "extra": extra or crypto.random_nonce(8).to_bytes(8, "big").hex()},
        )
        txout = TxOut.to_address(total_value, reward_address)
        return cls(inputs=[txin], outputs=[txout])

    # --- signing -----------------------------------------------------
    def sighash_preimage(self) -> dict:
        """Everything a signature binds: network, the exact set of inputs
        being spent (by outpoint, not by their satisfying witness data), and
        the exact outputs (destination + amount), plus locktime. This is why
        changing the destination, the amount, the fee (= sum(in)-sum(out)) or
        the network *after* a signature was produced always invalidates it.
        """
        return {
            "network": self.network,
            "locktime": self.locktime,
            "inputs": [{"prev_txid": i.prev_txid, "prev_index": i.prev_index} for i in self.inputs],
            "outputs": [o.to_dict() for o in self.outputs],
        }

    def sighash(self) -> bytes:
        return crypto.sha256d(canonical_bytes(self.sighash_preimage()))

    def sign_input_p2pkh(
        self,
        index: int,
        keypair: crypto.KeyPair,
        pq_keypair: Optional[tuple[bytes, bytes]] = None,
    ) -> None:
        """pq_keypair, if given, is (ml_dsa_public_key, ml_dsa_secret_key)."""
        digest = self.sighash()
        sig = keypair.sign_digest(digest).hex()
        witness: dict[str, Any] = {"pubkey": keypair.pubkey_hex, "sig": sig}
        if pq_keypair is not None:
            pq_pub, pq_sec = pq_keypair
            witness["pq_pubkey"] = pq_pub.hex()
            witness["pq_sig"] = crypto.pq_sign(pq_sec, digest).hex()
        self.inputs[index].witness.update(witness)

    def sign_input_multisig(self, index: int, keypair: crypto.KeyPair) -> None:
        digest = self.sighash()
        sig_entry = {"pubkey": keypair.pubkey_hex, "sig": keypair.sign_digest(digest).hex()}
        w = self.inputs[index].witness
        sigs = w.setdefault("sigs", [])
        sigs.append(sig_entry)

    # --- hashing / serialization --------------------------------------
    def to_dict(self) -> dict:
        return {
            "network": self.network,
            "locktime": self.locktime,
            "inputs": [i.to_dict() for i in self.inputs],
            "outputs": [o.to_dict() for o in self.outputs],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Transaction":
        return cls(
            inputs=[TxIn.from_dict(i) for i in d["inputs"]],
            outputs=[TxOut.from_dict(o) for o in d["outputs"]],
            locktime=d.get("locktime", 0),
            network=d.get("network", params.NETWORK_MAGIC),
        )

    def txid(self) -> str:
        return crypto.sha256d(canonical_bytes(self.to_dict())).hex()

    def serialized_size(self) -> int:
        return len(canonical_bytes(self.to_dict()))

    def total_output_value(self) -> int:
        return sum(o.value for o in self.outputs)


class TxValidationError(Exception):
    pass


UtxoLookup = Callable[[str, int], Optional[TxOut]]


def verify_non_coinbase_input(tx: Transaction, index: int, spent_out: TxOut, require_hybrid_pq: bool) -> None:
    txin = tx.inputs[index]
    digest = tx.sighash()
    script = spent_out.script

    if script["type"] == "p2pkh":
        pubkey_hex = txin.witness.get("pubkey")
        sig_hex = txin.witness.get("sig")
        if not pubkey_hex or not sig_hex:
            raise TxValidationError(f"input {index}: missing pubkey/signature")
        pubkey = bytes.fromhex(pubkey_hex)
        if crypto.hash160(pubkey).hex() != script["hash160"]:
            raise TxValidationError(f"input {index}: pubkey does not match output hash160")
        if not crypto.ecdsa_verify(pubkey, digest, bytes.fromhex(sig_hex)):
            raise TxValidationError(f"input {index}: invalid ECDSA signature")

        pq_sig_hex = txin.witness.get("pq_sig")
        pq_pub_hex = txin.witness.get("pq_pubkey")
        if require_hybrid_pq or pq_sig_hex:
            if not pq_sig_hex or not pq_pub_hex:
                raise TxValidationError(f"input {index}: hybrid policy requires a valid ML-DSA signature")
            if not crypto.pq_verify(bytes.fromhex(pq_pub_hex), digest, bytes.fromhex(pq_sig_hex)):
                raise TxValidationError(f"input {index}: invalid post-quantum (ML-DSA) signature")

    elif script["type"] == "p2ms":
        sigs = txin.witness.get("sigs", [])
        valid_pubkeys_used: set[str] = set()
        allowed = set(script["pubkeys"])
        for entry in sigs:
            pk_hex, sig_hex = entry.get("pubkey"), entry.get("sig")
            if pk_hex not in allowed:
                continue
            if crypto.ecdsa_verify(bytes.fromhex(pk_hex), digest, bytes.fromhex(sig_hex)):
                valid_pubkeys_used.add(pk_hex)
        if len(valid_pubkeys_used) < script["m"]:
            raise TxValidationError(
                f"input {index}: multisig requires {script['m']} valid distinct signatures, got {len(valid_pubkeys_used)}"
            )
    else:
        raise TxValidationError(f"input {index}: unknown script type {script['type']!r}")


def verify_transaction(
    tx: Transaction,
    lookup: UtxoLookup,
    require_hybrid_pq: bool = False,
) -> int:
    """Validates a non-coinbase transaction against a UTXO lookup.
    Returns the fee (sum(inputs) - sum(outputs)) on success, raises
    TxValidationError otherwise. Does NOT check for double-spends against
    the mempool/other txs in the same block -- that's the caller's job,
    since it requires knowledge of what else is being applied.
    """
    if tx.is_coinbase():
        raise TxValidationError("verify_transaction called on a coinbase transaction")
    if not tx.inputs:
        raise TxValidationError("transaction has no inputs")
    if not tx.outputs:
        raise TxValidationError("transaction has no outputs")
    if tx.network != params.NETWORK_MAGIC:
        raise TxValidationError("wrong network magic")
    if tx.serialized_size() > params.MAX_TX_SIZE_BYTES:
        raise TxValidationError("transaction too large")
    if any(o.value <= 0 for o in tx.outputs):
        raise TxValidationError("output value must be positive")
    for o in tx.outputs:  # finding #20 hotfix -- see _validate_p2ms_shape's docstring
        _validate_p2ms_shape(o.script)

    seen_outpoints = set()
    total_in = 0
    for i, txin in enumerate(tx.inputs):
        op = txin.outpoint()
        if op in seen_outpoints:
            raise TxValidationError("duplicate input within the same transaction")
        seen_outpoints.add(op)
        spent_out = lookup(*op)
        if spent_out is None:
            raise TxValidationError(f"input {i}: referenced output {op} is unspent-unknown or already spent")
        verify_non_coinbase_input(tx, i, spent_out, require_hybrid_pq)
        total_in += spent_out.value

    total_out = tx.total_output_value()
    fee = total_in - total_out
    if fee < 0:
        raise TxValidationError("outputs exceed inputs (would create money)")
    return fee

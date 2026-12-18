"""Transaction model: a simplified Bitcoin-style UTXO transaction.

Output script types supported:
  - "p2pkh": pay to a single address (hash160 of a compressed secp256k1 pubkey)
  - "p2ms":  m-of-n multisig, for the high-value-account requirement
  - "p2pkh_hybrid": like "p2pkh", but the output ALSO commits to a specific
    ML-DSA public key at creation time (see _p2pkh_hybrid_script below).
    Security audit finding #2 (2026-12-16): plain "p2pkh" plus
    --hybrid-pq/require_hybrid_pq does NOT provide this -- it only requires
    *some* valid ML-DSA signature from *some* attached pubkey, never that
    it's the address owner's specific PQ key, so anyone holding the
    classical secret (e.g. a quantum attacker who recovered it from an
    exposed ECDSA pubkey -- precisely the threat hybrid PQ exists to stop)
    can mint a fresh throwaway PQ keypair on the spot and pass the check
    trivially. "p2pkh_hybrid" closes that gap by committing to the PQ
    pubkey's hash in the output itself, the same way "p2pkh" already
    commits to the classical pubkey's hash. It cannot be retrofitted onto
    an existing "p2pkh" output/address -- the commitment has to exist at
    UTXO-creation time -- so genuine post-quantum protection requires
    moving funds to a newly-generated hybrid address, not just attaching a
    stored PQ key to an old one. See docs/SECURITY_COMPARISON.md and
    docs/THREAT_MODEL.md section 7 for the user-facing explanation, and
    tests/test_security_audit.py for the PoC this was designed against.
  - "p2ms_hybrid": like "p2ms", but each of the n classical pubkeys has its
    own committed ML-DSA pubkey hash. Security audit finding #4
    (2026-12-17): plain "p2ms" doesn't check require_hybrid_pq AT ALL --
    not weakly, not unbound, just not at all -- so the script type meant
    for "high-value accounts" had zero post-quantum protection regardless
    of node configuration. A spend counts a signer toward the m threshold
    only if their classical signature verifies AND they reveal the exact
    PQ key that signer's slot committed to AND that key's ML-DSA signature
    verifies -- so, like p2pkh_hybrid, it cannot be satisfied by minting an
    unrelated throwaway PQ keypair. Plain "p2ms" is left as-is (undocumented
    protection would be worse than documented absence of it); existing
    multisig outputs have no post-quantum protection and moving to
    "p2ms_hybrid" requires new outputs, the same constraint p2pkh_hybrid has.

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

# Security audit finding #17 (2026-12-17), found by the directed
# Python/Rust differential fuzzing corpus (tests/test_differential_fuzz_corpus.py
# / rust/core/tests/security_audit_differential_corpus.rs): Rust's
# `Script::from_json` only ever reads the specific fields each script type
# declares (e.g. "type"/"hash160" for p2pkh) -- any extra, unrecognized
# key in a script dict is silently dropped the moment it's parsed into
# `Script`, because that enum has no field to hold it. Python's script was,
# until this fix, a completely untyped `dict`, carried through verbatim
# including any extra keys. Since both languages compute a transaction's
# sighash/txid from their OWN internal representation of each output's
# script (`TxOut.to_dict()` in Python, `TxOut::to_canonical()` in Rust),
# not from a cached copy of the original wire bytes, an output script
# with ANY extra key would hash differently in the two languages: Python's
# hash covers it, Rust's doesn't. A transaction (or a coinbase output
# inside a mined block) carrying such a script would get a signature that
# verifies under Python's digest and fails under Rust's -- or, for a
# coinbase, a block hash the two clients could never agree on -- a genuine
# cross-client consensus fork, not a cosmetic difference. Costs an
# attacker (or, just as easily, a future well-intentioned client adding an
# optional field without a coordinated upgrade) nothing to trigger: no
# cryptography is forged, no existing rule is bypassed, the field is
# simply added to an otherwise-ordinary output.
#
# Fixed by validating every output script's exact field set -- no more, no
# fewer than what that script type declares -- at the same boundary Rust
# already enforces it structurally: when an output first becomes part of
# an accepted transaction (verify_transaction, below) or an accepted
# coinbase (chainstate.py's coinbase-output loop). An unknown script type
# is rejected the same way it always was (verify_non_coinbase_input's
# "unknown script type" branch already refused to spend one; this adds
# the same refusal at creation time too, closing the gap instead of
# deferring it to whoever tries to spend it later).
SCRIPT_REQUIRED_FIELDS: dict[str, frozenset[str]] = {
    "p2pkh": frozenset({"hash160"}),
    "p2ms": frozenset({"m", "pubkeys"}),
    "p2pkh_hybrid": frozenset({"hash160", "pq_hash"}),
    "p2ms_hybrid": frozenset({"m", "pubkeys", "pq_hashes"}),
}


def validate_script_shape(script: object) -> None:
    """Rejects any output script whose field set doesn't *exactly* match
    its declared type -- unknown type, missing field or extra field alike.
    See the finding #17 comment above COINBASE_PREV_TXID for why this
    needs to exist at all. Raises TxValidationError, never a bare
    KeyError/TypeError, so a malformed script is always a clean reject."""
    if not isinstance(script, dict):
        raise TxValidationError("script must be an object")
    script_type = script.get("type")
    if not isinstance(script_type, str) or script_type not in SCRIPT_REQUIRED_FIELDS:
        raise TxValidationError(f"unknown script type {script_type!r}")
    expected = {"type"} | SCRIPT_REQUIRED_FIELDS[script_type]
    actual = set(script.keys())
    if actual != expected:
        raise TxValidationError(
            f"script type {script_type!r} has unexpected fields: "
            f"extra={sorted(actual - expected)} missing={sorted(expected - actual)}"
        )
    # Security audit finding #20 (2026-12-17): "m" and "pubkeys" used to
    # only be range-checked (1 <= m <= len(pubkeys)) inside the
    # convenience constructors (_p2ms_script/_p2ms_hybrid_script) that
    # ordinary wallet code calls when BUILDING a fresh output -- never
    # here, on the path every output actually takes when a transaction is
    # being accepted. A hand-crafted output with "m": 0 sailed through
    # unchanged, and at spend time the check in verify_transaction's
    # p2ms/p2ms_hybrid branches is `len(valid_pubkeys_used) < script["m"]`
    # -- with m=0 that's "0 < 0", False, so the spend is accepted with
    # ZERO signatures: anyone, not just the intended signers, could take
    # the funds. Confirmed exploitable end-to-end (mine a UTXO, spend it
    # into an m=0 multisig output, then spend THAT with an empty sigs
    # list and no keys at all) before this fix existed. m <= 0 or
    # m > len(pubkeys) are both rejected now, for the same reason finding
    # #6 rejected bool/float output values: any type/range a legitimate
    # constructor would never produce is exactly what an attacker-crafted
    # script looks like. See
    # tests/test_security_audit.py::test_finding20_... and Rust's mirror
    # in rust/core/src/tx.rs::Script::from_json.
    if script_type in ("p2ms", "p2ms_hybrid"):
        pubkeys = script.get("pubkeys")
        if not isinstance(pubkeys, list) or not pubkeys:
            raise TxValidationError(f"{script_type}: pubkeys must be a non-empty list")
        m = script.get("m")
        if isinstance(m, bool) or not isinstance(m, int):
            raise TxValidationError(f"{script_type}: m must be a plain integer, got {m!r}")
        if not (1 <= m <= len(pubkeys)):
            raise TxValidationError(
                f"{script_type}: m={m} is out of range for {len(pubkeys)} pubkeys "
                f"(must be 1 <= m <= len(pubkeys))"
            )


def _p2pkh_script(address: str) -> dict:
    return {"type": "p2pkh", "hash160": crypto.address_to_hash160(address).hex()}


def _p2pkh_hybrid_script(address: str, pq_pubkey: bytes) -> dict:
    """Like _p2pkh_script, but also commits to a specific ML-DSA public key.
    `pq_hash` is a plain sha256 of the raw public key bytes -- it only has
    to be a one-way commitment an attacker can't satisfy without the exact
    original key, not a second address scheme of its own."""
    return {
        "type": "p2pkh_hybrid",
        "hash160": crypto.address_to_hash160(address).hex(),
        "pq_hash": crypto.sha256(pq_pubkey).hex(),
    }


def _p2ms_script(m: int, pubkeys: list[str]) -> dict:
    if not (1 <= m <= len(pubkeys)):
        raise ValueError("invalid m-of-n multisig parameters")
    return {"type": "p2ms", "m": m, "pubkeys": sorted(pubkeys)}


def _p2ms_hybrid_script(m: int, pairs: list[tuple[str, bytes]]) -> dict:
    """Like _p2ms_script, but each classical pubkey has its own committed
    ML-DSA pubkey hash -- see the module docstring's "p2ms_hybrid" entry.
    `pairs` is (classical_pubkey_hex, pq_pubkey_bytes) for every signer."""
    if not (1 <= m <= len(pairs)):
        raise ValueError("invalid m-of-n multisig parameters")
    sorted_pairs = sorted(pairs, key=lambda p: p[0])
    return {
        "type": "p2ms_hybrid",
        "m": m,
        "pubkeys": [p[0] for p in sorted_pairs],
        "pq_hashes": {p[0]: crypto.sha256(p[1]).hex() for p in sorted_pairs},
    }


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

    @classmethod
    def to_hybrid_address(cls, value: int, address: str, pq_pubkey: bytes) -> "TxOut":
        """A genuinely post-quantum-bound output: see _p2pkh_hybrid_script
        and the module docstring's "p2pkh_hybrid" entry."""
        return cls(value=value, script=_p2pkh_hybrid_script(address, pq_pubkey))

    @classmethod
    def to_hybrid_multisig(cls, value: int, m: int, pairs: list[tuple[str, bytes]]) -> "TxOut":
        """A post-quantum-bound multisig output: see _p2ms_hybrid_script
        and the module docstring's "p2ms_hybrid" entry."""
        return cls(value=value, script=_p2ms_hybrid_script(m, pairs))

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
    # DO NOT "fix" this to read params.NETWORK_MAGIC fresh on every
    # construction. A dataclass field default is evaluated once, at class
    # body execution (module import) time -- so this is always whatever
    # NETWORK_MAGIC was at that moment, never a live read of the current
    # network profile, no matter how many times apply_network_profile() is
    # called afterward. new_coinbase() below relies on exactly this to
    # *not* pass network= explicitly, which is how every coinbase ever
    # mined -- including the committed, launched mainnet genesis itself,
    # confirmed by direct inspection of the live chain 2026-12-18, see
    # docs/ROADMAP_PENDING.md's "known quirks" section and finding #21 in
    # docs/SECURITY_AUDIT_2026-12-16.md -- ended up permanently stamped
    # "sixcoin-local-testnet-1" regardless of profile. It is harmless only
    # because coinbase transactions never go through verify_transaction's
    # network check. Changing this now would make a freshly mined coinbase
    # hash differently than every historical one already on disk and in
    # Rust's own faithfully-matching new_coinbase (rust/core/src/tx.rs) --
    # that is a fork, not a fix. Real sends are unaffected: wallet.py's
    # approve_and_sign() always passes network=request.network explicitly,
    # built from a fresh params.NETWORK_MAGIC read in build_signing_request().
    network: str = params.NETWORK_MAGIC

    def is_coinbase(self) -> bool:
        return (
            len(self.inputs) == 1
            and self.inputs[0].prev_txid == COINBASE_PREV_TXID
            and self.inputs[0].prev_index == COINBASE_PREV_INDEX
        )

    @classmethod
    def new_coinbase(cls, height: int, reward_address: str, total_value: int, extra: str = "") -> "Transaction":
        # Deliberately NOT passing network= here -- see the long comment on
        # the `network` field's default above before "fixing" this.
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

    def sign_input_multisig_hybrid(
        self, index: int, keypair: crypto.KeyPair, pq_keypair: tuple[bytes, bytes]
    ) -> None:
        """Like sign_input_multisig, but also attaches the ML-DSA signature
        a "p2ms_hybrid" output requires from this specific signer's slot."""
        digest = self.sighash()
        pq_pub, pq_sec = pq_keypair
        sig_entry = {
            "pubkey": keypair.pubkey_hex,
            "sig": keypair.sign_digest(digest).hex(),
            "pq_pubkey": pq_pub.hex(),
            "pq_sig": crypto.pq_sign(pq_sec, digest).hex(),
        }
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

    elif script["type"] == "p2pkh_hybrid":
        # Security audit finding #2 fix: same as "p2pkh", but the PQ pubkey
        # revealed here MUST be the one this output committed to at
        # creation time -- closing the "attacker mints their own throwaway
        # PQ keypair" gap plain "p2pkh" + require_hybrid_pq never closed.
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
        if not pq_sig_hex or not pq_pub_hex:
            raise TxValidationError(f"input {index}: p2pkh_hybrid requires a valid ML-DSA signature")
        pq_pub = bytes.fromhex(pq_pub_hex)
        if crypto.sha256(pq_pub).hex() != script["pq_hash"]:
            raise TxValidationError(
                f"input {index}: the revealed PQ public key does not match the one this output committed to"
            )
        if not crypto.pq_verify(pq_pub, digest, bytes.fromhex(pq_sig_hex)):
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

    elif script["type"] == "p2ms_hybrid":
        # Security audit finding #4 fix: plain "p2ms" above never checks
        # require_hybrid_pq at all. Here every one of the m signers counted
        # must reveal the exact PQ key their slot committed to, not merely
        # attach *some* valid ML-DSA signature -- the same binding
        # "p2pkh_hybrid" applies to a single key, per signer.
        sigs = txin.witness.get("sigs", [])
        valid_pubkeys_used = set()
        allowed = set(script["pubkeys"])
        pq_hashes = script["pq_hashes"]
        for entry in sigs:
            pk_hex, sig_hex = entry.get("pubkey"), entry.get("sig")
            pq_pub_hex, pq_sig_hex = entry.get("pq_pubkey"), entry.get("pq_sig")
            if pk_hex not in allowed or not sig_hex or not pq_pub_hex or not pq_sig_hex:
                continue
            if crypto.sha256(bytes.fromhex(pq_pub_hex)).hex() != pq_hashes.get(pk_hex):
                continue  # revealed PQ key doesn't match this signer's commitment
            if not crypto.ecdsa_verify(bytes.fromhex(pk_hex), digest, bytes.fromhex(sig_hex)):
                continue
            if not crypto.pq_verify(bytes.fromhex(pq_pub_hex), digest, bytes.fromhex(pq_sig_hex)):
                continue
            valid_pubkeys_used.add(pk_hex)
        if len(valid_pubkeys_used) < script["m"]:
            raise TxValidationError(
                f"input {index}: hybrid multisig requires {script['m']} valid bound "
                f"signatures, got {len(valid_pubkeys_used)}"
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
    # Security audit finding #6 (2026-12-17): the original check here was
    # just "o.value <= 0", which happily accepts a bool (True passes as a
    # harmless 1, but the type confusion is still real) or a float -- unlike
    # the coinbase-output check finding #1 added, which explicitly excludes
    # both. Rust's TxOut::from_json already rejects these at parse time
    # (serde_json's as_u64() returns None for anything that isn't a
    # non-negative integer literal), so this was a real Python/Rust
    # acceptance asymmetry, not merely cosmetic: a Python node could accept
    # into its UTXO set an output whose value is a float, which then
    # permanently breaks the "every amount is a plain integer" invariant the
    # rest of the codebase (balances, change calculation, display) assumes.
    # See tests/test_security_audit.py for the regression test.
    for o in tx.outputs:
        if isinstance(o.value, bool) or not isinstance(o.value, int) or o.value <= 0:
            raise TxValidationError("output value must be a positive, non-bool integer")
        # Security audit finding #17 (2026-12-17): see validate_script_shape's
        # docstring and the comment above COINBASE_PREV_TXID -- an output
        # script with an extra or missing field hashes differently in Rust
        # (which silently drops anything it doesn't recognize) than in
        # Python (which, before this, kept the script as a raw untyped
        # dict). Rejecting it here, at creation time, means no malformed-
        # shape script can ever enter the UTXO set to begin with.
        validate_script_shape(o.script)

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

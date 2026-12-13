"""Hybrid classical+post-quantum signature prototype (FIPS 204 ML-DSA-44).

Models a future flag-day consensus upgrade: require_hybrid_pq=False (the
default today) accepts classical-only transactions; flipping it to True
-- as a coordinated network upgrade would -- then requires a valid ML-DSA
signature on every input in addition to the classical ECDSA one. See
docs/SECURITY_COMPARISON.md section 5 for the migration-path discussion.
"""
import pytest

from sixcoin import crypto, params
from sixcoin.transaction import Transaction, TxIn, TxOut, TxValidationError, verify_transaction


def _funded_utxo(value=5 * params.COIN):
    owner = crypto.KeyPair.generate()
    txout = TxOut.to_address(value, owner.address)
    return owner, (lambda t, i: txout if (t, i) == ("fund_txid", 0) else None)


def test_classical_only_accepted_when_hybrid_not_required():
    owner, lookup = _funded_utxo()
    tx = Transaction(inputs=[TxIn("fund_txid", 0)], outputs=[TxOut.to_address(1, crypto.KeyPair.generate().address)])
    tx.sign_input_p2pkh(0, owner)
    verify_transaction(tx, lookup, require_hybrid_pq=False)


def test_classical_only_rejected_once_hybrid_required():
    owner, lookup = _funded_utxo()
    tx = Transaction(inputs=[TxIn("fund_txid", 0)], outputs=[TxOut.to_address(1, crypto.KeyPair.generate().address)])
    tx.sign_input_p2pkh(0, owner)
    with pytest.raises(TxValidationError, match="hybrid policy requires"):
        verify_transaction(tx, lookup, require_hybrid_pq=True)


def test_hybrid_signature_accepted_once_required():
    owner, lookup = _funded_utxo()
    pq_pub, pq_sec = crypto.pq_generate_keypair()
    tx = Transaction(inputs=[TxIn("fund_txid", 0)], outputs=[TxOut.to_address(1, crypto.KeyPair.generate().address)])
    tx.sign_input_p2pkh(0, owner, pq_keypair=(pq_pub, pq_sec))
    verify_transaction(tx, lookup, require_hybrid_pq=True)


def test_tampered_pq_signature_rejected_even_when_optional():
    # Once a pq_sig is present at all, it must be valid -- a node cannot
    # attach garbage PQ data to "look" hybrid-signed.
    owner, lookup = _funded_utxo()
    pq_pub, pq_sec = crypto.pq_generate_keypair()
    tx = Transaction(inputs=[TxIn("fund_txid", 0)], outputs=[TxOut.to_address(1, crypto.KeyPair.generate().address)])
    tx.sign_input_p2pkh(0, owner, pq_keypair=(pq_pub, pq_sec))
    tx.inputs[0].witness["pq_sig"] = bytes(len(bytes.fromhex(tx.inputs[0].witness["pq_sig"]))).hex()
    with pytest.raises(TxValidationError, match="post-quantum"):
        verify_transaction(tx, lookup, require_hybrid_pq=False)


def test_mismatched_pq_keypair_rejected():
    owner, lookup = _funded_utxo()
    pq_pub, _ = crypto.pq_generate_keypair()
    _, wrong_pq_sec = crypto.pq_generate_keypair()
    tx = Transaction(inputs=[TxIn("fund_txid", 0)], outputs=[TxOut.to_address(1, crypto.KeyPair.generate().address)])
    tx.sign_input_p2pkh(0, owner, pq_keypair=(pq_pub, wrong_pq_sec))
    with pytest.raises(TxValidationError, match="post-quantum"):
        verify_transaction(tx, lookup, require_hybrid_pq=True)

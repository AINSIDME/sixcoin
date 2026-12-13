"""Tests for the wallet's two-phase signer flow (docs: wallet anti-phishing
requirement) -- prepare_send() shows exactly what approve_and_sign() signs,
and nothing can change those fields after approval without invalidating the
signature.
"""
import pytest

from sixcoin import crypto, params
from sixcoin.mempool import Mempool
from sixcoin.transaction import TxValidationError, verify_transaction
from sixcoin.wallet import StoredKey, Wallet, approve_and_sign, prepare_send

from .helpers import fresh_chain, mature_utxos, mine_n


def _wallet_with_key(tmp_path, kp, label="k"):
    w = Wallet(str(tmp_path / "wallet.json"))
    w.keys.append(StoredKey(label=label, secret_hex=kp.secret_hex))
    return w


def test_signing_request_matches_what_gets_signed(tmp_path):
    chain, kp = fresh_chain()
    mempool = Mempool(chain)
    mine_n(chain, mempool, params.COINBASE_MATURITY + 1, kp.address)
    utxos = mature_utxos(chain, kp.address)
    w = _wallet_with_key(tmp_path, kp)
    recipient = crypto.KeyPair.generate().address

    request = prepare_send(utxos, recipient, amount=3 * params.COIN, fee=500, change_address=kp.address)
    assert request.to_address == recipient
    assert request.amount == 3 * params.COIN
    assert request.fee == 500

    tx = approve_and_sign(request, w)
    # the signed tx's outputs must be exactly what the request displayed
    assert tx.outputs[0].value == request.amount
    fee = verify_transaction(tx, lambda t, i: chain.utxo.get(t, i))
    assert fee == request.fee


def test_tampering_after_signing_invalidates_signature(tmp_path):
    chain, kp = fresh_chain()
    mempool = Mempool(chain)
    mine_n(chain, mempool, params.COINBASE_MATURITY + 1, kp.address)
    utxos = mature_utxos(chain, kp.address)
    w = _wallet_with_key(tmp_path, kp)
    recipient = crypto.KeyPair.generate().address

    request = prepare_send(utxos, recipient, amount=3 * params.COIN, fee=500, change_address=kp.address)
    tx = approve_and_sign(request, w)
    verify_transaction(tx, lambda t, i: chain.utxo.get(t, i))  # valid before tampering

    attacker_address = crypto.KeyPair.generate().address
    tx.outputs[0].script = tx.outputs[0].script.copy()
    tx.outputs[0].script["hash160"] = crypto.address_to_hash160(attacker_address).hex()
    with pytest.raises(TxValidationError):
        verify_transaction(tx, lambda t, i: chain.utxo.get(t, i))


def test_tampering_amount_after_signing_invalidates_signature(tmp_path):
    chain, kp = fresh_chain()
    mempool = Mempool(chain)
    mine_n(chain, mempool, params.COINBASE_MATURITY + 1, kp.address)
    utxos = mature_utxos(chain, kp.address)
    w = _wallet_with_key(tmp_path, kp)
    recipient = crypto.KeyPair.generate().address

    request = prepare_send(utxos, recipient, amount=3 * params.COIN, fee=500, change_address=kp.address)
    tx = approve_and_sign(request, w)

    tx.outputs[0].value += 1  # attacker (or a buggy relay) bumps the amount by the smallest unit
    with pytest.raises(TxValidationError):
        verify_transaction(tx, lambda t, i: chain.utxo.get(t, i))


def test_insufficient_funds_rejected(tmp_path):
    chain, kp = fresh_chain()
    mempool = Mempool(chain)
    mine_n(chain, mempool, params.COINBASE_MATURITY + 1, kp.address)
    utxos = mature_utxos(chain, kp.address)
    w = _wallet_with_key(tmp_path, kp)
    recipient = crypto.KeyPair.generate().address
    total = sum(u.value for u in utxos)

    with pytest.raises(Exception):
        prepare_send(utxos, recipient, amount=total * 10, fee=0, change_address=kp.address)

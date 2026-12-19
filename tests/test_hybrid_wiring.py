"""Regression tests for the wallet/CLI/RPC wiring that makes "p2pkh_hybrid"
(genuine post-quantum-bound outputs, see transaction.py's module docstring
and TxOut.to_hybrid_address) actually reachable end-to-end, instead of only
existing as a validated-but-never-constructed script type.

Before this wiring: verify_non_coinbase_input already enforced p2pkh_hybrid
correctly (see test_security_audit.py findings #2/#4 and test_hybrid_pq.py),
but nothing in wallet.py/cli.py ever built one, and utxo.py/rpc.py excluded
p2pkh_hybrid from balance/UTXO lookups entirely -- so funds sent to a
genuinely PQ-bound address would confirm on-chain but be invisible to the
owner's own wallet. These tests cover the wiring that closes that gap.
"""
from __future__ import annotations

import pytest

from sixcoin import crypto, params
from sixcoin.mempool import Mempool
from sixcoin.rpc import spendable_utxos_for
from sixcoin.transaction import TxValidationError, verify_transaction
from sixcoin.wallet import (
    SpendableUTXO,
    StoredKey,
    Wallet,
    WalletError,
    approve_and_sign,
    parse_hybrid_descriptor,
    prepare_send,
)

from .helpers import TEST_DIFFICULTY_BITS, fresh_chain, mature_utxos, mine_n


def _bare_wallet(keypair: crypto.KeyPair, label: str = "test") -> Wallet:
    w = Wallet.__new__(Wallet)
    w.path = None  # type: ignore[assignment]
    w.keys = [StoredKey(label=label, secret_hex=keypair.secret_hex)]
    w.pq_keys = {}
    w._passphrase = None
    w.is_encrypted = False
    w.save = lambda: None
    return w


def test_hybrid_receive_descriptor_round_trips():
    kp = crypto.KeyPair.generate()
    w = _bare_wallet(kp)
    w.add_pq_key(kp.address, label="recv")
    descriptor = w.hybrid_receive_descriptor(kp.address)
    assert descriptor.startswith("sixc-hybrid:1:")

    address, pq_pubkey = parse_hybrid_descriptor(descriptor)
    assert address == kp.address
    pub, _sec = w.pq_keypair_for(kp.address)
    assert pq_pubkey == pub


def test_hybrid_receive_descriptor_requires_a_pq_key():
    kp = crypto.KeyPair.generate()
    w = _bare_wallet(kp)
    with pytest.raises(WalletError, match="no PQ key"):
        w.hybrid_receive_descriptor(kp.address)


@pytest.mark.parametrize("broken", [
    "not-a-descriptor-at-all",
    "sixc-hybrid:1:",
    "sixc-hybrid:1:onlyoneaddresspart",
    "sixc-hybrid:1:SomeAddress:nothex!!",
    "sixc-hybrid:1:SomeAddress:aabb",  # too short to be a 1312-byte pubkey
    "sixc-hybrid:1::deadbeef",  # empty address
])
def test_parse_hybrid_descriptor_rejects_malformed_input(broken):
    with pytest.raises(WalletError):
        parse_hybrid_descriptor(broken)


def test_add_pq_key_refuses_silent_overwrite_but_allows_forced_one():
    kp = crypto.KeyPair.generate()
    w = _bare_wallet(kp)
    w.add_pq_key(kp.address)
    first_pub, _ = w.pq_keypair_for(kp.address)

    with pytest.raises(WalletError, match="already has a PQ key"):
        w.add_pq_key(kp.address)
    # Refused, so the key must be unchanged.
    still_pub, _ = w.pq_keypair_for(kp.address)
    assert still_pub == first_pub

    w.add_pq_key(kp.address, force=True)
    new_pub, _ = w.pq_keypair_for(kp.address)
    assert new_pub != first_pub


def test_sending_to_a_hybrid_descriptor_builds_a_genuinely_bound_output_that_verifies():
    chain, miner_kp = fresh_chain(difficulty_bits=TEST_DIFFICULTY_BITS, require_hybrid_pq=False)
    mempool_ = Mempool(chain)
    mine_n(chain, mempool_, params.COINBASE_MATURITY + 1, miner_kp.address)
    w_miner = _bare_wallet(miner_kp, label="miner")

    recipient_kp = crypto.KeyPair.generate()
    w_recipient = _bare_wallet(recipient_kp, label="recipient")
    w_recipient.add_pq_key(recipient_kp.address, label="recv")
    descriptor = w_recipient.hybrid_receive_descriptor(recipient_kp.address)

    utxos = mature_utxos(chain, miner_kp.address)
    to_address, to_pq_pubkey = parse_hybrid_descriptor(descriptor)
    req = prepare_send(utxos, to_address, amount=5 * params.COIN, fee=0,
                        change_address=miner_kp.address, to_pq_pubkey=to_pq_pubkey)
    assert req.to_pq_pubkey == to_pq_pubkey
    tx = approve_and_sign(req, w_miner, use_hybrid_pq=False)
    assert tx.outputs[0].script["type"] == "p2pkh_hybrid"
    assert tx.outputs[0].script["pq_hash"] == crypto.sha256(to_pq_pubkey).hex()

    def _lookup(txid, idx):
        return chain.utxo.get(txid, idx)

    verify_transaction(tx, _lookup, require_hybrid_pq=False)  # must not raise, inputs still unspent here

    mempool_.accept(tx)  # independently re-validates and must not raise either
    mine_n(chain, mempool_, 1, miner_kp.address)


def test_balance_and_utxo_lookups_see_hybrid_funds():
    chain, miner_kp = fresh_chain(difficulty_bits=TEST_DIFFICULTY_BITS, require_hybrid_pq=False)
    mempool_ = Mempool(chain)
    mine_n(chain, mempool_, params.COINBASE_MATURITY + 1, miner_kp.address)
    w_miner = _bare_wallet(miner_kp, label="miner")

    recipient_kp = crypto.KeyPair.generate()
    w_recipient = _bare_wallet(recipient_kp, label="recipient")
    w_recipient.add_pq_key(recipient_kp.address, label="recv")
    descriptor = w_recipient.hybrid_receive_descriptor(recipient_kp.address)
    to_address, to_pq_pubkey = parse_hybrid_descriptor(descriptor)

    before = chain.utxo.balance_of_address(crypto.address_to_hash160(recipient_kp.address).hex())
    assert before == 0

    utxos = mature_utxos(chain, miner_kp.address)
    req = prepare_send(utxos, to_address, amount=5 * params.COIN, fee=0,
                        change_address=miner_kp.address, to_pq_pubkey=to_pq_pubkey)
    tx = approve_and_sign(req, w_miner, use_hybrid_pq=False)
    mempool_.accept(tx)
    mine_n(chain, mempool_, 1, miner_kp.address)

    after = chain.utxo.balance_of_address(crypto.address_to_hash160(recipient_kp.address).hex())
    assert after == 5 * params.COIN, "a p2pkh_hybrid deposit must be visible in balance_of_address"

    class _FakeChain:
        def __init__(self, real):
            self.utxo = real.utxo
            self.tip_height = real.tip_height

    class _FakeNode:
        def __init__(self, real_chain):
            import threading
            self.chain = _FakeChain(real_chain)
            self.lock = threading.Lock()

    fake_node = _FakeNode(chain)
    found = spendable_utxos_for(fake_node, crypto.address_to_hash160(recipient_kp.address).hex())
    assert len(found) == 1
    assert found[0]["type"] == "p2pkh_hybrid"
    assert found[0]["value"] == 5 * params.COIN


def test_spending_from_a_hybrid_utxo_auto_attaches_pq_signature_even_without_the_flag():
    chain, miner_kp = fresh_chain(difficulty_bits=TEST_DIFFICULTY_BITS, require_hybrid_pq=False)
    mempool_ = Mempool(chain)
    mine_n(chain, mempool_, params.COINBASE_MATURITY + 1, miner_kp.address)
    w_miner = _bare_wallet(miner_kp, label="miner")

    recipient_kp = crypto.KeyPair.generate()
    w_recipient = _bare_wallet(recipient_kp, label="recipient")
    w_recipient.add_pq_key(recipient_kp.address, label="recv")
    descriptor = w_recipient.hybrid_receive_descriptor(recipient_kp.address)
    to_address, to_pq_pubkey = parse_hybrid_descriptor(descriptor)

    utxos = mature_utxos(chain, miner_kp.address)
    fund_req = prepare_send(utxos, to_address, amount=5 * params.COIN, fee=0,
                             change_address=miner_kp.address, to_pq_pubkey=to_pq_pubkey)
    fund_tx = approve_and_sign(fund_req, w_miner, use_hybrid_pq=False)
    mempool_.accept(fund_tx)
    mine_n(chain, mempool_, 1, miner_kp.address)

    hash160 = crypto.address_to_hash160(recipient_kp.address).hex()
    spendable = []
    for (txid, idx), entry in chain.utxo.snapshot().items():
        if entry.script.get("type") == "p2pkh_hybrid" and entry.script.get("hash160") == hash160:
            spendable.append(SpendableUTXO(txid, idx, entry.value, recipient_kp.address, script_type="p2pkh_hybrid"))
    assert spendable, "the hybrid deposit from the previous step must be spendable"

    onward_kp = crypto.KeyPair.generate()
    send_req = prepare_send(spendable, onward_kp.address, amount=1 * params.COIN, fee=0,
                             change_address=recipient_kp.address)
    assert send_req.requires_hybrid_pq_signing()

    # use_hybrid_pq=False here on purpose: spending a p2pkh_hybrid input
    # must attach a PQ signature regardless, because it's mandatory for that
    # script type, not merely requested.
    tx = approve_and_sign(send_req, w_recipient, use_hybrid_pq=False)
    assert tx.inputs[0].witness.get("pq_sig")
    assert tx.inputs[0].witness.get("pq_pubkey") == to_pq_pubkey.hex()

    def _lookup(txid, idx):
        return chain.utxo.get(txid, idx)

    verify_transaction(tx, _lookup, require_hybrid_pq=False)  # must not raise


def test_approve_and_sign_refuses_to_build_a_tx_it_cannot_validly_pq_sign():
    chain, miner_kp = fresh_chain(difficulty_bits=TEST_DIFFICULTY_BITS, require_hybrid_pq=False)
    mempool_ = Mempool(chain)
    mine_n(chain, mempool_, params.COINBASE_MATURITY + 1, miner_kp.address)
    w_miner = _bare_wallet(miner_kp, label="miner")  # no PQ key attached

    utxos = mature_utxos(chain, miner_kp.address)
    recipient_kp = crypto.KeyPair.generate()
    req = prepare_send(utxos, recipient_kp.address, amount=1 * params.COIN, fee=0,
                        change_address=miner_kp.address)
    with pytest.raises(WalletError, match="needs a PQ signature"):
        approve_and_sign(req, w_miner, use_hybrid_pq=True)

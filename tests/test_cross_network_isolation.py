"""Finding #21 follow-up (2026-12-18): finding #21 itself is informational
and permanent (a coinbase metadata field, never checked for consensus
acceptance -- see docs/SECURITY_AUDIT_2026-12-16.md and
docs/RISK_REGISTER.md R-24). But "a network-identity field is sometimes
wrong" is exactly the kind of fact that should NOT be accepted as harmless
on reasoning alone. This file independently tests every property finding
#21's own writeup claimed, rather than just asserting them:

- A transaction signed under one network's magic is rejected if replayed
  against a node running a different profile (not just "the strings
  differ" -- the actual verify_transaction() call path).
- An address encoded under one profile's version byte is rejected under
  another's -- already covered by
  tests/test_network_profiles.py::test_address_generated_under_one_profile_rejected_under_another,
  cross-referenced here rather than duplicated.
- A coinbase whose value matches one profile's subsidy schedule but not
  the active one is rejected on amount, independently of the network-magic
  field finding #21 is about (this is what actually stops a chain minted
  under the wrong profile's economics from being silently accepted, not
  the network-magic check, which coinbase transactions skip entirely).
- The real P2P handshake gate (finding #9) rejects a mismatched
  network_magic using the same code every real two-node connection goes
  through, not a reimplementation of the check.
"""
from __future__ import annotations

import pytest

from sixcoin import crypto, miner, params
from sixcoin.chainstate import ConsensusError
from sixcoin.mempool import Mempool, MempoolRejectError
from sixcoin.transaction import Transaction, TxIn, TxOut

from .helpers import fresh_chain, mine_n, mature_utxos, TEST_DIFFICULTY_BITS


def test_a_transaction_signed_under_one_network_is_rejected_under_another():
    chain, kp = fresh_chain()
    mempool = Mempool(chain)
    mine_n(chain, mempool, params.COINBASE_MATURITY + 1, kp.address)
    utxo = mature_utxos(chain, kp.address)[0]

    dest_kp = crypto.KeyPair.generate()
    txin = TxIn(prev_txid=utxo.txid, prev_index=utxo.index, witness={})
    txout = TxOut.to_address(utxo.value - 10, dest_kp.address)
    # Explicitly stamped with a DIFFERENT network's magic than whatever
    # fresh_chain()'s local-dev process is actually running as -- this is
    # exactly what a transaction replayed from testnet-v1 or mainnet onto
    # this local-dev chain would look like.
    assert params.NETWORK_MAGIC != "sixcoin-mainnet"
    tx = Transaction(inputs=[txin], outputs=[txout], network="sixcoin-mainnet")
    tx.sign_input_p2pkh(0, kp)

    with pytest.raises(MempoolRejectError, match="wrong network magic"):
        mempool.accept(tx)


# test_address_generated_under_one_profile_rejected_under_another
# (tests/test_network_profiles.py) already covers the address-namespace
# question with the same real code path; not duplicated here.


def test_a_block_valid_under_one_economic_schedule_is_rejected_under_another():
    """The real protection against "cross-network UTXO contamination"
    finding #21 raised the question of -- not the network-magic field
    (coinbase transactions skip that check entirely, which is finding
    #21's whole point), but the coinbase *value* check in chainstate.py,
    which reads the active profile's subsidy_at_height() live, at
    validation time, not at mining time. Builds and mines a real block
    while one schedule is active, then validates that exact same block
    object -- not a reconstruction -- after the active schedule has
    changed, simulating a node that adopted a different profile's
    economics trying to accept a block that doesn't match it."""
    chain, kp = fresh_chain()  # local-dev active: INITIAL_SUBSIDY=50*COIN, pre-halving at height 1
    mempool = Mempool(chain)
    template = chain.build_block_template(chain.tip_height + 1, [], kp.address)
    assert template.txs[0].total_output_value() == params.INITIAL_SUBSIDY
    found = miner.mine(template)
    assert found is not None

    original = params.HALVING_INTERVAL
    params.HALVING_INTERVAL = 1  # now height 1 is past a halving under the "new" active schedule
    try:
        with pytest.raises(ConsensusError, match="bad-coinbase-value"):
            chain.accept_block(found)
    finally:
        params.HALVING_INTERVAL = original


def test_p2p_handshake_gate_rejects_mismatched_network_magic():
    """Exercises the real, production Node._on_hello code path (the fix
    for finding #9) directly -- not a reimplementation of the check.
    Uses a minimal stand-in for its one collaborator (a real two-node
    socket connection auto-completes a correct handshake immediately,
    which would hide exactly the branch this test needs to exercise), but
    the method under test is the genuine one, imported from sixcoin.node,
    not copied."""
    import socket
    from sixcoin.block import genesis_block
    from sixcoin.node import Node

    def _free_port() -> int:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        return port

    class _FakePeer:
        def __init__(self):
            self.handshake_ok = False
            self.closed_reason = None

        def close(self, reason: str) -> None:
            self.closed_reason = reason

    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(TEST_DIFFICULTY_BITS)
    genesis = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)
    node = Node("127.0.0.1", _free_port(), genesis, name="isolation-test")

    fake_peer = _FakePeer()
    node._on_hello(fake_peer, {"t": "hello", "network_magic": "sixcoin-some-other-network"})
    assert fake_peer.handshake_ok is False
    assert "network magic mismatch" in fake_peer.closed_reason

    # And the positive case, same method, same fake: a matching magic does
    # complete the handshake -- confirms the fake isn't just vacuously
    # passing by never reaching the success branch.
    fake_peer2 = _FakePeer()
    node._on_hello(fake_peer2, {"t": "hello", "network_magic": params.NETWORK_MAGIC,
                                 "best_height": 0, "best_hash": genesis.block_hash()})
    assert fake_peer2.handshake_ok is True

"""P2P robustness beyond basic sync (tests/test_p2p_sync.py):

- connect_with_retry() recovers when a declared peer hasn't started
  listening yet, and stops retrying once the node is told to stop.
- A real network partition between 3 nodes, each side mining its own
  divergent blocks, reconnected afterward: all three must converge on the
  same tip hash, the same balances, and a total circulating supply that
  still exactly matches subsidy_at_height() summed over the winning
  chain -- proving the reorg neither lost nor duplicated any coins.

These wait loops poll for an eventual, deterministic outcome (socket EOF
propagation, chain re-sync) rather than racing anything, so a generous
deadline only affects how long a genuinely stuck test takes to fail, not
correctness. Widened from 5s/10s after seeing real GitHub Actions runners
blow past 5s under load (observed alongside a concurrent multi-minute
Rust compile in the same CI run), not because of a logic race.
"""
from __future__ import annotations

import socket
import threading
import time

import pytest

from sixcoin import crypto, params
from sixcoin.block import genesis_block
from sixcoin.node import Node

from .helpers import TEST_DIFFICULTY_BITS


@pytest.fixture(autouse=True)
def _local_dev_profile():
    # Deterministic regardless of what other test files left ACTIVE_NETWORK_PROFILE
    # as -- this file's subsidy-conservation math assumes local-dev's
    # HALVING_INTERVAL=150, far above the handful of blocks mined here.
    params.apply_network_profile("local-dev")
    yield
    params.apply_network_profile("local-dev")


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _new_node(name: str, genesis) -> Node:
    node = Node("127.0.0.1", _free_port(), genesis, name=name)
    node.start()
    return node


def test_connect_with_retry_recovers_from_late_peer_startup():
    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(TEST_DIFFICULTY_BITS)
    genesis = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)

    node_a = _new_node("a", genesis)
    try:
        # Reserve B's port now, but don't start a node on it yet -- A's
        # retry loop must survive hitting a closed port repeatedly.
        late_port = _free_port()
        node_a.connect_peer_with_retry("127.0.0.1", late_port, initial_delay=0.2, max_delay=0.5)

        time.sleep(1.0)
        assert len(node_a.p2p.peers) == 0  # nobody there yet -- still retrying, not given up

        node_b = Node("127.0.0.1", late_port, genesis, name="b")
        node_b.start()
        try:
            deadline = time.time() + 15.0
            while time.time() < deadline and len(node_a.p2p.peers) == 0:
                time.sleep(0.1)
            assert len(node_a.p2p.peers) == 1
            assert len(node_b.p2p.peers) == 1
        finally:
            node_b.stop()
    finally:
        node_a.stop()


def test_connect_retry_thread_stops_when_node_stops():
    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(TEST_DIFFICULTY_BITS)
    genesis = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)

    node_a = _new_node("a", genesis)
    never_listening_port = _free_port()
    before = threading.active_count()
    thread = node_a.connect_peer_with_retry("127.0.0.1", never_listening_port,
                                             initial_delay=0.1, max_delay=0.2)
    time.sleep(0.5)
    assert thread.is_alive()  # still retrying against nobody

    node_a.stop()
    thread.join(timeout=2.0)
    assert not thread.is_alive()
    assert threading.active_count() <= before + 1  # the accept-loop thread may linger briefly; the retry loop must not


def test_partition_then_reconnect_converges_with_conserved_emission():
    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(TEST_DIFFICULTY_BITS)
    genesis = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)

    node_a = _new_node("a", genesis)
    node_b = _new_node("b", genesis)
    node_c = _new_node("c", genesis)
    try:
        # Full mesh, then a shared baseline before the partition.
        assert node_b.connect_peer(node_a.p2p.host, node_a.p2p.port) is not None
        peer_c_to_a = node_c.connect_peer(node_a.p2p.host, node_a.p2p.port)
        peer_c_to_b = node_c.connect_peer(node_b.p2p.host, node_b.p2p.port)
        assert peer_c_to_a is not None and peer_c_to_b is not None

        node_a.mine_blocks(2, kp.address)

        def synced_at(height):
            return (node_a.chain.tip_height == node_b.chain.tip_height == node_c.chain.tip_height == height
                    and node_a.chain.tip_hash == node_b.chain.tip_hash == node_c.chain.tip_hash)

        deadline = time.time() + 15.0
        while time.time() < deadline and not synced_at(2):
            time.sleep(0.1)
        assert synced_at(2)

        # Partition: sever both of C's links to the {A, B} side. Closing
        # C's own (outbound) sockets is enough -- A and B each see EOF on
        # their corresponding inbound peer and clean it up on their own,
        # exactly as a real network split would look from each side.
        peer_c_to_a.close("simulated partition")
        peer_c_to_b.close("simulated partition")

        def partitioned():
            # C sees its own close() immediately; A and B only notice once
            # their blocking recv() gets the resulting EOF, which can lag
            # C's side by a beat -- wait for all three, not just C's.
            return not node_c.p2p.peers and len(node_a.p2p.peers) == 1 and len(node_b.p2p.peers) == 1

        deadline = time.time() + 15.0
        while time.time() < deadline and not partitioned():
            time.sleep(0.1)
        assert partitioned(), (len(node_a.p2p.peers), len(node_b.p2p.peers), len(node_c.p2p.peers))

        # Diverge: the {A, B} side mines more blocks than the isolated C, to
        # guarantee {A, B}'s branch has strictly more cumulative work --
        # a deterministic winner once reconnected.
        maj_kp = crypto.KeyPair.generate()
        minority_kp = crypto.KeyPair.generate()
        node_a.mine_blocks(4, maj_kp.address)
        node_c.mine_blocks(2, minority_kp.address)

        deadline = time.time() + 15.0
        while time.time() < deadline and node_b.chain.tip_height != 6:
            time.sleep(0.1)
        assert node_a.chain.tip_height == node_b.chain.tip_height == 6
        assert node_c.chain.tip_height == 4
        assert node_a.chain.tip_hash != node_c.chain.tip_hash

        # Reconnect C to the majority side.
        assert node_c.connect_peer(node_a.p2p.host, node_a.p2p.port) is not None
        assert node_c.connect_peer(node_b.p2p.host, node_b.p2p.port) is not None

        deadline = time.time() + 20.0
        while time.time() < deadline and not synced_at(6):
            time.sleep(0.1)
        assert synced_at(6), (node_a.chain.tip_height, node_b.chain.tip_height, node_c.chain.tip_height)

        # C must have reorged onto the majority branch: its own minority
        # blocks are orphaned, and their reward never counts.
        h160_majority = crypto.address_to_hash160(maj_kp.address).hex()
        h160_minority = crypto.address_to_hash160(minority_kp.address).hex()
        for node in (node_a, node_b, node_c):
            assert node.chain.utxo.balance_of_address(h160_majority) == 4 * params.subsidy_at_height(3)
            assert node.chain.utxo.balance_of_address(h160_minority) == 0

        # Conservation: total value actually spendable across the whole UTXO
        # set must equal exactly the sum of every subsidy the winning chain's
        # heights are entitled to -- neither inflated nor lost by the reorg.
        expected_total = sum(params.subsidy_at_height(h) for h in range(node_a.chain.tip_height + 1))
        for node in (node_a, node_b, node_c):
            actual_total = sum(e.value for e in node.chain.utxo.snapshot().values())
            assert actual_total == expected_total
    finally:
        node_a.stop()
        node_b.stop()
        node_c.stop()


def test_asymmetric_five_node_partition_heals_through_a_single_bridge():
    """Extends the 3-node case to 5 nodes split into two unequal groups
    (3 vs 2) joined only by a single bridge link -- closer to a real
    network split, where one WAN link going down can separate two whole
    clusters that stay internally connected to each other the whole time.
    """
    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(TEST_DIFFICULTY_BITS)
    genesis = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)

    majority = [_new_node(f"m{i}", genesis) for i in range(3)]
    minority = [_new_node(f"n{i}", genesis) for i in range(2)]
    all_nodes = majority + minority
    try:
        m1, m2, m3 = majority
        n1, n2 = minority
        assert m2.connect_peer(m1.p2p.host, m1.p2p.port) is not None
        assert m3.connect_peer(m2.p2p.host, m2.p2p.port) is not None
        assert n2.connect_peer(n1.p2p.host, n1.p2p.port) is not None
        bridge = n1.connect_peer(m1.p2p.host, m1.p2p.port)
        assert bridge is not None

        m1.mine_blocks(2, kp.address)

        def all_synced_at(height):
            heights = [n.chain.tip_height for n in all_nodes]
            hashes = [n.chain.tip_hash for n in all_nodes]
            return heights == [height] * 5 and len(set(hashes)) == 1

        deadline = time.time() + 15.0
        while time.time() < deadline and not all_synced_at(2):
            time.sleep(0.1)
        assert all_synced_at(2)

        # Sever the one bridge between the two clusters.
        bridge.close("simulated partition")

        def bridge_down():
            return len(n1.p2p.peers) == 1 and len(m1.p2p.peers) == 1  # each lost only the bridge

        deadline = time.time() + 15.0
        while time.time() < deadline and not bridge_down():
            time.sleep(0.1)
        assert bridge_down()

        maj_kp = crypto.KeyPair.generate()
        min_kp = crypto.KeyPair.generate()
        m1.mine_blocks(5, maj_kp.address)
        n1.mine_blocks(2, min_kp.address)

        deadline = time.time() + 15.0
        while time.time() < deadline and not (m2.chain.tip_height == 7 and n2.chain.tip_height == 4):
            time.sleep(0.1)
        assert m1.chain.tip_height == m2.chain.tip_height == m3.chain.tip_height == 7
        assert n1.chain.tip_height == n2.chain.tip_height == 4
        assert m1.chain.tip_hash != n1.chain.tip_hash

        # Heal: reconnect the bridge.
        assert n1.connect_peer(m1.p2p.host, m1.p2p.port) is not None

        deadline = time.time() + 20.0
        while time.time() < deadline and not all_synced_at(7):
            time.sleep(0.1)
        assert all_synced_at(7), [n.chain.tip_height for n in all_nodes]

        h160_majority = crypto.address_to_hash160(maj_kp.address).hex()
        h160_minority = crypto.address_to_hash160(min_kp.address).hex()
        expected_total = sum(params.subsidy_at_height(h) for h in range(m1.chain.tip_height + 1))
        for node in all_nodes:
            assert node.chain.utxo.balance_of_address(h160_majority) == 5 * params.subsidy_at_height(3)
            assert node.chain.utxo.balance_of_address(h160_minority) == 0
            actual_total = sum(e.value for e in node.chain.utxo.snapshot().values())
            assert actual_total == expected_total
    finally:
        for node in all_nodes:
            node.stop()

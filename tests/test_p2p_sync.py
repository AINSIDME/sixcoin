"""Real two-node sync over real loopback TCP sockets.

Before this file, no test in this suite ever connected two full Node
instances together and confirmed a block mined on one actually reaches the
other via P2P gossip -- only scripts/demo_three_nodes.py and
scripts/demo_testnet_v1.py exercised that path, manually. That gap is why
a real bug survived unnoticed: P2PNode.connect() used
socket.create_connection(host, port, timeout=5.0) for the outbound side,
which leaves the *connected* socket's timeout at 5.0 instead of resetting
it to blocking. The next recv() in Peer._recv_loop then raised
socket.timeout (an OSError subclass, silently swallowed) after 5 idle
seconds with no messages exchanged, which closed that side -- and once it
closed, the other side saw EOF and closed too. Two nodes that connect and
then sit idle for more than ~5 seconds before the first block appears
(exactly what happens at testnet-v1's ~20s/block difficulty, but never at
local-dev's sub-2s/block demo speed) silently lost their only peer link
and never synced again. Fixed in P2PNode.connect() by calling
sock.settimeout(None) right after the connection succeeds.
"""
from __future__ import annotations

import socket
import time

from sixcoin import crypto, params
from sixcoin.block import genesis_block
from sixcoin.node import Node

from .helpers import TEST_DIFFICULTY_BITS


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _two_connected_nodes():
    kp = crypto.KeyPair.generate()
    target = params.target_from_bits(TEST_DIFFICULTY_BITS)
    genesis = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)
    node_a = Node("127.0.0.1", _free_port(), genesis, name="a")
    node_b = Node("127.0.0.1", _free_port(), genesis, name="b")
    node_a.start()
    node_b.start()
    peer = node_b.connect_peer(node_a.p2p.host, node_a.p2p.port)
    assert peer is not None and peer.alive
    return node_a, node_b, kp


def test_connect_resets_socket_timeout_to_blocking():
    """Pins the bug directly: the connecting side's socket must not keep
    the connect-phase timeout forever once connected, or an idle peer link
    dies on its own after that many seconds.

    Security audit finding #18 (2026-12-17) changed exactly what the
    socket's timeout is immediately after connect() returns: it used to be
    cleared to blocking (None) right away; now it is deliberately set to
    params.PEER_HANDSHAKE_TIMEOUT_SECONDS instead, so a peer that connects
    and then never sends anything at all doesn't hold its slot forever for
    free (see params.py's comment on PEER_HANDSHAKE_TIMEOUT_SECONDS).
    Peer._recv_loop clears it back to None the moment the first real chunk
    of data arrives -- which, since both sides send "hello" synchronously
    right at connect time (finding #11), happens within the same fraction
    of a second as the TCP handshake itself in practice. This test polls
    for that instead of asserting it synchronously right after connect(),
    since the clearing happens in the recv-loop thread, not in connect()
    itself -- but the underlying property this test exists to pin (no
    stale connect-phase timeout lingers forever) is unchanged."""
    node_a, node_b, _ = _two_connected_nodes()
    try:
        peer = node_b.p2p.peers[0]
        deadline = time.time() + 5.0
        while time.time() < deadline and peer.sock.gettimeout() is not None:
            time.sleep(0.02)
        assert peer.sock.gettimeout() is None
    finally:
        node_a.stop()
        node_b.stop()


def test_two_nodes_survive_an_idle_period_longer_than_the_old_default_timeout():
    """Connect, then do nothing for longer than the old 5.0s connect-phase
    timeout. Both sides must still be connected afterward -- regression
    test for the exact failure scripts/demo_testnet_v1.py hit."""
    node_a, node_b, _ = _two_connected_nodes()
    try:
        time.sleep(6.0)
        assert len(node_a.p2p.peers) == 1 and node_a.p2p.peers[0].alive
        assert len(node_b.p2p.peers) == 1 and node_b.p2p.peers[0].alive
    finally:
        node_a.stop()
        node_b.stop()


def test_block_mined_after_idle_period_still_propagates_via_p2p():
    """The real end-to-end case: two nodes connect, stay idle past the old
    timeout window, and a block mined afterward on one must still reach
    the other -- proving the link is genuinely alive, not just "not yet
    noticed as dead"."""
    node_a, node_b, kp = _two_connected_nodes()
    try:
        time.sleep(6.0)
        node_a.mine_blocks(1, kp.address)

        deadline = time.time() + 10.0
        while time.time() < deadline and node_b.chain.tip_height < 1:
            time.sleep(0.1)

        assert node_b.chain.tip_height == 1
        assert node_b.chain.tip_hash == node_a.chain.tip_hash
    finally:
        node_a.stop()
        node_b.stop()

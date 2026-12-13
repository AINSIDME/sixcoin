"""DoS-resilience checks (docs/THREAT_MODEL.md section 3): rate limiting,
oversized-message handling and the connection cap, all enforced before any
expensive block/tx validation runs. These are lab-scale measurements of
this prototype's own limits, not a claim about behavior under real
internet-scale adversarial conditions -- see docs/TEST_RESULTS.md for the
measured numbers and their explicit caveats.
"""
import json
import socket
import time

from sixcoin import params
from sixcoin.p2p import P2PNode, TokenBucket


def test_token_bucket_enforces_rate(monkeypatch):
    fake_time = [0.0]
    monkeypatch.setattr("sixcoin.p2p.time.monotonic", lambda: fake_time[0])
    bucket = TokenBucket(rate_per_sec=10, burst=5)

    for _ in range(5):
        assert bucket.take()
    assert not bucket.take(), "burst allowance should be exhausted"

    fake_time[0] += 1.0  # 1 second later, 10 tokens/sec refill
    assert bucket.take()


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_oversized_message_disconnects_peer_without_crashing():
    port = _free_port()
    node = P2PNode("127.0.0.1", port)
    received = []
    node.on("tx", lambda peer, msg: received.append(msg))
    node.start()
    try:
        sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        sock.sendall(b"x" * (params.MAX_MESSAGE_BYTES + 1024) + b"\n")
        time.sleep(0.3)
        # the connection should have been closed by the node
        sock.settimeout(1)
        data = sock.recv(16)
        assert data == b"", "node should have closed the oversized-message connection"

        # node must still be fully functional for a well-behaved peer afterwards
        sock2 = socket.create_connection(("127.0.0.1", port), timeout=5)
        sock2.sendall((json.dumps({"t": "tx", "payload": "legit"}) + "\n").encode())
        time.sleep(0.2)
        assert len(received) == 1
    finally:
        node.stop()


def test_rate_limited_peer_does_not_block_legitimate_peers():
    port = _free_port()
    node = P2PNode("127.0.0.1", port)
    received = []
    node.on("mark", lambda peer, msg: received.append(msg["id"]))
    node.start()
    try:
        flooder = socket.create_connection(("127.0.0.1", port), timeout=5)
        good = socket.create_connection(("127.0.0.1", port), timeout=5)

        # flood far faster than PEER_RATE_LIMIT_MSGS_PER_SEC
        flood_count = params.PEER_RATE_LIMIT_BURST * 8
        payload = (json.dumps({"t": "mark", "id": "flood"}) + "\n").encode()
        flooder.sendall(payload * flood_count)

        good.sendall((json.dumps({"t": "mark", "id": "legit"}) + "\n").encode())
        time.sleep(0.5)

        assert "legit" in received, "a well-behaved peer's message must still be processed during a flood"
        flood_accepted = received.count("flood")
        assert flood_accepted < flood_count, "rate limiting must drop some fraction of the flood"
    finally:
        node.stop()


def test_max_peer_connections_enforced(monkeypatch):
    monkeypatch.setattr(params, "MAX_PEER_CONNECTIONS", 2)
    port = _free_port()
    node = P2PNode("127.0.0.1", port)
    node.start()
    try:
        s1 = socket.create_connection(("127.0.0.1", port), timeout=5)
        s2 = socket.create_connection(("127.0.0.1", port), timeout=5)
        time.sleep(0.2)
        s3 = socket.create_connection(("127.0.0.1", port), timeout=5)
        time.sleep(0.3)
        s3.settimeout(1)
        data = s3.recv(16)
        assert data == b"", "connection beyond MAX_PEER_CONNECTIONS must be refused"
        assert len(node.peers) == 2
    finally:
        node.stop()

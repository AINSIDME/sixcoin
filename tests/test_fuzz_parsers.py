"""Fuzzing of the two places untrusted bytes first meet this codebase: the
P2P line parser (sixcoin/p2p.py) and Transaction/Block.from_dict()
(sixcoin/transaction.py, sixcoin/block.py).

No new dependency: plain stdlib `random` with a fixed seed, so a failure is
reproducible. The property under test is never "rejects bad input with a
specific error" (from_dict() isn't meant to fully validate -- that's
chainstate.validate_block's job) -- it's "a malformed message never crashes
the node, hangs, or escapes as an unexpected exception type". Found one
real bug this way: deeply nested JSON raised RecursionError, which the
P2P parser's except clause didn't catch (fixed in sixcoin/p2p.py;
test_recursion_error_from_deeply_nested_json_does_not_kill_connection
below is the regression test for exactly that).
"""
from __future__ import annotations

import json
import random
import socket
import time

import pytest

from sixcoin.block import Block
from sixcoin.p2p import P2PNode
from sixcoin.transaction import Transaction

SEED = 20261213  # fixed: a fuzz failure must be reproducible, not a one-off


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


# -- Transaction/Block.from_dict(): malformed dicts must never hang or crash
# with something other than a small set of ordinary, already-handled
# exception types. -----------------------------------------------------

_SCALAR_GARBAGE = [None, True, False, 0, -1, 3.14, "", "garbage", [], {}, [1, 2], float("inf")]
ACCEPTABLE_EXCEPTIONS = (KeyError, TypeError, ValueError, AttributeError, IndexError,
                         UnicodeDecodeError, OverflowError)


def _random_garbage_dict(rng: random.Random, depth: int = 0) -> object:
    if depth > 4 or rng.random() < 0.3:
        return rng.choice(_SCALAR_GARBAGE)
    shape = rng.choice(["dict", "list", "scalar"])
    if shape == "dict":
        keys = rng.sample(
            ["height", "prev_hash", "timestamp", "target", "nonce", "txs",
             "value", "script", "inputs", "outputs", "locktime", "network",
             "prev_txid", "prev_index", "witness"],
            k=rng.randint(0, 6),
        )
        return {k: _random_garbage_dict(rng, depth + 1) for k in keys}
    if shape == "list":
        return [_random_garbage_dict(rng, depth + 1) for _ in range(rng.randint(0, 4))]
    return rng.choice(_SCALAR_GARBAGE)


@pytest.mark.parametrize("n", range(200))
def test_transaction_from_dict_never_crashes_unexpectedly(n):
    rng = random.Random(f"{SEED}-tx-{n}")
    garbage = _random_garbage_dict(rng)
    try:
        Transaction.from_dict(garbage)
    except ACCEPTABLE_EXCEPTIONS:
        pass
    except RecursionError:
        pytest.fail("Transaction.from_dict() must not be vulnerable to stack-depth fuzzing")


@pytest.mark.parametrize("n", range(200))
def test_block_from_dict_never_crashes_unexpectedly(n):
    rng = random.Random(f"{SEED}-block-{n}")
    garbage = _random_garbage_dict(rng)
    try:
        Block.from_dict(garbage)
    except ACCEPTABLE_EXCEPTIONS:
        pass
    except RecursionError:
        pytest.fail("Block.from_dict() must not be vulnerable to stack-depth fuzzing")


def test_transaction_from_dict_rejects_non_dict_top_level():
    for garbage in _SCALAR_GARBAGE:
        with pytest.raises(ACCEPTABLE_EXCEPTIONS):
            Transaction.from_dict(garbage)


# -- P2P line parser: the node process itself must survive, and a
# well-behaved peer must still be served afterward. ----------------------

def _send_lines(sock: socket.socket, lines: list[bytes]) -> None:
    sock.sendall(b"\n".join(lines) + b"\n")


def test_node_survives_a_stream_of_random_malformed_messages():
    port = _free_port()
    node = P2PNode("127.0.0.1", port)
    received = []
    node.on("mark", lambda peer, msg: received.append(msg["id"]))
    node.start()
    try:
        rng = random.Random(SEED)
        sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        lines = []
        for i in range(300):
            garbage = _random_garbage_dict(rng)
            try:
                lines.append(json.dumps(garbage).encode("utf-8"))
            except (TypeError, ValueError):
                lines.append(b"not even json: \x00\xff{{{")
        _send_lines(sock, lines)
        time.sleep(0.5)

        # The node (and ideally this same connection) must still work.
        sock.sendall((json.dumps({"t": "mark", "id": "alive"}) + "\n").encode())
        time.sleep(0.3)
        assert "alive" in received
    finally:
        node.stop()


def test_recursion_error_from_deeply_nested_json_does_not_kill_connection():
    """Regression test for the real bug found while writing this file:
    json.loads() on a sufficiently deeply nested array/object raises
    RecursionError, not json.JSONDecodeError -- the P2P parser's except
    clause didn't originally catch that, so one crafted line killed the
    peer's recv thread with an uncaught traceback instead of being quietly
    ignored like any other malformed message."""
    port = _free_port()
    node = P2PNode("127.0.0.1", port)
    received = []
    node.on("mark", lambda peer, msg: received.append(msg["id"]))
    node.start()
    try:
        sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        deeply_nested = b"[" * 100_000 + b"]" * 100_000
        sock.sendall(deeply_nested + b"\n")
        sock.sendall((json.dumps({"t": "mark", "id": "same-connection"}) + "\n").encode())
        time.sleep(0.5)
        assert "same-connection" in received
    finally:
        node.stop()

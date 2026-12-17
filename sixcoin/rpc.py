"""Local control-plane HTTP API for a running node, used by the wallet CLI.

Bound to 127.0.0.1 only -- it is never exposed to the P2P network or to
other machines, and it is a separate port/protocol from the P2P gossip
port entirely. This is the boundary where a GUI/CLI wallet would sit; the
wallet's own signing decisions (wallet.py) never happen on the node side
of this API, only transaction *broadcast* does.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .block import Block
from .chainstate import ConsensusError
from .mempool import MempoolRejectError
from .node import Node
from .transaction import Transaction


def spendable_utxos_for(node: Node, address_hash160_hex: str) -> list[dict]:
    out = []
    with node.lock:
        for (txid, idx), entry in node.chain.utxo.snapshot().items():
            if entry.script.get("type") == "p2pkh" and entry.script.get("hash160") == address_hash160_hex:
                if entry.is_coinbase:
                    from . import params
                    if node.chain.tip_height + 1 - entry.height < params.COINBASE_MATURITY:
                        continue
                out.append({"txid": txid, "index": idx, "value": entry.value})
    return out


def make_handler(node: Node):
    class Handler(BaseHTTPRequestHandler):
        # Without this, Nagle's algorithm plus Windows' delayed-ACK timer
        # adds ~100-150ms to every single request on localhost -- harmless
        # for one call, but it's exactly what made the wallet dashboard (14
        # sequential RPC calls per page load) and the mining loop (one RPC
        # call per block) feel slow for no real computational reason.
        disable_nagle_algorithm = True

        def log_message(self, fmt, *args):  # quiet; node.log carries app-level events
            pass

        def _json(self, code: int, obj: dict) -> None:
            body = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            if parsed.path == "/info":
                self._json(200, node.info())
            elif parsed.path == "/utxos":
                addr_hash160 = qs.get("hash160", [""])[0]
                self._json(200, {"utxos": spendable_utxos_for(node, addr_hash160)})
            elif parsed.path == "/balance":
                addr_hash160 = qs.get("hash160", [""])[0]
                with node.lock:
                    bal = node.chain.utxo.balance_of_address(addr_hash160)
                self._json(200, {"balance": bal})
            elif parsed.path == "/block":
                h = qs.get("hash", [None])[0]
                height = qs.get("height", [None])[0]
                with node.lock:
                    if height is not None:
                        h = node.chain.hash_at_height(int(height))
                    block = node.chain.get_block(h) if h else None
                if block:
                    block_dict = block.to_dict()
                    # Added for the public explorer page (docs/explorer.html):
                    # block.to_dict()/tx.to_dict() never include a tx's own
                    # txid (it's derived from the other fields, not stored),
                    # but a UI linking from a block's tx list to that tx's
                    # own detail page needs it without having to carry a
                    # hashing library of its own. This only touches the
                    # throwaway dict built for this one HTTP response, never
                    # the dict _persist_chain() separately builds and
                    # serializes to chain_store -- the on-disk/consensus
                    # format is unchanged.
                    for tx_obj, tx_dict in zip(block.txs, block_dict["txs"]):
                        tx_dict["txid"] = tx_obj.txid()
                    self._json(200, {"block": block_dict, "hash": h})
                else:
                    self._json(404, {"error": "not found"})
            elif parsed.path == "/tx":
                txid = qs.get("txid", [None])[0]
                result = node.find_tx(txid) if txid else None
                if result:
                    self._json(200, result)
                else:
                    self._json(404, {"error": "not found"})
            elif parsed.path == "/blocks":
                # Read-only, bounded summary listing for tooling (the
                # public explorer/API) -- batches what would otherwise be
                # `count` separate /block round-trips.
                try:
                    from_height_arg = qs.get("from_height", [None])[0]
                    from_height = int(from_height_arg) if from_height_arg is not None else None
                    count = max(1, min(int(qs.get("count", ["20"])[0]), 100))
                except ValueError:
                    self._json(400, {"error": "invalid from_height/count"})
                    return
                summaries = []
                with node.lock:
                    tip = node.chain.tip_height
                    start = min(from_height, tip) if from_height is not None else tip
                    start = max(-1, start)  # an absurdly negative from_height must not blow up the range below
                    for h in range(start, max(-1, start - count), -1):
                        bh = node.chain.hash_at_height(h)
                        block = node.chain.get_block(bh) if bh else None
                        if block is None:
                            continue
                        reward = sum(o.value for o in block.txs[0].outputs) if block.txs else 0
                        summaries.append({
                            "height": h, "hash": bh, "timestamp": block.timestamp,
                            "n_txs": len(block.txs), "reward": reward,
                        })
                self._json(200, {"blocks": summaries, "tip_height": tip})
            elif parsed.path == "/log":
                n = int(qs.get("n", ["50"])[0])
                self._json(200, {"log": node.log[-n:]})
            else:
                self._json(404, {"error": "unknown endpoint"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", 0))
            if length > 1_000_000:
                self._json(413, {"error": "payload too large"})
                return
            raw = self.rfile.read(length) if length else b"{}"
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                self._json(400, {"error": "invalid JSON"})
                return
            parsed = urlparse(self.path)
            if parsed.path == "/mine":
                count = int(payload.get("blocks", 1))
                address = payload["address"]
                mined = node.mine_blocks(count, address)
                self._json(200, {"mined": mined, "tip_height": node.chain.tip_height})
            elif parsed.path == "/submit_tx":
                try:
                    tx = Transaction.from_dict(payload["tx"])
                    fee = node.accept_transaction(tx)
                    self._json(200, {"txid": tx.txid(), "fee": fee})
                except MempoolRejectError as e:
                    self._json(400, {"error": str(e)})
            elif parsed.path == "/submit_block":
                try:
                    block = Block.from_dict(payload["block"])
                    node._try_accept_block(block, None)
                    self._json(200, {"ok": True})
                except ConsensusError as e:
                    self._json(400, {"error": str(e)})
            else:
                self._json(404, {"error": "unknown endpoint"})

    return Handler


def run_rpc_server(node: Node, host: str, port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(node))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server

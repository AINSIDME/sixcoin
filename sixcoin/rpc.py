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
                    self._json(200, {"block": block.to_dict(), "hash": h})
                else:
                    self._json(404, {"error": "not found"})
            elif parsed.path == "/log":
                n = int(qs.get("n", ["50"])[0])
                self._json(200, {"log": node.log[-n:]})
            else:
                self._json(404, {"error": "unknown endpoint"})

        def do_POST(self) -> None:
            # Security audit finding (2026-12-16): binding to 127.0.0.1 stops
            # other machines, not a malicious *webpage* open in the same
            # browser on this machine -- a page at any origin can still POST
            # here (e.g. a plain HTML form with enctype="text/plain", crafted
            # so its serialized body happens to parse as the JSON this
            # endpoint expects; that's a known, real CSRF technique against
            # JSON APIs, not a theoretical one). A browser always attaches an
            # `Origin` header to a cross-origin POST; every legitimate caller
            # here (the wallet CLI, docs/sixcoin-web.py's proxy, curl) is a
            # plain process-to-process HTTP client that never sends one.
            # Rejecting any request that carries one blocks browser-based
            # CSRF without affecting any real caller.
            if self.headers.get("Origin") is not None:
                self._json(403, {"error": "cross-origin requests are not allowed"})
                return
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

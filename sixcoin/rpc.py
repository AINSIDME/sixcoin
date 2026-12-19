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


# "p2pkh_hybrid" shares "p2pkh"'s hash160 field, so it belongs to the same
# address's spendable set -- see utxo.py's UTXOSet._ADDRESS_SCRIPT_TYPES for
# why this must match, and the "type" field below, which lets a caller tell
# the two apart (wallet-send needs this to know a PQ signature is mandatory,
# not optional, for that specific input).
_ADDRESS_SCRIPT_TYPES = frozenset({"p2pkh", "p2pkh_hybrid"})


def spendable_utxos_for(node: Node, address_hash160_hex: str) -> list[dict]:
    out = []
    with node.lock:
        for (txid, idx), entry in node.chain.utxo.snapshot().items():
            if entry.script.get("type") in _ADDRESS_SCRIPT_TYPES and entry.script.get("hash160") == address_hash160_hex:
                if entry.is_coinbase:
                    from . import params
                    if node.chain.tip_height + 1 - entry.height < params.COINBASE_MATURITY:
                        continue
                out.append({"txid": txid, "index": idx, "value": entry.value, "type": entry.script.get("type")})
    return out


def make_handler(node: Node, host: str, port: int):
    # Security audit finding #14 (2026-12-17): the do_POST Origin check
    # below stops an ordinary cross-origin fetch() from a malicious
    # webpage, but a browser omits the Origin header entirely for a
    # request it believes is same-origin -- and DNS rebinding is exactly a
    # technique for making the browser believe that: an attacker's page
    # is first served from their own domain, then that domain's DNS is
    # repointed at 127.0.0.1 mid-session, after which the browser treats
    # requests to it as same-origin (no Origin header sent) even though
    # they now land on this node's RPC port. The Origin check alone cannot
    # detect this; what the browser cannot spoof is the literal
    # scheme-less `Host` header value, which still reflects the URL the
    # page's own script targeted (the attacker's domain:port), not
    # wherever that domain's DNS currently happens to resolve. Validating
    # it against an explicit allowlist closes exactly the gap the Origin
    # check leaves open, for every endpoint (GET included -- the previous
    # Origin check only covered do_POST, leaving every GET endpoint, e.g.
    # /utxos, /balance, /log, readable the same rebinding way). See
    # tests/test_security_audit.py::test_finding14_... and Bitcoin Core's
    # own real fix for the identical class of bug in its JSON-RPC server.
    allowed_hosts = {f"{host}:{port}"}
    if host in ("127.0.0.1", "localhost", "::1", "0.0.0.0"):
        allowed_hosts.update({f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"})

    class Handler(BaseHTTPRequestHandler):
        def _host_header_ok(self) -> bool:
            return self.headers.get("Host") in allowed_hosts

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
            if not self._host_header_ok():
                self._json(403, {"error": "unexpected Host header"})
                return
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
            # CSRF without affecting any real caller. Finding #14
            # (2026-12-17): this alone is defeated by DNS rebinding, which
            # makes the browser treat the request as same-origin (so it
            # sends no Origin header at all) -- see _host_header_ok above,
            # which this doesn't replace but is still checked first.
            if not self._host_header_ok():
                self._json(403, {"error": "unexpected Host header"})
                return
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
                except (KeyError, TypeError, AttributeError, ValueError):
                    # Transaction.from_dict has no validation of its own --
                    # it's a direct dict-field read, so a structurally
                    # malformed "tx" (missing/wrong-typed inputs/outputs,
                    # not even a dict at all) raises a plain KeyError/
                    # TypeError/AttributeError here, before
                    # node.accept_transaction's own full validation ever
                    # gets a chance to run. This endpoint used to only
                    # catch MempoolRejectError, so a malformed payload like
                    # that escaped uncaught -- harmless when the only
                    # caller was the trusted local wallet CLI, but this
                    # endpoint is now also reached indirectly (never
                    # directly) by scripts/public_api.py's public
                    # /api/submit_tx forward, where a malformed body is
                    # something any anonymous caller can trivially send.
                    # An uncaught exception here would otherwise propagate
                    # out of do_POST with no clean HTTP response at all
                    # (not even a proper error status), rather than this
                    # ordinary, already-logged-nowhere-sensitive 400.
                    self._json(400, {"error": "malformed transaction payload"})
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
    server = ThreadingHTTPServer((host, port), make_handler(node, host, port))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server

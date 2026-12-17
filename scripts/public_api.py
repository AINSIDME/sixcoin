"""Public, read-only JSON API for a running SixCoin node, meant to sit on
an internet-facing host (unlike rpc.py, which binds to 127.0.0.1 only) so
the public website's pages can show live network status and an address's
balance without the visitor installing or running anything locally.

Structurally read-only, the same way scripts/explorer.py is: this module
registers no POST handler at all, and the only node data it ever touches
is whatever the target node's own RPC (rpc.py) already exposes over GET
(/info, /balance, /utxos) -- it never calls node.mine_blocks,
node.accept_transaction, or anything that could move a coin or mint a
block. It talks to that RPC only over HTTP, so it can run on a totally
different machine from the node itself, which is the point: a cheap VM
can run this and the node, while most of the fleet mines unattended at
home.

Usage:
  python scripts/public_api.py --rpc http://127.0.0.1:19902 --host 0.0.0.0 --port 8090
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import urllib.error
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from sixcoin import crypto, params  # noqa: E402

# Simple fixed-window per-IP rate limit: a public anonymous endpoint on a
# small VM should not be able to run up a bill or peg the CPU just because
# one client hammers it.
RATE_LIMIT = 60  # requests
RATE_WINDOW = 60.0  # seconds
_hits: dict[str, list[float]] = {}


def _rate_limited(ip: str) -> bool:
    now = time.monotonic()
    window = _hits.setdefault(ip, [])
    window[:] = [t for t in window if now - t < RATE_WINDOW]
    if len(window) >= RATE_LIMIT:
        return True
    window.append(now)
    return False


def make_handler(rpc_base: str):
    def rpc_get(path: str) -> dict:
        with urlopen(f"{rpc_base}{path}", timeout=10) as resp:
            return json.loads(resp.read())

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _json(self, code: int, obj: dict) -> None:
            body = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
            self.end_headers()

        def do_GET(self):
            if _rate_limited(self.client_address[0]):
                self._json(429, {"error": "Demasiadas solicitudes. Esperá un momento."})
                return
            parsed = urlsplit(self.path)
            qs = parse_qs(parsed.query)
            if parsed.path == "/api/status":
                self._status(qs)
            elif parsed.path == "/api/blocks":
                self._blocks(qs)
            elif parsed.path == "/api/block":
                self._block(qs)
            elif parsed.path == "/api/tx":
                self._tx(qs)
            else:
                self._json(404, {"error": "Ruta no encontrada."})

        def _status(self, qs: dict) -> None:
            address = qs.get("address", [None])[0]
            try:
                info = rpc_get("/info")
            except OSError:
                self._json(502, {"error": "El nodo semilla no respondió."})
                return
            if address is not None:
                if not isinstance(address, str) or not re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{26,45}", address):
                    self._json(400, {"error": "La dirección pública no tiene un formato válido."})
                    return
                try:
                    hash160_hex = crypto.address_to_hash160(address).hex()
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                    return
                try:
                    bal = rpc_get(f"/balance?hash160={hash160_hex}")
                    utxos = rpc_get(f"/utxos?hash160={hash160_hex}")
                except OSError:
                    self._json(502, {"error": "El nodo semilla no respondió."})
                    return
                info["balance"] = bal["balance"]
                info["spendable"] = sum(u["value"] for u in utxos["utxos"])
                info["utxos"] = utxos["utxos"][:100]  # bounded: this is for display, not spend construction
            self._json(200, info)

        # --- block explorer read routes --------------------------------
        # Every value accepted below is strictly validated (digits-only or
        # hex-only, via a fixed regex) BEFORE it is ever interpolated into
        # an rpc_get() URL -- rpc_get() does no quoting of its own, so an
        # unvalidated value here could inject extra query parameters or
        # path segments into the request this process makes to the node's
        # own RPC. None of these can ever reach a POST/write endpoint on
        # that RPC: rpc_get() only ever issues GETs, to a fixed set of
        # paths this file itself constructs, never to a path or method
        # derived from the request path's own structure.
        def _blocks(self, qs: dict) -> None:
            before = qs.get("before", [None])[0]
            limit = qs.get("limit", ["20"])[0]
            if before is not None and not re.fullmatch(r"\d{1,18}", before):
                self._json(400, {"error": "before debe ser un número."})
                return
            if not re.fullmatch(r"\d{1,3}", limit) or not (1 <= int(limit) <= 100):
                self._json(400, {"error": "limit debe ser un número entre 1 y 100."})
                return
            path = f"/blocks?count={limit}"
            if before is not None:
                path += f"&from_height={before}"
            try:
                self._json(200, rpc_get(path))
            except OSError:
                self._json(502, {"error": "El nodo semilla no respondió."})

        def _block(self, qs: dict) -> None:
            height = qs.get("height", [None])[0]
            block_hash = qs.get("hash", [None])[0]
            if height is not None:
                if not re.fullmatch(r"\d{1,18}", height):
                    self._json(400, {"error": "height debe ser un número."})
                    return
                path = f"/block?height={height}"
            elif block_hash is not None:
                if not re.fullmatch(r"[0-9a-fA-F]{64}", block_hash):
                    self._json(400, {"error": "hash debe ser 64 caracteres hexadecimales."})
                    return
                path = f"/block?hash={block_hash}"
            else:
                self._json(400, {"error": "falta height o hash."})
                return
            try:
                result = rpc_get(path)
            except urllib.error.HTTPError as e:
                self._json(404 if e.code == 404 else 502, {"error": "Bloque no encontrado."})
                return
            except OSError:
                self._json(502, {"error": "El nodo semilla no respondió."})
                return
            self._json(200, result)

        def _tx(self, qs: dict) -> None:
            txid = qs.get("txid", [None])[0]
            if not txid or not re.fullmatch(r"[0-9a-fA-F]{64}", txid):
                self._json(400, {"error": "txid debe ser 64 caracteres hexadecimales."})
                return
            try:
                result = rpc_get(f"/tx?txid={txid}")
            except urllib.error.HTTPError as e:
                self._json(404 if e.code == 404 else 502, {"error": "Transacción no encontrada."})
                return
            except OSError:
                self._json(502, {"error": "El nodo semilla no respondió."})
                return
            self._json(200, result)

    return Handler


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rpc", required=True, help="base URL of a node's RPC, e.g. http://127.0.0.1:19902")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8090)
    ap.add_argument("--network-profile", default="mainnet",
                     help="network profile to decode addresses against (sets the address version byte).")
    args = ap.parse_args()
    params.apply_network_profile(args.network_profile)
    with ThreadingHTTPServer((args.host, args.port), make_handler(args.rpc)) as server:
        print(f"public read-only API for {args.rpc} listening on {args.host}:{args.port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()

"""Public JSON API for a running SixCoin node, meant to sit on an
internet-facing host (unlike rpc.py, which binds to 127.0.0.1 only) so
the public website's pages can show live network status and an address's
balance without the visitor installing or running anything locally.

Read-only by default, the same way scripts/explorer.py is: every GET
route below only ever touches whatever the target node's own RPC
(rpc.py) already exposes over GET (/info, /balance, /utxos) -- never
node.mine_blocks or anything that could mint a block.

The one write route, POST /api/submit_tx (added for the browser wallet's
client-side hybrid post-quantum send feature -- see docs/wallet.html and
docs/VAULT_FORMAT_SPEC.md's sibling docs), is a narrow, validated forward
of an ALREADY-SIGNED transaction to the node's own /submit_tx. It never
constructs, signs or chooses a transaction itself, and it enforces no
consensus rule of its own -- node.accept_transaction (via rpc.py) is the
only place a submitted transaction is ever actually validated, exactly as
for the CLI wallet. This route exists purely so a transaction signed
entirely client-side (classical secp256k1 signature, plus a real,
address-bound ML-DSA signature for a p2pkh_hybrid output) has a public
path onto the network without the sender running their own node. It is
rate-limited separately and more strictly than the read routes below,
since broadcasting is the one action here with any resource cost on the
node/mempool side, and a public anonymous write endpoint is new attack
surface that a public anonymous read endpoint is not.

Usage:
  python scripts/public_api.py --rpc http://127.0.0.1:19902 --host 0.0.0.0 --port 8090
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import urllib.error
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from sixcoin import crypto, params  # noqa: E402

# Simple fixed-window per-IP rate limit: a public anonymous endpoint on a
# small VM should not be able to run up a bill or peg the CPU just because
# one client hammers it.
RATE_LIMIT = 60  # requests
RATE_WINDOW = 60.0  # seconds
_hits: dict[str, list[float]] = {}

# A stricter, separate limit for the one write route (submit_tx): a real
# sender broadcasts a handful of transactions a minute at most, and this
# bound is what keeps a single abusive client from using this public,
# anonymous endpoint to flood the node's mempool.
SUBMIT_RATE_LIMIT = 10  # requests
SUBMIT_RATE_WINDOW = 60.0  # seconds
_submit_hits: dict[str, list[float]] = {}

# A global (all-IPs-combined) ceiling for submit_tx, on top of the
# per-IP one above: the per-IP limit alone does nothing against a
# distributed flood from many different source addresses, and this is
# the one write route where that matters (it does real work on the node:
# full signature + consensus verification per attempt).
GLOBAL_SUBMIT_RATE_LIMIT = 120  # requests
GLOBAL_SUBMIT_RATE_WINDOW = 60.0  # seconds
_global_submit_hits: list[float] = []

# A signed transaction this format ever legitimately produces is a few KB
# at most (even a multi-input p2pkh_hybrid spend, with its ~1312-byte PQ
# pubkey and ~2420-byte ML-DSA signature per input); this cap is generous
# for that and far below rpc.py's own 1MB cap, so this edge process never
# has to buffer a large, obviously-not-a-real-transaction body before
# node.accept_transaction gets the chance to reject it properly anyway.
MAX_SUBMIT_BODY_BYTES = 131072  # 128 KiB

# Bounds how much of an early-rejected request's body this process will
# read-and-discard before closing the connection (see Handler._reject).
# Generous relative to MAX_SUBMIT_BODY_BYTES so any body a real client
# could plausibly send gets drained cleanly, but still bounded: draining
# an attacker-claimed multi-gigabyte Content-Length would make the drain
# itself a DoS vector, so above this cap the connection is simply closed
# with whatever bytes are unread -- a less graceful close for a payload
# that was never going to be accepted anyway.
DRAIN_CAP_BYTES = MAX_SUBMIT_BODY_BYTES * 4

# Bounds how many submit_tx forwards can be in flight at once, so a burst
# of legitimate-looking requests (within the rate limits above, but still
# many) can't pile up concurrent full-verification calls against the node
# and exhaust this process's own threads/memory. A request that can't get
# a slot fails fast (503) instead of queuing indefinitely.
MAX_CONCURRENT_SUBMITS = 8
_submit_semaphore = threading.BoundedSemaphore(MAX_CONCURRENT_SUBMITS)

# --- circuit breaker --------------------------------------------------
# Manual kill-switch: an operator creates this file (empty content is
# fine) to immediately disable submit_tx, no restart or redeploy needed,
# and deletes it to re-enable. Checked fresh on every request.
KILL_SWITCH_PATH = Path(__file__).resolve().parent / "submit_tx.disabled"

# Automatic trip: if submit_tx sees a burst of failures (bad signatures,
# malformed bodies, node-side rejections -- anything that isn't a clean
# 200) within a short window, that is either an attack or a broken client
# hammering the endpoint either way, worth a cooldown rather than letting
# the node keep paying full verification cost per attempt. This does not
# replace the node's own validation (verify_transaction/mempool.accept
# still do that in full for every attempt that does reach them); it only
# bounds how much *wasted* verification work a bad actor can cause here.
BREAKER_FAILURE_THRESHOLD = 20  # failures
BREAKER_WINDOW = 60.0  # seconds
BREAKER_COOLDOWN = 120.0  # seconds
_breaker_lock = threading.Lock()
_breaker_failures: list[float] = []
_breaker_tripped_until = 0.0


def _record_submit_failure() -> None:
    global _breaker_tripped_until
    now = time.monotonic()
    with _breaker_lock:
        _breaker_failures[:] = [t for t in _breaker_failures if now - t < BREAKER_WINDOW]
        _breaker_failures.append(now)
        if len(_breaker_failures) >= BREAKER_FAILURE_THRESHOLD:
            _breaker_tripped_until = now + BREAKER_COOLDOWN
            _breaker_failures.clear()


def _breaker_is_tripped() -> bool:
    return time.monotonic() < _breaker_tripped_until


def _rate_limited(ip: str, hits: dict[str, list[float]] | None = None, limit: int = RATE_LIMIT, window: float = RATE_WINDOW) -> bool:
    store = hits if hits is not None else _hits
    now = time.monotonic()
    bucket = store.setdefault(ip, [])
    bucket[:] = [t for t in bucket if now - t < window]
    if len(bucket) >= limit:
        return True
    bucket.append(now)
    return False


def _global_rate_limited() -> bool:
    now = time.monotonic()
    _global_submit_hits[:] = [t for t in _global_submit_hits if now - t < GLOBAL_SUBMIT_RATE_WINDOW]
    if len(_global_submit_hits) >= GLOBAL_SUBMIT_RATE_LIMIT:
        return True
    _global_submit_hits.append(now)
    return False


def _log_submit(ip: str, outcome: str, detail: str = "") -> None:
    # Sanitized by construction: callers only ever pass a fixed outcome
    # label and, at most, a short node-side error STRING (never the
    # submitted transaction's own bytes/witness/signature data, and never
    # anything from request headers beyond the IP already logged
    # everywhere else in this process).
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    line = f"[{stamp}] submit_tx ip={ip} outcome={outcome}"
    if detail:
        line += f" detail={detail[:200]!r}"
    print(line, file=sys.stderr, flush=True)


def make_handler(rpc_base: str, allowed_origins: frozenset[str] = frozenset({"https://sixc.org"})):
    def rpc_get(path: str) -> dict:
        with urlopen(f"{rpc_base}{path}", timeout=10) as resp:
            return json.loads(resp.read())

    def rpc_post(path: str, obj: dict, timeout: float = 15.0) -> tuple[int, dict]:
        body = json.dumps(obj).encode("utf-8")
        req = Request(f"{rpc_base}{path}", data=body, method="POST", headers={"Content-Type": "application/json"})
        try:
            with urlopen(req, timeout=timeout) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read())
            except (json.JSONDecodeError, ValueError):
                return e.code, {"error": "unexpected response from node"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _origin_for_cors(self) -> str | None:
            origin = self.headers.get("Origin")
            return origin if origin in allowed_origins else None

        def _reject(self, code: int, obj: dict, *, restrict_cors: bool = False) -> None:
            """Like _json, but for a rejection sent before this handler has
            read the request's own body: drains (reads and discards) up to
            DRAIN_CAP_BYTES of it first. Without this, closing a connection
            that still has unread bytes sitting in the kernel's receive
            buffer can make the OS send a TCP RST instead of a clean FIN --
            which surfaces to an otherwise well-behaved client as a raw
            connection-abort error (reproduced on Windows as WinError 10053
            under load) instead of a readable error response, even though
            the server did send one. Reproduced via
            tests/test_block_explorer_api.py::test_submit_tx_rejects_an_oversized_body,
            which failed intermittently under CPU contention before this
            fix and now passes reliably because the client's full write is
            always drained before the server closes.
            """
            length_header = self.headers.get("Content-Length")
            try:
                length = int(length_header) if length_header is not None else -1
            except ValueError:
                length = -1
            if 0 <= length <= DRAIN_CAP_BYTES:
                try:
                    self.rfile.read(length)
                except OSError:
                    pass
            self._json(code, obj, restrict_cors=restrict_cors)

        def _json(self, code: int, obj: dict, *, restrict_cors: bool = False) -> None:
            body = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            if restrict_cors:
                allowed = self._origin_for_cors()
                if allowed:
                    self.send_header("Access-Control-Allow-Origin", allowed)
                    self.send_header("Vary", "Origin")
            else:
                self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self):
            parsed = urlsplit(self.path)
            self.send_response(204)
            if parsed.path == "/api/submit_tx":
                allowed = self._origin_for_cors()
                if allowed:
                    self.send_header("Access-Control-Allow-Origin", allowed)
                    self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
            else:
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

        def do_POST(self):
            parsed = urlsplit(self.path)
            if parsed.path != "/api/submit_tx":
                # _reject, not _json: this request may carry a body (any
                # POST to a wrong path) that nothing has read yet -- see
                # _reject's docstring for why an unread body can turn this
                # 404's connection close into a raw client-side abort
                # instead of a readable response.
                self._reject(404, {"error": "Ruta no encontrada."}, restrict_cors=True)
                return
            self._submit_tx()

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
                # Despite this field's original "for display, not spend
                # construction" intent, docs/wallet.html's buildAndSignTransaction
                # uses exactly this list to pick inputs -- so the old 100-entry
                # cap silently capped how much of a balance the web wallet
                # could ever actually send, with no warning, for any address
                # holding more than 100 UTXOs (routine for a continuously
                # solo-mining address, where every block reward is its own
                # UTXO). Bounded much higher instead of removed outright, to
                # keep a worst-case response size sane against an address
                # deliberately bloated with many tiny UTXOs.
                info["utxos"] = utxos["utxos"][:20000]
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
                if e.code == 404:
                    # Not yet confirmed in a block. This public API has no
                    # mempool-inspection route of its own (mempool contents
                    # are node-internal, not part of the read surface this
                    # file exposes), so the wallet UI treats "not found"
                    # right after a successful submit_tx as "pending" and
                    # keeps polling -- see docs/wallet.html's send-status flow.
                    self._json(404, {"error": "Transacción no encontrada o aún pendiente en el mempool."})
                else:
                    self._json(502, {"error": "El nodo semilla no respondió."})
                return
            except OSError:
                self._json(502, {"error": "El nodo semilla no respondió."})
                return
            try:
                tip_height = rpc_get("/info").get("tip_height")
                if isinstance(tip_height, int):
                    result["confirmations"] = max(0, tip_height - result["height"] + 1)
            except OSError:
                pass  # confirmations is a convenience field; omitting it is not an error
            self._json(200, result)

        # --- write route: broadcast an already-signed transaction -------
        # See the module docstring for what this route does and does not
        # do. It never signs, builds or chooses a transaction; it only
        # forwards one, after edge-layer hardening (kill switch, circuit
        # breaker, rate limits, concurrency bound, size cap) that has
        # nothing to do with whether the transaction itself is valid --
        # node.accept_transaction (reached via rpc_post's call to the
        # node's own /submit_tx) is the sole authority on that.
        def _submit_tx(self) -> None:
            ip = self.client_address[0]

            if KILL_SWITCH_PATH.exists():
                self._reject(503, {"error": "El envío de transacciones está temporalmente deshabilitado por mantenimiento."}, restrict_cors=True)
                return
            if _breaker_is_tripped():
                self._reject(503, {"error": "El servicio de envío está pausado temporalmente por una ráfaga de errores. Probá de nuevo en unos minutos."}, restrict_cors=True)
                return
            if _global_rate_limited():
                self._reject(429, {"error": "El servicio de envío está saturado. Probá de nuevo en unos instantes."}, restrict_cors=True)
                return
            if _rate_limited(ip, _submit_hits, SUBMIT_RATE_LIMIT, SUBMIT_RATE_WINDOW):
                self._reject(429, {"error": "Demasiadas transacciones enviadas desde esta dirección. Esperá un momento."}, restrict_cors=True)
                return

            length_header = self.headers.get("Content-Length")
            try:
                length = int(length_header) if length_header is not None else -1
            except ValueError:
                length = -1
            if length < 0:
                self._reject(400, {"error": "Falta Content-Length."}, restrict_cors=True)
                return
            if length > MAX_SUBMIT_BODY_BYTES:
                self._reject(413, {"error": "La transacción es demasiado grande."}, restrict_cors=True)
                return
            raw = self.rfile.read(length)

            content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if content_type != "application/json":
                self._json(415, {"error": "Content-Type debe ser application/json."}, restrict_cors=True)
                return

            try:
                payload = json.loads(raw)
            except (json.JSONDecodeError, RecursionError, UnicodeDecodeError):
                _record_submit_failure()
                _log_submit(ip, "bad-json")
                self._json(400, {"error": "JSON inválido."}, restrict_cors=True)
                return
            if not isinstance(payload, dict) or not isinstance(payload.get("tx"), dict):
                _record_submit_failure()
                _log_submit(ip, "bad-shape")
                self._json(400, {"error": "El cuerpo debe tener la forma {\"tx\": {...}}."}, restrict_cors=True)
                return

            if not _submit_semaphore.acquire(blocking=False):
                self._json(503, {"error": "El servicio de envío está ocupado. Probá de nuevo en unos instantes."}, restrict_cors=True)
                return
            try:
                try:
                    status, result = rpc_post("/submit_tx", {"tx": payload["tx"]})
                except OSError:
                    _log_submit(ip, "node-unreachable")
                    self._json(502, {"error": "El nodo semilla no respondió."}, restrict_cors=True)
                    return
            finally:
                _submit_semaphore.release()

            if status == 200:
                _log_submit(ip, "accepted", result.get("txid", ""))
                self._json(200, result, restrict_cors=True)
            else:
                _record_submit_failure()
                _log_submit(ip, "rejected", result.get("error", ""))
                self._json(400, result, restrict_cors=True)

    return Handler


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rpc", required=True, help="base URL of a node's RPC, e.g. http://127.0.0.1:19902")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8090)
    ap.add_argument("--network-profile", default="mainnet",
                     help="network profile to decode addresses against (sets the address version byte).")
    ap.add_argument("--allowed-origin", action="append", default=None,
                     help="an origin (e.g. https://sixc.org) allowed to receive CORS headers for POST "
                          "/api/submit_tx; repeatable. Defaults to https://sixc.org. The GET read routes "
                          "are unaffected and stay open to any origin, as before.")
    args = ap.parse_args()
    params.apply_network_profile(args.network_profile)
    allowed_origins = frozenset(args.allowed_origin) if args.allowed_origin else frozenset({"https://sixc.org"})
    with ThreadingHTTPServer((args.host, args.port), make_handler(args.rpc, allowed_origins)) as server:
        print(f"public API for {args.rpc} listening on {args.host}:{args.port} "
              f"(submit_tx CORS allowed for: {', '.join(sorted(allowed_origins))})", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()

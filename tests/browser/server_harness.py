"""Isolated local test harness for docs/wallet.html's send/receive/hybrid-PQ
flows, used by this directory's Playwright CI test. Starts a real (but
throwaway, in-memory) node + local RPC + public_api, all on 127.0.0.1, with
submit_tx CORS restricted to the local docs server's own origin. Never
touches mainnet or any real funds/keys -- `params.apply_network_profile`
only affects this process's own in-memory Params instance.

Prints a single JSON line with connection info, then runs an HTTP control
server on CONTROL_PORT so the driving Playwright test can ask it to fund an
address / mine a block / mint a fresh address, without needing to reach into
node internals from JavaScript.

Usage: python tests/browser/server_harness.py
"""
from __future__ import annotations

import importlib.util
import json
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))
from sixcoin import crypto, params  # noqa: E402
from sixcoin.block import genesis_block  # noqa: E402
from sixcoin.node import Node  # noqa: E402
from sixcoin.rpc import run_rpc_server  # noqa: E402

SCRIPTS = PROJECT_ROOT / "scripts"
spec = importlib.util.spec_from_file_location("sixcoin_public_api", SCRIPTS / "public_api.py")
public_api = importlib.util.module_from_spec(spec)
spec.loader.exec_module(public_api)

RPC_PORT = _free_port()
API_PORT = _free_port()
CONTROL_PORT = _free_port()
DOCS_PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8793
DOCS_ORIGIN = f"http://127.0.0.1:{DOCS_PORT}"

params.apply_network_profile("mainnet")
miner_kp = crypto.KeyPair.generate()
target = params.target_from_bits(10)  # trivial PoW: this is a functional test, not a mining benchmark
genesis = genesis_block(miner_kp.address, target, params.GENESIS_TIMESTAMP)
node = Node("127.0.0.1", _free_port(), genesis, name="wallet-ci-node", require_hybrid_pq=True)  # matches the real deployed mainnet's policy
rpc_server = run_rpc_server(node, "127.0.0.1", RPC_PORT)
node.mine_blocks(params.COINBASE_MATURITY + 5, miner_kp.address)

api_server = public_api.ThreadingHTTPServer(
    ("127.0.0.1", API_PORT), public_api.make_handler(f"http://127.0.0.1:{RPC_PORT}", frozenset({DOCS_ORIGIN}))
)
threading.Thread(target=api_server.serve_forever, daemon=True).start()


class ControlHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        from urllib.parse import urlsplit, parse_qs
        parsed = urlsplit(self.path)
        qs = parse_qs(parsed.query)
        if parsed.path == "/fund":
            address = qs["address"][0]
            blocks = int(qs.get("blocks", ["1"])[0])
            node.mine_blocks(blocks, address)
            # mature the coinbase we just created so it's actually spendable,
            # not just visible in the total balance
            node.mine_blocks(params.COINBASE_MATURITY, miner_kp.address)
            self._json(200, {"tip_height": node.chain.tip_height})
        elif parsed.path == "/mine":
            address = qs.get("address", [miner_kp.address])[0]
            blocks = int(qs.get("blocks", ["1"])[0])
            node.mine_blocks(blocks, address)
            self._json(200, {"tip_height": node.chain.tip_height})
        elif parsed.path == "/newaddress":
            fresh = crypto.KeyPair.generate()
            self._json(200, {"address": fresh.address})
        elif parsed.path == "/stop":
            self._json(200, {"ok": True})
            threading.Thread(target=lambda: (api_server.shutdown(), rpc_server.shutdown())).start()
        else:
            self._json(404, {"error": "unknown"})


control = ThreadingHTTPServer(("127.0.0.1", CONTROL_PORT), ControlHandler)
print(json.dumps({
    "rpc_port": RPC_PORT, "api_port": API_PORT, "control_port": CONTROL_PORT,
    "miner_address": miner_kp.address, "tip_height": node.chain.tip_height,
}), flush=True)
control.serve_forever()

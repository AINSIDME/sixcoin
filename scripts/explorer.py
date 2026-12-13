"""A minimal, read-only block explorer for a running SixCoin node.

Structurally read-only: this module registers no POST handler and no
handler that calls any node method other than the read-only accessors
already used by rpc.py (node.chain.get_block/hash_at_height,
node.chain.utxo.snapshot/balance_of_address, node.info()). It never calls
node.mine_blocks, node.accept_transaction, or anything from sixcoin.wallet
-- there is no code path from an HTTP request into this process to moving
a coin or minting a block. tests/test_explorer.py asserts this directly
by enumerating the handler's registered routes and confirming none of
them is a POST.

Usage:
  python scripts/explorer.py --rpc http://127.0.0.1:19301 --host 127.0.0.1 --port 8080

It talks to a node only through that node's existing HTTP RPC (rpc.py) --
it never touches the node process directly -- so it can run on a totally
different machine from the node itself, pointed at the node's RPC address.
"""
from __future__ import annotations

import argparse
import html
import json
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


def _rpc_get(base: str, path: str) -> dict:
    with urllib.request.urlopen(f"{base}{path}", timeout=10) as r:
        return json.loads(r.read())


def _page(title: str, body: str) -> bytes:
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<style>
body {{ font-family: monospace; margin: 2em; background: #111; color: #ddd; }}
a {{ color: #6cf; }}
table {{ border-collapse: collapse; width: 100%; }}
td, th {{ border: 1px solid #333; padding: 4px 8px; text-align: left; }}
.pending {{ color: #f80; }}
</style></head>
<body>
<h2><a href="/">SixCoin explorer (read-only)</a></h2>
{body}
</body></html>""".encode("utf-8")


def make_handler(rpc_base: str):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _html(self, code: int, title: str, body: str) -> None:
            data = _page(title, body)
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            try:
                if parsed.path == "/":
                    self._render_index()
                elif parsed.path == "/block":
                    self._render_block(qs.get("height", [None])[0], qs.get("hash", [None])[0])
                elif parsed.path == "/address":
                    self._render_address(qs.get("hash160", [""])[0])
                else:
                    self._html(404, "not found", "<p>unknown page</p>")
            except Exception as e:  # never leak a stack trace to an HTTP client
                self._html(502, "error", f"<p class='pending'>could not reach node RPC: {html.escape(str(e))}</p>")

        # read-only renders below: every data access is a GET against the
        # node's own RPC (rpc.py), never a direct call into node internals.
        def _render_index(self) -> None:
            info = _rpc_get(rpc_base, "/info")
            rows = []
            tip = info["tip_height"]
            for h in range(tip, max(-1, tip - 20), -1):
                result = _rpc_get(rpc_base, f"/block?height={h}")
                block, block_hash = result["block"], result["hash"]
                ntx = len(block["txs"])
                reward = sum(o["value"] for o in block["txs"][0]["outputs"]) / 100_000_000
                rows.append(f"<tr><td><a href='/block?height={h}'>{h}</a></td>"
                            f"<td>{html.escape(block_hash)[:16]}...</td>"
                            f"<td>{ntx}</td><td>{reward:.8f}</td></tr>")
            body = f"""
<p>network profile: <b>{html.escape(info['network_profile'])}</b>
 (magic={html.escape(info['network_magic'])}) &middot;
 tip height: <b>{tip}</b> &middot; peers: {info['peers']} &middot; mempool: {info['mempool_size']}</p>
<p>Look up an address: <form action="/address" method="get">
<input name="hash160" placeholder="address hash160 (hex)"><input type="submit" value="Go"></form></p>
<table><tr><th>height</th><th>hash</th><th>txs</th><th>coinbase reward</th></tr>
{''.join(rows)}
</table>"""
            self._html(200, "SixCoin explorer", body)

        def _render_block(self, height, h) -> None:
            path = f"/block?height={height}" if height is not None else f"/block?hash={h}"
            result = _rpc_get(rpc_base, path)
            block, block_hash = result["block"], result["hash"]
            tx_rows = []
            for tx in block["txs"]:
                ins = len(tx.get("inputs", []))
                outs_total = sum(o["value"] for o in tx["outputs"]) / 100_000_000
                tx_rows.append(f"<tr><td>{ins} input(s)</td><td>{len(tx['outputs'])} output(s)</td>"
                                f"<td>{outs_total:.8f} total out</td></tr>")
            body = f"""
<p>height {block['height']} &middot; hash {html.escape(block_hash)[:16]}...
&middot; prev_hash {html.escape(block['prev_hash'])[:16]}...
&middot; timestamp {block['timestamp']}</p>
<table><tr><th>inputs</th><th>outputs</th><th>total value</th></tr>{''.join(tx_rows)}</table>
<p><a href="/block?height={block['height']-1}">&larr; previous block</a></p>"""
            self._html(200, f"block {block['height']}", body)

        def _render_address(self, hash160: str) -> None:
            if not hash160:
                self._html(200, "address", "<p>no address given</p>")
                return
            bal = _rpc_get(rpc_base, f"/balance?hash160={hash160}")["balance"]
            utxos = _rpc_get(rpc_base, f"/utxos?hash160={hash160}")["utxos"]
            rows = "".join(f"<tr><td>{html.escape(u['txid'])[:16]}...</td><td>{u['index']}</td>"
                            f"<td>{u['value'] / 100_000_000:.8f}</td></tr>" for u in utxos)
            body = f"""<p>hash160: {html.escape(hash160)}</p>
<p>balance: <b>{bal / 100_000_000:.8f} coins</b> ({bal} raw units)</p>
<table><tr><th>txid</th><th>index</th><th>value</th></tr>{rows}</table>"""
            self._html(200, "address", body)

    return Handler


def run_explorer(rpc_base: str, host: str, port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(rpc_base))
    import threading
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rpc", required=True, help="base URL of a node's RPC, e.g. http://127.0.0.1:19301")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8080)
    args = ap.parse_args()
    run_explorer(args.rpc, args.host, args.port)
    print(f"read-only explorer for {args.rpc} listening on http://{args.host}:{args.port}")
    import time
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

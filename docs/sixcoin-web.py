"""Serve the SixCoin wallet and run its node on the operator's own computer."""
from __future__ import annotations

import argparse
import json
import re
import secrets
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
LOOPBACK = "127.0.0.1"
STATIC = {
    "/": "index.html",
    "/index.html": "index.html",
    "/wallet.html": "wallet.html",
    "/mine.html": "mine.html",
    "/actualizaciones.html": "actualizaciones.html",
}


def peer_endpoint(value: object) -> tuple[str, int]:
    if not isinstance(value, str) or len(value) > 260:
        raise ValueError("Ingresá un host o una dirección IPv4 seguida del puerto.")
    host, separator, port_text = value.strip().rpartition(":")
    if not separator or not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", host):
        raise ValueError("Usá el formato host:puerto.")
    if not port_text.isascii() or not port_text.isdecimal():
        raise ValueError("El puerto del peer debe ser un número.")
    port = int(port_text)
    if not 1 <= port <= 65535:
        raise ValueError("El puerto del peer debe estar entre 1 y 65535.")
    return host, port


def make_handler(node, demo, version, decode_address, spendable, consensus_error, web_port, rust_rpc):
    expected_host = f"{LOOPBACK}:{web_port}"
    origin = f"http://{expected_host}"
    mining_lock = threading.Lock()
    connect_lock = threading.Lock()

    def can_mine():
        return demo or node.info()["peers"] > 0

    def mining_progress():
        # Whether *anything* is mining right now against either engine --
        # this node's own (e.g. a request from another tab) or the
        # separate Rust node (e.g. a standalone script like
        # continuous_mine.py) -- so any tab can show real activity even
        # when it didn't start it itself. hashes/elapsed_ms only come from
        # the Rust engine, which tracks live progress; the embedded Python
        # engine doesn't, so those stay null for it.
        if mining_lock.locked():
            return {"active": True, "engine": "python", "hashes": None, "elapsed_ms": None}
        try:
            with urlopen(rust_rpc.rstrip("/") + "/info", timeout=1) as resp:
                rust_info = json.loads(resp.read())
        except (URLError, ValueError, OSError):
            rust_info = {}
        if rust_info.get("mining"):
            return {"active": True, "engine": "rust",
                    "hashes": rust_info.get("mining_hashes"), "elapsed_ms": rust_info.get("mining_elapsed_ms")}
        return {"active": False, "engine": None, "hashes": None, "elapsed_ms": None}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def send_body(self, status, body, content_type):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, status, payload):
            self.send_body(status, json.dumps(payload, ensure_ascii=False).encode(), "application/json; charset=utf-8")

        def public_hash(self, value):
            if not isinstance(value, str) or not re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{26,45}", value):
                raise ValueError("La dirección pública no tiene un formato válido.")
            try:
                return decode_address(value).hex()
            except ValueError as exc:
                raise ValueError("La dirección pública no pertenece a esta red o es inválida.") from exc

        def same_host(self):
            if self.headers.get("Host") == expected_host:
                return True
            self.send_json(403, {"error": "Abrí el panel usando la dirección local que imprime el lanzador."})
            return False

        def do_GET(self):
            if not self.same_host():
                return
            parsed = urlsplit(self.path)
            if path := STATIC.get(parsed.path):
                page = HERE / path
                if page.is_file():
                    self.send_body(200, page.read_bytes(), "text/html; charset=utf-8")
                else:
                    self.send_json(404, {"error": "Actualizá tu copia del repositorio para abrir esta página."})
                return
            if parsed.path == "/api/config":
                self.send_json(200, {"app": "sixcoin-web", "demo": demo, "version": version})
                return
            if parsed.path != "/api/status":
                self.send_json(404, {"error": "Ruta no encontrada."})
                return
            address = parse_qs(parsed.query).get("address", [None])[0]
            data = node.info()
            if address is not None:
                try:
                    address_hash = self.public_hash(address)
                except ValueError as exc:
                    self.send_json(400, {"error": str(exc)})
                    return
                with node.lock:
                    data["balance"] = node.chain.utxo.balance_of_address(address_hash)
                    data["spendable"] = sum(output["value"] for output in spendable(node, address_hash))
            progress = mining_progress()
            data.update(demo=demo, can_mine=can_mine(), mining_active=progress["active"],
                        mining_engine=progress["engine"], mining_hashes=progress["hashes"],
                        mining_elapsed_ms=progress["elapsed_ms"])
            self.send_json(200, data)

        def do_POST(self):
            if not self.same_host():
                return
            if (self.headers.get("Origin") != origin or self.headers.get("X-SixCoin-Local") != "1"
                    or self.headers.get_content_type() != "application/json"):
                self.send_json(403, {"error": "Esta acción solo está disponible desde el panel local."})
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 1 <= size <= 512:
                    raise ValueError("Cuerpo inválido.")
                payload = json.loads(self.rfile.read(size))
                if not isinstance(payload, dict):
                    raise ValueError("Se esperaba un objeto JSON.")
            except (ValueError, UnicodeError):
                self.send_json(400, {"error": "Solicitud inválida."})
                return
            if self.path == "/api/peer" and not demo:
                try:
                    host, port = peer_endpoint(payload.get("peer"))
                except ValueError as exc:
                    self.send_json(400, {"error": str(exc)})
                    return
                if not connect_lock.acquire(blocking=False):
                    self.send_json(409, {"error": "Ya hay una conexión pendiente."})
                    return
                try:
                    peer = node.connect_peer(host, port)
                except OSError:
                    peer = None
                finally:
                    connect_lock.release()
                if peer is None:
                    self.send_json(502, {"error": "El peer no respondió. Revisá host y puerto."})
                    return
                self.send_json(200, {"ok": True})
                return
            if self.path != "/api/mine":
                self.send_json(404, {"error": "Ruta no encontrada."})
                return
            address = payload.get("address")
            try:
                self.public_hash(address)
            except ValueError as exc:
                self.send_json(400, {"error": str(exc)})
                return
            if not can_mine():
                self.send_json(409, {"error": "Conectá al menos un peer activo de mainnet antes de minar."})
                return
            if not mining_lock.acquire(blocking=False):
                self.send_json(409, {"error": "Ya hay un intento de minería en curso."})
                return
            try:
                if payload.get("engine") == "rust":
                    try:
                        req = Request(
                            rust_rpc.rstrip("/") + "/mine",
                            data=json.dumps({"blocks": 1, "address": address}).encode(),
                            headers={"Content-Type": "application/json"},
                            method="POST",
                        )
                        with urlopen(req, timeout=180) as resp:
                            rust_data = json.loads(resp.read())
                    except HTTPError as exc:
                        if exc.code == 409:
                            # Another miner (this same tab, another tab, or a
                            # standalone script like continuous_mine.py) already
                            # has an attempt running against this Rust node.
                            # Surface the same message the panel's own
                            # mining_lock uses, so the page's existing
                            # wait-and-retry logic handles it instead of
                            # erroring out and racing a second hashing attempt.
                            self.send_json(409, {"error": "Ya hay un intento de minería en curso."})
                        else:
                            self.send_json(502, {"error": f"El nodo Rust devolvió un error ({exc.code})."})
                        return
                    except URLError:
                        self.send_json(502, {"error": f"No se pudo contactar el nodo Rust en {rust_rpc}. ¿Está corriendo?"})
                        return
                    except ValueError:
                        self.send_json(502, {"error": "El nodo Rust no devolvió una respuesta válida."})
                        return
                    mined = rust_data.get("mined", [])
                else:
                    mined = node.mine_blocks(1, address, max_attempts_per_block=500_000)
            except (RuntimeError, ValueError, consensus_error) as exc:
                self.send_json(409, {"error": f"El intento se interrumpió: {exc}"})
                return
            finally:
                mining_lock.release()
            self.send_json(200, {"mined": mined})

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Ruta al repositorio SixCoin.")
    parser.add_argument("--port", type=int, default=18091, help="Puerto HTTP local.")
    parser.add_argument("--p2p-port", type=int, default=0,
                        help="Puerto P2P local. 0 permite al sistema elegir uno libre.")
    parser.add_argument("--chain-store", type=Path, help="Archivo local de la cadena de mainnet.")
    parser.add_argument("--demo", action="store_true", help="Demostración local aislada, sin mainnet.")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--peer", type=str, default="35.253.143.175:19901",
                        help="host:puerto de un peer mainnet al que conectarse automáticamente al arrancar. "
                             "Por defecto, el nodo semilla público del proyecto.")
    parser.add_argument("--rust-rpc", type=str, default="http://127.0.0.1:19912",
                        help="URL del RPC de un nodo SixCoin en Rust, usado solo si la página pide minar con 'engine: rust'.")
    parser.add_argument("--no-hybrid-pq", dest="hybrid_pq", action="store_false", default=True,
                        help="Desactiva la exigencia de firma híbrida poscuántica (ML-DSA) que el resto de la red "
                             "(nodo semilla, nodo de casa, nodo Rust) ya exige por defecto. No afecta a la minería, "
                             "solo a transacciones de envío.")
    options = parser.parse_args()

    repo = options.repo.resolve()
    if not (repo / "sixcoin" / "node.py").is_file():
        parser.error("Ejecutá este archivo desde la raíz del repositorio SixCoin o indicá --repo.")
    if not all((HERE / name).is_file() for name in ('index.html', 'wallet.html', 'mine.html')):
        parser.error("El lanzador y los dos archivos HTML deben estar en la misma carpeta.")
    sys.path.insert(0, str(repo))

    try:
        from sixcoin import crypto, params
        from sixcoin.block import Block, genesis_block
        from sixcoin.chainstate import ConsensusError
        from sixcoin.node import Node
        from sixcoin.rpc import spendable_utxos_for
    except ImportError as exc:
        parser.exit(1, f"Instalá las dependencias del repositorio primero: {exc}\n")

    params.apply_network_profile("local-dev" if options.demo else "mainnet")
    if options.demo:
        secret = crypto.KeyPair.generate()
        genesis = genesis_block(secret.address, params.target_from_bits(params.INITIAL_DIFFICULTY_BITS),
                                params.GENESIS_TIMESTAMP)
        del secret
        chain_store = None
    else:
        try:
            source = json.loads((repo / "network" / "mainnet_genesis.json").read_text())
            if source.get("network_profile") != "mainnet":
                raise ValueError("El perfil del génesis no es mainnet.")
            genesis = Block.from_dict(source["genesis"])
        except (OSError, KeyError, ValueError) as exc:
            parser.exit(1, f"No se pudo cargar el génesis oficial del repositorio: {exc}\n")
        chain_store = str(options.chain_store or repo / "chain-web-mainnet.json")

    web_port = options.port
    node = Node(LOOPBACK, 0 if options.demo else options.p2p_port, genesis, name="sixcoin-web",
                chain_store=chain_store, require_hybrid_pq=options.hybrid_pq)
    node.load_chain_store()
    handler = make_handler(node, options.demo, params.ADDRESS_VERSION_BYTE,
                           crypto.address_to_hash160, spendable_utxos_for, ConsensusError, web_port,
                           options.rust_rpc)
    with ThreadingHTTPServer((LOOPBACK, web_port), handler) as server:
        node.start()
        if options.peer and not options.demo:
            try:
                peer_host, peer_port = peer_endpoint(options.peer)
            except ValueError as exc:
                parser.exit(1, f"--peer inválido: {exc}\n")
            node.connect_peer_with_retry(peer_host, peer_port)
        try:
            url = f"http://{LOOPBACK}:{web_port}/wallet.html"
            print(f"Abrí {url}  |  Ctrl+C para cerrar el nodo", flush=True)
            if not options.no_browser:
                webbrowser.open(url)
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            node.stop()


if __name__ == "__main__":
    main()


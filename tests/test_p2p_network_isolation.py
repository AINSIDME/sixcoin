"""Two nodes on genuinely different networks must reject each other at the
P2P handshake, not just fail to exchange usable signatures later.

This needs two real, separate OS processes (not two Node objects in this
same interpreter): sixcoin/params.py's network profile is process-global
state (NETWORK_MAGIC, ADDRESS_VERSION_BYTE, etc. are module attributes
mutated in place by apply_network_profile()), so there is no way for one
Python process to genuinely "be" two different networks at once -- the
same way two real independent node operators would each run their own
process. See docs/TESTNET_V1_GUIDE.md and docs/EMISSION.md section 7 for
why local-dev and testnet-v1 are kept as separate, incompatible profiles.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable


def _run_cli(*args: str, cwd: Path = REPO_ROOT) -> str:
    result = subprocess.run([PY, "-m", "sixcoin.cli", *args], cwd=cwd,
                             capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, f"cli {args} failed:\n{result.stdout}\n{result.stderr}"
    return result.stdout.strip()


def _rpc_get(base: str, path: str, timeout: float = 5.0) -> dict:
    with urllib.request.urlopen(f"{base}{path}", timeout=timeout) as r:
        return json.loads(r.read())


def _wait_for_rpc(base: str, timeout: float = 10.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            _rpc_get(base, "/info")
            return
        except Exception:
            time.sleep(0.2)
    raise TimeoutError(f"node at {base} never became reachable")


def _free_port() -> int:
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_nodes_on_different_network_profiles_reject_each_other(tmp_path):
    local_addr = _run_cli("wallet-newaddress", "--wallet", str(tmp_path / "wa.json"),
                           "--network-profile", "local-dev")
    testnet_addr = _run_cli("wallet-newaddress", "--wallet", str(tmp_path / "wb.json"),
                             "--network-profile", "testnet-v1")

    genesis_local = tmp_path / "genesis_local.json"
    genesis_testnet = tmp_path / "genesis_testnet.json"
    _run_cli("genesis-init", "--address", local_addr, "--out", str(genesis_local),
              "--network-profile", "local-dev")
    _run_cli("genesis-init", "--address", testnet_addr, "--out", str(genesis_testnet),
              "--network-profile", "testnet-v1")

    port_a, rpc_a = _free_port(), _free_port()
    port_b, rpc_b = _free_port(), _free_port()
    base_a, base_b = f"http://127.0.0.1:{rpc_a}", f"http://127.0.0.1:{rpc_b}"

    proc_a = subprocess.Popen(
        [PY, "-m", "sixcoin.cli", "node", "--host", "127.0.0.1", "--port", str(port_a),
         "--rpc-host", "127.0.0.1", "--rpc-port", str(rpc_a), "--genesis", str(genesis_local), "--name", "iso-a"],
        cwd=REPO_ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        _wait_for_rpc(base_a)
        proc_b = subprocess.Popen(
            [PY, "-m", "sixcoin.cli", "node", "--host", "127.0.0.1", "--port", str(port_b),
             "--rpc-host", "127.0.0.1", "--rpc-port", str(rpc_b), "--genesis", str(genesis_testnet),
             "--name", "iso-b", "--peers", f"127.0.0.1:{port_a}"],
            cwd=REPO_ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            _wait_for_rpc(base_b)

            info_a = _rpc_get(base_a, "/info")
            info_b = _rpc_get(base_b, "/info")
            assert info_a["network_profile"] == "local-dev"
            assert info_b["network_profile"] == "testnet-v1"
            assert info_a["network_magic"] != info_b["network_magic"]

            # B's connect attempt to A will succeed at the TCP level (A is
            # genuinely listening) but must then be rejected at the "hello"
            # handshake by network_magic -- it must never settle into a
            # connected state, however briefly it was connected in between.
            time.sleep(4.0)
            assert _rpc_get(base_a, "/info")["peers"] == 0
            assert _rpc_get(base_b, "/info")["peers"] == 0
        finally:
            proc_b.terminate()
            try:
                proc_b.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc_b.kill()
    finally:
        proc_a.terminate()
        try:
            proc_a.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc_a.kill()

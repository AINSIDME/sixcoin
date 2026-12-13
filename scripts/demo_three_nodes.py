"""End-to-end demo: a genuinely separate-process, 3-node local SixCoin
network. Creates a shared genesis, launches three `sixcoin.cli node`
subprocesses peered to each other, creates two wallets, mines blocks,
transfers coins between them, and verifies all three nodes converge on the
same tip and the same balances -- each node computing that independently
from the blocks it received over the (real, loopback TCP) P2P protocol.

Usage: python scripts/demo_three_nodes.py
Exits non-zero and prints what failed if any step doesn't hold.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # so `from sixcoin import ...` works regardless of cwd
PY = sys.executable
WORKDIR = ROOT / "demo_run"


def rpc_get(base, path):
    with urllib.request.urlopen(f"{base}{path}", timeout=10) as r:
        return json.loads(r.read())


def rpc_post(base, path, payload):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(f"{base}{path}", data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def run_cli(*args) -> str:
    result = subprocess.run([PY, "-m", "sixcoin.cli", *args], cwd=ROOT, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"cli {args} failed:\n{result.stdout}\n{result.stderr}")
    return result.stdout.strip()


def wait_for_rpc(base, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            rpc_get(base, "/info")
            return
        except Exception:
            time.sleep(0.2)
    raise TimeoutError(f"node at {base} never became reachable")


def wait_until(predicate, timeout=20.0, interval=0.3, description="condition"):
    deadline = time.time() + timeout
    last_exc = None
    while time.time() < deadline:
        try:
            if predicate():
                return
        except Exception as e:
            last_exc = e
        time.sleep(interval)
    raise TimeoutError(f"timed out waiting for: {description} (last error: {last_exc})")


def main() -> int:
    log_lines = []

    def log(msg):
        print(msg)
        log_lines.append(msg)

    WORKDIR.mkdir(exist_ok=True)
    for f in WORKDIR.glob("*"):
        f.unlink()

    log("=== 1. Wallets and genesis ===")
    wallet_a = str(WORKDIR / "wallet_a.json")
    wallet_b = str(WORKDIR / "wallet_b.json")
    addr_a = run_cli("wallet-newaddress", "--wallet", wallet_a, "--label", "alice-mining")
    addr_b = run_cli("wallet-newaddress", "--wallet", wallet_b, "--label", "bob")
    log(f"alice (miner) address: {addr_a}")
    log(f"bob address:            {addr_b}")

    genesis_path = str(WORKDIR / "genesis.json")
    out = run_cli("genesis-init", "--address", addr_a, "--out", genesis_path)
    log(out)

    log("\n=== 2. Launching 3 node processes (real TCP, loopback) ===")
    ports = {"node1": (19201, 19301), "node2": (19202, 19302), "node3": (19203, 19303)}
    peers_for = {
        "node1": "127.0.0.1:19202,127.0.0.1:19203",
        "node2": "127.0.0.1:19201,127.0.0.1:19203",
        "node3": "127.0.0.1:19201,127.0.0.1:19202",
    }
    procs = {}
    logs = {}
    for name, (p2p_port, rpc_port) in ports.items():
        log_file = open(WORKDIR / f"{name}.log", "w")
        logs[name] = log_file
        proc = subprocess.Popen(
            [PY, "-m", "sixcoin.cli", "node",
             "--host", "127.0.0.1", "--port", str(p2p_port),
             "--rpc-host", "127.0.0.1", "--rpc-port", str(rpc_port),
             "--genesis", genesis_path, "--peers", peers_for[name], "--name", name],
            cwd=ROOT, stdout=log_file, stderr=subprocess.STDOUT,
        )
        procs[name] = proc

    bases = {name: f"http://127.0.0.1:{rpc}" for name, (_, rpc) in ports.items()}
    try:
        for name, base in bases.items():
            wait_for_rpc(base)
            log(f"{name} RPC reachable at {base}")

        log("\n=== 3. Mine blocks on node1 to mature alice's coinbase ===")
        from sixcoin import params
        mined = rpc_post(bases["node1"], "/mine", {"blocks": params.COINBASE_MATURITY + 2, "address": addr_a})
        log(f"node1 mined {len(mined['mined'])} blocks, tip height now {mined['tip_height']}")

        def all_converged(expected_height):
            heights = {n: rpc_get(b, "/info")["tip_height"] for n, b in bases.items()}
            hashes = {n: rpc_get(b, "/info")["tip_hash"] for n, b in bases.items()}
            log(f"  heights={heights} hashes={ {n: h[:10] for n, h in hashes.items()} }")
            return all(h == expected_height for h in heights.values()) and len(set(hashes.values())) == 1

        log("\n=== 4. Wait for node2 and node3 to sync via P2P ===")
        wait_until(lambda: all_converged(mined["tip_height"]), timeout=30, description="3-node convergence after mining")
        log("All 3 nodes converged on the same tip height and hash.")

        log("\n=== 5. Transfer from alice to bob, broadcast via node1 ===")
        result = run_cli("wallet-send", "--wallet", wallet_a, "--rpc", bases["node1"],
                          "--frm", addr_a, "--to", addr_b, "--amount", "500000000", "--fee", "1000", "--yes")
        log(result)

        log("\n=== 6. Mine a confirming block and wait for propagation ===")
        mined2 = rpc_post(bases["node1"], "/mine", {"blocks": 1, "address": addr_a})
        log(f"node1 mined block, tip height now {mined2['tip_height']}")
        wait_until(lambda: all_converged(mined2["tip_height"]), timeout=30, description="convergence after the transfer")

        log("\n=== 7. Independent balance check on all 3 nodes ===")
        from sixcoin import crypto
        hash160_b = crypto.address_to_hash160(addr_b).hex()
        for name, base in bases.items():
            bal = rpc_get(base, f"/balance?hash160={hash160_b}")["balance"]
            log(f"  {name}: bob's balance = {bal}")
            assert bal == 500000000, f"{name} disagrees on bob's balance: {bal}"
        log("All 3 nodes independently computed the same balance for bob.")

        log("\nDEMO PASSED")
        return 0
    finally:
        for name, proc in procs.items():
            proc.terminate()
        for name, proc in procs.items():
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        for f in logs.values():
            f.close()
        (WORKDIR / "TEST_RESULTS_transcript.txt").write_text("\n".join(log_lines))


if __name__ == "__main__":
    sys.exit(main())

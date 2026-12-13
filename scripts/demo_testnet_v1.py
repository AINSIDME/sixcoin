"""End-to-end demo of SixCoin's first public-testnet identity ("testnet-v1"):
two genuinely separate node processes, each in its own working directory
(simulating two independent operators), real loopback TCP P2P, chain
persistence, a transfer, a real process restart, and a read-only explorer
attached to one of them.

What this demonstrates, and what it explicitly does not:
  - Both operator directories are isolated (separate wallets, separate
    --chain-store files, separate working directories) -- only the
    genesis.json bytes and the P2P host:port are shared between them,
    exactly as two independent real operators would have to share them.
    The genesis is created ONCE by "operator A" and then copied byte-for-
    byte to "operator B" -- never regenerated -- because regenerating it
    would produce a different (and incompatible) genesis hash.
  - Both processes run on 127.0.0.1 on this one machine: this is NOT a
    test across two physical machines or network segments (different IP,
    NAT, firewalls, real internet latency). That remains explicitly
    PENDING -- see docs/TESTNET_V1_GUIDE.md.

Usage: python scripts/demo_testnet_v1.py
Exits non-zero and prints what failed if any step doesn't hold.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
PY = sys.executable
WORKDIR = ROOT / "testnet_v1_run"


def rpc_get(base, path):
    with urllib.request.urlopen(f"{base}{path}", timeout=10) as r:
        return json.loads(r.read())


def rpc_post(base, path, payload, timeout=600):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(f"{base}{path}", data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def run_cli(*args, cwd) -> str:
    result = subprocess.run([PY, "-m", "sixcoin.cli", *args], cwd=cwd, capture_output=True, text=True)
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


def wait_until(predicate, timeout=30.0, interval=0.3, description="condition"):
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


def mine_n_blocks(base, address, n, log, deadline_seconds=3600):
    """Mine `n` blocks and return once /info's tip_height genuinely reflects
    it -- ground truth, not the /mine HTTP response.

    The node's miner is single-threaded CPU work (sixcoin/miner.py) with no
    guaranteed upper bound on how long any one block takes, and real
    hardware is not always idle: a prior run of this script on this same
    machine timed out at the HTTP layer purely because two unrelated,
    forgotten background test processes were competing for CPU the whole
    time, not because of any consensus or RPC bug. A single blocking POST
    with a fixed client-side timeout is fragile to exactly that kind of
    variable load -- a real external operator would not lose their node's
    progress just because a monitoring request gave up, so this doesn't
    either: the /mine call for all `n` blocks runs in a background thread
    (its own very long timeout is just a safety net), while the main thread
    polls /info -- the same source of truth any operator or the explorer
    would use -- until the real tip height catches up.
    """
    start_height = rpc_get(base, "/info")["tip_height"]
    target_height = start_height + n
    error_box = []

    def _mine():
        try:
            rpc_post(base, "/mine", {"blocks": n, "address": address}, timeout=deadline_seconds)
        except Exception as e:
            error_box.append(e)  # non-fatal: the node keeps mining regardless; /info below is ground truth

    t = threading.Thread(target=_mine, daemon=True)
    t.start()

    last = [start_height]

    def _progress():
        h = rpc_get(base, "/info")["tip_height"]
        if h != last[0]:
            log(f"  tip_height={h} (+{h - start_height}/{n})")
            last[0] = h
        return h >= target_height

    wait_until(_progress, timeout=deadline_seconds, interval=5.0, description=f"{n} block(s) to be mined")
    if error_box:
        log(f"  (the /mine HTTP call itself raised {error_box[0]!r} -- harmless, ground truth above confirms "
            f"the blocks were mined anyway)")
    return rpc_get(base, "/info")


def start_node(name, workdir, p2p_port, rpc_port, genesis_path, peers, chain_store):
    log_file = open(workdir / f"{name}.log", "w")
    args = [PY, "-m", "sixcoin.cli", "node",
            "--host", "127.0.0.1", "--port", str(p2p_port),
            "--rpc-host", "127.0.0.1", "--rpc-port", str(rpc_port),
            "--genesis", genesis_path, "--chain-store", chain_store, "--name", name]
    if peers:
        args += ["--peers", peers]
    proc = subprocess.Popen(args, cwd=ROOT, stdout=log_file, stderr=subprocess.STDOUT)
    return proc, log_file


def stop(proc):
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


def main() -> int:
    log_lines = []

    def log(msg):
        print(msg)
        log_lines.append(msg)

    if WORKDIR.exists():
        shutil.rmtree(WORKDIR)
    op_a = WORKDIR / "operator_a"
    op_b = WORKDIR / "operator_b"
    op_a.mkdir(parents=True)
    op_b.mkdir(parents=True)

    log("=== 1. Operator A creates the wallet, then the ONE canonical testnet-v1 genesis ===")
    wallet_a = str(op_a / "wallet.json")
    addr_a = run_cli("wallet-newaddress", "--wallet", wallet_a, "--label", "operator-a",
                      "--network-profile", "testnet-v1", cwd=ROOT)
    log(f"operator A address (testnet-v1): {addr_a}")

    genesis_a = op_a / "genesis.json"
    out = run_cli("genesis-init", "--address", addr_a, "--out", str(genesis_a),
                   "--network-profile", "testnet-v1", cwd=ROOT)
    log(out)

    log("\n=== 2. Operator B receives the SAME genesis.json bytes (never regenerates it) ===")
    genesis_b = op_b / "genesis.json"
    shutil.copyfile(genesis_a, genesis_b)
    assert genesis_a.read_bytes() == genesis_b.read_bytes()
    log(f"copied {genesis_a} -> {genesis_b} byte-for-byte")

    wallet_b = str(op_b / "wallet.json")
    addr_b = run_cli("wallet-newaddress", "--wallet", wallet_b, "--label", "operator-b",
                      "--network-profile", "testnet-v1", cwd=ROOT)
    log(f"operator B address (testnet-v1): {addr_b}")

    log("\n=== 3. Launch two independent node processes, peered over loopback TCP ===")
    PORT_A, RPC_A = 19601, 19701
    PORT_B, RPC_B = 19602, 19702
    chain_store_a = str(op_a / "chain.json")
    chain_store_b = str(op_b / "chain.json")
    base_a, base_b = f"http://127.0.0.1:{RPC_A}", f"http://127.0.0.1:{RPC_B}"
    explorer_proc = None
    explorer_log = None
    # Operator A comes up first and is confirmed listening *before* operator
    # B starts. This used to be required: cli.py's cmd_node made exactly one
    # outbound connect attempt with no retry, so starting both at once (the
    # first version of this script did) raced that single attempt against
    # A's listener coming up and silently left them unconnected forever -- a
    # real bug this run caught, not a hypothetical one. cmd_node now calls
    # connect_peer_with_retry() (exponential backoff, see
    # sixcoin/p2p.py::P2PNode.connect_with_retry and
    # tests/test_p2p_resilience.py), so this strict ordering is no longer
    # strictly necessary -- kept anyway as cheap, explicit defense.
    proc_b, log_b = None, None
    proc_a, log_a = start_node("operator-a", op_a, PORT_A, RPC_A, str(genesis_a), "", chain_store_a)
    try:
        wait_for_rpc(base_a)
        log(f"operator A RPC reachable at {base_a}")
        proc_b, log_b = start_node("operator-b", op_b, PORT_B, RPC_B, str(genesis_b),
                                    f"127.0.0.1:{PORT_A}", chain_store_b)
        wait_for_rpc(base_b)
        log(f"operator B RPC reachable at {base_b}")
        info_a = rpc_get(base_a, "/info")
        assert info_a["network_profile"] == "testnet-v1"
        log(f"operator A node reports network_profile={info_a['network_profile']!r} magic={info_a['network_magic']!r}")

        log("\n=== 4. Operator A mines to mature its coinbase ===")
        from sixcoin import params
        n_blocks = params.NETWORK_PROFILES["testnet-v1"]["coinbase_maturity"] + 2
        mined = mine_n_blocks(base_a, addr_a, n_blocks, log)
        log(f"operator A mined to tip height {mined['tip_height']}")

        def converged(expected_height):
            ha, hb = rpc_get(base_a, "/info"), rpc_get(base_b, "/info")
            log(f"  A: height={ha['tip_height']} hash={ha['tip_hash'][:10]}  "
                f"B: height={hb['tip_height']} hash={hb['tip_hash'][:10]}")
            return ha["tip_height"] == hb["tip_height"] == expected_height and ha["tip_hash"] == hb["tip_hash"]

        log("\n=== 5. Wait for operator B to sync via P2P from operator A ===")
        wait_until(lambda: converged(mined["tip_height"]), description="2-operator convergence after mining")
        log("Both independent operators converged on the same tip height and hash.")

        log("\n=== 6. Transfer from operator A to operator B, broadcast via A's node ===")
        result = run_cli("wallet-send", "--wallet", wallet_a, "--rpc", base_a,
                          "--frm", addr_a, "--to", addr_b, "--amount", "500000000", "--fee", "1000",
                          "--network-profile", "testnet-v1", "--yes", cwd=ROOT)
        log(result)

        mined2 = mine_n_blocks(base_a, addr_a, 1, log)
        log(f"operator A mined confirming block, tip height now {mined2['tip_height']}")
        wait_until(lambda: converged(mined2["tip_height"]), description="convergence after the transfer")

        from sixcoin import crypto
        # This script's own process never ran under the testnet-v1 profile --
        # only the node/wallet subprocesses did, each in its own process.
        # address_to_hash160() reads params.ADDRESS_VERSION_BYTE at call time,
        # which defaults to local-dev's until this is called explicitly here.
        params.apply_network_profile("testnet-v1")
        hash160_b = crypto.address_to_hash160(addr_b).hex()
        bal_a_view = rpc_get(base_a, f"/balance?hash160={hash160_b}")["balance"]
        bal_b_view = rpc_get(base_b, f"/balance?hash160={hash160_b}")["balance"]
        log(f"operator B's balance, as seen by A's node: {bal_a_view}; by B's own node: {bal_b_view}")
        assert bal_a_view == bal_b_view == 500_000_000

        log("\n=== 7. Restart operator A's node process and confirm it recovers from --chain-store ===")
        height_before_restart = rpc_get(base_a, "/info")["tip_height"]
        stop(proc_a)
        log_a.close()
        wait_until(lambda: not _port_open(RPC_A), timeout=10, description="operator A RPC to actually stop")
        proc_a, log_a = start_node("operator-a", op_a, PORT_A, RPC_A, str(genesis_a),
                                    f"127.0.0.1:{PORT_B}", chain_store_a)
        wait_for_rpc(base_a)
        info_after = rpc_get(base_a, "/info")
        log(f"operator A restarted: tip_height before={height_before_restart} after={info_after['tip_height']}")
        assert info_after["tip_height"] == height_before_restart
        bal_after_restart = rpc_get(base_a, f"/balance?hash160={hash160_b}")["balance"]
        assert bal_after_restart == 500_000_000
        log("Balances survived a real process restart, recovered from disk and re-validated.")

        log("\n=== 8. Attach a read-only explorer to operator B's node ===")
        EXPLORER_PORT = 19801
        explorer_log = open(op_b / "explorer.log", "w")
        explorer_proc = subprocess.Popen(
            [PY, str(ROOT / "scripts" / "explorer.py"), "--rpc", base_b, "--host", "127.0.0.1", "--port", str(EXPLORER_PORT)],
            cwd=ROOT, stdout=explorer_log, stderr=subprocess.STDOUT,
        )
        explorer_base = f"http://127.0.0.1:{EXPLORER_PORT}"
        wait_until(lambda: urllib.request.urlopen(f"{explorer_base}/", timeout=3).status == 200,
                   description="explorer to come up")
        index_html = urllib.request.urlopen(f"{explorer_base}/").read().decode()
        assert "testnet-v1" in index_html
        addr_page = urllib.request.urlopen(f"{explorer_base}/address?hash160={hash160_b}").read().decode()
        assert "5.00000000 coins" in addr_page
        log("Read-only explorer served the correct network profile and operator B's balance.")

        log("\nDEMO PASSED")
        return 0
    finally:
        stop(proc_a)
        if proc_b:
            stop(proc_b)
        if explorer_proc:
            stop(explorer_proc)
        log_a.close()
        if log_b:
            log_b.close()
        if explorer_log:
            explorer_log.close()
        (WORKDIR / "TEST_RESULTS_transcript.txt").write_text("\n".join(log_lines))


def _port_open(port: int) -> bool:
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.3)
    try:
        s.connect(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


if __name__ == "__main__":
    sys.exit(main())

"""Real cross-machine test between two independent SixCoin node operators,
on two different computers -- not a simulation and not loopback TCP on one
machine, unlike scripts/demo_testnet_v1.py and scripts/demo_three_nodes.py.

This cannot be run end-to-end by one process: each operator runs their own
half, on their own machine, and the two halves talk to each other over a
real network connection. Coordinate out of band (chat, phone, sitting next
to each other) to: (1) copy operator A's genesis.json to operator B's
machine exactly once, byte-for-byte, never regenerated, and (2) exchange
each side's address/host/port as this script prints them.

What you need before running this:
  - Two machines that can run this repo's Python environment, reachable
    from each other over TCP on operator A's chosen P2P port. Simplest
    setups: both on the same LAN/Wi-Fi, or joined by a VPN/mesh network
    (e.g. Tailscale) that gives operator A a stable reachable address,
    or operator A's machine has a port forwarded through its router/
    firewall to the chosen P2P port.
  - A way to transfer one small file (genesis.json, a few hundred bytes)
    between the two machines once: email, a USB drive, a chat app, scp --
    anything. It only has to happen once, at the start.
  - Operator A's RPC port must stay unreachable from the public network --
    it has no authentication and includes /mine and /submit_tx. Only the
    P2P port needs to be reachable from operator B. This script always
    binds RPC to 127.0.0.1 and only exposes --p2p-host for the P2P port,
    enforcing this by construction (see start_node() below).

Usage, on operator A's machine:
    python scripts/cross_machine_test.py operator-a \\
        --workdir ./cross_machine_a --public-host <A's address reachable from B> \\
        --p2p-port 19601 --rpc-port 19711

  It prints operator A's deposit address, then the exact command operator
  B needs (with the host/port filled in), then mines to maturity, then
  waits for B to connect. Once connected, it pauses and asks you to paste
  in operator B's deposit address (read off operator B's own terminal) --
  or pass --send-to/--send-amount up front to skip the pause. It sends a
  confirmable transfer, restarts its own node process to prove recovery
  from --chain-store, and writes workdir/result.json.

Usage, on operator B's machine (after receiving genesis.json from A):
    python scripts/cross_machine_test.py operator-b \\
        --workdir ./cross_machine_b --genesis <path to the copied genesis.json> \\
        --peer-host <A's --public-host> --peer-port <A's --p2p-port> --rpc-port 19712

  It prints operator B's deposit address (give this to operator A), then
  waits to connect and sync, printing its own state as it changes. Once
  operator A tells you (out of band) that they've sent the transfer,
  restarted, and written their own result.json, press Enter here to record
  operator B's final state the same way (or pass --auto-finalize-after for
  an unattended/scripted run).

Once both sides have written result.json, copy either file to the other
machine (or both to a third machine) and run:
    python scripts/compare_cross_machine_results.py <a_result.json> <b_result.json>

Everything in this script was verified to work correctly as two processes
on loopback (127.0.0.1) before being described as "ready" -- that confirms
the automation logic itself, but NOT the things that only a real network
between two real machines can test (NAT, firewalls, real latency). Those
remain explicitly [PENDIENTE] until this script is actually run that way.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
PY = sys.executable

from sixcoin import crypto, params  # noqa: E402
from sixcoin.block import Block  # noqa: E402


def genesis_hash_of(genesis_path) -> str:
    return Block.from_dict(json.loads(Path(genesis_path).read_text())["genesis"]).block_hash()


def rpc_get(base, path):
    with urllib.request.urlopen(f"{base}{path}", timeout=10) as r:
        return json.loads(r.read())


def rpc_post(base, path, payload, timeout=600):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(f"{base}{path}", data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def run_cli(*args, cwd):
    result = subprocess.run([PY, "-m", "sixcoin.cli", *args], cwd=cwd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"cli {args} failed:\n{result.stdout}\n{result.stderr}")
    return result.stdout.strip()


def wait_for_rpc(base, timeout=20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            rpc_get(base, "/info")
            return
        except Exception:
            time.sleep(0.3)
    raise TimeoutError(f"node at {base} never became reachable")


def wait_until(predicate, timeout, interval, description, on_tick=None):
    deadline = time.time() + timeout
    last_exc = None
    while time.time() < deadline:
        try:
            if predicate():
                return
        except Exception as e:
            last_exc = e
        if on_tick:
            on_tick()
        time.sleep(interval)
    raise TimeoutError(f"timed out after {timeout}s waiting for: {description} (last error: {last_exc})")


def mine_n_blocks(base, address, n, log, deadline_seconds=3600):
    start_height = rpc_get(base, "/info")["tip_height"]
    target_height = start_height + n
    import threading
    error_box = []

    def _mine():
        try:
            rpc_post(base, "/mine", {"blocks": n, "address": address}, timeout=deadline_seconds)
        except Exception as e:
            error_box.append(e)

    t = threading.Thread(target=_mine, daemon=True)
    t.start()
    last = [start_height]

    def _progress():
        h = rpc_get(base, "/info")["tip_height"]
        if h != last[0]:
            log(f"  tip_height={h} (+{h - start_height}/{n})")
            last[0] = h
        return h >= target_height

    wait_until(_progress, timeout=deadline_seconds, interval=3.0, description=f"{n} block(s) to be mined")
    if error_box:
        log(f"  (the /mine HTTP call itself raised {error_box[0]!r} -- harmless, the polled height above "
            f"confirms the blocks were mined anyway)")
    return rpc_get(base, "/info")


def start_node(name, workdir, p2p_host, p2p_port, rpc_port, genesis_path, peers, chain_store, network_profile):
    log_path = workdir / f"{name}.log"
    log_file = open(log_path, "w")
    args = [PY, "-m", "sixcoin.cli", "node",
            "--host", p2p_host, "--port", str(p2p_port),
            # RPC always stays on loopback, regardless of p2p_host -- it has
            # no authentication and includes /mine and /submit_tx.
            "--rpc-host", "127.0.0.1", "--rpc-port", str(rpc_port),
            "--genesis", str(genesis_path), "--chain-store", str(chain_store),
            "--network-profile", network_profile, "--name", name]
    if peers:
        args += ["--peers", peers]
    proc = subprocess.Popen(args, cwd=ROOT, stdout=log_file, stderr=subprocess.STDOUT)
    return proc, log_file, log_path


def stop(proc):
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


def cmd_operator_a(args) -> int:
    def log(msg):
        print(msg, flush=True)

    # wallet-newaddress/genesis-init below run in their own subprocess and
    # apply --network-profile themselves, but this process also calls
    # crypto.address_to_hash160() directly (below, on operator B's address) --
    # that decodes against whatever profile is active in *this* process,
    # which defaults to "local-dev" and was never changed, so it would raise
    # "invalid address version byte" on any other profile's address.
    params.apply_network_profile(args.network_profile)

    workdir = Path(args.workdir).resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    wallet = str(workdir / "wallet.json")
    genesis_path = workdir / "genesis.json"
    chain_store = str(workdir / "chain.json")
    rpc_base = f"http://127.0.0.1:{args.rpc_port}"

    log("=== Operator A: wallet + genesis ===")
    addr_a = run_cli("wallet-newaddress", "--wallet", wallet, "--label", "operator-a",
                      "--network-profile", args.network_profile, cwd=ROOT)
    log(f"operator A address: {addr_a}")
    out = run_cli("genesis-init", "--address", addr_a, "--out", str(genesis_path),
                   "--network-profile", args.network_profile, cwd=ROOT)
    log(out)
    log("")
    log(f"STEP 1 (manual, out of band): copy {genesis_path}")
    log(f"        to operator B's machine now. Never let B regenerate it.")
    log("")
    log("STEP 2 (operator B runs this on their machine, once they have the file above):")
    log(f"    python scripts/cross_machine_test.py operator-b \\")
    log(f"        --workdir <their workdir> --genesis <path to the copied genesis.json> \\")
    log(f"        --peer-host {args.public_host} --peer-port {args.p2p_port} --rpc-port <their rpc port>")
    log("")

    log("=== Starting operator A's node (P2P on %s:%s, RPC on 127.0.0.1:%s, never exposed) ===" %
        (args.p2p_host, args.p2p_port, args.rpc_port))
    proc, log_file, log_path = start_node("operator-a", workdir, args.p2p_host, args.p2p_port, args.rpc_port,
                                           genesis_path, "", chain_store, args.network_profile)
    try:
        wait_for_rpc(rpc_base)
        log(f"RPC reachable locally at {rpc_base} (node log: {log_path})")

        log("\n=== Mining to maturity ===")
        mine_n_blocks(rpc_base, addr_a, params.COINBASE_MATURITY + 1, log)

        log(f"\n=== Waiting up to {args.peer_timeout}s for operator B to connect ===")
        last_reminder = [0.0]

        def _remind():
            now = time.time()
            if now - last_reminder[0] > 20:
                log(f"  still waiting for a peer... operator B needs to be running against "
                    f"{args.public_host}:{args.p2p_port}")
                last_reminder[0] = now

        wait_until(lambda: rpc_get(rpc_base, "/info")["peers"] >= 1,
                   timeout=args.peer_timeout, interval=1.0, description="operator B to connect", on_tick=_remind)
        log("operator B connected.")

        send_to = args.send_to
        if not send_to:
            send_to = input("\nPaste operator B's deposit address (printed on their terminal): ").strip()
        send_amount = args.send_amount

        log(f"\n=== Sending {send_amount} to {send_to} ===")
        run_cli("wallet-send", "--wallet", wallet, "--rpc", rpc_base, "--frm", addr_a, "--to", send_to,
                "--amount", str(send_amount), "--yes", "--network-profile", args.network_profile, cwd=ROOT)
        mine_n_blocks(rpc_base, addr_a, 1, log)

        hash160_b = crypto.address_to_hash160(send_to).hex()
        balance_b = rpc_get(rpc_base, f"/balance?hash160={hash160_b}")["balance"]
        log(f"operator B's balance, as seen by A's node: {balance_b}")

        info_before = rpc_get(rpc_base, "/info")
        log(f"\n=== Restarting operator A's node process to confirm recovery from --chain-store ===")
        stop(proc)
        log_file.close()
        proc, log_file, log_path = start_node("operator-a-restarted", workdir, args.p2p_host, args.p2p_port,
                                               args.rpc_port, genesis_path, "", chain_store, args.network_profile)
        wait_for_rpc(rpc_base)
        info_after = rpc_get(rpc_base, "/info")
        log(f"tip_height before={info_before['tip_height']} after={info_after['tip_height']}")
        if info_before["tip_height"] != info_after["tip_height"] or info_before["tip_hash"] != info_after["tip_hash"]:
            log("FAIL: tip changed across restart -- recovery from --chain-store did not work")
            return 1

        result = {
            "role": "a",
            "genesis_hash": genesis_hash_of(genesis_path),
            "own_address": addr_a,
            "counterparty_address": send_to,
            "counterparty_balance_as_seen_by_me": balance_b,
            "tip_height": info_after["tip_height"],
            "tip_hash": info_after["tip_hash"],
        }
        (workdir / "result.json").write_text(json.dumps(result, indent=2))
        log(f"\nWrote {workdir / 'result.json'}")
        log("Copy this file next to operator B's result.json and run compare_cross_machine_results.py")
        log("\nTell operator B now (out of band) that you are done -- they are waiting on exactly this "
            "to record their own final state.")
        log("\nOPERATOR A SIDE: PASSED (pending operator B's own result and the comparison step)")
        return 0
    finally:
        stop(proc)
        log_file.close()


def cmd_operator_b(args) -> int:
    def log(msg):
        print(msg, flush=True)

    # see the matching comment in cmd_operator_a -- this process calls
    # crypto.address_to_hash160() directly on its own address below, which
    # needs the right profile active here, not just in the subprocess calls.
    params.apply_network_profile(args.network_profile)

    workdir = Path(args.workdir).resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    wallet = str(workdir / "wallet.json")
    genesis_path = Path(args.genesis).resolve()
    if not genesis_path.is_file():
        log(f"FAIL: genesis file not found at {genesis_path} -- copy it from operator A first")
        return 1
    chain_store = str(workdir / "chain.json")
    rpc_base = f"http://127.0.0.1:{args.rpc_port}"

    log("=== Operator B: wallet ===")
    addr_b = run_cli("wallet-newaddress", "--wallet", wallet, "--label", "operator-b",
                      "--network-profile", args.network_profile, cwd=ROOT)
    log(f"YOUR DEPOSIT ADDRESS (give this to operator A): {addr_b}")

    log(f"\n=== Starting operator B's node, peered against {args.peer_host}:{args.peer_port} ===")
    proc, log_file, log_path = start_node("operator-b", workdir, args.p2p_host, args.p2p_port, args.rpc_port,
                                           genesis_path, f"{args.peer_host}:{args.peer_port}", chain_store,
                                           args.network_profile)
    try:
        wait_for_rpc(rpc_base)
        log(f"RPC reachable locally at {rpc_base} (node log: {log_path})")

        log(f"\n=== Waiting up to {args.sync_timeout}s to connect to operator A ===")
        wait_until(lambda: rpc_get(rpc_base, "/info")["peers"] >= 1,
                   timeout=args.sync_timeout, interval=1.0, description="connecting to operator A")
        log("connected.")

        log("\n=== Watching sync progress (prints whenever the tip changes) ===")
        import threading
        done_event = threading.Event()

        def _wait_for_signal():
            if args.auto_finalize_after is not None:
                done_event.wait(args.auto_finalize_after)
            else:
                try:
                    input("\nPress Enter once operator A reports it has sent the transfer, restarted its "
                          "node, and written its own result.json (or just wait -- this times out on its "
                          f"own after {args.sync_timeout:.0f}s): ")
                except EOFError:
                    pass
            done_event.set()

        threading.Thread(target=_wait_for_signal, daemon=True).start()

        last_height = [-1]
        deadline = time.time() + args.sync_timeout
        while time.time() < deadline and not done_event.is_set():
            h = rpc_get(rpc_base, "/info")["tip_height"]
            if h != last_height[0]:
                log(f"  tip_height={h}")
                last_height[0] = h
            done_event.wait(1.0)
        if not done_event.is_set():
            log(f"(sync-timeout of {args.sync_timeout}s reached without a signal -- recording final state anyway)")

        info = rpc_get(rpc_base, "/info")
        hash160_b = crypto.address_to_hash160(addr_b).hex()
        own_balance = rpc_get(rpc_base, f"/balance?hash160={hash160_b}")["balance"]
        log(f"final state: tip_height={info['tip_height']} tip_hash={info['tip_hash']} own_balance={own_balance}")

        result = {
            "role": "b",
            "genesis_hash": genesis_hash_of(genesis_path),
            "own_address": addr_b,
            "own_balance": own_balance,
            "tip_height": info["tip_height"],
            "tip_hash": info["tip_hash"],
        }
        (workdir / "result.json").write_text(json.dumps(result, indent=2))
        log(f"\nWrote {workdir / 'result.json'}")
        log("Copy this file next to operator A's result.json and run compare_cross_machine_results.py")
        log("\nOPERATOR B SIDE: PASSED (pending operator A's own result and the comparison step)")
        return 0
    finally:
        stop(proc)
        log_file.close()


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="role", required=True)

    a = sub.add_parser("operator-a")
    a.add_argument("--workdir", required=True)
    a.add_argument("--public-host", required=True,
                   help="address operator B should connect to -- a LAN IP, a VPN/mesh address, or a "
                        "port-forwarded public IP; never just '0.0.0.0' or '127.0.0.1'")
    a.add_argument("--p2p-host", default="0.0.0.0", help="local bind address for the P2P listener")
    a.add_argument("--p2p-port", type=int, default=19601)
    a.add_argument("--rpc-port", type=int, default=19711)
    a.add_argument("--network-profile", default="testnet-v1", choices=sorted(params.NETWORK_PROFILES))
    a.add_argument("--peer-timeout", type=float, default=600.0)
    a.add_argument("--send-to", default=None, help="skip the interactive pause; pass operator B's address directly")
    a.add_argument("--send-amount", type=int, default=5 * params.COIN)
    a.set_defaults(func=cmd_operator_a)

    b = sub.add_parser("operator-b")
    b.add_argument("--workdir", required=True)
    b.add_argument("--genesis", required=True, help="path to the genesis.json copied from operator A")
    b.add_argument("--peer-host", required=True, help="operator A's --public-host")
    b.add_argument("--peer-port", type=int, required=True, help="operator A's --p2p-port")
    b.add_argument("--p2p-host", default="0.0.0.0")
    b.add_argument("--p2p-port", type=int, default=19602)
    b.add_argument("--rpc-port", type=int, default=19712)
    b.add_argument("--network-profile", default="testnet-v1", choices=sorted(params.NETWORK_PROFILES))
    b.add_argument("--sync-timeout", type=float, default=600.0)
    b.add_argument("--auto-finalize-after", type=float, default=None,
                   help="skip the interactive prompt and just wait this many seconds before recording "
                        "the final state -- for scripted/unattended runs; omit it for normal manual use")
    b.set_defaults(func=cmd_operator_b)

    args = p.parse_args()
    try:
        return args.func(args)
    except TimeoutError as e:
        print(f"FAIL: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())

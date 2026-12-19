"""Command-line entrypoint: `python -m sixcoin.cli <command> ...`

Subcommands:
  genesis-init   create a shared genesis.json for a local test network
  node           run a node (P2P + RPC) using a genesis.json
  wallet         newaddress / balance / send / mine, talking to a node's RPC
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

from . import crypto, params
from .block import Block, genesis_block
from .node import Node
from .rpc import run_rpc_server
from .wallet import (
    Wallet,
    WalletError,
    migrate_to_encrypted,
    prepare_send,
    approve_and_sign,
    parse_hybrid_descriptor,
    SpendableUTXO,
)


def _wallet_passphrase_for_open(passphrase_env: str | None, wallet_path: str) -> str | None:
    """Passphrase to use for opening/creating `wallet_path`, or None for a
    plain cleartext wallet. A named environment variable always wins (for
    scripted/non-interactive use -- never a bare --passphrase argument,
    which would leak into shell history and this process's argument
    list). Otherwise, prompts interactively (getpass: no echo) only if the
    file on disk is already encrypted, so creating a brand-new cleartext
    wallet is never unexpectedly forced to be interactive."""
    if passphrase_env:
        passphrase = os.environ.get(passphrase_env)
        if passphrase is None:
            raise SystemExit(f"environment variable {passphrase_env!r} is not set")
        return passphrase
    p = Path(wallet_path)
    if p.exists():
        try:
            raw = json.loads(p.read_text())
        except json.JSONDecodeError:
            return None
        if raw.get("encrypted"):
            return getpass.getpass(f"Passphrase for {wallet_path}: ")
    return None


def _rpc_get(base: str, path: str) -> dict:
    with urllib.request.urlopen(f"{base}{path}", timeout=10) as r:
        return json.loads(r.read())


def _rpc_post(base: str, path: str, payload: dict, timeout: int = 600) -> dict:
    data = json.dumps(payload).encode()
    req = urllib.request.Request(f"{base}{path}", data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def cmd_genesis_init(args: argparse.Namespace) -> None:
    params.apply_network_profile(args.network_profile)
    target = params.target_from_bits(params.INITIAL_DIFFICULTY_BITS)
    genesis = genesis_block(args.address, target, params.GENESIS_TIMESTAMP)
    Path(args.out).write_text(json.dumps({"genesis": genesis.to_dict(), "network_profile": args.network_profile}, indent=2))
    print(f"network profile: {args.network_profile} (magic={params.NETWORK_MAGIC!r})")
    print(f"genesis hash: {genesis.block_hash()}")
    print(f"wrote {args.out}")


def cmd_node(args: argparse.Namespace) -> None:
    gdata = json.loads(Path(args.genesis).read_text())
    profile = gdata.get("network_profile", args.network_profile)
    params.apply_network_profile(profile)
    genesis = Block.from_dict(gdata["genesis"])
    node = Node(args.host, args.port, genesis, require_hybrid_pq=args.hybrid_pq, name=args.name,
                chain_store=args.chain_store)
    if args.chain_store:
        loaded = node.load_chain_store()
        print(f"[{node.name}] loaded {loaded} block(s) from {args.chain_store}, tip height {node.chain.tip_height}")
    node.start()
    run_rpc_server(node, args.rpc_host, args.rpc_port)
    print(f"[{node.name}] network profile: {profile} (magic={params.NETWORK_MAGIC!r})")
    print(f"[{node.name}] p2p listening on {args.host}:{args.port}, rpc on {args.rpc_host}:{args.rpc_port}")
    print(f"[{node.name}] genesis {genesis.block_hash()[:16]}  tip height {node.chain.tip_height}")

    if args.peers:
        for p in args.peers.split(","):
            host, port = p.split(":")
            # Retries with backoff in a background thread instead of a single
            # one-shot attempt: two independent operators starting their
            # nodes close together will very often have one side try to
            # connect before the other's listener is up yet, which used to
            # fail silently and permanently (see docs/ROADMAP_PENDING.md).
            node.connect_peer_with_retry(host, int(port))
            print(f"[{node.name}] connecting to {p} (retrying with backoff until it succeeds or the node stops)")

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print(f"[{node.name}] shutting down")
        node.stop()


def cmd_wallet_newaddress(args: argparse.Namespace) -> None:
    params.apply_network_profile(args.network_profile)
    passphrase = _wallet_passphrase_for_open(args.passphrase_env, args.wallet)
    w = Wallet(args.wallet, passphrase=passphrase)
    addr = w.new_address(label=args.label or "", with_pq=not args.no_pq)
    print(addr)  # stdout carries exactly the address -- scripts rely on that; everything else goes to stderr
    if w.is_encrypted:
        print("note: this wallet file is passphrase-encrypted.", file=sys.stderr)
    else:
        print("note: this wallet file is NOT encrypted (cleartext private keys). "
              "Pass --passphrase-env NAME here next time to encrypt it from the moment "
              "it's created, or run 'wallet-encrypt' now to protect it.", file=sys.stderr)
    if args.no_pq:
        print("note: created with --no-pq -- this address cannot send anything on a "
              "network that requires hybrid signatures (mainnet does) until you run "
              "'wallet-addpq' for it first.", file=sys.stderr)
    else:
        print(f"hybrid receive descriptor (share this to receive genuinely PQ-bound funds): "
              f"{w.hybrid_receive_descriptor(addr)}", file=sys.stderr)


def cmd_wallet_addpq(args: argparse.Namespace) -> None:
    params.apply_network_profile(args.network_profile)
    passphrase = _wallet_passphrase_for_open(args.passphrase_env, args.wallet)
    w = Wallet(args.wallet, passphrase=passphrase)
    w.add_pq_key(args.address, label=args.label or "", force=args.force)
    print(f"attached a new ML-DSA keypair to {args.address}", file=sys.stderr)
    print("note: this only lets the address sign hybrid transactions at all -- for genuine "
          "post-quantum binding, share this address's hybrid receive descriptor with senders "
          "instead of the plain address:", file=sys.stderr)
    print(w.hybrid_receive_descriptor(args.address), file=sys.stderr)


def cmd_wallet_hybrid_address(args: argparse.Namespace) -> None:
    params.apply_network_profile(args.network_profile)
    passphrase = _wallet_passphrase_for_open(args.passphrase_env, args.wallet)
    w = Wallet(args.wallet, passphrase=passphrase)
    print(w.hybrid_receive_descriptor(args.address))


def cmd_wallet_balance(args: argparse.Namespace) -> None:
    params.apply_network_profile(args.network_profile)
    hash160 = crypto.address_to_hash160(args.address).hex()
    result = _rpc_get(args.rpc, f"/balance?hash160={hash160}")
    print(f"{result['balance']} ({result['balance'] / params.COIN:.8f} coins)")


def cmd_wallet_encrypt(args: argparse.Namespace) -> None:
    passphrase = os.environ.get(args.passphrase_env)
    if passphrase is None:
        raise SystemExit(f"environment variable {args.passphrase_env!r} is not set")
    backup = migrate_to_encrypted(args.wallet, passphrase, keep_cleartext_backup=not args.no_backup)
    print(f"{args.wallet} is now passphrase-encrypted")
    if backup:
        print(f"cleartext backup kept at {backup} -- delete it securely once you have "
              f"confirmed the new encrypted file opens with your passphrase")


def cmd_wallet_send(args: argparse.Namespace) -> None:
    params.apply_network_profile(args.network_profile)
    passphrase = _wallet_passphrase_for_open(args.passphrase_env, args.wallet)
    w = Wallet(args.wallet, passphrase=passphrase)
    from_hash160 = crypto.address_to_hash160(args.frm).hex()
    utxo_data = _rpc_get(args.rpc, f"/utxos?hash160={from_hash160}")["utxos"]
    available = [
        SpendableUTXO(u["txid"], u["index"], u["value"], args.frm, script_type=u.get("type", "p2pkh"))
        for u in utxo_data
    ]

    # A destination may be a plain address or a "sixc-hybrid:1:..." receive
    # descriptor (see Wallet.hybrid_receive_descriptor) -- detect which and
    # build a genuinely PQ-bound "p2pkh_hybrid" output for the latter.
    to_address, to_pq_pubkey = args.to, None
    if args.to.startswith("sixc-hybrid:"):
        try:
            to_address, to_pq_pubkey = parse_hybrid_descriptor(args.to)
        except WalletError as exc:
            raise SystemExit(f"error: {exc}")

    request = prepare_send(available, to_address, args.amount, args.fee, change_address=args.frm,
                            to_pq_pubkey=to_pq_pubkey)
    print("--- Review before approving ---")
    print(request.human_summary())
    print("--------------------------------")
    if not args.yes:
        answer = input("Sign and broadcast this exact transaction? [y/N] ")
        if answer.strip().lower() != "y":
            print("aborted")
            return

    try:
        tx = approve_and_sign(request, w, use_hybrid_pq=args.hybrid_pq)
    except WalletError as exc:
        raise SystemExit(f"error: {exc}")
    result = _rpc_post(args.rpc, "/submit_tx", {"tx": tx.to_dict()})
    print(f"broadcast txid {result.get('txid')} fee {result.get('fee')}")


def cmd_wallet_mine(args: argparse.Namespace) -> None:
    result = _rpc_post(args.rpc, "/mine", {"blocks": args.blocks, "address": args.address})
    print(f"mined {len(result['mined'])} block(s), tip height now {result['tip_height']}")


def cmd_node_info(args: argparse.Namespace) -> None:
    print(json.dumps(_rpc_get(args.rpc, "/info"), indent=2))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="sixcoin")
    sub = p.add_subparsers(dest="command", required=True)

    gi = sub.add_parser("genesis-init")
    gi.add_argument("--address", required=True)
    gi.add_argument("--out", default="genesis.json")
    gi.add_argument("--network-profile", default="local-dev", choices=sorted(params.NETWORK_PROFILES))
    gi.set_defaults(func=cmd_genesis_init)

    nd = sub.add_parser("node")
    nd.add_argument("--host", default="127.0.0.1")
    nd.add_argument("--port", type=int, required=True)
    nd.add_argument("--rpc-host", default="127.0.0.1")
    nd.add_argument("--rpc-port", type=int, required=True)
    nd.add_argument("--genesis", default="genesis.json")
    nd.add_argument("--peers", default="", help="comma-separated host:port list")
    nd.add_argument("--hybrid-pq", action="store_true")
    nd.add_argument("--name", default="")
    nd.add_argument("--chain-store", default=None,
                     help="path to persist the chain to disk; loaded (and re-validated) on startup if present")
    nd.add_argument("--network-profile", default="local-dev", choices=sorted(params.NETWORK_PROFILES),
                     help="used only if --genesis's file predates network_profile tagging")
    nd.set_defaults(func=cmd_node)

    ni = sub.add_parser("node-info")
    ni.add_argument("--rpc", required=True)
    ni.set_defaults(func=cmd_node_info)

    wa = sub.add_parser("wallet-newaddress")
    wa.add_argument("--wallet", required=True)
    wa.add_argument("--label", default="")
    wa.add_argument("--no-pq", action="store_true",
                     help="skip attaching a post-quantum (ML-DSA) key. By default every new address gets "
                          "one, so it can always send on a network that requires hybrid signatures "
                          "(mainnet does) without a separate 'wallet-addpq' step later.")
    wa.add_argument("--network-profile", default="local-dev", choices=sorted(params.NETWORK_PROFILES))
    wa.add_argument("--passphrase-env", default=None,
                     help="name of an env var holding the wallet passphrase -- set this to encrypt the "
                          "wallet from the moment it's created, instead of leaving it cleartext until a "
                          "later 'wallet-encrypt' call. Never pass a passphrase as a bare argument.")
    wa.set_defaults(func=cmd_wallet_newaddress)

    wp = sub.add_parser("wallet-addpq")
    wp.add_argument("--wallet", required=True)
    wp.add_argument("--address", required=True)
    wp.add_argument("--label", default="")
    wp.add_argument("--force", action="store_true",
                     help="overwrite an existing PQ key for this address. Refused by default: this would "
                          "permanently break spending any 'p2pkh_hybrid' funds already received under the "
                          "old key, which this wallet has no way to check for on its own.")
    wp.add_argument("--network-profile", default="local-dev", choices=sorted(params.NETWORK_PROFILES))
    wp.add_argument("--passphrase-env", default=None,
                     help="name of an env var holding the wallet passphrase -- never pass a passphrase as a bare argument")
    wp.set_defaults(func=cmd_wallet_addpq)

    wh = sub.add_parser("wallet-hybrid-address",
                         help="print the 'sixc-hybrid:1:...' receive descriptor for an address that already "
                              "has a PQ key -- share this (not the bare address) to receive genuinely "
                              "post-quantum-bound ('p2pkh_hybrid') funds")
    wh.add_argument("--wallet", required=True)
    wh.add_argument("--address", required=True)
    wh.add_argument("--network-profile", default="local-dev", choices=sorted(params.NETWORK_PROFILES))
    wh.add_argument("--passphrase-env", default=None,
                     help="name of an env var holding the wallet passphrase -- never pass a passphrase as a bare argument")
    wh.set_defaults(func=cmd_wallet_hybrid_address)

    wb = sub.add_parser("wallet-balance")
    wb.add_argument("--rpc", required=True)
    wb.add_argument("--address", required=True)
    wb.add_argument("--network-profile", default="local-dev", choices=sorted(params.NETWORK_PROFILES))
    wb.set_defaults(func=cmd_wallet_balance)

    we = sub.add_parser("wallet-encrypt")
    we.add_argument("--wallet", required=True)
    we.add_argument("--passphrase-env", required=True,
                     help="name of an env var holding the new passphrase -- never pass a passphrase as a bare argument")
    we.add_argument("--no-backup", action="store_true", help="skip writing a cleartext .bak copy first (not recommended)")
    we.set_defaults(func=cmd_wallet_encrypt)

    ws = sub.add_parser("wallet-send")
    ws.add_argument("--wallet", required=True)
    ws.add_argument("--rpc", required=True)
    ws.add_argument("--frm", required=True)
    ws.add_argument("--to", required=True,
                     help="a plain address, or a 'sixc-hybrid:1:<address>:<pq_pubkey_hex>' receive "
                          "descriptor (from 'wallet-hybrid-address') to send a genuinely PQ-bound "
                          "'p2pkh_hybrid' output instead of a plain one")
    ws.add_argument("--amount", type=int, required=True)
    ws.add_argument("--fee", type=int, default=0)
    ws.add_argument("--yes", action="store_true")
    ws.add_argument("--hybrid-pq", action="store_true")
    ws.add_argument("--network-profile", default="local-dev", choices=sorted(params.NETWORK_PROFILES))
    ws.add_argument("--passphrase-env", default=None,
                     help="name of an env var holding the wallet passphrase -- never pass a passphrase as a bare argument")
    ws.set_defaults(func=cmd_wallet_send)

    wm = sub.add_parser("wallet-mine")
    wm.add_argument("--rpc", required=True)
    wm.add_argument("--address", required=True)
    wm.add_argument("--blocks", type=int, default=1)
    wm.set_defaults(func=cmd_wallet_mine)

    return p


def main(argv=None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()

"""Independent Python-side supply reconciliation against a real,
persisted chain-store JSON file (the format `Node.load_chain_store`
reads, and `Node._persist_chain` writes -- e.g. a copy of the live
mainnet seed node's `seed_data/chain.json`).

Loads the real mainnet genesis from network/mainnet_genesis.json,
replays every stored block through the REAL consensus path
(`Blockchain.accept_block`, the same one P2P/mining use -- not a
shortcut that merely trusts the file), then reports:
  - total coinbase issuance (sum of every coinbase output ever mined)
  - total UTXO-set value (sum of every currently-unspent output)
  - whether they match exactly (they must: this chain has zero
    non-coinbase transactions so far, see docs/MONETARY_INTEGRITY_REPORT.md)
  - the maximum theoretical future supply, from the emission schedule

This script makes NO network calls and modifies nothing. It is read-only
diagnostic tooling, meant to be run against a snapshot already fetched
separately (e.g. via `gcloud compute scp`/`ssh ... cat seed_data/chain.json`).

Usage: python scripts/reconcile_supply.py <path-to-chain-store.json>
"""
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from sixcoin import params  # noqa: E402
from sixcoin.block import Block  # noqa: E402
from sixcoin.chainstate import Blockchain  # noqa: E402


def main(chain_store_path: str) -> None:
    params.apply_network_profile("mainnet")

    with open(REPO_ROOT / "network" / "mainnet_genesis.json", encoding="utf-8") as f:
        genesis_doc = json.load(f)
    genesis = Block.from_dict(genesis_doc["genesis"])

    chain = Blockchain(genesis)

    with open(chain_store_path, encoding="utf-8") as f:
        data = json.load(f)
    stored_blocks = data["blocks"]

    stored_genesis_hash = Block.from_dict(stored_blocks[0]).block_hash()
    assert stored_genesis_hash == genesis.block_hash(), (
        f"chain store genesis ({stored_genesis_hash[:16]}) does not match "
        f"network/mainnet_genesis.json ({genesis.block_hash()[:16]}) -- "
        "wrong file, or the official genesis itself diverged from what the "
        "live chain actually has on disk"
    )

    total_coinbase_issuance = 0
    for bd in stored_blocks:
        block = Block.from_dict(bd)
        if bd["height"] > 0:
            result = chain.accept_block(block)
            assert result in ("connected", "reorged", "accepted-side-branch", "duplicate"), (
                f"block at height {bd['height']} failed real consensus validation: {result}"
            )
        coinbase = block.txs[0]
        total_coinbase_issuance += coinbase.total_output_value()

    total_utxo_value = sum(entry.value for entry in chain.utxo.snapshot().values())

    max_future_supply = 0
    epoch = 0
    while True:
        s = params.subsidy_at_height(epoch * params.HALVING_INTERVAL)
        if s == 0:
            break
        max_future_supply += s * params.HALVING_INTERVAL
        epoch += 1

    result = {
        "tip_height": chain.tip_height,
        "tip_hash": chain.tip_hash,
        "blocks_replayed_through_real_consensus": len(stored_blocks) - 1,
        "total_coinbase_issuance_base_units": total_coinbase_issuance,
        "total_utxo_value_base_units": total_utxo_value,
        "issuance_equals_utxo_value": total_coinbase_issuance == total_utxo_value,
        "max_future_supply_base_units": max_future_supply,
        "max_future_supply_sixc": max_future_supply / params.COIN,
        "current_issuance_pct_of_max": (total_coinbase_issuance / max_future_supply) * 100,
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("usage: python scripts/reconcile_supply.py <path-to-chain-store.json>", file=sys.stderr)
        sys.exit(1)
    main(sys.argv[1])

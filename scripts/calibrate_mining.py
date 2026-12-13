"""Measure real mining throughput on this machine, in attempts/second.

Why this exists: sixcoin/miner.py recomputes the merkle root and
reserializes the block header on every nonce attempt (deliberately, see its
docstring -- this project optimizes for readable consensus code, not
hashrate), so raw SHA-256d benchmarks overstate real throughput. The
INITIAL_DIFFICULTY_BITS comment in sixcoin/params.py documents a prior
measurement (~99,000 attempts/sec) this script lets you reproduce or
re-check on different hardware -- useful before trusting any "average
block time" estimate for a given difficulty, since that estimate is only
as good as the attempts/sec number it is divided from.

Usage: python scripts/calibrate_mining.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sixcoin import params  # noqa: E402
from sixcoin.block import genesis_block  # noqa: E402
from sixcoin.chainstate import Blockchain  # noqa: E402

# Any valid address for the active profile; not spent from, only used to
# build a realistic coinbase output in the template being hashed.
DUMMY_LOCAL_DEV_ADDRESS = "SeJwUZHWR4ma7Kn4j3Dd1f8SrjqhgskkkU"


def measure(attempts: int = 300_000) -> float:
    params.apply_network_profile("local-dev")
    easy_target = params.target_from_bits(16)
    genesis = genesis_block(DUMMY_LOCAL_DEV_ADDRESS, easy_target, params.GENESIS_TIMESTAMP)
    chain = Blockchain(genesis)
    template = chain.build_block_template(1, [], DUMMY_LOCAL_DEV_ADDRESS)
    template.target = params.target_from_bits(256)  # never met -> meets_pow() always runs the full check

    start = time.time()
    for nonce in range(attempts):
        template.nonce = nonce
        template.meets_pow()
    elapsed = time.time() - start
    return attempts / elapsed


def main() -> int:
    rate = measure()
    print(f"measured {rate:.0f} meets_pow() attempts/sec on this machine "
          f"(merkle root + header serialization + sha256d, not raw hashing)")
    print("estimated average block time at each testnet-v1-relevant difficulty:")
    for bits in (16, 18, 19, 20, 21, 22):
        expected_attempts = 2 ** bits
        print(f"  bits={bits}: {expected_attempts:>10,} expected attempts -> ~{expected_attempts / rate:.1f}s/block")
    print("\nNote: this is CPU-bound and single-threaded (sixcoin/miner.py). Any other "
          "CPU-heavy process running concurrently (including a forgotten background test "
          "run) will slow real mining by a similar multiple -- see docs/ROADMAP_PENDING.md "
          "section 'Robustez de red hallada al construir la demo de testnet-v1'.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

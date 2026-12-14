"""Measures REAL aggregate mining throughput when N miner processes run
concurrently on this one machine, instead of assuming linear scaling
(N * single-process rate) like docs/MAINNET_READINESS.md's scenario table
does. This only measures same-machine CPU contention -- it says nothing
about network propagation or consensus effects between independent
machines, which require real external operators (see
docs/PUBLIC_TESTNET_OPERATOR_GUIDE.md) and cannot be measured here.

Usage: python scripts/calibrate_mining_concurrent.py
"""
from __future__ import annotations

import multiprocessing as mp
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sixcoin import params  # noqa: E402
from sixcoin.block import genesis_block  # noqa: E402
from sixcoin.chainstate import Blockchain  # noqa: E402

DUMMY_LOCAL_DEV_ADDRESS = "SeJwUZHWR4ma7Kn4j3Dd1f8SrjqhgskkkU"


def _worker(attempts: int) -> float:
    params.apply_network_profile("local-dev")
    easy_target = params.target_from_bits(16)
    genesis = genesis_block(DUMMY_LOCAL_DEV_ADDRESS, easy_target, params.GENESIS_TIMESTAMP)
    chain = Blockchain(genesis)
    template = chain.build_block_template(1, [], DUMMY_LOCAL_DEV_ADDRESS)
    template.target = params.target_from_bits(256)  # never met -> full check runs every time

    start = time.time()
    for nonce in range(attempts):
        template.nonce = nonce
        template.meets_pow()
    elapsed = time.time() - start
    return attempts / elapsed


def measure_concurrent(n_workers: int, attempts_per_worker: int = 200_000) -> tuple[float, list[float]]:
    wall_start = time.time()
    with mp.Pool(n_workers) as pool:
        rates = pool.map(_worker, [attempts_per_worker] * n_workers)
    wall_elapsed = time.time() - wall_start
    # Real aggregate throughput = total attempts actually done / real wall-clock
    # time taken to do them all concurrently (not the sum of each worker's own
    # rate, which would double-count contention already reflected in wall time).
    total_attempts = attempts_per_worker * n_workers
    aggregate_rate = total_attempts / wall_elapsed
    return aggregate_rate, rates


def main() -> int:
    cpus = os.cpu_count() or 1
    print(f"this machine reports {cpus} logical CPUs\n")
    baseline = None
    for n in (1, 2, 4, 8, min(16, cpus)):
        if n > cpus:
            continue
        aggregate_rate, per_worker_rates = measure_concurrent(n)
        if baseline is None:
            baseline = aggregate_rate
        naive_linear = baseline * n
        efficiency = aggregate_rate / naive_linear * 100 if naive_linear else 0
        avg_per_worker = sum(per_worker_rates) / len(per_worker_rates)
        print(f"n={n:>2} concurrent miner processes: "
              f"real aggregate = {aggregate_rate:,.0f} attempts/sec "
              f"(naive linear n*rate(1) would be {naive_linear:,.0f}, "
              f"efficiency {efficiency:.0f}%), "
              f"avg per-process rate = {avg_per_worker:,.0f}/sec")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

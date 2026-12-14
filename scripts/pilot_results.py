"""Aggregates closed-pilot operator result files (see
docs/PILOT_RESULT_SCHEMA.md) into a summary: how many operators completed
each step, where they got stuck, sync-time stats, reconnection-test pass
rate, and repeat-usage rate. Reads every *.json file in a directory (each
one an operator's self-reported result) -- this script does not collect
data itself, it only summarizes what operators already sent back.

Usage: python scripts/pilot_results.py --dir pilot_results/
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

STEPS = [
    "received_package", "verified_hashes", "installed_deps", "tests_passed",
    "node_started", "synced_with_network", "wallet_created", "mined_first_block",
    "sent_test_tx", "received_test_tx", "restarted_node", "balance_correct_after_restart",
]


def load_results(directory: Path) -> list[dict]:
    results = []
    for path in sorted(directory.glob("*.json")):
        data = json.loads(path.read_text())
        data["_source_file"] = path.name
        results.append(data)
    return results


def summarize(results: list[dict]) -> str:
    lines = []
    n = len(results)
    lines.append(f"{n} operator result file(s) loaded\n")
    if n == 0:
        lines.append("No results yet -- nothing to summarize.")
        return "\n".join(lines)

    lines.append("Step completion funnel (how many operators reached each step):")
    for step in STEPS:
        completed = sum(1 for r in results if r.get("steps", {}).get(step) is True)
        lines.append(f"  {step}: {completed}/{n}")

    blocked = [r for r in results if r.get("blocked_at")]
    lines.append(f"\nBlocked before finishing: {len(blocked)}/{n}")
    for r in blocked:
        lines.append(f"  {r.get('operator_id', r['_source_file'])}: stuck at "
                      f"'{r['blocked_at']}' -- {r.get('blocker_description', '(no description)')}")

    sync_times = [r["sync_seconds"] for r in results if r.get("sync_seconds") is not None]
    if sync_times:
        lines.append(f"\nSync time (seconds), n={len(sync_times)}: "
                      f"min={min(sync_times):.1f}, median={statistics.median(sync_times):.1f}, "
                      f"max={max(sync_times):.1f}")
    else:
        lines.append("\nSync time: no data yet")

    reconnect_tested = [r for r in results if r.get("reconnect_test", {}).get("disconnected")]
    reconnect_ok = [r for r in reconnect_tested if r["reconnect_test"].get("reconnected_automatically")]
    lines.append(f"\nReconnection tested by {len(reconnect_tested)}/{n} operators; "
                 f"{len(reconnect_ok)}/{len(reconnect_tested) or 1} reconnected automatically")

    reused = sum(1 for r in results if r.get("reused_network_again") is True)
    lines.append(f"\nReturned to use the network again (not just the first session): {reused}/{n}")

    blocks = [r.get("blocks_mined_by_me", 0) for r in results]
    total_blocks = sum(blocks)
    if total_blocks:
        lines.append(f"\nMining concentration (blocks found by each operator, out of {total_blocks} total):")
        for r, b in zip(results, blocks):
            pct = (b / total_blocks * 100) if total_blocks else 0
            lines.append(f"  {r.get('operator_id', r['_source_file'])}: {b} ({pct:.0f}%)")

    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="pilot_results")
    args = ap.parse_args()
    directory = Path(args.dir)
    if not directory.exists():
        print(f"{directory} does not exist yet -- no results to summarize.")
        return 0
    results = load_results(directory)
    print(summarize(results))
    return 0


if __name__ == "__main__":
    sys.exit(main())

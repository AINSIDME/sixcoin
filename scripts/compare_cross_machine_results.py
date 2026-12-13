"""Compare the result.json files written by operator-a and operator-b
(scripts/cross_machine_test.py) after a real cross-machine run, once both
files have been copied onto the same machine (or a third one).

Usage:
    python scripts/compare_cross_machine_results.py a_result.json b_result.json

Checks, independently of which file is passed first:
  - both sides used the same genesis (same genesis_hash)
  - both sides converged on the same tip (same tip_height and tip_hash)
  - operator A's own view of operator B's balance matches operator B's own
    view of its own balance -- the actual transfer, confirmed from both
    sides independently, not just "the chains match"

Prints PASS/FAIL in the same style as the other demo scripts in this
repo and exits non-zero on any mismatch.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 3:
        print(f"usage: {sys.argv[0]} <result_1.json> <result_2.json>")
        return 2

    results = [json.loads(Path(p).read_text()) for p in sys.argv[1:3]]
    by_role = {r["role"]: r for r in results}
    if set(by_role) != {"a", "b"}:
        print(f"FAIL: expected one 'a' result and one 'b' result, got roles {sorted(by_role)}")
        return 1
    a, b = by_role["a"], by_role["b"]

    failures = []
    if a["genesis_hash"] != b["genesis_hash"]:
        failures.append(f"genesis_hash mismatch: a={a['genesis_hash']} b={b['genesis_hash']}")
    if a["tip_height"] != b["tip_height"]:
        failures.append(f"tip_height mismatch: a={a['tip_height']} b={b['tip_height']}")
    if a["tip_hash"] != b["tip_hash"]:
        failures.append(f"tip_hash mismatch: a={a['tip_hash']} b={b['tip_hash']}")
    if a["counterparty_address"] != b["own_address"]:
        failures.append(f"address mismatch: a sent to {a['counterparty_address']!r}, "
                         f"b's own address is {b['own_address']!r}")
    if a["counterparty_balance_as_seen_by_me"] != b["own_balance"]:
        failures.append(f"balance mismatch: a sees b's balance as {a['counterparty_balance_as_seen_by_me']}, "
                         f"b sees its own balance as {b['own_balance']}")

    if failures:
        print("CROSS-MACHINE TEST FAILED:")
        for f in failures:
            print(f"  - {f}")
        return 1

    print(f"Both operators converged on tip_height={a['tip_height']} tip_hash={a['tip_hash']}")
    print(f"Operator B's balance ({b['own_balance']}) confirmed identically from both sides")
    print("CROSS-MACHINE TEST PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())

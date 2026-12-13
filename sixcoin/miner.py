"""A deliberately simple, single-threaded proof-of-work miner.

Not performance-optimized (merkle root is recomputed on every nonce attempt
rather than cached) -- this project's scope is demonstrating consensus
*rules*, not competing on hashrate. See docs/TEST_RESULTS.md for the
measured hashes/sec this gives on commodity hardware and what that implies
about honest local-network block times at the configured difficulty.
"""
from __future__ import annotations

from typing import Optional

from .block import Block


def mine(template: Block, max_attempts: int = 50_000_000) -> Optional[Block]:
    for nonce in range(max_attempts):
        template.nonce = nonce
        if template.meets_pow():
            return template
    return None

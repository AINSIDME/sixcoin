"""Block structure, Merkle tree and proof-of-work.

Merkle tree note: the classic Bitcoin merkle-tree implementation had a bug
(CVE-2012-2459) where duplicating the last hash on an odd-sized level let an
attacker create two different transaction sets with the same merkle root by
duplicating a transaction. We avoid it the same way Bitcoin Core eventually
did: block validation explicitly rejects any block containing a duplicate
txid (see chainstate.validate_block), independent of the merkle computation
itself.
"""
from __future__ import annotations

from dataclasses import dataclass

from . import crypto
from .serialize import canonical_bytes
from .transaction import Transaction


def merkle_root(txids: list[str]) -> str:
    if not txids:
        raise ValueError("cannot compute merkle root of zero transactions")
    level = [bytes.fromhex(t) for t in txids]
    if len(level) == 1:
        return level[0].hex()
    while len(level) > 1:
        if len(level) % 2 == 1:
            level.append(level[-1])
        level = [crypto.sha256d(level[i] + level[i + 1]) for i in range(0, len(level), 2)]
    return level[0].hex()


@dataclass
class Block:
    height: int
    prev_hash: str
    timestamp: int
    target: int
    nonce: int
    txs: list[Transaction]

    def merkle_root(self) -> str:
        return merkle_root([tx.txid() for tx in self.txs])

    def header_dict(self) -> dict:
        return {
            "height": self.height,
            "prev_hash": self.prev_hash,
            "timestamp": self.timestamp,
            "target": self.target,
            "nonce": self.nonce,
            "merkle_root": self.merkle_root(),
        }

    def block_hash(self) -> str:
        return crypto.sha256d(canonical_bytes(self.header_dict())).hex()

    def meets_pow(self) -> bool:
        return int(self.block_hash(), 16) <= self.target

    def chainwork(self) -> int:
        """Work contributed by this single block: ~2**256 / (target+1)."""
        return (1 << 256) // (self.target + 1)

    def serialized_size(self) -> int:
        return len(canonical_bytes(self.to_dict()))

    def to_dict(self) -> dict:
        return {
            "height": self.height,
            "prev_hash": self.prev_hash,
            "timestamp": self.timestamp,
            "target": self.target,
            "nonce": self.nonce,
            "txs": [tx.to_dict() for tx in self.txs],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Block":
        return cls(
            height=d["height"],
            prev_hash=d["prev_hash"],
            timestamp=d["timestamp"],
            target=d["target"],
            nonce=d["nonce"],
            txs=[Transaction.from_dict(t) for t in d["txs"]],
        )


def genesis_block(coinbase_address: str, target: int, timestamp: int) -> Block:
    from . import params
    from .transaction import Transaction

    coinbase = Transaction.new_coinbase(0, coinbase_address, params.subsidy_at_height(0), extra="genesis")
    return Block(
        height=0,
        prev_hash="0" * 64,
        timestamp=timestamp,
        target=target,
        nonce=params.GENESIS_NONCE,
        txs=[coinbase],
    )

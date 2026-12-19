"""The UTXO set: the authoritative record of which outputs are spendable.

Every node computes and checks this independently from the block data it
receives -- there is no shared/trusted state. This is what "cada nodo
verifica la politica de emision de forma independiente" means in practice:
subsidy_at_height() and the UTXO arithmetic below are pure functions any
node runs for itself.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .transaction import TxOut


@dataclass
class UTXOEntry:
    value: int
    script: dict
    height: int
    is_coinbase: bool


class UTXOSet:
    def __init__(self) -> None:
        self._entries: dict[tuple[str, int], UTXOEntry] = {}

    def get(self, txid: str, index: int) -> Optional[UTXOEntry]:
        return self._entries.get((txid, index))

    def add(self, txid: str, index: int, txout: TxOut, height: int, is_coinbase: bool) -> None:
        self._entries[(txid, index)] = UTXOEntry(
            value=txout.value, script=txout.script, height=height, is_coinbase=is_coinbase
        )

    def spend(self, txid: str, index: int) -> UTXOEntry:
        key = (txid, index)
        entry = self._entries.pop(key)
        return entry

    def contains(self, txid: str, index: int) -> bool:
        return (txid, index) in self._entries

    def snapshot(self) -> dict[tuple[str, int], UTXOEntry]:
        """Shallow copy, used to support undo-on-reorg."""
        return dict(self._entries)

    def restore(self, snapshot: dict[tuple[str, int], UTXOEntry]) -> None:
        self._entries = dict(snapshot)

    # "p2pkh_hybrid" shares "p2pkh"'s hash160 field (see transaction.py's
    # _p2pkh_hybrid_script), so it belongs to the same address for balance
    # purposes. Without this, funds sent to a genuinely PQ-bound address
    # would confirm on-chain but be invisible here and in spendable_utxos_for
    # (rpc.py) -- found while wiring up real p2pkh_hybrid sends/receives.
    _ADDRESS_SCRIPT_TYPES = frozenset({"p2pkh", "p2pkh_hybrid"})

    def balance_of_address(self, address_hash160_hex: str) -> int:
        total = 0
        for entry in self._entries.values():
            if entry.script.get("type") in self._ADDRESS_SCRIPT_TYPES and entry.script.get("hash160") == address_hash160_hex:
                total += entry.value
        return total

    def __len__(self) -> int:
        return len(self._entries)

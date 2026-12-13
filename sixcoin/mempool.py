"""Pending-transaction pool.

Validates every transaction before accepting it -- cheap structural checks
first, then full signature/UTXO verification -- and tracks which outpoints
it already spends so two conflicting (double-spending) transactions can
never both sit in the pool at once. This is also where a basic DoS limit
(MEMPOOL_MAX_TXS) lives: see docs/THREAT_MODEL.md section 3.
"""
from __future__ import annotations

from . import params
from .chainstate import Blockchain
from .transaction import Transaction, TxValidationError, verify_transaction


class MempoolRejectError(Exception):
    pass


class Mempool:
    def __init__(self, chain: Blockchain) -> None:
        self.chain = chain
        self.txs: dict[str, Transaction] = {}
        self._spent_outpoints: set[tuple[str, int]] = set()

    def __len__(self) -> int:
        return len(self.txs)

    def _lookup(self, txid: str, index: int):
        if (txid, index) in self._spent_outpoints:
            return None
        return self.chain.utxo.get(txid, index)

    def accept(self, tx: Transaction) -> int:
        if tx.is_coinbase():
            raise MempoolRejectError("coinbase transactions cannot enter the mempool directly")
        txid = tx.txid()
        if txid in self.txs:
            raise MempoolRejectError("already in mempool")
        if len(self.txs) >= params.MEMPOOL_MAX_TXS:
            raise MempoolRejectError("mempool full")
        try:
            fee = verify_transaction(tx, self._lookup, require_hybrid_pq=self.chain.require_hybrid_pq)
        except TxValidationError as e:
            raise MempoolRejectError(str(e)) from e
        for txin in tx.inputs:
            if txin.outpoint() in self._spent_outpoints:
                raise MempoolRejectError("conflicts with another mempool transaction (double-spend)")
        for txin in tx.inputs:
            self._spent_outpoints.add(txin.outpoint())
        self.txs[txid] = tx
        return fee

    def remove(self, txid: str) -> None:
        tx = self.txs.pop(txid, None)
        if tx is None:
            return
        for txin in tx.inputs:
            self._spent_outpoints.discard(txin.outpoint())

    def remove_confirmed(self, confirmed_txs: list[Transaction]) -> None:
        for tx in confirmed_txs:
            self.remove(tx.txid())

    def select_for_block(self, max_txs: int = params.MAX_BLOCK_TXS - 1) -> list[Transaction]:
        return list(self.txs.values())[:max_txs]

    def reject_conflicts_with(self, block_txs: list[Transaction]) -> None:
        """After a reorg, mempool txs that spent an outpoint now considered
        unconfirmed again are fine; but any mempool tx that conflicts with a
        newly-confirmed tx (same outpoint, different tx) must be dropped."""
        confirmed_outpoints = set()
        for tx in block_txs:
            for txin in tx.inputs:
                confirmed_outpoints.add(txin.outpoint())
        for txid in list(self.txs.keys()):
            tx = self.txs[txid]
            if any(txin.outpoint() in confirmed_outpoints for txin in tx.inputs):
                self.remove(txid)

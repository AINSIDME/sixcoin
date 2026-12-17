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
        # Security audit finding #12 (2026-12-17): this used to return
        # whatever chain.utxo.get() gave back, with no maturity check at
        # all -- unlike chainstate._validate_and_apply_txs's own lookup,
        # which rejects an immature coinbase output. That let a tx
        # spending a just-mined (not yet mature) coinbase output sit in
        # the mempool as "accepted," even though mine_blocks() would then
        # build a block template around it, waste the whole PoW attempt
        # when chain.accept_block() rejects that block for the exact same
        # maturity reason, and repeat forever: select_for_block() returns
        # txs in a fixed order, so a stuck immature-spend sitting early in
        # the pool blocks every tx behind it from ever being mined, not
        # just itself. A node also relays whatever its mempool accepts, so
        # this tx could reach and stall every other synced node's mining
        # too, not just the one that first accepted it. Reproduced
        # end-to-end in tests/test_security_audit.py
        # (test_finding12_...). Maturity is checked against the height the
        # *next* block would actually have (tip_height + 1), exactly
        # matching chainstate's own check at block-application time, so a
        # tx becomes mempool-eligible in precisely the same block it would
        # first be mineable in -- no earlier, no later.
        if (txid, index) in self._spent_outpoints:
            return None
        entry = self.chain.utxo.get(txid, index)
        if entry is None:
            return None
        if entry.is_coinbase and (self.chain.tip_height + 1 - entry.height) < params.COINBASE_MATURITY:
            return None
        return entry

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

    def select_for_block(
        self,
        max_txs: int = params.MAX_BLOCK_TXS - 1,
        max_bytes: int = params.MAX_BLOCK_SIZE_BYTES - params.COINBASE_RESERVED_BYTES,
    ) -> list[Transaction]:
        # Security audit finding #13 (2026-12-17): used to cap by count
        # alone. See params.COINBASE_RESERVED_BYTES's comment for why that
        # never actually bounded the assembled block's byte size. Stops
        # (does not skip-and-continue past) the first tx that would push
        # the running total over budget, keeping this a strict prefix of
        # mempool iteration order -- same selection policy as before, just
        # also bounded by bytes, not only by count.
        selected = []
        total_bytes = 0
        for tx in self.txs.values():
            if len(selected) >= max_txs:
                break
            tx_bytes = tx.serialized_size()
            if total_bytes + tx_bytes > max_bytes:
                break
            selected.append(tx)
            total_bytes += tx_bytes
        return selected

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

"""The consensus engine: block validation, the active chain, and reorgs.

Fork choice follows Bitcoin's rule exactly: the active chain is whichever
valid chain has the greatest cumulative proof-of-work ("chainwork"), not
whichever chain is longest or arrived first. reorganize_to() implements
this by disconnecting blocks down to the common ancestor and reconnecting
the winning branch, restoring the UTXO set at each step from recorded undo
data -- so a reorg can never silently corrupt balances.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional

from . import params
from .block import Block
from .transaction import Transaction, TxValidationError, validate_script_shape, verify_transaction
from .utxo import UTXOSet


class ConsensusError(Exception):
    pass


@dataclass
class BlockUndo:
    removed: list[tuple[tuple[str, int], object]]  # (outpoint, UTXOEntry) removed when connecting
    added: list[tuple[str, int]]  # outpoints created when connecting


@dataclass
class BlockRecord:
    block: Block
    height: int
    chainwork: int  # cumulative work from genesis through this block
    hash: str


class Blockchain:
    def __init__(self, genesis: Block, require_hybrid_pq: bool = params.HYBRID_PQ_REQUIRED_DEFAULT) -> None:
        self.require_hybrid_pq = require_hybrid_pq
        self.blocks: dict[str, BlockRecord] = {}
        self.active_chain: list[str] = []  # block hashes, genesis..tip
        self.utxo = UTXOSet()
        self._undo: dict[str, BlockUndo] = {}  # per block hash, valid only while that block is on active_chain
        self.invalid_blocks: set[str] = set()

        ghash = genesis.block_hash()
        self.blocks[ghash] = BlockRecord(block=genesis, height=0, chainwork=genesis.chainwork(), hash=ghash)
        self.active_chain.append(ghash)
        undo = self._apply_block(genesis, height=0)
        self._undo[ghash] = undo

    # ------------------------------------------------------------------
    @property
    def tip_hash(self) -> str:
        return self.active_chain[-1]

    @property
    def tip_height(self) -> int:
        return len(self.active_chain) - 1

    def tip_block(self) -> Block:
        return self.blocks[self.tip_hash].block

    def get_block(self, h: str) -> Optional[Block]:
        rec = self.blocks.get(h)
        return rec.block if rec else None

    def height_of(self, h: str) -> Optional[int]:
        rec = self.blocks.get(h)
        return rec.height if rec else None

    def hash_at_height(self, height: int) -> Optional[str]:
        if 0 <= height < len(self.active_chain):
            return self.active_chain[height]
        return None

    # ------------------------------------------------------------------
    def next_target(self, prev_record: BlockRecord) -> int:
        height = prev_record.height + 1
        if height % params.RETARGET_INTERVAL != 0:
            return prev_record.block.target
        # retarget: look back RETARGET_INTERVAL blocks on the chain prev_record belongs to
        window_start_height = height - params.RETARGET_INTERVAL
        start_hash = self._ancestor_hash(prev_record.hash, window_start_height)
        if start_hash is None:
            return prev_record.block.target
        start_block = self.blocks[start_hash].block
        actual_timespan = prev_record.block.timestamp - start_block.timestamp
        expected_timespan = params.RETARGET_INTERVAL * params.TARGET_BLOCK_TIME_SECONDS
        actual_timespan = max(expected_timespan // params.MAX_RETARGET_FACTOR,
                               min(expected_timespan * params.MAX_RETARGET_FACTOR, actual_timespan or 1))
        new_target = prev_record.block.target * actual_timespan // expected_timespan
        max_target = params.target_from_bits(params.MIN_DIFFICULTY_BITS)
        min_target = params.target_from_bits(params.MAX_DIFFICULTY_BITS)
        return max(min_target, min(max_target, new_target))

    def _ancestor_hash(self, start_hash: str, target_height: int) -> Optional[str]:
        h = start_hash
        while True:
            rec = self.blocks.get(h)
            if rec is None:
                return None
            if rec.height == target_height:
                return h
            if rec.height < target_height:
                return None
            h = rec.block.prev_hash

    # ------------------------------------------------------------------
    def validate_block_structure(self, block: Block, prev_record: BlockRecord) -> None:
        if block.height != prev_record.height + 1:
            raise ConsensusError("bad-height")
        if block.prev_hash != prev_record.hash:
            raise ConsensusError("bad-prevhash")
        if not block.txs or not block.txs[0].is_coinbase():
            raise ConsensusError("first-tx-not-coinbase")
        for tx in block.txs[1:]:
            if tx.is_coinbase():
                raise ConsensusError("multiple-coinbase")
        txids = [tx.txid() for tx in block.txs]
        if len(set(txids)) != len(txids):
            raise ConsensusError("duplicate-txid-in-block")  # mitigates CVE-2012-2459-style merkle ambiguity
        if len(block.txs) > params.MAX_BLOCK_TXS:
            raise ConsensusError("too-many-txs")
        if block.serialized_size() > params.MAX_BLOCK_SIZE_BYTES:
            raise ConsensusError("block-too-large")
        if block.timestamp < prev_record.block.timestamp:
            # Reject only time moving *backwards* (which would let a miner
            # manipulate the difficulty retarget window), not merely equal
            # timestamps: with a short TARGET_BLOCK_TIME_SECONDS, or in a
            # low-difficulty test/local network, multiple blocks can
            # legitimately be found within the same integer second. Bitcoin
            # itself allows this too -- its real rule is "greater than the
            # median of the last 11 blocks", not "strictly greater than the
            # immediate parent".
            raise ConsensusError("timestamp-too-old")
        if block.timestamp > int(time.time()) + 7200:
            raise ConsensusError("timestamp-too-far-in-future")
        expected_target = self.next_target(prev_record)
        if block.target != expected_target:
            raise ConsensusError(f"bad-diffbits: expected {expected_target}, got {block.target}")
        if not block.meets_pow():
            raise ConsensusError("hash-does-not-meet-target")

    def _validate_and_apply_txs(self, block: Block) -> tuple[int, list[tuple[tuple[str, int], object]], list[tuple[str, int]]]:
        """Validates every non-coinbase tx (independently re-deriving the fee
        and coinbase-subsidy budget -- no trust in any value the block claims),
        then applies all UTXO changes. Returns (total_fees, removed, added)."""
        height = block.height
        removed: list[tuple[tuple[str, int], object]] = []
        added: list[tuple[str, int]] = []
        spent_in_block: set[tuple[str, int]] = set()

        def lookup(txid: str, index: int):
            entry = self.utxo.get(txid, index)
            if entry is None or (txid, index) in spent_in_block:
                return None
            if entry.is_coinbase and (height - entry.height) < params.COINBASE_MATURITY:
                return None  # immature coinbase: not yet spendable
            return entry

        def _undo_and_raise(reason: str) -> None:
            for (txid_, idx_), entry_ in reversed(removed):
                self.utxo.add(txid_, idx_, entry_, entry_.height, entry_.is_coinbase)
            for txid_, idx_ in added:
                self.utxo.spend(txid_, idx_)
            raise ConsensusError(reason)

        # Security audit finding #3 (2026-12-17, BIP30-style): a transaction's
        # txid depends only on its own content (inputs/outputs/locktime), not
        # on the real height of the block that mines it. Nothing previously
        # stopped a miner from replaying the *exact same coinbase bytes* --
        # same witness-declared height, same "extra" nonce, same reward
        # address and value -- inside a block at a much later real height.
        # Since UTXOSet.add() unconditionally overwrites, replaying a txid
        # that already has a live (unspent) entry either re-freezes someone's
        # already-matured balance as freshly-immature, or -- if that output
        # was already legitimately spent -- resurrects it as a brand-new
        # spendable UTXO, duplicating money that was already spent once.
        # Reproduced end-to-end in tests/test_security_audit.py
        # (duplicate_coinbase_txid_cannot_resurrect_an_already_spent_output).
        # Matches how Bitcoin Core actually closed BIP30: reject any tx whose
        # txid still has any live output before this block, for every tx in
        # the block, coinbase included.
        def _reject_if_txid_reuses_a_live_output(txid: str, num_outputs: int) -> None:
            for idx in range(num_outputs):
                if self.utxo.contains(txid, idx):
                    _undo_and_raise(
                        f"duplicate-txid-reuses-live-output: {txid} output {idx} "
                        "already exists as an unspent output from an earlier block"
                    )

        total_fees = 0
        for tx in block.txs[1:]:
            try:
                fee = verify_transaction(tx, lookup, require_hybrid_pq=self.require_hybrid_pq)
            except TxValidationError as e:
                raise ConsensusError(f"tx {tx.txid()} invalid: {e}") from e
            total_fees += fee
            for txin in tx.inputs:
                op = txin.outpoint()
                spent_in_block.add(op)
                entry = self.utxo.spend(*op)
                removed.append((op, entry))
            txid = tx.txid()
            _reject_if_txid_reuses_a_live_output(txid, len(tx.outputs))
            for idx, txout in enumerate(tx.outputs):
                self.utxo.add(txid, idx, txout, height, is_coinbase=False)
                added.append((txid, idx))

        coinbase = block.txs[0]
        expected_subsidy = params.subsidy_at_height(height)

        # Security audit finding #1 (2026-12-16): the sum-only check below
        # ("claimed <= subsidy + fees") used to be the *only* check on a
        # coinbase's outputs. A coinbase with one absurdly large output and a
        # second, compensating negative-value output sums to a legitimate
        # subsidy and passed -- while BOTH outputs were then added to the
        # UTXO set, including the large one, fully spendable once mature.
        # Reproduced end-to-end in tests/test_security_audit.py
        # (forged_coinbase_output_with_negative_sibling_is_rejected), which
        # failed against the old code before this check existed. Each output
        # must individually be a plain non-negative int (bool is an int
        # subclass in Python and must be excluded explicitly; a coinbase MAY
        # legitimately have a single zero-value output once emission reaches
        # zero, see tests/test_emission.py, so this is ">= 0", not "> 0" like
        # verify_transaction's non-coinbase rule).
        for out in coinbase.outputs:
            value = out.value
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                _undo_and_raise(f"bad-coinbase-output-value: {value!r} is not a non-negative integer")
            # Security audit finding #17 (2026-12-17): same cross-client
            # hashing divergence verify_transaction's output loop guards
            # against (see transaction.py's comment above COINBASE_PREV_TXID),
            # but coinbase outputs never go through verify_transaction (it
            # explicitly refuses coinbase transactions), so they need the
            # same check applied here instead.
            try:
                validate_script_shape(out.script)
            except TxValidationError as e:
                _undo_and_raise(f"bad-coinbase-output-script: {e}")

        if coinbase.total_output_value() > expected_subsidy + total_fees:
            _undo_and_raise(
                f"bad-coinbase-value: claimed {coinbase.total_output_value()}, "
                f"max allowed {expected_subsidy + total_fees} (subsidy {expected_subsidy} + fees {total_fees})"
            )
        cb_txid = coinbase.txid()
        _reject_if_txid_reuses_a_live_output(cb_txid, len(coinbase.outputs))
        for idx, txout in enumerate(coinbase.outputs):
            self.utxo.add(cb_txid, idx, txout, height, is_coinbase=True)
            added.append((cb_txid, idx))

        return total_fees, removed, added

    def _apply_block(self, block: Block, height: int) -> BlockUndo:
        if height == 0:
            # genesis: coinbase accepted unconditionally, no prior UTXO state to validate against
            coinbase = block.txs[0]
            cb_txid = coinbase.txid()
            added = []
            for idx, txout in enumerate(coinbase.outputs):
                self.utxo.add(cb_txid, idx, txout, 0, is_coinbase=True)
                added.append((cb_txid, idx))
            return BlockUndo(removed=[], added=added)
        _, removed, added = self._validate_and_apply_txs(block)
        return BlockUndo(removed=removed, added=added)

    def _undo_block(self, undo: BlockUndo) -> None:
        for txid, idx in undo.added:
            try:
                self.utxo.spend(txid, idx)
            except KeyError:
                pass
        for op, entry in undo.removed:
            self.utxo._entries[op] = entry  # restore exactly as it was

    # ------------------------------------------------------------------
    def accept_block(self, block: Block) -> str:
        """Validates `block` and stores it. Every block -- whether it extends
        the live tip or a side branch -- is validated the same way: roll the
        live UTXO set back (via recorded undo data) to the fork point shared
        with the current active chain, replay every block from there up to
        and including this one against that reconstructed state, and only
        then decide whether the result wins by cumulative work. If the
        replay fails at any point, or the resulting branch does not beat the
        current tip, the live state is restored byte-for-byte from a
        snapshot taken before any of this started -- a reorg attempt can
        never partially apply and corrupt the UTXO set.

        Returns one of: 'connected', 'reorged', 'accepted-side-branch',
        'duplicate'. Raises ConsensusError if invalid (also marking it, and
        anything already known to descend from it, permanently invalid).
        Raises KeyError if prev_hash is unknown: an orphan, which the P2P
        layer must treat as "fetch the missing parent first".
        """
        bhash = block.block_hash()
        if bhash in self.blocks:
            return "duplicate"
        if bhash in self.invalid_blocks or block.prev_hash in self.invalid_blocks:
            self.invalid_blocks.add(bhash)
            raise ConsensusError("block descends from a previously-rejected invalid block")

        prev_record = self.blocks[block.prev_hash]  # KeyError -> orphan, handled by caller
        self.validate_block_structure(block, prev_record)

        # Walk back from this block's parent to the nearest ancestor that is
        # still on the *current* active chain -- the fork point.
        active_set = set(self.active_chain)
        side_branch_prefix: list[str] = []  # already-known side blocks, fork point (excl.) .. parent (incl.)
        h = block.prev_hash
        while h not in active_set:
            side_branch_prefix.append(h)
            h = self.blocks[h].block.prev_hash
        fork_hash = h
        side_branch_prefix.reverse()
        fork_height = self.blocks[fork_hash].height

        snapshot = self.utxo.snapshot()
        chain_backup = list(self.active_chain)
        old_tip_chainwork = self.blocks[chain_backup[-1]].chainwork

        while len(self.active_chain) - 1 > fork_height:
            old_hash = self.active_chain.pop()
            self._undo_block(self._undo[old_hash])

        new_chainwork = prev_record.chainwork + block.chainwork()
        self.blocks[bhash] = BlockRecord(block=block, height=prev_record.height + 1, chainwork=new_chainwork, hash=bhash)

        try:
            for seq_hash in side_branch_prefix + [bhash]:
                rec = self.blocks[seq_hash]
                self._undo[seq_hash] = self._apply_block(rec.block, rec.height)
                self.active_chain.append(seq_hash)
        except ConsensusError:
            self.utxo.restore(snapshot)
            self.active_chain = chain_backup
            self.invalid_blocks.add(bhash)
            del self.blocks[bhash]
            raise

        new_tip_chainwork = self.blocks[self.active_chain[-1]].chainwork
        if new_tip_chainwork <= old_tip_chainwork:
            # Valid, but doesn't beat the current chain: record it (so a
            # future child of it doesn't need to be re-validated from
            # scratch -- it will still be re-replayed, but we know it's
            # individually sound) and revert the live state.
            self.utxo.restore(snapshot)
            self.active_chain = chain_backup
            return "accepted-side-branch"

        return "connected" if fork_height == len(chain_backup) - 1 else "reorged"

    # ------------------------------------------------------------------
    def build_block_template(self, height: int, mempool_txs: list[Transaction], reward_address: str) -> Block:
        prev_record = self.blocks[self.tip_hash]
        total_fees = 0
        for tx in mempool_txs:
            total_fees += verify_transaction(tx, lambda t, i: self.utxo.get(t, i), require_hybrid_pq=self.require_hybrid_pq)
        subsidy = params.subsidy_at_height(height) + total_fees
        coinbase = Transaction.new_coinbase(height, reward_address, subsidy)
        return Block(
            height=height,
            prev_hash=self.tip_hash,
            timestamp=int(time.time()),
            target=self.next_target(prev_record),
            nonce=0,
            txs=[coinbase] + mempool_txs,
        )

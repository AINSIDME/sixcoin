"""A deliberate, coordinated double-spend-via-hidden-fork, run over real
P2P between two independent Node objects (not by poking one Blockchain
object directly, like tests/test_exchange_integration.py's
test_reorg_can_remove_a_shallow_deposit does).

The attacker:
  1. publicly spends a UTXO to the "exchange"'s deposit address and gets
     it gossiped, mined, and confirmed on the exchange's own node;
  2. had already, before revealing anything, built a longer private
     branch from the same fork point that spends the *same* UTXO to its
     own stash address instead (classic selfish-mining-style
     block-withholding: the blocks are added straight to the attacker's
     own chainstate, bypassing the node's normal broadcast-on-accept
     path, so nothing leaks over the wire while they're "secret");
  3. reveals the longer branch by broadcasting a single inv_block for its
     tip -- the exchange's node does not know that block, pulls it via
     get_block, discovers it is an orphan, walks the chain back to the
     common ancestor one get_block at a time (the same orphan-resolution
     path that handles an ordinary late block), and reorgs onto it.

This shows the attack succeeding at a 1-confirmation depth the attacker
had a prepared 2-block lead against, and then shows the same two nodes,
with the attacker's hidden lead now spent, settling a second, honestly
mined deposit at 3 confirmations without it being touched -- i.e. the
risk is specific to confirming before an attacker's achievable private
lead is exceeded, not confirmations in general.
"""
from __future__ import annotations

import socket
import time

from sixcoin import crypto, miner, params
from sixcoin.block import Block, genesis_block
from sixcoin.exchange_integration import scan_deposits
from sixcoin.node import Node
from sixcoin.transaction import Transaction
from sixcoin.wallet import StoredKey, Wallet, approve_and_sign, prepare_send

from .helpers import TEST_DIFFICULTY_BITS, mature_utxos


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _new_node(name: str, genesis) -> Node:
    node = Node("127.0.0.1", _free_port(), genesis, name=name)
    node.start()
    return node


def _wait_for_tip(node: Node, tip_hash: str, timeout: float = 5.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if node.chain.tip_hash == tip_hash:
            return
        time.sleep(0.05)
    raise AssertionError(f"{node.name} never reached tip {tip_hash[:12]}; stuck at {node.chain.tip_hash[:12]}")


def test_attacker_reorgs_away_a_shallow_deposit_via_real_p2p_reveal(tmp_path):
    params.apply_network_profile("local-dev")
    try:
        kp = crypto.KeyPair.generate()  # attacker's own mining key
        target = params.target_from_bits(TEST_DIFFICULTY_BITS)
        genesis = genesis_block(kp.address, target, params.GENESIS_TIMESTAMP)

        attacker = _new_node("attacker", genesis)
        exchange = _new_node("exchange", genesis)
        try:
            assert exchange.connect_peer(attacker.p2p.host, attacker.p2p.port) is not None

            attacker.mine_blocks(params.COINBASE_MATURITY + 1, kp.address)
            _wait_for_tip(exchange, attacker.chain.tip_hash)
            fork_hash = attacker.chain.tip_hash
            fork_record = attacker.chain.blocks[fork_hash]

            exchange_kp = crypto.KeyPair.generate()  # the exchange's deposit address
            stash_kp = crypto.KeyPair.generate()  # where the attacker actually keeps the coins

            wallet = Wallet(str(tmp_path / "attacker_wallet.json"))
            wallet.keys.append(StoredKey(label="attacker", secret_hex=kp.secret_hex))

            utxos = mature_utxos(attacker.chain, kp.address)
            spend_amount = 5 * params.COIN

            # Publicly: pay the exchange, get it mined and confirmed.
            deposit_req = prepare_send(utxos, exchange_kp.address, amount=spend_amount, fee=0,
                                        change_address=kp.address)
            deposit_tx = approve_and_sign(deposit_req, wallet)
            attacker.accept_transaction(deposit_tx)
            attacker.mine_blocks(1, kp.address)
            _wait_for_tip(exchange, attacker.chain.tip_hash)

            deposits = scan_deposits(exchange.chain, exchange_kp.address)
            assert len(deposits) == 1
            assert deposits[0].value == spend_amount
            assert deposits[0].confirmations == 1

            # Secretly (these two chain.accept_block calls never go through
            # the node's normal broadcast-on-accept path, so nothing is
            # gossiped to the exchange here): a longer branch from the same
            # fork point that spends the *same* UTXOs to the attacker's own
            # stash address instead of the exchange's.
            double_spend_req = prepare_send(utxos, stash_kp.address, amount=spend_amount, fee=0,
                                             change_address=kp.address)
            double_spend_tx = approve_and_sign(double_spend_req, wallet)

            # Real wall-clock timestamps (matching what build_block_template
            # uses for every other block here), not offsets from the fork
            # point -- an artificially advanced timestamp on these two
            # blocks would make every later, honestly timed block look
            # "older than its parent" and get rejected by consensus.
            target_1 = attacker.chain.next_target(fork_record)
            priv1 = Block(height=fork_record.height + 1, prev_hash=fork_hash,
                           timestamp=max(int(time.time()), fork_record.block.timestamp), target=target_1, nonce=0,
                           txs=[Transaction.new_coinbase(fork_record.height + 1, kp.address,
                                                          params.subsidy_at_height(fork_record.height + 1)),
                                double_spend_tx])
            priv1 = miner.mine(priv1)
            with attacker.lock:
                result = attacker.chain.accept_block(priv1)
            assert result == "accepted-side-branch", (
                "the private branch should tie the public branch's height here, "
                "not already be ahead of it"
            )

            priv1_record = attacker.chain.blocks[priv1.block_hash()]
            target_2 = attacker.chain.next_target(priv1_record)
            priv2 = Block(height=priv1_record.height + 1, prev_hash=priv1.block_hash(),
                           timestamp=max(int(time.time()), priv1.timestamp), target=target_2, nonce=0,
                           txs=[Transaction.new_coinbase(priv1_record.height + 1, kp.address,
                                                          params.subsidy_at_height(priv1_record.height + 1))])
            priv2 = miner.mine(priv2)
            with attacker.lock:
                result = attacker.chain.accept_block(priv2)
            assert result == "reorged", "the attacker's own node must already see its longer branch as the tip"

            private_tip = attacker.chain.tip_hash
            assert private_tip == priv2.block_hash()

            # The exchange never saw any of that -- confirm it's still on
            # the public branch before the reveal.
            assert exchange.chain.tip_hash != private_tip
            assert len(scan_deposits(exchange.chain, exchange_kp.address)) == 1

            # Reveal: announce only the new tip. The exchange doesn't know
            # it, pulls it, finds it's an orphan, and walks the chain back
            # to the fork point one get_block at a time -- the same path
            # that handles any ordinary late block.
            attacker.p2p.broadcast({"t": "inv_block", "hash": private_tip, "height": attacker.chain.tip_height})
            _wait_for_tip(exchange, private_tip)

            # The deposit is gone from the exchange's point of view...
            assert scan_deposits(exchange.chain, exchange_kp.address) == []
            # ...and the attacker's stash is credited instead, on the
            # exchange's own view of the (now-reorged) chain.
            stash_utxos = [
                e for e in exchange.chain.utxo.snapshot().values()
                if e.script.get("hash160") == crypto.address_to_hash160(stash_kp.address).hex()
            ]
            assert sum(e.value for e in stash_utxos) == spend_amount
            assert not any(
                e.script.get("hash160") == crypto.address_to_hash160(exchange_kp.address).hex()
                for e in exchange.chain.utxo.snapshot().values()
            )

            # Emission is still conserved through all of this: the reorg
            # moved coins between addresses, it did not create or destroy any.
            total_supply = sum(params.subsidy_at_height(h) for h in range(exchange.chain.tip_height + 1))
            assert sum(e.value for e in exchange.chain.utxo.snapshot().values()) == total_supply
            assert sum(e.value for e in attacker.chain.utxo.snapshot().values()) == total_supply

            # Contrast: the attacker's hidden lead is now spent. A second,
            # honestly mined deposit confirmed to a real depth (3, deeper
            # than the attacker has any further private blocks for) is not
            # touched -- the risk above was specific to confirming before
            # exceeding an attacker's *actual* achievable private lead, not
            # a blanket statement that confirmations never matter.
            utxos_2 = mature_utxos(attacker.chain, kp.address)
            second_deposit_req = prepare_send(utxos_2, exchange_kp.address, amount=2 * params.COIN, fee=0,
                                               change_address=kp.address)
            second_deposit_tx = approve_and_sign(second_deposit_req, wallet)
            attacker.accept_transaction(second_deposit_tx)
            attacker.mine_blocks(3, kp.address)
            _wait_for_tip(exchange, attacker.chain.tip_hash)

            deposits_2 = scan_deposits(exchange.chain, exchange_kp.address)
            assert len(deposits_2) == 1
            assert deposits_2[0].value == 2 * params.COIN
            assert deposits_2[0].confirmations == 3
        finally:
            attacker.stop()
            exchange.stop()
    finally:
        params.apply_network_profile("local-dev")

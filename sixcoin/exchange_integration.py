"""Exchange-integration helpers: deposit detection and confirmation
counting for a custodial integrator watching this chain.

This is deliberately thin. It answers only the mechanical question "what
UTXOs currently pay address X, and how many confirmations does each have
on the active chain" -- by reading the same Blockchain/UTXOSet objects
consensus itself maintains, so a deposit this reports can never be newer
or different in content than what consensus has actually validated. It
does not decide a safe confirmation depth, does not persist a seen-deposit
ledger, and does not credit any account; those are integrator policy, not
a protocol property. See docs/EXCHANGE_INTEGRATION_GUIDE.md.
"""
from __future__ import annotations

from dataclasses import dataclass

from . import crypto
from .chainstate import Blockchain


@dataclass
class DepositView:
    txid: str
    index: int
    value: int
    height: int
    confirmations: int
    is_coinbase: bool


def confirmations_for_height(chain: Blockchain, height: int) -> int:
    """1 confirmation at the block the output was mined in (Bitcoin's
    convention), growing by one per block mined on top of it since."""
    return chain.tip_height - height + 1


def scan_deposits(chain: Blockchain, address: str) -> list[DepositView]:
    """Every UTXO currently paying `address`. Re-scanning after a reorg can
    return a different list, or a different confirmation count for the
    same txid, than a previous call -- that is intentional: nothing here is
    cached, every call reflects the live active-chain UTXO set exactly."""
    hash160 = crypto.address_to_hash160(address).hex()
    out = []
    for (txid, idx), entry in chain.utxo.snapshot().items():
        # "p2pkh_hybrid" shares "p2pkh"'s hash160 field (same address);
        # excluding it would make a genuinely PQ-bound deposit invisible to
        # an integrator watching this address -- see utxo.py's matching fix.
        if entry.script.get("type") not in ("p2pkh", "p2pkh_hybrid") or entry.script.get("hash160") != hash160:
            continue
        out.append(DepositView(
            txid=txid,
            index=idx,
            value=entry.value,
            height=entry.height,
            confirmations=confirmations_for_height(chain, entry.height),
            is_coinbase=entry.is_coinbase,
        ))
    return out

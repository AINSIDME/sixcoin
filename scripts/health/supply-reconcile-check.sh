#!/bin/bash
# Daily independent monetary-supply reconciliation for the live seed node.
# Replays the real chain-store through full consensus validation (the same
# scripts/reconcile_supply.py used throughout the 2026-12-16 security audit)
# and alerts if issuance and UTXO value ever disagree, or if the replay
# itself fails (which would mean the live chain-store no longer validates
# under the currently-deployed code -- a far more serious condition).
#
# Deliberately does not restart, patch, or otherwise touch the running
# consensus services on a mismatch: a monetary inconsistency is exactly
# the kind of finding that must be investigated with the evidence intact,
# never "resolved" by bouncing the service that might be the only copy of
# the state that produced it.
set -u
HEALTH_DIR=/home/sixcoin/health
LOG="$HEALTH_DIR/supply_reconcile.log"
mkdir -p "$HEALTH_DIR"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/notify.sh"
NOW=$(date -u +%Y-%m-%dT%H:%M:%SZ)

cd /home/sixcoin/sixcoin
result=$(/home/sixcoin/sixcoin/.venv/bin/python scripts/reconcile_supply.py /home/sixcoin/sixcoin/seed_data/chain.json 2>&1)
status=$?
echo "[$NOW] $result" >> "$LOG"

if [ "$status" -ne 0 ]; then
  send_alert CRITICAL "supply_reconcile_script_failed" "supply reconciliation script failed (exit $status): $result"
  exit 0
fi
clear_alert "supply_reconcile_script_failed"

equal=$(echo "$result" | python3 -c "import json,sys; print(json.load(sys.stdin).get('issuance_equals_utxo_value'))" 2>/dev/null)
if [ "$equal" != "True" ]; then
  send_alert CRITICAL "supply_mismatch" "monetary supply mismatch detected -- issuance_equals_utxo_value=$equal : $result"
else
  clear_alert "supply_mismatch"
fi

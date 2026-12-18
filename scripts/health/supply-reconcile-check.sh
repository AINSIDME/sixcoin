#!/bin/bash
# Daily independent monetary-supply reconciliation for the live seed node.
# Replays the real chain-store through full consensus validation (the same
# scripts/reconcile_supply.py used throughout the 2026-12-16 security audit)
# and alerts if issuance and UTXO value ever disagree, or if the replay
# itself fails (which would mean the live chain-store no longer validates
# under the currently-deployed code -- a far more serious condition).
set -u
HEALTH_DIR=/home/sixcoin/health
ALERTS="$HEALTH_DIR/alerts.log"
LOG="$HEALTH_DIR/supply_reconcile.log"
mkdir -p "$HEALTH_DIR"
NOW=$(date -u +%Y-%m-%dT%H:%M:%SZ)

cd /home/sixcoin/sixcoin
result=$(/home/sixcoin/sixcoin/.venv/bin/python scripts/reconcile_supply.py /home/sixcoin/sixcoin/seed_data/chain.json 2>&1)
status=$?
echo "[$NOW] $result" >> "$LOG"

if [ "$status" -ne 0 ]; then
  echo "[$NOW] ALERT: supply reconciliation script failed (exit $status): $result" | tee -a "$ALERTS" >> "$LOG"
  exit 0
fi

equal=$(echo "$result" | python3 -c "import json,sys; print(json.load(sys.stdin).get('issuance_equals_utxo_value'))" 2>/dev/null)
if [ "$equal" != "True" ]; then
  echo "[$NOW] ALERT: monetary supply mismatch detected -- issuance_equals_utxo_value=$equal : $result" | tee -a "$ALERTS" >> "$LOG"
fi

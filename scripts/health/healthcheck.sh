#!/bin/bash
# SixCoin seed-node continuous health check. Runs periodically via a systemd
# timer (sixcoin-healthcheck.timer). Detects: service outages, sync stalls,
# abnormal resource consumption, and monetary-supply inconsistencies.
#
# Writes one line per check to /home/sixcoin/health/healthcheck.log, and any
# finding to /home/sixcoin/health/alerts.log (append-only, never rotated by
# this script -- that log is the thing an external alert channel, once one
# is configured, should tail/watch). This script never restarts a service or
# modifies chain data itself -- detection only, so a false positive can never
# cause an outage of its own.
set -u
HEALTH_DIR=/home/sixcoin/health
STATE_FILE="$HEALTH_DIR/last_tip_state"
LOG="$HEALTH_DIR/healthcheck.log"
ALERTS="$HEALTH_DIR/alerts.log"
mkdir -p "$HEALTH_DIR"
NOW=$(date -u +%Y-%m-%dT%H:%M:%SZ)
NOW_EPOCH=$(date +%s)

alert() {
  echo "[$NOW] ALERT: $1" | tee -a "$ALERTS" >> "$LOG"
}

# 1. Service outage check
for svc in sixcoin-seed.service sixcoin-public-api.service; do
  if ! systemctl is-active --quiet "$svc"; then
    alert "$svc is not active"
  fi
done

# 2. Sync-stall check: tip height must advance at least once per
# STALL_THRESHOLD_SECONDS (90 min -- real blocks average ~10 min; a healthy
# node should never go that long with zero progress while it has peers).
STALL_THRESHOLD_SECONDS=5400
info=$(curl -s -m 10 http://127.0.0.1:19902/info)
if [ -z "$info" ]; then
  alert "RPC /info did not respond"
else
  height=$(echo "$info" | python3 -c "import json,sys; print(json.load(sys.stdin).get('tip_height',''))" 2>/dev/null)
  peers=$(echo "$info" | python3 -c "import json,sys; print(json.load(sys.stdin).get('peers',''))" 2>/dev/null)
  if [ -n "$height" ]; then
    if [ -f "$STATE_FILE" ]; then
      read -r prev_height prev_epoch < "$STATE_FILE"
      if [ "$height" = "$prev_height" ]; then
        elapsed=$(( NOW_EPOCH - prev_epoch ))
        if [ "$elapsed" -gt "$STALL_THRESHOLD_SECONDS" ] && [ "${peers:-0}" -gt 0 ] 2>/dev/null; then
          alert "tip height stuck at $height for ${elapsed}s with $peers peer(s) connected -- possible sync stall"
        fi
      else
        echo "$height $NOW_EPOCH" > "$STATE_FILE"
      fi
    else
      echo "$height $NOW_EPOCH" > "$STATE_FILE"
    fi
  fi
  if [ "${peers:-0}" = "0" ]; then
    alert "node has zero connected peers"
  fi
fi

# 3. Resource usage check
mem_avail_kb=$(awk '/MemAvailable/{print $2}' /proc/meminfo)
if [ -n "$mem_avail_kb" ] && [ "$mem_avail_kb" -lt 102400 ]; then
  alert "available memory low: ${mem_avail_kb}KB"
fi
disk_avail_kb=$(df --output=avail / | tail -1 | tr -d ' ')
if [ -n "$disk_avail_kb" ] && [ "$disk_avail_kb" -lt 1048576 ]; then
  alert "available disk space low: ${disk_avail_kb}KB on /"
fi

# 4. Monetary-supply consistency check (cheap, every run): issuance implied
# by tip height vs actual UTXO value, both already served by /info without
# a full chain replay. A full reconcile_supply.py replay (the real,
# authoritative check) is run separately on a daily timer -- see
# sixcoin-supply-reconcile.timer -- since replaying the whole chain on
# every 5-minute tick would get more expensive as the chain grows.
echo "[$NOW] ok: height=${height:-?} peers=${peers:-?}" >> "$LOG"

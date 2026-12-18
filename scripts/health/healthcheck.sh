#!/bin/bash
# SixCoin seed-node continuous health check. Runs every 5 minutes via
# sixcoin-healthcheck.timer. Detection only: it never restarts a service,
# never touches chain data, and never calls any write RPC -- a false
# positive here can never itself cause an outage, and a real monetary
# inconsistency is reported, never "fixed" by bouncing a consensus
# service (that could mask the very evidence needed to diagnose it).
#
# Checks: service availability, chain-height/sync-stall (which also
# covers "is the network still producing and propagating blocks" -- this
# node does not mine itself, so there is no separate mining check; a
# stalled tip height is the observable symptom either way), peer
# connectivity, CPU, RAM, disk. A full monetary-supply reconciliation is
# too expensive to run every 5 minutes as the chain grows -- see
# supply-reconcile-check.sh (daily) for that.
set -u
HEALTH_DIR=/home/sixcoin/health
STATE_FILE="$HEALTH_DIR/last_tip_state"
LOG="$HEALTH_DIR/healthcheck.log"
mkdir -p "$HEALTH_DIR"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/notify.sh"

NOW=$(date -u +%Y-%m-%dT%H:%M:%SZ)
NOW_EPOCH=$(date +%s)

# 1. Service availability
for svc in sixcoin-seed.service sixcoin-public-api.service; do
  key="service_down_${svc}"
  if systemctl is-active --quiet "$svc"; then
    clear_alert "$key"
  else
    send_alert CRITICAL "$key" "$svc is not active"
  fi
done

# 2. Chain height / sync-stall / peer connectivity
STALL_THRESHOLD_SECONDS=5400  # real blocks average ~10 min; 90 min of zero progress with peers connected is a real stall, not noise
info=$(curl -s -m 10 http://127.0.0.1:19902/info)
if [ -z "$info" ]; then
  send_alert CRITICAL "rpc_unresponsive" "RPC /info did not respond within 10s"
else
  clear_alert "rpc_unresponsive"
  height=$(echo "$info" | python3 -c "import json,sys; print(json.load(sys.stdin).get('tip_height',''))" 2>/dev/null)
  peers=$(echo "$info" | python3 -c "import json,sys; print(json.load(sys.stdin).get('peers',''))" 2>/dev/null)

  if [ "${peers:-0}" = "0" ] 2>/dev/null; then
    send_alert WARNING "zero_peers" "node has zero connected peers"
  else
    clear_alert "zero_peers"
  fi

  if [ -n "$height" ]; then
    if [ -f "$STATE_FILE" ]; then
      read -r prev_height prev_epoch < "$STATE_FILE"
      if [ "$height" = "$prev_height" ]; then
        elapsed=$(( NOW_EPOCH - prev_epoch ))
        if [ "$elapsed" -gt "$STALL_THRESHOLD_SECONDS" ] && [ "${peers:-0}" -gt 0 ] 2>/dev/null; then
          send_alert CRITICAL "sync_stall" "tip height stuck at $height for ${elapsed}s with $peers peer(s) connected -- possible sync/propagation failure"
        fi
      else
        echo "$height $NOW_EPOCH" > "$STATE_FILE"
        clear_alert "sync_stall"
      fi
    else
      echo "$height $NOW_EPOCH" > "$STATE_FILE"
    fi
  fi
fi

# 3. Resource usage: memory, disk, CPU
mem_avail_kb=$(awk '/MemAvailable/{print $2}' /proc/meminfo)
if [ -n "$mem_avail_kb" ] && [ "$mem_avail_kb" -lt 102400 ]; then
  send_alert WARNING "low_memory" "available memory low: ${mem_avail_kb}KB"
else
  clear_alert "low_memory"
fi

disk_avail_kb=$(df --output=avail / | tail -1 | tr -d ' ')
if [ -n "$disk_avail_kb" ] && [ "$disk_avail_kb" -lt 1048576 ]; then
  send_alert WARNING "low_disk" "available disk space low: ${disk_avail_kb}KB on /"
else
  clear_alert "low_disk"
fi

# 1-minute load average as a fraction of CPU core count -- simple,
# dependency-free proxy for sustained CPU pressure (no `top`/`mpstat`
# parsing needed).
load1=$(awk '{print $1}' /proc/loadavg)
ncpu=$(nproc 2>/dev/null || echo 1)
cpu_pressure=$(python3 -c "print(1 if float('$load1') / float('$ncpu') > 1.5 else 0)" 2>/dev/null || echo 0)
if [ "$cpu_pressure" = "1" ]; then
  send_alert WARNING "high_cpu_load" "1-minute load average $load1 across $ncpu core(s) -- sustained CPU pressure"
else
  clear_alert "high_cpu_load"
fi

echo "[$NOW] ok: height=${height:-?} peers=${peers:-?} mem_avail_kb=${mem_avail_kb:-?} disk_avail_kb=${disk_avail_kb:-?} load1=${load1:-?}" >> "$LOG"

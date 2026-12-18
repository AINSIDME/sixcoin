#!/bin/bash
# Shared alert-delivery helper for scripts/health/*.sh. Sourced, not run
# directly. Reads delivery credentials from an out-of-repo file
# (/home/sixcoin/health/notify.env by default, override with
# SIXCOIN_NOTIFY_ENV) -- see notify.env.example in this directory for the
# variable names. Never commit a real notify.env: it holds a bot token
# and/or SMTP credentials.
#
# Two things any caller gets by sourcing this file:
#   send_alert <severity> <key> <message>
#     severity: CRITICAL | WARNING | INFO
#     key:      a short, stable identifier for *this kind* of condition
#                (e.g. "service_down_sixcoin-seed", "supply_mismatch") --
#                used for deduplication, so make it specific enough that
#                two unrelated problems never share one.
#     Logs to alerts.log unconditionally. Sends to every configured
#     channel (Telegram, email) only if this exact key hasn't already
#     fired within ALERT_DEDUP_COOLDOWN_SECONDS, so a condition that
#     stays true for hours doesn't page anyone every 5 minutes.
#   clear_alert <key>
#     Call when a check that previously alerted now passes, so the next
#     time it fails it alerts immediately rather than waiting out a stale
#     cooldown from the last incident.

HEALTH_DIR="${HEALTH_DIR:-/home/sixcoin/health}"
ALERT_STATE_DIR="$HEALTH_DIR/alert_state"
ALERTS="$HEALTH_DIR/alerts.log"
ALERT_DEDUP_COOLDOWN_SECONDS="${ALERT_DEDUP_COOLDOWN_SECONDS:-3600}"
NOTIFY_ENV="${SIXCOIN_NOTIFY_ENV:-$HEALTH_DIR/notify.env}"

mkdir -p "$ALERT_STATE_DIR"
# notify.env is operator-provided, outside the repo, and must never be
# world-readable (it can hold a bot token / SMTP password).
if [ -f "$NOTIFY_ENV" ]; then
  # shellcheck disable=SC1090
  source "$NOTIFY_ENV"
fi

_dispatch_telegram() {
  local text="$1"
  if [ -n "${SIXCOIN_TELEGRAM_BOT_TOKEN:-}" ] && [ -n "${SIXCOIN_TELEGRAM_CHAT_ID:-}" ]; then
    curl -s -m 10 -X POST "https://api.telegram.org/bot${SIXCOIN_TELEGRAM_BOT_TOKEN}/sendMessage" \
      --data-urlencode "chat_id=${SIXCOIN_TELEGRAM_CHAT_ID}" \
      --data-urlencode "text=${text}" \
      > /dev/null 2>&1
  fi
}

_dispatch_email() {
  local subject="$1" body="$2"
  if [ -n "${SIXCOIN_ALERT_EMAIL_TO:-}" ] && command -v mail > /dev/null 2>&1; then
    # Relies on the host's own configured MTA (or a sendmail-compatible
    # shim) -- this script deliberately does not speak SMTP itself or
    # handle SMTP credentials; that belongs to whatever MTA the operator
    # already trusts on this host.
    echo "$body" | mail -s "$subject" "${SIXCOIN_ALERT_EMAIL_TO}" > /dev/null 2>&1
  fi
}

send_alert() {
  local severity="$1" key="$2" message="$3"
  local now ts
  now=$(date +%s)
  ts=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  echo "[$ts] $severity ($key): $message" | tee -a "$ALERTS" >> "$HEALTH_DIR/healthcheck.log" 2>/dev/null

  local state_file="$ALERT_STATE_DIR/$key"
  local last=0
  [ -f "$state_file" ] && last=$(cat "$state_file" 2>/dev/null || echo 0)
  local elapsed=$(( now - last ))
  if [ "$elapsed" -lt "$ALERT_DEDUP_COOLDOWN_SECONDS" ]; then
    return 0  # deduplicated: already notified for this key recently
  fi
  echo "$now" > "$state_file"

  _dispatch_telegram "[SixCoin seed node] $severity: $message"
  _dispatch_email "[SixCoin seed node] $severity: $key" "$message"
}

clear_alert() {
  local key="$1"
  rm -f "$ALERT_STATE_DIR/$key" 2>/dev/null
}

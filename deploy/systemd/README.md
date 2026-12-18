# Seed-node monitoring units

These install on the live seed node (`/etc/systemd/system/`) to run
`scripts/health/healthcheck.sh` every 5 minutes and
`scripts/health/supply-reconcile-check.sh` once a day. Both are detection
only — neither restarts a service, mines a block, or touches chain data;
they only append to `/home/sixcoin/health/healthcheck.log`,
`/home/sixcoin/health/supply_reconcile.log`, and, on a finding,
`/home/sixcoin/health/alerts.log`.

`scripts/health/notify.sh` (sourced by both checks) can deliver alerts to
Telegram and/or email, each severity-tagged (`CRITICAL`/`WARNING`) and
deduplicated per distinct condition (one notification per hour per
condition, not one per 5-minute tick, while the condition stays true —
see `ALERT_DEDUP_COOLDOWN_SECONDS` in `notify.sh`). Every finding is
always logged locally to `alerts.log` regardless of whether a channel is
configured. **No channel is configured by default** — see "Notifications"
below. A missing channel never blocks this install or the monitoring
itself; it only means nothing is dispatched outside `alerts.log` yet.

Neither script ever restarts a service, mines a block, or writes to
`seed_data/` — on purpose, including on a detected monetary mismatch:
that is exactly the condition that must be investigated with the
evidence intact, not auto-remediated by bouncing the process that
produced it.

## Install

```
sudo cp scripts/health/*.sh /home/sixcoin/sixcoin/scripts/health/
sudo chmod +x /home/sixcoin/sixcoin/scripts/health/*.sh
sudo cp deploy/systemd/*.service deploy/systemd/*.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now sixcoin-healthcheck.timer sixcoin-supply-reconcile.timer
```

Both timers' units already set `WantedBy=timers.target` and
`Persistent=true`, so `enable` makes them survive a reboot (a missed run
while the host was down fires once it's back), matching
`sixcoin-seed.service`/`sixcoin-public-api.service`'s own existing
`WantedBy=multi-user.target`.

## Notifications (optional, off by default)

```
sudo cp scripts/health/notify.env.example /home/sixcoin/health/notify.env
sudo chown sixcoin:sixcoin /home/sixcoin/health/notify.env
sudo chmod 600 /home/sixcoin/health/notify.env
sudo -u sixcoin nano /home/sixcoin/health/notify.env   # fill in a bot token and/or a recipient
```

`notify.env` lives outside this repository and is never committed —
`.gitignore` excludes it, and only `notify.env.example` (with every value
blank) is tracked. It must stay `600`, owned by `sixcoin`, since it can
hold a Telegram bot token. This monitoring system exposes no network
endpoint of its own (no new RPC route, no new open port) — it only reads
the node's existing localhost-only `/info` RPC and the local filesystem,
so there is nothing here for a remote attacker to reach even before
`notify.env` is configured.

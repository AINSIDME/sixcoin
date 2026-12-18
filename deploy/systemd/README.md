# Seed-node monitoring units

These install on the live seed node (`/etc/systemd/system/`) to run
`scripts/health/healthcheck.sh` every 5 minutes and
`scripts/health/supply-reconcile-check.sh` once a day. Both are detection
only — neither restarts a service, mines a block, or touches chain data;
they only append to `/home/sixcoin/health/healthcheck.log`,
`/home/sixcoin/health/supply_reconcile.log`, and, on a finding,
`/home/sixcoin/health/alerts.log`.

**This does not send an alert anywhere outside the server.** `alerts.log`
is a local file an operator (or a future integration) can tail or poll.
Wiring it to an actual notification channel (email, Slack, a paging
service) needs a destination and credentials this repository does not
have and this change does not invent one unasked. Until that's decided,
treat `alerts.log` as something to check, not something that pages anyone.

## Install

```
sudo cp scripts/health/*.sh /home/sixcoin/sixcoin/scripts/health/
sudo chmod +x /home/sixcoin/sixcoin/scripts/health/*.sh
sudo cp deploy/systemd/*.service deploy/systemd/*.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now sixcoin-healthcheck.timer sixcoin-supply-reconcile.timer
```

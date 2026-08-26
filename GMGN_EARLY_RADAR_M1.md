# GMGN_EARLY_RADAR_M1

## Goal

Detect **BASECAT-style early on-chain acceleration** before a token is already
fully vertical. This is a discovery / research radar, not a trading engine.

The motivating pattern is a token whose activity accelerates on consecutive
observations: buy participation and buy USD rise materially within minutes,
liquidity remains tradeable, holder / Smart Money participation expands, and
risk / concentration fields do not show an obvious trap.

## Hard isolation invariant

This package is intentionally outside `scanner/runner.py` and the production
Binance perpetual pipeline.

- **No order placement**
- **No private key / wallet signing**
- **No change to Binance Stage1 / Stage1 V2 / Deep Scan / Decision Gate**
- **No change to production scanner cadence**
- GMGN queries are API-key-only, read-only commands
- Output is local JSON / JSONL under `~/persistent-artifacts/gmgn-early-radar`

## Why local one-minute cron instead of GitHub schedule

The existing cloud-runner cutover report already observed GitHub scheduled
workflow drift by tens of minutes under load. A BASECAT-like signal can change
materially in ~5-10 minutes, so GitHub schedule is structurally too slow for
this radar. M1 uses the existing Linux VM's local cron every minute, protected
by a non-blocking file lock so two cycles can never overlap.

The installer copies the radar runtime to `~/.local/share/gmgn-early-radar`.
It does **not** run from the GitHub Actions checkout, avoiding a race with the
hourly `actions/checkout` used by the production Binance scanner.

## Data source

Official `gmgn-cli` only. M1 uses:

```bash
gmgn-cli market trending --chain base --interval 1m --order-by volume --limit 100 --raw
gmgn-cli market trending --chain base --interval 5m --order-by volume --limit 100 --raw
gmgn-cli track smartmoney --chain base --side buy --limit 200 --raw
gmgn-cli token info --chain base --address <token> --raw
```

The same sequence runs for Solana by default.

Important terminology: GMGN `trending.buys` is **buy swap count**, not the
GMGN app notification's proprietary unique "active traders" count. M1 never
mislabels it as active-trader count. It combines buy-swap acceleration with
exact `token info` buy USD, holder growth and distinct Smart Money makers.

## M1 signal model

### Hard rejection

A candidate is rejected before A/B alerting when any known field violates:

- market cap below $100k or above $50m
- liquidity below $25k
- honeypot flag
- wash-trading flag
- rug ratio > 30%
- Top-10 holder concentration > 55%
- bundler concentration > 35%
- insider / rat-trader concentration > 35%
- 5-minute price change already > +60% (too extended for this early-entry model)

These are discovery guardrails, not a guarantee that a token is safe.

### Momentum evidence

Default positive evidence includes:

- >= 15 buy swaps in 1m
- >= 50 buy swaps in 5m
- buy ratio >= 62%
- 1m volume / market cap >= 0.2%
- 5m volume / market cap >= 1.0%
- distinct Smart Money buyers in the recent window
- Smart Money USD material relative to market cap
- holder count / smart-wallet count increasing
- modest positive price confirmation without already going vertical

### BASECAT-like acceleration requirement

**A grade can never happen on the first observation.**

A requires a second observation plus all core acceleration conditions:

- 5m buy count >= threshold
- 1m buy dominance >= threshold
- 5m turnover >= threshold
- 5m buy count >= 1.5x the prior observation
- exact 5m buy USD **or** total 5m volume >= 1.5x prior observation
- total deterministic score >= A threshold
- no hard rejection

This makes a one-off trending spike a B/WATCH at most. The design encodes the
specific property that made the motivating BASECAT notification interesting:
**follow-through / acceleration on the next observation**.

All thresholds are environment-overridable and deliberately explicit so M2
can calibrate them from forward outcomes rather than silently editing history.

## Persistent outputs

Default directory:

```text
~/persistent-artifacts/gmgn-early-radar/
  state.json                 latest per-token observation + alert dedupe state
  candidate_events.jsonl     every B/A candidate snapshot
  alerts.jsonl               emitted A-grade alerts only
  cron.log                   one-minute runtime log / concise A alert lines
  radar.lock                 non-overlap lock file
```

A concise emitted line looks like:

```text
GMGN_A_ALERT BASE TOKEN mcap=$... liq=$... buys5m=... buy5m=$... buyAccel=...x usdAccel=...x smart15m=... score=... address=...
```

## Production setup

### 1. Create a read-only GMGN API key

Use GMGN API Management to create a personal API key and whitelist the cloud
VM's public **IPv4**. GMGN's current CLI docs state that IPv6 is not supported.

Do **not** paste the key into chat, commit it to this repo, or put it in a GitHub
artifact. Configure it directly on the VM:

```bash
npm install -g gmgn-cli
gmgn-cli config
gmgn-cli config --apply <YOUR_READ_ONLY_GMGN_API_KEY>
gmgn-cli config --check
```

The official public read-only key is suitable for a connectivity smoke test,
but GMGN documentation says production use should use a personal key.

### 2. Install the radar

After this branch is merged / checked out on the VM:

```bash
bash scripts/install_gmgn_early_radar.sh
```

The installer is idempotent. It:

1. installs `gmgn-cli` into `~/.local` if needed;
2. copies the runtime outside the Actions checkout;
3. refuses to enable cron until `gmgn-cli config --check` passes;
4. performs one read-only Base smoke cycle;
5. installs exactly one local one-minute cron entry.

### 3. Verify

```bash
crontab -l | grep GMGN_EARLY_RADAR_M1
tail -f ~/persistent-artifacts/gmgn-early-radar/cron.log
tail -f ~/persistent-artifacts/gmgn-early-radar/alerts.jsonl
```

## Testing

Pull requests touching this component trigger `.github/workflows/gmgn-radar-ci.yml`.
The tests are deterministic and network-free. They verify at minimum:

- interval-specific feature normalization
- a single hot snapshot can never become A
- a synthetic 80 -> 160 buy-count / $346k -> $638k buy-USD second observation becomes A
- low liquidity, honeypot, wash trading and already-vertical moves hard reject
- Smart Money aggregation counts distinct makers
- A-alert cooldown / score escalation behavior
- two full fake scan cycles persist state and emit exactly one A alert on cycle 2

## M2 after data collection

M1 intentionally does not tune for maximum alerts. Once candidate events and
forward prices accumulate, M2 should add a frozen outcome evaluator at e.g.
5m / 15m / 30m / 1h and measure:

- max favorable excursion after signal
- max adverse excursion after signal
- time to +20% / +50% / +100%
- rug / liquidity-collapse incidence
- precision of A vs B
- whether Smart Money clustering adds independent value after turnover /
  acceleration controls

Only after that evidence should thresholds be tightened / loosened or any
execution layer even be discussed.

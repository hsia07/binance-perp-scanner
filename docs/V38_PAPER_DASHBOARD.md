# Structure v3.8 Forward Paper Dashboard

## Purpose

This dashboard is a read-only observability layer for the frozen Structure v3.8 forward-paper validation.
It does **not** place orders and it does **not** use the exchange/VST account equity for sizing.

Primary research account:

- Starting shadow equity: **1000 USDT**
- 1 full allocated R: **1% = 10 USDT**
- STRONG: 1.00R = 10 USDT risk budget
- FAVORABLE: 0.50R = 5 USDT
- NEUTRAL: 0.25R = 2.5 USDT
- HOSTILE: 0.10R = 1 USDT
- Actual exchange/VST balance: **ignored** for v3.8 sizing/performance

The fixed-10U-per-R curve is the primary research view. A compounded-equity curve is display-only and must not be used to alter the frozen promotion gate.

## Dashboard contents

The UI reads these files only:

- `forward_paper/v1/forward_trades.csv`
- `forward_paper/v1/decisions.jsonl`
- `forward_paper/v1/gate_status.json`
- `forward_paper/v1/shadow_config.json`
- `research_specs/v38_validation_plan.json`

It displays:

- 1000U shadow equity curve
- closed/open trade counts
- PF, allocated AvgR, cumulative allocated R, MaxDD
- current frozen forward-gate progress
- every forward trade and its entry / SL / TP / regime tier / risk weight / outcome
- OPEN / REJECT / SKIP decision events
- full decision trace including reason codes, score components, confluences, market context, and structural context

## Start locally on the VM

```bash
cd /path/to/binance-perp-scanner
python3 scripts/v38_paper_dashboard.py
```

Default URL on the VM:

```text
http://127.0.0.1:8787
```

The default is intentionally loopback-only. Do not expose the unauthenticated dashboard directly to the public internet.

For remote viewing, prefer an SSH tunnel or a private overlay network. Example SSH tunnel from your computer:

```bash
ssh -L 8787:127.0.0.1:8787 <vm-user>@<vm-host>
```

Then browse to `http://127.0.0.1:8787` locally.

## Record a decision trace

The live v3.8 candidate pipeline should import `record_decision()` from `scripts.v38_decision_log`, or use the CLI during integration testing.

Example rejected candidate:

```bash
python3 scripts/v38_decision_log.py \
  --symbol ABCUSDT \
  --side SHORT \
  --verdict REJECT \
  --reason opposing_4h_support_too_close \
  --reason insufficient_structural_rr \
  --regime-score 0.61 \
  --regime-tier FAVORABLE \
  --risk-weight-r 0.5 \
  --entry 1.234 \
  --stop 1.270 \
  --target 1.160 \
  --structural-rr 2.06 \
  --confluence fib=true \
  --confluence fvg=true \
  --structure bos_confirmed=true \
  --structure rejection_confirmed=true
```

The above is only a logging example. Do not fabricate events in the real forward journal.

## Important accounting semantics

`forward_trades.csv` uses `net_r` for the result after the frozen risk allocation and after fees/slippage/funding. The dashboard converts this to the primary shadow P/L as:

```text
shadow_pnl_usdt = net_r * 10 USDT
```

For display only, an estimated raw-R result can be reconstructed as:

```text
raw_net_r ~= net_r / risk_weight_r
```

when `risk_weight_r > 0`.

## Frozen-strategy rule

Dashboard / paper-account code is infrastructure only. It must never retune or change:

- Candidate A entry
- SL
- TP
- fee assumptions
- Regime Score v1 component weights
- regime thresholds
- risk tiers

Any strategy change requires a new separately named research version and cannot be silently folded into v3.8.

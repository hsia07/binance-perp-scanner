# Binance Perpetual Scanner

## Isolated paper trading core (development)

An additive paper-only runtime is available via `python -m trading_core --help`.
See [the Chinese usage guide](docs/PAPER_TRADING_GUIDE.md) for offline demo,
replay, public-feed paper observation, controls, and explicit readiness limits.
It does not enable exchange orders or alter the production scanner.

A separate, default-locked [testnet execution experiment](docs/TESTNET_EXECUTION_GUIDE.md)
adds durable order intents, exchange-side SL/TP and supervised reconciliation.
`strategy-watch` connects the shared breakout/retest hypothesis to one demo
plan with risk sizing and local alerts. It does not consume the legacy scanner's
signals and has not been validated against the online demo exchange.
Optional `--user-stream` adds demo WebSocket evidence and reconciliation gates;
an explicitly enabled, separate `notify` process can forward alerts to HTTPS.
Neither online stream connectivity nor external alert delivery has been verified.

Fully independent AI-driven scanner for Binance USD-M perpetual futures. 

**Status:** Independent project, isolated from stocktrade.

## Architecture

- **Universe**: Canonical Binance exchangeInfo reconciliation with hard invariants
- **Stage 1**: Full-market lightweight scan (all valid perpetuals)
- **Deep Scan**: Targeted technical analysis on triggers only
- **Decision Gate**: Structured LONG/SHORT/WATCH/NO_TRADE/VETO judgments
- **Audit**: Verifiable snapshot with complete roster

## Requirements

- Python 3.10+
- requests, pandas, numpy

## Quick Start

```bash
pip install -r requirements.txt
python scripts/binance_preflight.py
python scripts/run_scan.py
```

## Artifacts

All runs produce `artifacts/binance_usdm_snapshot.json` with complete audit trail.

## Testing

```bash
pytest tests/
```

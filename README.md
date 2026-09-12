# Binance Perpetual Scanner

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

#!/usr/bin/env python3
"""Research-only v14 path substrate builder.
Consumes the frozen OI parent and historical Binance Vision 15m archives.
No strategy selection, no order placement, and no Final Holdout access.
"""

from pathlib import Path

PARENT = Path("parent/oi_positioning_factor_panel.csv.gz")
OUTPUT = Path("backtest_results/v14_path_substrate_v1")


def main():
    if not PARENT.exists():
        raise SystemExit(f"missing parent: {PARENT}")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    print("v14 path substrate builder initialized")


if __name__ == "__main__":
    main()

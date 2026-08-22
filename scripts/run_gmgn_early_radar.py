#!/usr/bin/env python3
import fcntl
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gmgn_early_radar import EarlyRadar, RadarConfig
from gmgn_early_radar.gmgn_cli import GMGNCliClient


def _print_alert(alert):
    f = alert.get("features", {})
    print(
        "GMGN_A_ALERT "
        f"{str(alert.get('chain', '')).upper()} "
        f"{alert.get('symbol') or '?'} "
        f"mcap=${float(alert.get('market_cap') or 0):,.0f} "
        f"liq=${float(alert.get('liquidity') or 0):,.0f} "
        f"buys5m={int(alert.get('buys_5m') or 0)} "
        f"buy5m=${float(alert.get('buy_volume_5m') or 0):,.0f} "
        f"buyAccel={float(f.get('buy_count_acceleration_5m') or 0):.2f}x "
        f"usdAccel={float(f.get('buy_usd_acceleration_5m') or 0):.2f}x "
        f"smart15m={int(alert.get('smartmoney_buy_wallets_15m') or 0)} "
        f"score={int(alert.get('score') or 0)} "
        f"address={alert.get('address')}"
    )


def main() -> int:
    cfg = RadarConfig()
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    client = GMGNCliClient(command=cfg.cli_command, timeout_seconds=cfg.cli_timeout_seconds)

    # Fast fail before touching state. The API key should be configured on the
    # VM itself; this script never reads, prints, or persists the key value.
    if not client.config_check():
        print(
            "GMGN radar not configured: run `gmgn-cli config` on the VM with "
            "a READ-ONLY GMGN API key and whitelist the VM IPv4.",
            file=sys.stderr,
        )
        return 2

    with cfg.lock_path.open("a+", encoding="utf-8") as lock_file:
        try:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            # A previous minute is still running. Skipping is safer than
            # overlapping state/JSONL writes and hammering the API.
            print(json.dumps({"status": "SKIPPED_OVERLAP"}, sort_keys=True))
            return 0

        radar = EarlyRadar(cfg=cfg, client=client)
        summary = radar.run_once()
        for alert in summary.get("alerts", []):
            _print_alert(alert)
        print(json.dumps({"status": "OK", **summary}, ensure_ascii=False, sort_keys=True))

        # A chain-level query failure is visible in the JSON/log but does not
        # poison future minute runs. Return non-zero only if every chain failed
        # before producing any merged/enriched data.
        useful = any(
            row.get("merged", 0) > 0 or row.get("enriched", 0) > 0
            for row in summary.get("chains", {}).values()
        )
        return 0 if useful else 1


if __name__ == "__main__":
    raise SystemExit(main())

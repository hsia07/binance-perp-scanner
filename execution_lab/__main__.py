"""Explicit, supervised testnet experiment CLI. Never reads mainnet key names."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import time

from .client import Credentials, DemoClient, ExchangeError, OrdersLocked
from .controller import Controller, Plan
from .journal import Journal


def main(argv=None):
    parser = argparse.ArgumentParser(description="Supervised Binance demo experiment; no mainnet support")
    parser.add_argument("--db", required=True)
    parser.add_argument("--enable-testnet-orders", action="store_true", help="explicitly permits DEMO exchange writes")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="local journal only; no credentials or network")
    sub.add_parser("preflight", help="signed read-only demo account inspection; no database creation")
    run = sub.add_parser("run", help="start/resume one supervised demo plan; Ctrl+C stops polling, not exchange orders")
    run.add_argument("--plan", help="JSON plan required only for an empty journal")
    run.add_argument("--poll-seconds", type=int, default=5)
    sub.add_parser("reconcile", help="one reconciliation step; may cancel/protect/close owned demo orders")
    args = parser.parse_args(argv)
    journal = None
    try:
        if args.command == "status":
            path = Path(args.db).resolve()
            with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
                row = db.execute("SELECT body FROM journal WHERE id=1").fetchone()
                print(json.dumps(json.loads(row[0]), indent=2))
            return 0
        if args.command in {"run", "reconcile"} and not args.enable_testnet_orders:
            raise OrdersLocked("explicit --enable-testnet-orders is required")
        credentials = Credentials(os.environ.get("BINANCE_DEMO_API_KEY", ""), os.environ.get("BINANCE_DEMO_API_SECRET", ""))
        client = DemoClient(credentials, enable_testnet_orders=args.enable_testnet_orders)
        if args.command == "preflight":
            snapshot = client.snapshot()
            print(json.dumps({"environment": client.environment, "orders_enabled": False,
                              "snapshot": snapshot}, indent=2, allow_nan=False))
            return 0
        journal = Journal(args.db, credentials.fingerprint)
        controller = Controller(client, journal)
        if args.command == "reconcile":
            state = controller.tick()
            print(json.dumps(state, indent=2))
            return 2 if state["phase"] == "HALTED" else 0
        if args.poll_seconds < 5:
            raise ValueError("poll interval must be at least 5 seconds")
        if journal.read()["phase"] == "EMPTY":
            if not args.plan:
                raise ValueError("empty journal requires --plan JSON file")
            controller.start(Plan(**json.loads(Path(args.plan).read_text())))
        elif args.plan:
            raise ValueError("existing journal: omit --plan to reconcile the saved intent")
        while True:
            state = controller.tick()
            print(json.dumps({"phase": state["phase"], "reason": state.get("reason"), "environment": client.environment}), flush=True)
            if state["phase"] == "DONE":
                return 0
            if state["phase"] == "HALTED" and state.get("reason") != "EXIT_REQUIRED":
                # No uncontrolled retry loop for 429, unknown writes or schema faults.
                print("Supervision required. Exchange orders/positions may still exist; inspect before explicit reconcile.")
                return 2
            time.sleep(args.poll_seconds)
    except KeyboardInterrupt:
        print("Polling stopped. This does not cancel exchange orders or prove the demo account is flat.")
        return 130
    except (ValueError, KeyError, TypeError, ArithmeticError, OSError, sqlite3.Error, ExchangeError, OrdersLocked) as exc:
        # Avoid signed URLs, key values, input file contents or raw exchange errors.
        print("Stopped: " + type(exc).__name__ + ". Inspect local journal and demo account before retrying.")
        return 2
    finally:
        if journal is not None:
            journal.close()


if __name__ == "__main__":
    raise SystemExit(main())

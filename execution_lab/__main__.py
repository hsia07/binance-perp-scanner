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
from .bridge import DemoMarketFeed, StrategyBridge
from .stream import UserStream, StreamFailure
from .notifications import AlertDelivery


def main(argv=None):
    parser = argparse.ArgumentParser(description="Supervised Binance demo experiment; no mainnet support")
    parser.add_argument("--db", required=True)
    parser.add_argument("--enable-testnet-orders", action="store_true", help="explicitly permits DEMO exchange writes")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="local journal only; no credentials or network")
    sub.add_parser("alerts", help="local critical alerts; does not send messages")
    notify = sub.add_parser("notify", help="deliver one due alert to an explicitly configured HTTPS webhook")
    notify.add_argument("--enable-alert-delivery", action="store_true")
    sub.add_parser("preflight", help="signed read-only demo account inspection; no database creation")
    run = sub.add_parser("run", help="start/resume one supervised demo plan; Ctrl+C stops polling, not exchange orders")
    run.add_argument("--plan", help="JSON plan required only for an empty journal")
    run.add_argument("--poll-seconds", type=int, default=5)
    run.add_argument("--user-stream", action="store_true", help="enable optional demo user WebSocket")
    watch = sub.add_parser("strategy-watch", help="one-symbol demo market -> strategy -> risk -> demo orders")
    watch.add_argument("--symbol", required=True)
    watch.add_argument("--poll-seconds", type=int, default=15)
    watch.add_argument("--user-stream", action="store_true")
    sub.add_parser("reconcile", help="one reconciliation step; may cancel/protect/close owned demo orders")
    args = parser.parse_args(argv)
    journal = None
    stream = None
    try:
        if args.command == "notify":
            delivery = AlertDelivery(args.db, os.environ.get("DEMO_ALERT_WEBHOOK", ""), enabled=args.enable_alert_delivery)
            try:
                print(delivery.once())
            finally:
                delivery.close()
            return 0
        if args.command in {"status", "alerts"}:
            path = Path(args.db).resolve()
            with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
                if args.command == "alerts":
                    print(json.dumps([json.loads(r[0]) for r in db.execute("SELECT body FROM alerts ORDER BY rowid")], indent=2))
                else:
                    row = db.execute("SELECT body FROM journal WHERE id=1").fetchone()
                    print(json.dumps(json.loads(row[0]), indent=2))
            return 0
        if args.command in {"run", "reconcile", "strategy-watch"} and not args.enable_testnet_orders:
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
        if args.user_stream:
            stream = UserStream(controller)
            stream.open()
        is_strategy = args.command == "strategy-watch"
        bridge, feed = (StrategyBridge(controller), DemoMarketFeed(client)) if is_strategy else (None, None)
        if is_strategy and journal.read().get("strategy_symbol", args.symbol) != args.symbol:
            raise ValueError("symbol does not match saved experiment")
        if not is_strategy and journal.read()["phase"] == "EMPTY":
            if not args.plan:
                raise ValueError("empty journal requires --plan JSON file")
            controller.start(Plan(**json.loads(Path(args.plan).read_text())))
        elif not is_strategy and args.plan:
            raise ValueError("existing journal: omit --plan to reconcile the saved intent")
        while True:
            if stream:
                stream.poll()
                stream.reconcile()
            if is_strategy and journal.read()["phase"] == "EMPTY":
                if journal.read().get("signal"):
                    raise ValueError("reserved signal requires inspection; automatic resubmission disabled")
                feed.refresh_specs()
                reason = bridge.observe(feed.snapshot(args.symbol))
                print(json.dumps({"strategy_reason": reason}), flush=True)
            state = controller.tick()
            print(json.dumps({"phase": state["phase"], "reason": state.get("reason"), "environment": client.environment}), flush=True)
            if state["phase"] == "DONE":
                return 0
            if state["phase"] == "HALTED" and state.get("reason") != "EXIT_REQUIRED":
                # No uncontrolled retry loop for 429, unknown writes or schema faults.
                print("Supervision required. Exchange orders/positions may still exist; inspect before explicit reconcile.")
                return 2
            time.sleep(min(args.poll_seconds, 5) if stream else args.poll_seconds)
    except KeyboardInterrupt:
        print("Polling stopped. This does not cancel exchange orders or prove the demo account is flat.")
        return 130
    except (ValueError, KeyError, TypeError, ArithmeticError, OSError, sqlite3.Error, ExchangeError, OrdersLocked, StreamFailure) as exc:
        # Avoid signed URLs, key values, input file contents or raw exchange errors.
        if journal is not None:
            try:
                with journal.lock():
                    state = journal.read()
                    if state["phase"] != "DONE":
                        state.update(phase="HALTED", reason="CLI_ERROR_" + type(exc).__name__)
                        journal.save(state, state["reason"])
            except (OSError, sqlite3.Error, RuntimeError):
                print("Local alert persistence failed; inspect demo account directly.")
        print("Stopped: " + type(exc).__name__ + ". Inspect local journal and demo account before retrying.")
        return 2
    finally:
        if stream is not None:
            stream.close()
        if journal is not None:
            journal.close()


if __name__ == "__main__":
    raise SystemExit(main())

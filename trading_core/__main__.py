"""Run with python -m trading_core --help. All actions are PAPER ONLY."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys
import time

from .engine import Engine
from .feed import PublicFeed
from .models import Candle, Config, Market, canonical


def demo_events():
    """Synthetic scenario exercising strategy->order->fill->exit. NOT evidence of edge."""
    hour = 3_600_000
    start = 1_800_000_000_000 // hour * hour
    candles = [Candle(start + i * hour, start + (i + 1) * hour - 1, 100, 101, 99, 100) for i in range(22)]
    candles.append(Candle(start + 22 * hour, start + 23 * hour - 1, 100, 104, 100, 103))
    def market(t, price, bars):
        return Market("DEMOUSDT", t, t, price - .01, price + .01, 1000, 1000, price,
                      .01, .001, .001, 5, tuple(bars))
    yield market(start + 23 * hour, 103, candles)
    candles.append(Candle(start + 23 * hour, start + 24 * hour - 1, 101, 102.5, 100.8, 102))
    t = start + 24 * hour
    yield market(t, 102, candles)
    yield market(t + 1000, 101.8, candles)
    yield market(t + 2000, 107, candles)


def main(argv=None):
    p = argparse.ArgumentParser(description="Isolated paper trading runtime. Real orders are unavailable.")
    p.add_argument("--db", required=True, help="explicit SQLite paper ledger path outside production artifacts")
    p.add_argument("--config", help="JSON Config overrides; must match ledger on restart")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("demo", help="synthetic end-to-end scenario; requires new ledger")
    sub.add_parser("status")
    sub.add_parser("audit", help="verify checksums and print full stored decision events")
    for name in ("pause", "resume", "flatten"):
        sub.add_parser(name, help="paper control; flatten awaits fresh market data")
    r = sub.add_parser("replay", help="chronological JSONL market/funding inputs; requires new ledger")
    r.add_argument("input")
    w = sub.add_parser("watch", help="public market observations + paper fills only; no API keys")
    w.add_argument("--symbols", nargs="+", default=["BTCUSDT", "ETHUSDT"])
    w.add_argument("--poll-seconds", type=float, default=15)
    w.add_argument("--iterations", type=int, default=0, help="0 = continuous")
    args = p.parse_args(argv)
    cfg = Config(**json.loads(Path(args.config).read_text())) if args.config else Config()
    db_path = Path(args.db).expanduser()
    if args.command in ("demo", "replay") and db_path.exists():
        p.error("demo/replay require a NEW ledger; existing evidence will not be overwritten")
    if args.command == "watch" and (args.poll_seconds < 5 or len(args.symbols) > 5 or args.iterations < 0):
        p.error("watch: poll >=5 seconds, <=5 symbols, iterations >=0")
    engine = Engine(args.db, cfg)
    try:
        if args.command == "demo":
            for m in demo_events():
                engine.step(m)
        elif args.command == "replay":
            with open(args.input, encoding="utf-8") as source:
                for number, line in enumerate(source, 1):
                    if not line.strip():
                        continue
                    item = json.loads(line)
                    if item.get("type") == "funding":
                        engine.settle_funding(**item["data"])
                    elif item.get("type") == "market":
                        engine.step(Market.from_dict(item["data"]))
                    else:
                        raise ValueError("unsupported replay event at line " + str(number))
        elif args.command == "audit":
            engine.store.verify()
            for e in engine.store.events():
                print(canonical(e))
            return 0
        elif args.command in ("pause", "resume", "flatten"):
            engine.control(args.command)
        elif args.command == "watch":
            feed = PublicFeed()
            i = 0
            errors = 0
            print("PAPER ONLY: polling cannot reconstruct intrapoll stops; not real trading performance.", file=sys.stderr)
            while not args.iterations or i < args.iterations:
                try:
                    # Refresh symbol/filter rules each observation cycle.
                    feed.refresh_specs()
                    for sym in args.symbols:
                        sym = sym.upper()
                        state = engine.store.read()
                        opened = [o["created_ms"] for o in state["orders"].values() if o["symbol"] == sym]
                        if opened:
                            since = state["funding_coverage"].get(sym, min(opened))
                            for event in feed.funding_since(sym, since):
                                engine.reconcile_funding(**event)
                        reason = engine.step(feed.snapshot(sym.upper()))
                        print(canonical({"symbol": sym.upper(), "result": reason, "status": engine.status()}), flush=True)
                except Exception as exc:
                    # Do not print URLs/response bodies/credentials. Persistent pause cancels new entries.
                    engine.control("pause")
                    errors += 1
                    print(canonical({"error": type(exc).__name__, "action": "PAUSED_NEW_ENTRIES", "live_locked": True}), flush=True)
                i += 1
                if not args.iterations or i < args.iterations:
                    time.sleep(args.poll_seconds)
        print(json.dumps(engine.status(), ensure_ascii=False, indent=2))
        return 1 if args.command == "watch" and errors else 0
    finally:
        engine.store.close()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError) as exc:
        print("ERROR: " + str(exc), file=sys.stderr)
        raise SystemExit(2)

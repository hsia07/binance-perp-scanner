import copy
from dataclasses import asdict, replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from trading_core.__main__ import demo_events, main
from trading_core.engine import Engine
from trading_core.feed import PublicFeed
from trading_core.models import Candle, Config, Market
from trading_core.research_metrics import trade_metrics
from trading_core.strategy import evaluate


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "paper.db"
        self.engine = Engine(self.path)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.engine.store.close)

    def quote(self, price=100, t=1_800_000_000_000, depth=1000, symbol="TESTUSDT"):
        return Market(symbol, t, t, price-.01, price+.01, depth, depth, price,
                      .01, .001, .001, 5, ())

    def order(self, side="LONG", qty_depth=1000):
        m = self.quote()
        self.engine.step(m)
        plan = dict(setup_id="test-plan", symbol=m.symbol, side=side, entry=100,
                    stop=95 if side == "LONG" else 105, target=110 if side == "LONG" else 90,
                    created_ms=m.asof_ms, expires_ms=m.asof_ms+900000,
                    strategy_version="test", signal_bar_ms=m.asof_ms-1)
        with self.engine.store.transaction() as state:
            self.assertEqual(self.engine._submit(state, m, plan), "ORDER_ACCEPTED_PAPER")
        fill = self.quote(99.8 if side == "LONG" else 100.2, m.asof_ms+1000, qty_depth)
        self.engine.step(fill)
        return m, fill

    def test_synthetic_end_to_end_uses_real_strategy(self):
        results = [self.engine.step(m) for m in demo_events()]
        self.assertEqual(results[0], "BREAKOUT_CONFIRMED")
        self.assertEqual(results[1], "ORDER_ACCEPTED_PAPER")
        self.assertEqual(self.engine.status()["closed_trades"], 1)
        self.assertFalse(self.engine.status()["positions"])
        self.assertTrue(self.engine.status()["live_locked"])
        kinds = [x["kind"] for x in self.engine.store.events()]
        self.assertIn("ENTRY_FILL_PAPER", kinds)
        self.assertIn("EXIT_FILL_PAPER", kinds)
        self.assertTrue(self.engine.store.verify())

    def test_short_linear_cash_pnl(self):
        _, fill = self.order("SHORT")
        p = self.engine.status()["positions"]["TESTUSDT"]
        balance = self.engine.status()["balance"]
        m = self.quote(89, fill.asof_ms+1000)
        self.engine.step(m)
        exit_price = m.ask * 1.0005
        expected = balance + (p["entry"]-exit_price)*p["qty"] - exit_price*p["qty"]*.0005
        self.assertAlmostEqual(self.engine.status()["balance"], expected)

    def test_partial_fill_duplicate_and_restart(self):
        _, fill = self.order(qty_depth=.05)
        first = self.engine.status()["positions"]["TESTUSDT"]["qty"]
        self.assertEqual(first, .005)
        self.assertEqual(self.engine.step(fill), "DUPLICATE_OR_OLD_QUOTE")
        second_engine = Engine(self.path)
        self.addCleanup(second_engine.store.close)
        self.assertEqual(second_engine.step(fill), "DUPLICATE_OR_OLD_QUOTE")
        second_engine.step(replace(fill, asof_ms=fill.asof_ms+1000, quote_ms=fill.quote_ms+1000))
        self.assertAlmostEqual(second_engine.status()["positions"]["TESTUSDT"]["qty"], 2*first)

    def test_stop_cancels_remaining_entry_and_exits_in_parts(self):
        _, fill = self.order(qty_depth=.1)
        stop = self.quote(94, fill.asof_ms+1000, depth=.05)
        self.engine.step(stop)
        state = self.engine.store.read()
        self.assertEqual(state["orders"]["test-plan"]["status"], "CANCELLED")
        self.assertEqual(state["positions"]["TESTUSDT"]["exit_reason"], "STOP")
        self.assertAlmostEqual(state["positions"]["TESTUSDT"]["qty"], .005)
        # A rebound does not resurrect the stopped position or pending entry.
        self.engine.step(self.quote(99, stop.asof_ms+1000))
        self.assertFalse(self.engine.status()["positions"])

    def test_data_gap_halts_persistently(self):
        _, fill = self.order()
        self.engine.step(self.quote(100, fill.asof_ms+180000))
        self.assertEqual(self.engine.status()["halt_reason"], "DATA_GAP_WITH_EXPOSURE")
        with self.assertRaises(ValueError):
            self.engine.control("resume")
        other = Engine(self.path)
        self.addCleanup(other.store.close)
        self.assertTrue(other.status()["halted"])

    def test_audit_failure_rolls_back_fill_and_quote(self):
        m, _ = self.order(qty_depth=0)
        before = self.engine.store.read()
        with patch.object(self.engine.store, "event", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.engine.step(self.quote(99.8, m.asof_ms+2000))
        self.assertEqual(self.engine.store.read(), before)

    def test_paused_new_entries_still_exit(self):
        _, fill = self.order()
        self.engine.control("pause")
        self.engine.step(self.quote(94, fill.asof_ms+1000))
        self.assertFalse(self.engine.status()["positions"])

    def test_flatten_waits_for_new_quote(self):
        _, fill = self.order()
        self.engine.control("flatten")
        self.assertTrue(self.engine.status()["positions"])
        self.assertEqual(self.engine.step(fill), "DUPLICATE_OR_OLD_QUOTE")
        self.engine.step(self.quote(100, fill.asof_ms+1000))
        self.assertFalse(self.engine.status()["positions"])

    def test_funding_sign_idempotency_and_late_rejection(self):
        _, fill = self.order("SHORT")
        qty = self.engine.status()["positions"]["TESTUSDT"]["qty"]
        paid = self.engine.settle_funding("TESTUSDT", fill.asof_ms+100, .001, 100)
        self.assertAlmostEqual(paid, -qty*.1)
        self.assertEqual(self.engine.settle_funding("TESTUSDT", fill.asof_ms+100, .001, 100), "DUPLICATE_FUNDING")
        with self.assertRaises(ValueError):
            self.engine.settle_funding("TESTUSDT", fill.asof_ms-1, .001, 100)

    def test_stale_quote_no_fills(self):
        m, _ = self.order(qty_depth=0)
        stale = replace(self.quote(99.8, m.asof_ms+2000), asof_ms=m.asof_ms+20000)
        self.assertEqual(self.engine.step(stale), "STALE_QUOTE")
        self.assertFalse(self.engine.status()["positions"])

    def test_bad_market_and_config_fail_closed(self):
        for mode in ("live", "testnet", "LIVE"):
            with self.assertRaises(ValueError):
                Config(mode=mode)
        for kwargs in ({"mark": float("nan")}, {"bid": 101, "ask": 100}, {"step_size": 0}):
            with self.assertRaises(ValueError):
                self.engine.step(replace(self.quote(), **kwargs))
        with self.assertRaises(ValueError):
            Engine(self.path, Config(initial_balance=121))

    def test_no_fill_on_signal_quote_and_expired_order(self):
        m, fill = self.order(qty_depth=0)
        self.assertFalse(self.engine.status()["positions"])
        with self.engine.store.transaction() as s:
            s["orders"]["test-plan"]["expires_ms"] = fill.asof_ms+500
        self.engine.step(self.quote(99.8, fill.asof_ms+1000))
        self.assertEqual(self.engine.store.read()["orders"]["test-plan"]["status"], "CANCELLED")

    def test_portfolio_risk_reserves_unfilled_orders(self):
        self.order(qty_depth=0)
        m = self.quote(100, 1_800_000_002_000)
        o = self.engine.store.read()["orders"]["test-plan"]
        with self.engine.store.transaction() as s:
            risk, margin = self.engine._exposure(s)
            self.assertGreater(risk, 0)
            self.assertLessEqual(risk, 120*.005+1e-9)
            self.assertLessEqual(margin, 120*.4)
            result = self.engine._submit(s, m, dict(o, setup_id="another"))
            self.assertEqual(result, "SYMBOL_ALREADY_OWNED")

    def test_unclosed_candle_cannot_trigger(self):
        m = next(demo_events())
        earlier = replace(m, asof_ms=m.asof_ms-1000, quote_ms=m.quote_ms-1000)
        _, plan, reason = evaluate(earlier, None, Config())
        self.assertIsNone(plan)
        self.assertEqual(reason, "NO_BREAKOUT")

    def test_daily_loss_persisted(self):
        m = self.quote()
        self.engine.step(m)
        with self.engine.store.transaction() as s:
            s["balance"] = 115
        self.engine.step(self.quote(100, m.asof_ms+1000))
        self.assertEqual(self.engine.status()["halt_reason"], "DAILY_LOSS_LIMIT")

    def test_checksum_corruption_detected(self):
        self.engine.store.db.execute("UPDATE events SET payload='{}' WHERE seq=1")
        with self.assertRaises(ValueError):
            self.engine.store.verify()

    def test_public_feed_cannot_call_account_or_order(self):
        feed = PublicFeed()
        for endpoint in ("/fapi/v1/order", "/fapi/v2/account", "https://example.org"):
            with self.assertRaises(ValueError):
                feed.get(endpoint)

    def test_new_metrics_use_initial_risk_not_mae(self):
        result = trade_metrics("SHORT", 100, 90, 2, 105, .1, .09, -.02)
        self.assertEqual(result["gross_return"], .1)
        self.assertEqual(result["initial_price_risk"], 10)
        self.assertAlmostEqual(result["net_r_multiple"], 1.983)
        self.assertEqual(trade_metrics("SHORT", 100, 110, 2, 105, 0, 0, 0)["gross_return"], -.1)

    def test_replay_same_inputs_same_ledger_events(self):
        events = list(demo_events())
        for m in events:
            self.engine.step(m)
        other = Engine(Path(self.tmp.name)/"other.db")
        self.addCleanup(other.store.close)
        for m in events:
            other.step(m)
        self.assertEqual(self.engine.store.events(), other.store.events())
        self.assertEqual(self.engine.status(), other.status())

    def test_late_published_funding_uses_old_inventory_after_exit(self):
        _, fill = self.order("SHORT")
        qty = self.engine.status()["positions"]["TESTUSDT"]["qty"]
        self.engine.step(self.quote(89, fill.asof_ms+2000))
        self.assertFalse(self.engine.status()["positions"])
        before = self.engine.status()["balance"]
        cost = self.engine.reconcile_funding("TESTUSDT", fill.asof_ms+1000, .001, 100, fill.asof_ms+3000)
        self.assertAlmostEqual(cost, -qty*.1)
        self.assertAlmostEqual(self.engine.status()["balance"], before + qty*.1)
        self.assertEqual(self.engine.reconcile_funding("TESTUSDT", fill.asof_ms+1000, .001, 100,
                                                     fill.asof_ms+4000), "DUPLICATE_FUNDING")

    def test_funding_same_millisecond_inventory_is_ambiguous(self):
        _, fill = self.order()
        with self.assertRaises(ValueError):
            self.engine.reconcile_funding("TESTUSDT", fill.asof_ms, .001, 100, fill.asof_ms+1000)

    def test_paper_cannot_touch_research_paths(self):
        for path in (Path(self.tmp.name)/"events.jsonl", Path(self.tmp.name)/"persistent-artifacts"/"test.db"):
            with self.assertRaises(ValueError):
                Engine(path)

    def test_setup_expires_by_elapsed_bars_not_observation_count(self):
        m = next(demo_events())
        state, _, _ = evaluate(m, None, Config())
        candles = list(m.candles)
        for i in range(5):
            start = candles[-1].close_ms+1
            candles.append(Candle(start, start+m.interval_ms-1, 102, 103, 101, 102))
        new = replace(m, candles=tuple(candles), asof_ms=candles[-1].close_ms+1,
                      quote_ms=candles[-1].close_ms+1)
        _, plan, reason = evaluate(new, state, Config())
        self.assertEqual(reason, "SETUP_EXPIRED")
        self.assertIsNone(plan)

    def test_public_response_contract_and_filters(self):
        feed = PublicFeed()
        spec = {"symbol": "TESTUSDT", "status": "TRADING", "contractType": "PERPETUAL", "quoteAsset": "USDT",
                "filters": [{"filterType": "PRICE_FILTER", "tickSize": "0.01"},
                            {"filterType": "LOT_SIZE", "stepSize": "0.001", "minQty": "0.001"},
                            {"filterType": "MIN_NOTIONAL", "notional": "5"}]}
        replies = {"/fapi/v1/exchangeInfo": {"symbols": [spec]}, "/fapi/v1/klines": [],
                   "/fapi/v1/premiumIndex": {"markPrice": "100", "time": 10000},
                   "/fapi/v1/ticker/bookTicker": {"bidPrice": "99.99", "askPrice": "100.01", "bidQty": "3", "askQty": "2", "time": 9999},
                   "/fapi/v1/time": {"serverTime": 10001}}
        with patch.object(feed, "get", side_effect=lambda path, **kwargs: replies[path]):
            market = feed.snapshot("TESTUSDT")
        self.assertEqual(market.quote_ms, 9999)
        self.assertEqual(market.min_notional, 5)

    def test_stop_with_empty_book_keeps_exit_pending(self):
        _, fill = self.order()
        self.engine.step(self.quote(94, fill.asof_ms+1000, depth=0))
        self.assertEqual(self.engine.status()["positions"]["TESTUSDT"]["exit_reason"], "STOP")
        self.assertTrue(any(e["kind"] == "EXIT_WAIT_DEPTH" for e in self.engine.store.events()))

    def test_limit_price_cannot_fill_if_slippage_exceeds_limit(self):
        m, _ = self.order(qty_depth=0)
        self.engine.step(self.quote(99.99, m.asof_ms+2000))
        self.assertFalse(self.engine.status()["positions"])

    def test_minimum_size_reject_never_rounds_up_risk(self):
        m = replace(self.quote(), min_notional=10000)
        self.engine.step(m)
        plan = dict(setup_id="oversized", symbol=m.symbol, side="LONG", entry=100, stop=95, target=110,
                    created_ms=m.asof_ms, expires_ms=m.asof_ms+10000)
        with self.engine.store.transaction() as s:
            self.assertEqual(self.engine._submit(s, m, plan), "SIZE_BELOW_EXCHANGE_MINIMUM")
        self.assertFalse(self.engine.status()["open_orders"])


if __name__ == "__main__":
    unittest.main()

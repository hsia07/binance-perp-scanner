"""Regression tests for M1A_1_UPSTREAM_CORRECTNESS_FIX.

Two pre-existing bugs found during M1A review, fixed here:
1. stage1.py read a nonexistent "quoteAsset" ticker field (real field is
   "quoteVolume") - volume_24h was always 0.0.
2. deep_scan.py fetched only 24 1h candles, one short of EMA-26's minimum
   of 26 - 1h ema_26 was structurally always None, and 1H trend was always
   "UNKNOWN" as a direct consequence.

No live network calls are made anywhere in this file.
"""

from scanner.stage1 import Stage1Scanner
from scanner.deep_scan import DeepScanner
from scanner.decision_gate import DecisionGate
from scanner.indicators import TechnicalIndicators
from tests.conftest import FakeBinanceClient, make_klines


# ---------------------------------------------------------------------
# Volume fix
# ---------------------------------------------------------------------
class TestVolumeFieldFix:
    def _client_with_ticker(self, ticker_extra: dict):
        ticker = {
            "AUSDT": {
                "symbol": "AUSDT", "lastPrice": "100", "priceChangePercent": "1",
                **ticker_extra,
            }
        }
        mark = {"AUSDT": {"symbol": "AUSDT", "markPrice": "100", "indexPrice": "100", "lastFundingRate": "0.0001"}}
        book = {"AUSDT": {"symbol": "AUSDT", "bidPrice": "99.9", "askPrice": "100.1"}}
        return FakeBinanceClient(ticker_by_symbol=ticker, mark_by_symbol=mark, book_by_symbol=book)

    def test_real_ticker_shaped_fixture_reads_quote_volume_correctly(self):
        """Real Binance ticker/24hr shape (verified live 2026-08-18): the
        quote-asset volume field is "quoteVolume", not "quoteAsset"."""
        client = self._client_with_ticker({"quoteVolume": "8702743504.51", "volume": "136311.600"})
        stage1 = Stage1Scanner(client)
        stage1.scan_all(["AUSDT"])
        assert stage1.results["AUSDT"]["volume_24h"] == 8702743504.51

    def test_missing_quote_volume_stays_none_not_zero(self):
        """A ticker entry that genuinely lacks quoteVolume must not be
        silently treated as zero volume - it's unknown, not zero."""
        client = self._client_with_ticker({})  # no quoteVolume key at all
        stage1 = Stage1Scanner(client)
        stage1.scan_all(["AUSDT"])
        assert stage1.results["AUSDT"]["volume_24h"] is None

    def test_old_wrong_field_name_would_have_produced_zero(self):
        """Documents the bug being fixed: a ticker with the old (wrong)
        "quoteAsset" key but no "quoteVolume" must NOT be read as that
        value - confirms the fix actually switched fields, not just added
        a fallback."""
        client = self._client_with_ticker({"quoteAsset": "999999999"})
        stage1 = Stage1Scanner(client)
        stage1.scan_all(["AUSDT"])
        assert stage1.results["AUSDT"]["volume_24h"] is None

    def test_high_volume_trigger_fires_after_fix(self):
        """Previously dead code: volume_24h was always 0, so this trigger
        branch could never fire. Confirms it now genuinely engages."""
        client = self._client_with_ticker({"quoteVolume": "2000000000"})  # > 1B threshold
        stage1 = Stage1Scanner(client)
        stage1.scan_all(["AUSDT"])
        assert stage1.results["AUSDT"]["stage1_status"] == "STAGE1_TRIGGER"

    def test_missing_volume_does_not_crash_trigger_logic(self):
        client = self._client_with_ticker({})
        stage1 = Stage1Scanner(client)
        # must not raise (None > 1000000000 would TypeError without the guard)
        stage1.scan_all(["AUSDT"])
        assert stage1.results["AUSDT"]["stage1_status"] in ("STAGE1_TRIGGER", "STAGE1_PASS_NO_TRIGGER")

    def test_decision_gate_volume_bonus_applies_after_fix(self):
        gate = DecisionGate()
        stage1_data = {"volume_24h": 600000000.0, "price_change_24h": 0, "funding_rate": 0}
        deep_data = {"indicators_1h": {"rsi": 50}}
        result = gate._make_decision("AUSDT", stage1_data, deep_data)
        # score starts at 50; volume>500M adds +2 -> 52 (only the volume term isolated here)
        assert result["score"] == 52

    def test_decision_gate_handles_missing_volume_without_crash(self):
        gate = DecisionGate()
        stage1_data = {"volume_24h": None, "price_change_24h": 0, "funding_rate": 0}
        deep_data = {"indicators_1h": {"rsi": 50}}
        result = gate._make_decision("AUSDT", stage1_data, deep_data)
        assert result["decision"] != "N8"  # must not hit CALCULATION_ERROR
        assert result["score"] == 50  # no volume bonus, but no crash either


# ---------------------------------------------------------------------
# EMA26 fix
# ---------------------------------------------------------------------
class TestEma26Fix:
    def test_ema_minimum_requirement_is_exactly_period_length(self):
        """Ground truth for the fix: TechnicalIndicators.ema() itself is
        untouched - it needs len(values) >= period, nothing more."""
        values_25 = [float(i) for i in range(25)]
        values_26 = [float(i) for i in range(26)]
        assert TechnicalIndicators.ema(values_25, 26) is None
        assert TechnicalIndicators.ema(values_26, 26) is not None

    def test_deep_scan_1h_ema26_computable_with_new_limit(self):
        """With the fixed limit=100, 1h ema_26 must no longer be
        structurally None."""
        client = FakeBinanceClient(klines_by_symbol={"AUSDT": make_klines(100)})
        deep = DeepScanner(client)
        deep.scan_triggers(["AUSDT"])
        result = deep.results["AUSDT"]
        assert result["deep_scan_status"] == "DEEP_SCAN_COMPLETE"
        assert result["indicators_1h"]["ema_26"] is not None

    def test_deep_scan_requests_at_least_26_1h_candles(self):
        """Guards against the limit ever regressing back below EMA-26's
        minimum requirement."""
        seen_limits = {}

        class RecordingClient(FakeBinanceClient):
            def get_klines(self, symbol, interval, limit=100):
                seen_limits[interval] = limit
                return super().get_klines(symbol, interval, limit)

        client = RecordingClient(klines_by_symbol={"AUSDT": make_klines(100)})
        deep = DeepScanner(client)
        deep.scan_triggers(["AUSDT"])
        assert seen_limits["1h"] >= 26

    def test_insufficient_1h_candles_keeps_ema26_null_and_trend_unknown(self):
        """If Deep Scan is ever fed fewer than 26 1h candles (e.g. a
        symbol newly listed on Binance with little history), ema_26 and
        the 1H trend must fail closed to null/UNKNOWN, not fabricate a
        value or crash."""
        client = FakeBinanceClient(klines_by_symbol={"AUSDT": make_klines(20)})
        deep = DeepScanner(client)
        deep.scan_triggers(["AUSDT"])
        result = deep.results["AUSDT"]
        assert result["deep_scan_status"] == "DEEP_SCAN_COMPLETE"
        assert result["indicators_1h"]["ema_26"] is None

        gate = DecisionGate()
        assert gate._check_ema_cross(result["indicators_1h"]) == "UNKNOWN"

    def test_ema_cross_produces_real_verdict_with_sufficient_data(self):
        """End-to-end proof the fix actually changes behavior: a rising
        price series with 100 1h candles now yields a real BULLISH/BEARISH
        1H trend instead of always UNKNOWN."""
        client = FakeBinanceClient(klines_by_symbol={"AUSDT": make_klines(100, start_price=100.0, step=1.0)})
        deep = DeepScanner(client)
        deep.scan_triggers(["AUSDT"])
        indicators_1h = deep.results["AUSDT"]["indicators_1h"]

        gate = DecisionGate()
        trend = gate._check_ema_cross(indicators_1h)
        assert trend in ("BULLISH", "BEARISH")  # no longer UNKNOWN

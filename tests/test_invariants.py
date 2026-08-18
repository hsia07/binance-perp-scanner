"""
Comprehensive invariant and integration tests for binance-perp-scanner.
Every test exercises real production code paths (UniverseBuilder,
BulkMarketReconciliation, Stage1Scanner, DeepScanner, DecisionGate, Audit)
against deterministic fixtures/mocks (see conftest.py). No live network
calls are made anywhere in this file.
"""

import json
from pathlib import Path

import pytest

from scanner.universe import UniverseBuilder
from scanner.bulk_market import BulkMarketReconciliation
from scanner.stage1 import Stage1Scanner
from scanner.deep_scan import DeepScanner
from scanner.decision_gate import DecisionGate
from scanner.audit import Audit
from scanner.runner import ScannerRunner
from tests.conftest import FakeBinanceClient, make_symbol, make_klines

REPO_ROOT = Path(__file__).parent.parent


class TestUniverseInvariants:
    """Core universe invariants (1-10), exercised through real UniverseBuilder methods."""

    def test_duplicate_deduplication(self):
        """1. Duplicate symbol deduplication"""
        universe = UniverseBuilder()
        universe.raw_symbols = [
            make_symbol("BTCUSDT"),
            make_symbol("BTCUSDT"),  # duplicate
            make_symbol("ETHUSDT"),
        ]
        universe._deduplicate()
        assert len(universe.deduped_symbols) == 2
        assert set(universe.deduped_symbols.keys()) == {"BTCUSDT", "ETHUSDT"}

    def test_valid_excluded_partition(self):
        """2. valid/excluded partition via real parse_exchange_info"""
        exchange_info = {"symbols": [
            make_symbol("BTCUSDT"),
            make_symbol("ETHUSDT", status="BREAK"),
        ]}
        universe = UniverseBuilder()
        assert universe.parse_exchange_info(exchange_info)
        assert set(universe.valid_perpetuals.keys()) == {"BTCUSDT"}
        assert set(universe.excluded.keys()) == {"ETHUSDT"}

    def test_valid_excluded_disjoint(self):
        """3. valid ∩ excluded == empty, from a real mixed universe"""
        exchange_info = {"symbols": [
            make_symbol("BTCUSDT"),
            make_symbol("ETHUSDT", status="BREAK"),
            make_symbol("BADUSDT", contract_type="UNKNOWN"),
        ]}
        universe = UniverseBuilder()
        universe.parse_exchange_info(exchange_info)
        intersection = set(universe.valid_perpetuals) & set(universe.excluded)
        assert intersection == set()

    def test_valid_excluded_union(self):
        """4. valid ∪ excluded == dedup set, from a real mixed universe"""
        exchange_info = {"symbols": [
            make_symbol("BTCUSDT"),
            make_symbol("ETHUSDT", status="BREAK"),
            make_symbol("BADUSDT", contract_type="UNKNOWN"),
        ]}
        universe = UniverseBuilder()
        universe.parse_exchange_info(exchange_info)
        union = set(universe.valid_perpetuals) | set(universe.excluded)
        assert union == set(universe.deduped_symbols)

    def test_raw_equals_valid_plus_excluded(self):
        """5. raw == valid + excluded, from real build_audit()"""
        exchange_info = {"symbols": [
            make_symbol("BTCUSDT"),
            make_symbol("ETHUSDT", status="BREAK"),
            make_symbol("BADUSDT", contract_type="UNKNOWN"),
            make_symbol("LINKUSDT", contract_type="CURRENT_QUARTER"),
        ]}
        universe = UniverseBuilder()
        universe.parse_exchange_info(exchange_info)
        universe.build_audit()
        assert universe.audit["raw_equals_valid_plus_excluded"] is True
        assert universe.audit["invariant_pass"] is True
        assert universe.audit["raw_symbol_count"] == (
            universe.audit["valid_perpetual_count"] + universe.audit["excluded_count"]
        )

    def test_unknown_contract_type_excluded(self):
        """6. unknown contractType excluded"""
        universe = UniverseBuilder()
        universe.deduped_symbols = {
            "BTCUSDT": make_symbol("BTCUSDT"),
            "BADUSDT": make_symbol("BADUSDT", contract_type="UNKNOWN"),
        }
        universe._classify()
        assert "BADUSDT" in universe.excluded
        assert universe.excluded["BADUSDT"]["excluded_reason"] == "contractType=UNKNOWN"
        assert "BTCUSDT" in universe.valid_perpetuals

    def test_current_quarter_excluded(self):
        """7. CURRENT_QUARTER excluded"""
        universe = UniverseBuilder()
        universe.deduped_symbols = {
            "BTCQUARTER": make_symbol("BTCQUARTER", contract_type="CURRENT_QUARTER"),
            "BTCUSDT": make_symbol("BTCUSDT"),
        }
        universe._classify()
        assert "BTCQUARTER" in universe.excluded
        assert universe.excluded["BTCQUARTER"]["excluded_reason"] == "contractType=CURRENT_QUARTER"

    def test_next_quarter_excluded(self):
        """8. NEXT_QUARTER excluded"""
        universe = UniverseBuilder()
        universe.deduped_symbols = {
            "BTCQUARTER": make_symbol("BTCQUARTER", contract_type="NEXT_QUARTER"),
            "BTCUSDT": make_symbol("BTCUSDT"),
        }
        universe._classify()
        assert "BTCQUARTER" in universe.excluded
        assert universe.excluded["BTCQUARTER"]["excluded_reason"] == "contractType=NEXT_QUARTER"

    def test_non_trading_perpetual_excluded(self):
        """9. non-TRADING perpetual excluded"""
        universe = UniverseBuilder()
        universe.deduped_symbols = {
            "BTCUSDT": make_symbol("BTCUSDT", status="TRADING"),
            "ETHUSDT": make_symbol("ETHUSDT", status="BREAK"),
            "LINKUSDT": make_symbol("LINKUSDT", status="SETTLING"),
        }
        universe._classify()
        assert "BTCUSDT" in universe.valid_perpetuals
        assert "ETHUSDT" in universe.excluded
        assert "LINKUSDT" in universe.excluded

    def test_tradifi_perpetual_accepted_if_trading(self):
        """10. TRADIFI_PERPETUAL accepted iff status==TRADING"""
        universe = UniverseBuilder()
        universe.deduped_symbols = {
            "TRADFI1": make_symbol("TRADFI1", contract_type="TRADIFI_PERPETUAL"),
            "TRADFI2": make_symbol("TRADFI2", status="BREAK", contract_type="TRADIFI_PERPETUAL"),
        }
        universe._classify()
        assert "TRADFI1" in universe.valid_perpetuals
        assert "TRADFI2" in universe.excluded


class TestReconciliationInvariants:
    """11-13. Missing feed data => incomplete/N8 behavior, via real
    BulkMarketReconciliation and Stage1Scanner against a FakeBinanceClient.
    """

    def _client_missing(self, missing: str):
        """A client valid for BTCUSDT everywhere except the given feed, where
        the feed still returns data (for an unrelated symbol) so the
        reconciliation can distinguish "feed missing this symbol" from
        "feed call failed entirely"."""
        ticker = {"BTCUSDT": {"symbol": "BTCUSDT", "lastPrice": "100", "quoteAsset": "1000000", "priceChangePercent": "1"}}
        mark = {"BTCUSDT": {"symbol": "BTCUSDT", "markPrice": "100", "indexPrice": "100", "lastFundingRate": "0.0001"}}
        book = {"BTCUSDT": {"symbol": "BTCUSDT", "bidPrice": "99.9", "askPrice": "100.1"}}
        decoy_ticker = {"symbol": "OTHERUSDT", "lastPrice": "1", "quoteAsset": "1", "priceChangePercent": "0"}
        decoy_mark = {"symbol": "OTHERUSDT", "markPrice": "1", "indexPrice": "1", "lastFundingRate": "0"}
        decoy_book = {"symbol": "OTHERUSDT", "bidPrice": "1", "askPrice": "1"}
        if missing == "ticker":
            ticker = {"OTHERUSDT": decoy_ticker}
        elif missing == "mark":
            mark = {"OTHERUSDT": decoy_mark}
        elif missing == "book":
            book = {"OTHERUSDT": decoy_book}
        return FakeBinanceClient(ticker_by_symbol=ticker, mark_by_symbol=mark, book_by_symbol=book)

    def test_missing_ticker_incomplete(self):
        """11. Symbol missing from ticker feed => reconciliation flags it AND Stage1 can't scan it"""
        client = self._client_missing("ticker")
        recon = BulkMarketReconciliation(client, ["BTCUSDT"])
        audit = recon.reconcile_ticker()
        assert audit["ticker_missing_valid"] == 1
        assert "BTCUSDT" in audit["ticker_missing_valid_symbols"]

        stage1 = Stage1Scanner(client)
        stage1.scan_all(["BTCUSDT"])
        assert stage1.results["BTCUSDT"]["stage1_status"] == "STAGE1_FAIL_N8"
        assert stage1.audit["stage1_fail"] == 1

    def test_missing_mark_incomplete(self):
        """12. Symbol missing from mark price feed => reconciliation flags it AND Stage1 can't scan it"""
        client = self._client_missing("mark")
        recon = BulkMarketReconciliation(client, ["BTCUSDT"])
        audit = recon.reconcile_mark_price()
        assert audit["mark_missing_valid"] == 1

        stage1 = Stage1Scanner(client)
        stage1.scan_all(["BTCUSDT"])
        assert stage1.results["BTCUSDT"]["stage1_status"] == "STAGE1_FAIL_N8"

    def test_missing_book_ticker_incomplete(self):
        """13. Symbol missing from bookTicker feed => reconciliation flags it AND Stage1 can't scan it"""
        client = self._client_missing("book")
        recon = BulkMarketReconciliation(client, ["BTCUSDT"])
        audit = recon.reconcile_book_ticker()
        assert audit["book_missing_valid"] == 1

        stage1 = Stage1Scanner(client)
        stage1.scan_all(["BTCUSDT"])
        assert stage1.results["BTCUSDT"]["stage1_status"] == "STAGE1_FAIL_N8"

    def test_missing_valid_forces_scan_incomplete(self):
        """Reconciliation gaps must actually force scan_status away from COMPLETE
        (ties reconciliation invariants to the real Completion Gate in Audit.build)."""
        reconciliation = {
            "ticker_missing_valid": 1, "mark_missing_valid": 0, "book_missing_valid": 0,
        }
        audit = Audit()
        result = audit.build(
            universe_audit={"invariant_pass": True},
            reconciliation=reconciliation,
            stage1_audit={"stage1_fail": 0},
            deep_scan_audit={"deep_scan_fail": 0},
            decision_audit={},
            timestamps={"all_fresh": True},
        )
        assert result["scan_status"] != "COMPLETE"


class TestStage1Invariants:
    """14-16. Stage1/DeepScan coverage invariants."""

    def _full_client(self, symbols, trigger_symbols=None, fail_klines_symbols=None):
        trigger_symbols = trigger_symbols or set()
        fail_klines_symbols = fail_klines_symbols or set()
        ticker, mark, book, klines = {}, {}, {}, {}
        for s in symbols:
            change = "10" if s in trigger_symbols else "1"
            ticker[s] = {"symbol": s, "lastPrice": "100", "quoteAsset": "1000", "priceChangePercent": change}
            mark[s] = {"symbol": s, "markPrice": "100", "indexPrice": "100", "lastFundingRate": "0.0001"}
            book[s] = {"symbol": s, "bidPrice": "99.9", "askPrice": "100.1"}
            if s not in fail_klines_symbols:
                klines[s] = make_klines(30)
        return FakeBinanceClient(
            ticker_by_symbol=ticker, mark_by_symbol=mark, book_by_symbol=book,
            klines_by_symbol=klines, fail_deep_scan_symbols=fail_klines_symbols,
        )

    def test_stage1_covers_entire_valid_universe(self):
        """14. Stage1 must process every valid symbol, no more, no less"""
        symbols = [f"SYM{i}USDT" for i in range(10)]
        client = self._full_client(symbols)
        stage1 = Stage1Scanner(client)
        stage1.scan_all(symbols)
        assert stage1.audit["stage1_total"] == len(symbols)
        assert set(stage1.results.keys()) == set(symbols)

    def test_every_trigger_enters_deep_scan(self):
        """15. Every Stage1 trigger must be handed to Deep Scan"""
        symbols = [f"SYM{i}USDT" for i in range(5)]
        triggers = {"SYM1USDT", "SYM3USDT"}
        client = self._full_client(symbols, trigger_symbols=triggers)
        stage1 = Stage1Scanner(client)
        stage1.scan_all(symbols)
        found_triggers = set(stage1.get_triggers())
        assert found_triggers == triggers

        deep = DeepScanner(client)
        deep.scan_triggers(list(found_triggers))
        assert deep.audit["deep_scan_required"] == len(found_triggers)
        assert set(deep.results.keys()) == found_triggers
        for sym in found_triggers:
            assert deep.results[sym]["deep_scan_status"] == "DEEP_SCAN_COMPLETE"

    def test_deep_scan_failure_forces_incomplete(self):
        """16. A Deep Scan failure must propagate to scan_status != COMPLETE"""
        symbols = ["SYM0USDT", "SYM1USDT"]
        triggers = {"SYM0USDT", "SYM1USDT"}
        client = self._full_client(symbols, trigger_symbols=triggers, fail_klines_symbols={"SYM1USDT"})
        stage1 = Stage1Scanner(client)
        stage1.scan_all(symbols)
        deep = DeepScanner(client)
        deep.scan_triggers(stage1.get_triggers())

        assert deep.results["SYM1USDT"]["deep_scan_status"] == "DEEP_SCAN_FAIL"
        assert deep.audit["deep_scan_fail"] == 1

        audit = Audit()
        result = audit.build(
            universe_audit={"invariant_pass": True},
            reconciliation={"ticker_missing_valid": 0, "mark_missing_valid": 0, "book_missing_valid": 0},
            stage1_audit=stage1.audit,
            deep_scan_audit=deep.audit,
            decision_audit={},
            timestamps={"all_fresh": True},
        )
        assert result["scan_status"] != "COMPLETE"


class TestDecisionGateInvariants:
    """17-20. Decision gate hard vetoes and completion-gated formality."""

    def test_stale_data_no_formal_signals(self):
        """17. Stale/incomplete deep-scan data must prevent a formal LONG/SHORT"""
        gate = DecisionGate()
        stage1_results = {"SYM": {"spread_bps": 1, "funding_rate": 0.0}}
        deep_scan_results = {"SYM": {"deep_scan_status": "DEEP_SCAN_FAIL"}}
        decisions = gate.make_decisions(stage1_results, deep_scan_results, {})
        assert decisions["SYM"]["decision"] == "VETO"
        assert decisions["SYM"]["veto_reason"] == "STALE_DATA"

    def test_rr_less_than_1_5_hard_veto(self):
        """18. RR < 1.5 hard veto (see tests/test_trade_geometry.py for full coverage)"""
        gate = DecisionGate()
        deep_data = {"indicators_1h": {"lowest_20": 100, "highest_20": 105, "current_price": 100, "atr": 10}}
        result = gate._apply_trade_geometry_gate("SYM", {"symbol": "SYM", "decision": "LONG"}, deep_data)
        assert result["decision"] == "VETO"
        assert result["veto_reason"] == "N7"

    def test_more_than_1_atr_from_entry_hard_veto(self):
        """19. >1 ATR away from ideal entry hard veto (see tests/test_trade_geometry.py for full coverage)"""
        gate = DecisionGate()
        deep_data = {"indicators_1h": {"lowest_20": 100, "highest_20": 130, "current_price": 112, "atr": 10}}
        result = gate._apply_trade_geometry_gate("SYM", {"symbol": "SYM", "decision": "LONG"}, deep_data)
        assert result["decision"] == "VETO"
        assert result["veto_reason"] == "N5"

    def test_incomplete_scan_no_formal_signals(self):
        """20. An overall-incomplete scan must downgrade any formal LONG/SHORT to WATCH"""
        gate = DecisionGate()
        gate.decisions = {
            "A": {"symbol": "A", "decision": "LONG"},
            "B": {"symbol": "B", "decision": "SHORT"},
            "C": {"symbol": "C", "decision": "WATCH"},
        }
        gate.audit["long_count"] = 1
        gate.audit["short_count"] = 1
        gate.audit["watch_count"] = 1

        gate.downgrade_for_incomplete_scan()

        assert gate.decisions["A"]["decision"] == "WATCH"
        assert gate.decisions["A"]["downgrade_reason"] == "SCAN_INCOMPLETE"
        assert gate.decisions["B"]["decision"] == "WATCH"
        assert gate.decisions["C"]["decision"] == "WATCH"
        assert gate.audit["long_count"] == 0
        assert gate.audit["short_count"] == 0
        assert gate.audit["watch_count"] == 3


class TestCandidatesExtension:
    """M1A additive extension: runner._build_candidates persists already-
    computed stage1/deep_scan/decision detail without touching any
    scoring/trigger/veto logic. Only symbols that reached Deep Scan appear.
    """

    def test_build_candidates_covers_only_deep_scanned_symbols(self):
        runner = ScannerRunner.__new__(ScannerRunner)  # skip __init__ (no client needed)
        universe_data = {
            "AUSDT": {"contractType": "PERPETUAL"},
            "BUSDT": {"contractType": "PERPETUAL"},
        }
        stage1_results = {
            "AUSDT": {"symbol": "AUSDT", "stage1_status": "STAGE1_TRIGGER"},
            "BUSDT": {"symbol": "BUSDT", "stage1_status": "STAGE1_PASS_NO_TRIGGER"},
        }
        deep_scan_results = {
            "AUSDT": {"symbol": "AUSDT", "deep_scan_status": "DEEP_SCAN_COMPLETE"},
        }
        decisions = {
            "AUSDT": {"symbol": "AUSDT", "decision": "LONG", "score": 70},
        }

        candidates = runner._build_candidates(universe_data, stage1_results, deep_scan_results, decisions)

        assert len(candidates) == 1
        assert candidates[0]["symbol"] == "AUSDT"
        assert candidates[0]["contract_type"] == "PERPETUAL"
        assert candidates[0]["stage1"]["stage1_status"] == "STAGE1_TRIGGER"
        assert candidates[0]["deep_scan"]["deep_scan_status"] == "DEEP_SCAN_COMPLETE"
        assert candidates[0]["decision"]["decision"] == "LONG"

    def test_build_candidates_does_not_mutate_inputs(self):
        runner = ScannerRunner.__new__(ScannerRunner)
        deep_scan_results = {"AUSDT": {"symbol": "AUSDT", "deep_scan_status": "DEEP_SCAN_COMPLETE"}}
        stage1_results = {"AUSDT": {"symbol": "AUSDT"}}
        decisions = {"AUSDT": {"symbol": "AUSDT", "decision": "WATCH"}}
        import copy
        before = copy.deepcopy(deep_scan_results)

        runner._build_candidates({}, stage1_results, deep_scan_results, decisions)

        assert deep_scan_results == before


class TestSnapshotInvariants:
    """21-24. Snapshot file and audit trail invariants against the committed live artifact."""

    @pytest.fixture
    def snapshot(self):
        snapshot_path = REPO_ROOT / "artifacts" / "binance_usdm_snapshot.json"
        assert snapshot_path.exists(), "binance_usdm_snapshot.json must exist for this test"
        with open(snapshot_path, encoding="utf-8") as f:
            return json.load(f)

    def test_snapshot_schema_validation(self, snapshot):
        """21. Snapshot schema validation"""
        required_keys = [
            "scan_id", "started_at", "completed_at", "scan_status",
            "universe", "reconciliation", "stage1", "deep_scan",
            "decisions", "audit", "roster",
        ]
        for key in required_keys:
            assert key in snapshot, f"Missing required key: {key}"
        assert snapshot["scan_status"] in ["COMPLETE", "INCOMPLETE_NO_VALID_TRADE_DECISION", "FAILED"]

    def test_roster_count_matches_valid_count(self, snapshot):
        """22. Roster count must equal valid_perpetual_count"""
        valid_count = snapshot["universe"]["valid_perpetual_count"]
        assert len(snapshot["roster"]) == valid_count

    def test_decision_counts_reconcile(self, snapshot):
        """23. Decision counts must reconcile with Deep Scan results"""
        d = snapshot["decisions"]
        total_decided = (
            d.get("long_count", 0) + d.get("short_count", 0) + d.get("watch_count", 0)
            + d.get("no_trade_count", 0) + d.get("veto_count", 0) + d.get("n8_count", 0)
        )
        # DecisionGate.make_decisions assigns exactly one decision per deep-scan
        # result (success or fail), so the total must equal deep_scan_required.
        assert total_decided == snapshot["deep_scan"]["deep_scan_required"]

    def test_unknown_missing_audit_forces_incomplete(self, snapshot):
        """24. Any missing-valid feed data (unknown/unreconciled) must force INCOMPLETE"""
        r = snapshot["reconciliation"]
        missing_total = r.get("ticker_missing_valid", 0) + r.get("mark_missing_valid", 0) + r.get("book_missing_valid", 0)
        if missing_total > 0:
            assert snapshot["scan_status"] != "COMPLETE"
        else:
            # No missing data in this run - assert the gate logic itself,
            # not just the absence of the triggering condition.
            audit = Audit()
            forced = audit.build(
                universe_audit={"invariant_pass": True},
                reconciliation={"ticker_missing_valid": 1, "mark_missing_valid": 0, "book_missing_valid": 0},
                stage1_audit={"stage1_fail": 0},
                deep_scan_audit={"deep_scan_fail": 0},
                decision_audit={},
                timestamps={"all_fresh": True},
            )
            assert forced["scan_status"] != "COMPLETE"

    def test_live_snapshot_invariant_pass(self, snapshot):
        """Universe invariant must hold on the live committed snapshot."""
        u = snapshot["universe"]
        assert u["invariant_pass"] is True
        assert u["raw_deduped_count"] == u["valid_perpetual_count"] + u["excluded_count"]

    def test_live_snapshot_no_secrets(self):
        """Verify no API keys, tokens, or credentials in the committed snapshot."""
        snapshot_path = REPO_ROOT / "artifacts" / "binance_usdm_snapshot.json"
        content = snapshot_path.read_text(encoding="utf-8").lower()
        forbidden = ["api_key", "apikey", "secret_key", "password", "bearer ", "c:\\users\\"]
        for pattern in forbidden:
            assert pattern not in content, f"Forbidden pattern found in snapshot: {pattern}"

import logging
import json
import os
from datetime import datetime
from typing import Dict
from . import config
from .binance_client import BinanceClient
from .universe import UniverseBuilder
from .bulk_market import BulkMarketReconciliation
from .stage1 import Stage1Scanner
from .deep_scan import DeepScanner
from .decision_gate import DecisionGate
from .audit import Audit
from scanner_v2 import shadow as v2_shadow
from scanner_v2.calibration import event_log as v2_event_log
from scanner_v2.calibration import outcome_filler as v2_outcome_filler

logger = logging.getLogger(__name__)

class ScannerRunner:
    """Orchestrate complete scan"""

    def __init__(self):
        self.client = BinanceClient()
        self.scan_id = datetime.utcnow().isoformat() + "Z"
        self.started_at = datetime.utcnow().isoformat() + "Z"
        self.snapshot = {}

    def run(self) -> bool:
        """Run complete scan pipeline"""
        logger.info(f"Starting scan {self.scan_id}")

        # Step 1: Build Universe
        logger.info("Step 1: Building canonical universe...")
        universe = UniverseBuilder()
        exchange_info = self.client.get_exchange_info()
        if not exchange_info or not universe.parse_exchange_info(exchange_info):
            logger.error("Failed to build universe")
            self._save_snapshot("FAILED", universe.audit if hasattr(universe, 'audit') else {})
            return False

        universe.build_audit()
        valid_symbols = universe.get_valid_symbols()
        logger.info(f"Valid perpetuals: {len(valid_symbols)}")

        # Step 2: Reconcile Bulk Feeds
        logger.info("Step 2: Reconciling bulk market feeds...")
        reconciler = BulkMarketReconciliation(self.client, valid_symbols)
        reconciliation = reconciler.full_reconciliation()

        # Step 3: Stage1 Scan
        logger.info("Step 3: Running Stage1 scan...")
        stage1_scanner = Stage1Scanner(self.client)
        if not stage1_scanner.scan_all(valid_symbols):
            logger.warning("Stage1 scan had failures")

        triggers = stage1_scanner.get_triggers()
        logger.info(f"Stage1 triggers: {len(triggers)}")

        # Step 3b: Stage1 V2 SHADOW MODE. Runs after production Stage1 has
        # already produced `triggers` (read above, untouched below) - V2
        # cannot influence what Deep Scan receives even in principle, by
        # ordering, not just by convention. Any V2 failure is caught here
        # and only logged: it must never fail the production scan.
        logger.info("Step 3b: Running Stage1 V2 shadow (non-production)...")
        # Defensive default (not a behavior change to Step 3b's own logic)
        # so v2_result is always bound even if run_shadow itself raises
        # before assigning it below - lets Step 8b degrade to "0
        # candidates available" instead of a NameError if V2 shadow fails
        # upstream (Step 8b's own try/except already prevents a crash
        # either way; this just gives it something sane to work with).
        v2_result = {}
        # Tracks whether this run's shadow_records were actually persisted
        # to stage1_v2_candidate_events.jsonl below. Step 8b (which
        # independently rebuilds the same event_ids in memory from
        # v2_result["shadow_records"] to route candidates through the
        # gate) must never route on this run's data unless persistence of
        # that exact data succeeded first - otherwise a gate evaluation
        # can be recorded for a candidate_event_id that no candidate_event
        # was ever written for (see CANDIDATE_LINEAGE_INTEGRITY_M1).
        v2_events_persisted = False
        # PRODUCTION_EVENT_STORE_ISOLATION_M1 (Phase 6): the exact set of
        # event_ids this run actually persisted below - Step 8b passes
        # this to the gate so a production gate evaluation can only be
        # recorded for an event_id proven present in this run's own
        # successfully-persisted batch, never on faith that "the write
        # step didn't throw" alone.
        persisted_event_ids = frozenset()
        try:
            v2_result = v2_shadow.run_shadow(valid_symbols, stage1_scanner.results, self.client)
            self._save_v2_artifacts(v2_result)
            logger.info(
                f"Stage1 V2 shadow: {v2_result['comparison']['v2_candidate_count']} candidates "
                f"(overlap={v2_result['comparison']['overlap_count']})"
            )
            try:
                events = [
                    v2_event_log.build_event(self.scan_id, record, v2_result.get("btc_regime"))
                    for record in v2_result["shadow_records"]
                ]
                events_path = os.path.join(config.ARTIFACTS_DIR, "stage1_v2_candidate_events.jsonl")
                v2_event_log.append_events(events, events_path)
                v2_events_persisted = True
                persisted_event_ids = frozenset(e["event_id"] for e in events)
                logger.info(f"Stage1 V2 candidate events appended: {len(events)} -> {events_path}")
            except Exception as e:
                logger.error(f"Stage1 V2 event logging failed (non-fatal): {e}")
        except Exception as e:
            logger.error(f"Stage1 V2 shadow failed (non-fatal, production unaffected): {e}")

        # Step 4: Deep Scan
        logger.info("Step 4: Running deep scan on triggers...")
        deep_scanner = DeepScanner(self.client)
        if triggers:
            if not deep_scanner.scan_triggers(triggers):
                logger.warning("Deep scan had failures")
        else:
            logger.info("No triggers for deep scan")

        # Step 5: Decision Gate
        logger.info("Step 5: Making trading decisions...")
        decision_gate = DecisionGate()
        decisions = decision_gate.make_decisions(
            stage1_scanner.results,
            deep_scanner.results,
            reconciliation
        )

        # Step 6: Build Audit
        logger.info("Step 6: Building audit...")
        audit = Audit()
        timestamps = {
            "max_data_age_seconds": 0,
            "all_fresh": True,
        }
        audit_data = audit.build(
            universe.audit,
            reconciliation,
            stage1_scanner.audit,
            deep_scanner.audit,
            decision_gate.audit,
            timestamps
        )

        if not audit.verify_invariants():
            logger.error("Audit invariants failed")

        # Formal LONG/SHORT signals require a COMPLETE scan. If the overall
        # scan is not COMPLETE, downgrade any LONG/SHORT to WATCH and
        # recompute the audit with the corrected counts.
        if audit_data.get("scan_status") != "COMPLETE":
            decision_gate.downgrade_for_incomplete_scan()
            audit_data = audit.build(
                universe.audit,
                reconciliation,
                stage1_scanner.audit,
                deep_scanner.audit,
                decision_gate.audit,
                timestamps
            )

        # Step 7: Build Full Roster
        logger.info("Step 7: Building complete roster...")
        roster = self._build_roster(
            valid_symbols,
            universe.get_valid_perpetuals_data(),
            stage1_scanner.results,
            deep_scanner.results,
            decisions
        )

        # Step 7b: Build rich candidate records. This is purely additive
        # persistence of data the pipeline already computed above (stage1
        # metrics, deep-scan indicators/OI/funding/book, decision detail
        # including trade geometry) - no new fetching, no scoring/trigger/
        # veto logic touched. Only symbols that reached Deep Scan are
        # included, since only those have this detail available.
        candidates = self._build_candidates(
            universe.get_valid_perpetuals_data(),
            stage1_scanner.results,
            deep_scanner.results,
            decisions
        )

        # Step 8: Save Snapshot
        self.completed_at = datetime.utcnow().isoformat() + "Z"
        scan_status = audit_data.get("scan_status", "UNKNOWN")

        self._save_snapshot(scan_status, {
            "scan_id": self.scan_id,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "scan_status": scan_status,
            "universe": universe.audit,
            "reconciliation": reconciliation,
            "stage1": stage1_scanner.audit,
            "deep_scan": deep_scanner.audit,
            "decisions": decision_gate.audit,
            "audit": audit_data,
            "roster": roster,
            "candidates": candidates,
        })

        # Step 8b: REAL_PROPOSER_SHADOW real-AI shadow decision pipeline.
        # Isolated exactly like Step 3b's V2 shadow block: any failure
        # here is caught and only logged, and this step runs strictly
        # after the production snapshot has already been saved above, so
        # it cannot affect scan_status, the snapshot content, or this
        # function's return value under any circumstance. Disabled by
        # default (RPS_ENABLED env var) - inert (zero API calls) unless
        # deliberately opted in.
        logger.info("Step 8b: Running real-AI proposer/critic shadow pipeline...")
        if not v2_events_persisted:
            # CANDIDATE_LINEAGE_INTEGRITY_M1 fix: Step 8b independently
            # rebuilds this run's candidate_event_ids in memory from the
            # same v2_result["shadow_records"] Step 3b used - it has no
            # way to tell, on its own, whether Step 3b's persistence of
            # those same records actually succeeded. Routing (and
            # recording a gate evaluation) for candidates whose event was
            # never written to stage1_v2_candidate_events.jsonl breaks the
            # candidate_event_id -> candidate_event referential integrity
            # invariant. Fail closed: skip Step 8b entirely for this run
            # rather than gate on unpersisted data. This does not change
            # gate strictness, geometry, AI prompt/model, or any trading
            # decision - it only withholds routing when this run's own
            # candidate persistence did not complete.
            logger.error(
                "Step 8b skipped: Stage1 V2 candidate events were not persisted this run "
                "(see Step 3b log above) - routing on unpersisted data would break "
                "candidate_event_id lineage integrity."
            )
        else:
            try:
                from real_proposer_shadow import pipeline as rps_pipeline
                shadow_summary = rps_pipeline.run_shadow_step(
                    self.scan_id, v2_result.get("shadow_records", []), v2_result.get("btc_regime"), self.client,
                    persisted_candidate_event_ids=persisted_event_ids,
                    source_component=rps_pipeline.SOURCE_COMPONENT_PRODUCTION,
                )
                logger.info(f"Shadow AI decision pipeline: {shadow_summary}")
            except Exception as e:
                logger.error(f"Real-AI proposer/critic shadow pipeline failed (non-fatal): {e}")

        # Step 8c: fill matured forward outcomes for Stage1 V2 candidate
        # events (Part C). Was previously never wired into the automatic
        # hourly pipeline - the existing forward-outcomes log was
        # populated by a single manual script run and never advanced past
        # that batch. Isolated exactly like Step 8b: runs after the
        # snapshot is saved, any failure is caught and only logged, and it
        # cannot affect scan_status, the snapshot, or this function's
        # return value. Bounded by outcome_filler's own MAX_FETCHES_PER_RUN
        # / REQUEST_THROTTLE_SECONDS - unchanged here.
        logger.info("Step 8c: Filling matured Stage1 V2 forward outcomes...")
        try:
            events_path = os.path.join(config.ARTIFACTS_DIR, "stage1_v2_candidate_events.jsonl")
            outcomes_path = os.path.join(config.ARTIFACTS_DIR, "stage1_v2_forward_outcomes.jsonl")
            fill_summary = v2_outcome_filler.fill_pending_outcomes(events_path, outcomes_path, client=self.client)
            logger.info(f"Stage1 V2 outcome fill: {fill_summary}")
        except Exception as e:
            logger.error(f"Stage1 V2 outcome fill failed (non-fatal): {e}")

        logger.info(f"Scan complete. Status: {scan_status}")
        return True

    def _build_roster(
        self,
        valid_symbols: list,
        universe_data: Dict,
        stage1_results: Dict,
        deep_scan_results: Dict,
        decisions: Dict
    ) -> list:
        """Build complete roster of all valid perpetuals"""
        roster = []

        for symbol in valid_symbols:
            universe_entry = universe_data.get(symbol, {})
            stage1_entry = stage1_results.get(symbol, {})
            deep_entry = deep_scan_results.get(symbol, {})
            decision_entry = decisions.get(symbol, {})

            roster_entry = {
                "symbol": symbol,
                "asset_class": "perpetual",
                "contract_type": universe_entry.get("contractType", "PERPETUAL"),
                "stage1_status": stage1_entry.get("stage1_status", "UNKNOWN"),
                "deep_scan_status": deep_entry.get("deep_scan_status", "NOT_SCANNED"),
                "decision": decision_entry.get("decision", "N8"),
                "score": decision_entry.get("score", 0),
                "data_age_seconds": 0,
            }
            roster.append(roster_entry)

        return roster

    def _build_candidates(
        self,
        universe_data: Dict,
        stage1_results: Dict,
        deep_scan_results: Dict,
        decisions: Dict,
    ) -> list:
        """Persist the full stage1/deep-scan/decision detail already held in
        memory for every symbol that reached Deep Scan. This is a read-only
        serialization of existing pipeline output - it adds no new market
        data fetches and changes no scoring/trigger/veto logic. Downstream
        consumers (e.g. decision_snapshot) should treat this as the richest
        available per-symbol data in the artifact; fields this scanner does
        not compute are simply absent, never fabricated.
        """
        candidates = []

        for symbol, deep_data in deep_scan_results.items():
            universe_entry = universe_data.get(symbol, {})
            stage1_data = stage1_results.get(symbol, {})
            decision_data = decisions.get(symbol, {})

            candidates.append({
                "symbol": symbol,
                "contract_type": universe_entry.get("contractType", "PERPETUAL"),
                "stage1": stage1_data,
                "deep_scan": deep_data,
                "decision": decision_data,
            })

        return candidates

    def _save_v2_artifacts(self, v2_result: Dict):
        """Writes stage1_v2_shadow.json and stage1_v1_v2_comparison.json.
        Nothing else in the pipeline reads these files - scan_status,
        roster, candidates, and the hourly workflow are unaffected whether
        or not this succeeds."""
        try:
            shadow_path = os.path.join(config.ARTIFACTS_DIR, "stage1_v2_shadow.json")
            comparison_path = os.path.join(config.ARTIFACTS_DIR, "stage1_v1_v2_comparison.json")

            with open(shadow_path, "w", encoding="utf-8") as f:
                json.dump([dict(r) for r in v2_result["shadow_records"]], f, indent=2, sort_keys=True)

            with open(comparison_path, "w", encoding="utf-8") as f:
                json.dump({
                    "scan_id": self.scan_id,
                    "generated_at": datetime.utcnow().isoformat() + "Z",
                    **v2_result["comparison"],
                }, f, indent=2, sort_keys=True)

            logger.info(f"Stage1 V2 shadow artifacts saved to {shadow_path} and {comparison_path}")
        except Exception as e:
            logger.error(f"Failed to save Stage1 V2 shadow artifacts: {e}")

    def _save_snapshot(self, scan_status: str, snapshot_data: Dict):
        """Save complete snapshot to JSON"""
        try:
            snapshot = {
                "scan_id": self.scan_id,
                "started_at": self.started_at,
                "completed_at": self.completed_at,
                "scan_status": scan_status,
                **snapshot_data,
            }

            with open(config.SNAPSHOT_PATH, "w") as f:
                json.dump(snapshot, f, indent=2)

            logger.info(f"Snapshot saved to {config.SNAPSHOT_PATH}")
        except Exception as e:
            logger.error(f"Failed to save snapshot: {e}")

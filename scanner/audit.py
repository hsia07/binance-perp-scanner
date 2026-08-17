import logging
from typing import Dict, List
from datetime import datetime

logger = logging.getLogger(__name__)

class Audit:
    """Build comprehensive audit report"""

    def __init__(self):
        self.audit: Dict = {}

    def build(
        self,
        universe_audit: Dict,
        reconciliation: Dict,
        stage1_audit: Dict,
        deep_scan_audit: Dict,
        decision_audit: Dict,
        timestamps: Dict,
    ) -> Dict:
        """Build complete audit"""

        # Check completion gate
        scan_complete = (
            universe_audit.get("invariant_pass", False) and
            reconciliation.get("ticker_missing_valid", 0) == 0 and
            reconciliation.get("mark_missing_valid", 0) == 0 and
            reconciliation.get("book_missing_valid", 0) == 0 and
            stage1_audit.get("stage1_fail", 0) == 0 and
            deep_scan_audit.get("deep_scan_fail", 0) == 0 and
            timestamps.get("all_fresh", False)
        )

        self.audit = {
            # Universe
            "exchange_info_success": universe_audit.get("exchange_info_success", False),
            "raw_symbol_count": universe_audit.get("raw_symbol_count", 0),
            "raw_deduped_count": universe_audit.get("raw_deduped_count", 0),
            "valid_perpetual_count": universe_audit.get("valid_perpetual_count", 0),
            "excluded_count": universe_audit.get("excluded_count", 0),
            "excluded_reason_counts": universe_audit.get("excluded_reason_counts", {}),
            "invariant_pass": universe_audit.get("invariant_pass", False),

            # Reconciliation
            "ticker_raw": reconciliation.get("ticker_raw", 0),
            "ticker_matched": reconciliation.get("ticker_matched", 0),
            "ticker_unmatched": reconciliation.get("ticker_unmatched", 0),
            "ticker_missing_valid": reconciliation.get("ticker_missing_valid", 0),
            "mark_raw": reconciliation.get("mark_raw", 0),
            "mark_matched": reconciliation.get("mark_matched", 0),
            "mark_unmatched": reconciliation.get("mark_unmatched", 0),
            "mark_missing_valid": reconciliation.get("mark_missing_valid", 0),
            "book_raw": reconciliation.get("book_raw", 0),
            "book_matched": reconciliation.get("book_matched", 0),
            "book_unmatched": reconciliation.get("book_unmatched", 0),
            "book_missing_valid": reconciliation.get("book_missing_valid", 0),

            # Stage 1
            "stage1_total": stage1_audit.get("stage1_total", 0),
            "stage1_success": stage1_audit.get("stage1_success", 0),
            "stage1_fail": stage1_audit.get("stage1_fail", 0),
            "stage1_trigger_count": stage1_audit.get("stage1_trigger_count", 0),

            # Deep Scan
            "deep_scan_required": deep_scan_audit.get("deep_scan_required", 0),
            "deep_scan_complete": deep_scan_audit.get("deep_scan_complete", 0),
            "deep_scan_fail": deep_scan_audit.get("deep_scan_fail", 0),

            # Decisions
            "long_count": decision_audit.get("long_count", 0),
            "short_count": decision_audit.get("short_count", 0),
            "watch_count": decision_audit.get("watch_count", 0),
            "no_trade_count": decision_audit.get("no_trade_count", 0),
            "veto_count": decision_audit.get("veto_count", 0),
            "n8_count": decision_audit.get("n8_count", 0),

            # Timestamps
            "max_data_age_seconds": timestamps.get("max_data_age_seconds", -1),
            "all_fresh": timestamps.get("all_fresh", False),

            # Completion
            "scan_status": "COMPLETE" if scan_complete else "INCOMPLETE_NO_VALID_TRADE_DECISION",
        }

        return self.audit

    def verify_invariants(self) -> bool:
        """Verify all audit invariants"""
        try:
            # Universe invariant
            raw = self.audit.get("raw_deduped_count", 0)
            valid = self.audit.get("valid_perpetual_count", 0)
            excluded = self.audit.get("excluded_count", 0)

            if raw != valid + excluded:
                logger.error(f"Universe invariant failed: {raw} != {valid} + {excluded}")
                return False

            # Stage1 invariant
            stage1_total = self.audit.get("stage1_total", 0)
            stage1_success = self.audit.get("stage1_success", 0)
            stage1_fail = self.audit.get("stage1_fail", 0)

            if stage1_total != stage1_success + stage1_fail:
                logger.error(f"Stage1 invariant failed: {stage1_total} != {stage1_success} + {stage1_fail}")
                return False

            # Decision counting
            decisions_sum = (
                self.audit.get("long_count", 0) +
                self.audit.get("short_count", 0) +
                self.audit.get("watch_count", 0) +
                self.audit.get("no_trade_count", 0) +
                self.audit.get("veto_count", 0) +
                self.audit.get("n8_count", 0)
            )

            if decisions_sum > stage1_success:
                logger.warning(f"Decision sum ({decisions_sum}) > stage1_success ({stage1_success})")

            return True

        except Exception as e:
            logger.error(f"Audit invariant check failed: {e}")
            return False

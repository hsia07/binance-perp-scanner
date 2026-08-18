import logging
from typing import Dict, List, Optional
from . import config
from .trade_geometry import compute_trade_geometry

logger = logging.getLogger(__name__)

class DecisionGate:
    """Make LONG/SHORT/WATCH/NO_TRADE/VETO decisions"""

    def __init__(self):
        self.decisions: Dict[str, Dict] = {}
        self.audit = {
            "long_count": 0,
            "short_count": 0,
            "watch_count": 0,
            "no_trade_count": 0,
            "veto_count": 0,
            "n8_count": 0,
        }

    def make_decisions(
        self,
        stage1_results: Dict[str, Dict],
        deep_scan_results: Dict[str, Dict],
        bulk_reconciliation: Dict
    ) -> Dict[str, Dict]:
        """Make decisions on all deep scan results"""

        for symbol, deep_data in deep_scan_results.items():
            if symbol not in stage1_results:
                continue

            stage1_data = stage1_results[symbol]

            # Check hard vetos first
            veto_reason = self._check_hard_veto(symbol, deep_data, stage1_data)
            if veto_reason:
                self.decisions[symbol] = {
                    "symbol": symbol,
                    "decision": "VETO",
                    "veto_reason": veto_reason,
                }
                self.audit["veto_count"] += 1
                continue

            # Simple decision logic (can be enhanced with ML)
            decision_result = self._make_decision(symbol, stage1_data, deep_data)

            # Trade geometry hard gates (RR, ATR distance) - only applies to
            # tentative LONG/SHORT candidates
            decision_result = self._apply_trade_geometry_gate(symbol, decision_result, deep_data)
            self.decisions[symbol] = decision_result

            # Update audit
            decision = decision_result.get("decision")
            if decision == "LONG":
                self.audit["long_count"] += 1
            elif decision == "SHORT":
                self.audit["short_count"] += 1
            elif decision == "WATCH":
                self.audit["watch_count"] += 1
            elif decision == "NO_TRADE":
                self.audit["no_trade_count"] += 1
            elif decision == "VETO":
                self.audit["veto_count"] += 1
            elif decision == "N8":
                self.audit["n8_count"] += 1

        return self.decisions

    def _check_hard_veto(self, symbol: str, deep_data: Dict, stage1_data: Dict) -> Optional[str]:
        """Check hard veto conditions"""

        # Stale data
        if deep_data.get("deep_scan_status") != "DEEP_SCAN_COMPLETE":
            return "STALE_DATA"

        # Missing critical indicators
        indicators_1h = deep_data.get("indicators_1h", {})
        if not indicators_1h or "atr" not in indicators_1h:
            return "MISSING_INDICATORS"

        # Abnormal spread
        spread_bps = stage1_data.get("spread_bps", 0)
        if spread_bps > 100:  # >100bps is suspicious
            return "ABNORMAL_SPREAD"

        # Extreme funding (veto only if extremely abnormal)
        funding = abs(stage1_data.get("funding_rate", 0))
        if funding > 0.2:  # >20% is extreme
            return "EXTREME_FUNDING"

        return None

    def _make_decision(self, symbol: str, stage1_data: Dict, deep_data: Dict) -> Dict:
        """Make decision on symbol"""

        try:
            price_change = stage1_data.get("price_change_24h", 0)
            # volume_24h can be None (missing quoteVolume upstream) - treat
            # unknown the same as not-high-volume for this scoring bonus.
            # The raw None is preserved wherever it is persisted for M1A.
            volume = stage1_data.get("volume_24h") or 0
            funding = stage1_data.get("funding_rate", 0)

            indicators_1h = deep_data.get("indicators_1h", {})
            indicators_15m = deep_data.get("indicators_15m", {})
            indicators_5m = deep_data.get("indicators_5m", {})

            rsi_1h = indicators_1h.get("rsi", 50)
            ema_cross_1h = self._check_ema_cross(indicators_1h)

            # Simple scoring
            score = 50  # Base score

            # Trend analysis
            if ema_cross_1h == "BULLISH":
                score += 10
            elif ema_cross_1h == "BEARISH":
                score -= 10

            # RSI extremes
            if rsi_1h < 30:
                score += 15  # Oversold
            elif rsi_1h > 70:
                score -= 15  # Overbought

            # Price action
            if price_change > 5:
                score -= 5  # Already moved a lot
            elif price_change < -5:
                score += 5  # Dropped a lot

            # Funding
            if funding > 0.01:
                score -= 3  # Positive funding = long bias
            elif funding < -0.01:
                score += 3  # Negative funding = short bias

            # Volume
            if volume > 500000000:
                score += 2  # Good volume

            # Decision based on score
            if score > 60:
                decision = "LONG"
                setup_quality = "HIGH" if score > 70 else "MEDIUM"
            elif score < 40:
                decision = "SHORT"
                setup_quality = "HIGH" if score < 30 else "MEDIUM"
            else:
                decision = "WATCH"
                setup_quality = "NEUTRAL"

            return {
                "symbol": symbol,
                "decision": decision,
                "score": score,
                "setup_quality": setup_quality,
                "entry_quality": "GOOD" if abs(rsi_1h - 50) > 10 else "FAIR",
                "reasons": [
                    f"1H trend: {ema_cross_1h}",
                    f"RSI: {rsi_1h:.1f}",
                    f"24h change: {price_change:.2f}%",
                    f"Funding: {funding:.4f}",
                ],
                "model_score": score,
            }

        except Exception as e:
            logger.error(f"Decision making failed for {symbol}: {e}")
            return {
                "symbol": symbol,
                "decision": "N8",
                "reason": "CALCULATION_ERROR",
            }

    def _apply_trade_geometry_gate(self, symbol: str, decision_result: Dict, deep_data: Dict) -> Dict:
        """Enforce RR (N7) and ATR-distance (N5) hard gates on LONG/SHORT candidates.

        A candidate whose entry/stop/target geometry cannot be defensibly
        determined from Deep Scan structure is downgraded to N8, never
        allowed to remain a formal LONG/SHORT.
        """
        decision = decision_result.get("decision")
        if decision not in ("LONG", "SHORT"):
            return decision_result

        indicators_1h = deep_data.get("indicators_1h", {})
        geometry = compute_trade_geometry(decision, indicators_1h)

        if geometry is None:
            return {
                "symbol": symbol,
                "decision": "N8",
                "reason": "GEOMETRY_UNDETERMINED",
            }

        if geometry["rr"] < config.MIN_RR:
            return {
                "symbol": symbol,
                "decision": "VETO",
                "veto_reason": "N7",
                "geometry": geometry,
            }

        if geometry["price_distance_atr"] > config.MAX_PRICE_DISTANCE_ATR:
            return {
                "symbol": symbol,
                "decision": "VETO",
                "veto_reason": "N5",
                "geometry": geometry,
            }

        decision_result["geometry"] = geometry
        return decision_result

    def downgrade_for_incomplete_scan(self):
        """A formal LONG/SHORT is only trustworthy when the overall scan is
        COMPLETE. Called by the runner when scan_status != COMPLETE; downgrades
        any LONG/SHORT to WATCH and recomputes the affected audit counts.
        """
        for symbol, decision_result in self.decisions.items():
            if decision_result.get("decision") in ("LONG", "SHORT"):
                self.decisions[symbol] = {
                    "symbol": symbol,
                    "decision": "WATCH",
                    "downgrade_reason": "SCAN_INCOMPLETE",
                    "original_decision": decision_result.get("decision"),
                }

        self.audit["long_count"] = sum(1 for d in self.decisions.values() if d.get("decision") == "LONG")
        self.audit["short_count"] = sum(1 for d in self.decisions.values() if d.get("decision") == "SHORT")
        self.audit["watch_count"] = sum(1 for d in self.decisions.values() if d.get("decision") == "WATCH")

    def _check_ema_cross(self, indicators: Dict) -> str:
        """Check EMA crossover"""
        ema_12 = indicators.get("ema_12")
        ema_26 = indicators.get("ema_26")

        if not (ema_12 and ema_26):
            return "UNKNOWN"

        if ema_12 > ema_26:
            return "BULLISH"
        elif ema_12 < ema_26:
            return "BEARISH"
        else:
            return "NEUTRAL"

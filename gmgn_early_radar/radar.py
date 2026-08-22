import time
from typing import Any, Dict, Mapping, Optional

from .config import RadarConfig
from .features import (
    aggregate_smartmoney_buys,
    apply_smartmoney_cluster,
    enrich_with_token_info,
    merge_trending_rows,
    preliminary_rank_score,
)
from .gmgn_cli import GMGNCliClient
from .scoring import evaluate_candidate
from .security import final_security_check
from .state import (
    append_jsonl,
    load_state,
    prune_state,
    save_state_atomic,
    should_emit_alert,
    token_key,
)


class EarlyRadar:
    """Read-only early on-chain momentum radar.

    The class has no dependency on scanner.runner and no execution methods.
    Its only side effects are GMGN read queries plus local state / JSONL logs.
    """

    def __init__(self, cfg: Optional[RadarConfig] = None, client: Optional[GMGNCliClient] = None):
        self.cfg = cfg or RadarConfig()
        self.client = client or GMGNCliClient(
            command=self.cfg.cli_command,
            timeout_seconds=self.cfg.cli_timeout_seconds,
        )

    def _cheap_universe_filter(self, row: Mapping[str, Any]) -> bool:
        """Bound expensive token-info calls without deciding an alert."""
        mcap = float(row.get("market_cap") or 0.0)
        liquidity = float(row.get("liquidity") or 0.0)
        if not (self.cfg.min_market_cap <= mcap <= self.cfg.max_market_cap):
            return False
        if liquidity < self.cfg.min_liquidity:
            return False
        if int(row.get("is_honeypot", -1) or -1) == 1:
            return False
        if bool(row.get("is_wash_trading")):
            return False
        return True

    def _candidate_event(
        self,
        row: Mapping[str, Any],
        verdict: Mapping[str, Any],
        now_ts: int,
    ) -> Dict[str, Any]:
        return {
            "event_type": "GMGN_EARLY_CANDIDATE",
            "timestamp": now_ts,
            "chain": row.get("chain"),
            "address": row.get("address"),
            "symbol": row.get("symbol"),
            "name": row.get("name"),
            "grade": verdict.get("grade"),
            "score": verdict.get("score"),
            "basecat_like": verdict.get("basecat_like"),
            "reasons": list(verdict.get("reasons", [])),
            "reject_reasons": list(verdict.get("reject_reasons", [])),
            "security": verdict.get("security"),
            "price": row.get("price"),
            "market_cap": row.get("market_cap"),
            "liquidity": row.get("liquidity"),
            "holder_count": row.get("holder_count"),
            "smart_degen_count": row.get("smart_degen_count"),
            "buys_1m": row.get("buys_1m"),
            "sells_1m": row.get("sells_1m"),
            "buy_ratio_1m": row.get("buy_ratio_1m"),
            "buy_volume_1m": row.get("buy_volume_1m", 0.0),
            "volume_1m": row.get("volume_1m"),
            "buys_5m": row.get("buys_5m"),
            "sells_5m": row.get("sells_5m"),
            "buy_ratio_5m": row.get("buy_ratio_5m"),
            "buy_volume_5m": row.get("buy_volume_5m", 0.0),
            "volume_5m": row.get("volume_5m"),
            "price_change_5m": row.get("price_change_5m"),
            "smartmoney_buy_wallets_15m": row.get("smartmoney_buy_wallets_15m", 0),
            "smartmoney_buy_usd_15m": row.get("smartmoney_buy_usd_15m", 0.0),
            "rug_ratio": row.get("rug_ratio"),
            "top_10_holder_rate": row.get("top_10_holder_rate"),
            "bundler_rate": row.get("bundler_rate"),
            "insider_rate": row.get("insider_rate"),
            "features": dict(verdict.get("features", {})),
        }

    def _confirm_a_security(
        self,
        chain: str,
        address: str,
        verdict: Dict[str, Any],
        summary: Dict[str, Any],
    ) -> Dict[str, Any]:
        if verdict.get("grade") != "A":
            return verdict
        try:
            security = self.client.token_security(chain, address)
        except Exception as exc:
            # A must be security-confirmed. A transient security endpoint
            # failure is not proof of danger, so downgrade to B rather than
            # inventing a hard rejection; the token remains recorded for the
            # next cycle and can re-qualify when confirmation is available.
            verdict = dict(verdict)
            verdict["grade"] = "B"
            verdict["reasons"] = list(verdict.get("reasons", [])) + ["security_confirmation_unavailable"]
            verdict["security"] = {"passed": False, "unavailable": True}
            summary["errors"].append({
                "chain": chain,
                "address": address,
                "stage": "token_security",
                "error": str(exc)[:500],
            })
            return verdict

        result = final_security_check(chain, security, self.cfg)
        verdict = dict(verdict)
        verdict["security"] = result
        if not result["passed"]:
            verdict["grade"] = "REJECT"
            verdict["reject_reasons"] = list(verdict.get("reject_reasons", [])) + list(result["reject_reasons"])
        return verdict

    def run_once(self, now_ts: Optional[int] = None) -> Dict[str, Any]:
        now_ts = int(now_ts if now_ts is not None else time.time())
        self.cfg.data_dir.mkdir(parents=True, exist_ok=True)
        state = load_state(self.cfg.state_path)
        prune_state(state, now_ts, self.cfg.state_retention_seconds)

        summary: Dict[str, Any] = {
            "timestamp": now_ts,
            "chains": {},
            "candidate_count": 0,
            "a_count": 0,
            "b_count": 0,
            "alerts": [],
            "errors": [],
        }

        for chain in self.cfg.chains:
            chain_summary = {
                "trending_1m": 0,
                "trending_5m": 0,
                "merged": 0,
                "enriched": 0,
                "a": 0,
                "b": 0,
            }
            summary["chains"][chain] = chain_summary

            try:
                rows_1m = self.client.trending(chain, "1m", self.cfg.trending_limit)
                rows_5m = self.client.trending(chain, "5m", self.cfg.trending_limit)
            except Exception as exc:
                summary["errors"].append({"chain": chain, "stage": "trending", "error": str(exc)[:500]})
                continue

            chain_summary["trending_1m"] = len(rows_1m)
            chain_summary["trending_5m"] = len(rows_5m)
            merged = merge_trending_rows(chain, rows_1m, rows_5m)
            chain_summary["merged"] = len(merged)

            # One Smart Money call per chain per cycle, then aggregate locally.
            try:
                smart_rows = self.client.smartmoney(chain, self.cfg.smartmoney_limit)
                smart_clusters = aggregate_smartmoney_buys(
                    smart_rows,
                    now_ts=now_ts,
                    window_seconds=self.cfg.smartmoney_window_seconds,
                )
            except Exception as exc:
                smart_clusters = {}
                summary["errors"].append({"chain": chain, "stage": "smartmoney", "error": str(exc)[:500]})

            eligible = [row for row in merged if self._cheap_universe_filter(row)]
            eligible.sort(key=preliminary_rank_score, reverse=True)
            selected = eligible[: self.cfg.max_enrichment_candidates]

            for row in selected:
                address = str(row.get("address") or "")
                if not address:
                    continue
                try:
                    info = self.client.token_info(chain, address)
                    enriched = enrich_with_token_info(dict(row), info)
                except Exception as exc:
                    summary["errors"].append({
                        "chain": chain,
                        "address": address,
                        "stage": "token_info",
                        "error": str(exc)[:500],
                    })
                    continue

                enriched = apply_smartmoney_cluster(
                    enriched,
                    smart_clusters.get(address.lower()),
                )
                key = token_key(chain, address)
                previous = state["tokens"].get(key)
                verdict = evaluate_candidate(enriched, previous, self.cfg)
                verdict = self._confirm_a_security(chain, address, verdict, summary)
                chain_summary["enriched"] += 1

                if verdict["grade"] in ("A", "B"):
                    event = self._candidate_event(enriched, verdict, now_ts)
                    append_jsonl(self.cfg.events_path, event)
                    summary["candidate_count"] += 1
                    if verdict["grade"] == "A":
                        summary["a_count"] += 1
                        chain_summary["a"] += 1
                    else:
                        summary["b_count"] += 1
                        chain_summary["b"] += 1

                emit, emit_reason = should_emit_alert(
                    key,
                    verdict,
                    state["alerts"],
                    now_ts,
                    self.cfg,
                )
                if emit:
                    alert = self._candidate_event(enriched, verdict, now_ts)
                    alert["event_type"] = "GMGN_EARLY_ALERT"
                    alert["emit_reason"] = emit_reason
                    append_jsonl(self.cfg.alerts_path, alert)
                    summary["alerts"].append(alert)
                    state["alerts"][key] = {
                        "timestamp": now_ts,
                        "grade": verdict["grade"],
                        "score": verdict["score"],
                    }

                # Save the exact enriched observation used by the gate. The
                # next one-minute cycle therefore compares like-for-like data.
                state_row = dict(enriched)
                state_row["observed_at"] = now_ts
                state_row["last_grade"] = verdict["grade"]
                state_row["last_score"] = verdict["score"]
                state["tokens"][key] = state_row

        save_state_atomic(self.cfg.state_path, state)
        return summary

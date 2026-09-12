#!/usr/bin/env python3
"""Append-only decision journal for the frozen v3.8 forward-paper process.

This module is intentionally strategy-agnostic: it records what the frozen engine
already decided. It must never change entry, stop, target, regime score, or risk tier.
The dashboard consumes this JSONL file to explain accepted and rejected candidates.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

DEFAULT_OUT = Path("forward_paper/v1/decisions.jsonl")
DEFAULT_CONFIG = Path("forward_paper/v1/shadow_config.json")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def f(v: Any, default: Optional[float] = None) -> Optional[float]:
    try:
        if v is None or v == "":
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def parse_kv(values: Iterable[str]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for item in values:
        if "=" not in item:
            raise ValueError(f"expected key=value, got: {item}")
        k, v = item.split("=", 1)
        k = k.strip()
        v = v.strip()
        if not k:
            raise ValueError("empty key")
        if v.lower() in {"true", "false"}:
            out[k] = v.lower() == "true"
            continue
        try:
            out[k] = int(v)
            continue
        except ValueError:
            pass
        try:
            out[k] = float(v)
            continue
        except ValueError:
            pass
        out[k] = v
    return out


def load_shadow_config(path: Path = DEFAULT_CONFIG) -> dict:
    if not path.exists():
        return {
            "starting_equity_usdt": 1000.0,
            "full_risk_pct": 0.01,
            "fixed_full_risk_usdt": 10.0,
            "accounting_mode": "fixed_reference_risk",
        }
    return json.loads(path.read_text(encoding="utf-8"))


def append_jsonl(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    with path.open("a", encoding="utf-8") as fh:
        if os.name == "posix":
            try:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            except Exception:
                pass
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())
        if os.name == "posix":
            try:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass


def record_decision(
    *,
    symbol: str,
    side: str,
    verdict: str,
    reasons: Iterable[str],
    signal_time_utc: Optional[str] = None,
    trade_id: Optional[str] = None,
    regime_score: Optional[float] = None,
    regime_tier: Optional[str] = None,
    risk_weight_r: Optional[float] = None,
    entry: Optional[float] = None,
    stop: Optional[float] = None,
    target: Optional[float] = None,
    structural_rr: Optional[float] = None,
    confluences: Optional[dict] = None,
    score_components: Optional[dict] = None,
    structure: Optional[dict] = None,
    market: Optional[dict] = None,
    integrity: Optional[dict] = None,
    out_path: Path = DEFAULT_OUT,
    config_path: Path = DEFAULT_CONFIG,
) -> dict:
    cfg = load_shadow_config(config_path)
    full_risk = f(cfg.get("fixed_full_risk_usdt"), 10.0) or 10.0
    rw = f(risk_weight_r, 0.0) or 0.0
    risk_budget = full_risk * rw
    row = {
        "schema_version": "v38_decision_v1",
        "decision_id": str(uuid.uuid4()),
        "trade_id": trade_id,
        "signal_time_utc": signal_time_utc or now_iso(),
        "recorded_at_utc": now_iso(),
        "symbol": symbol.upper(),
        "side": side.upper(),
        "verdict": verdict.upper(),
        "reason_codes": [str(x) for x in reasons],
        "regime_score": f(regime_score),
        "regime_tier": regime_tier,
        "risk_weight_r": rw,
        "shadow_risk_budget_usdt": risk_budget,
        "levels": {
            "entry": f(entry),
            "stop": f(stop),
            "target": f(target),
            "structural_rr": f(structural_rr),
        },
        "confluences": confluences or {},
        "score_components": score_components or {},
        "structure": structure or {},
        "market": market or {},
        "integrity": integrity or {},
        "research_only": True,
        "order_placement": False,
    }
    append_jsonl(out_path, row)
    return row


def main() -> int:
    ap = argparse.ArgumentParser(description="Record one frozen-v3.8 decision trace")
    ap.add_argument("--symbol", required=True)
    ap.add_argument("--side", required=True, choices=["LONG", "SHORT", "long", "short"])
    ap.add_argument("--verdict", required=True, choices=["OPEN", "REJECT", "SKIP", "open", "reject", "skip"])
    ap.add_argument("--reason", action="append", default=[])
    ap.add_argument("--signal-time-utc")
    ap.add_argument("--trade-id")
    ap.add_argument("--regime-score", type=float)
    ap.add_argument("--regime-tier")
    ap.add_argument("--risk-weight-r", type=float, default=0.0)
    ap.add_argument("--entry", type=float)
    ap.add_argument("--stop", type=float)
    ap.add_argument("--target", type=float)
    ap.add_argument("--structural-rr", type=float)
    ap.add_argument("--confluence", action="append", default=[])
    ap.add_argument("--score-component", action="append", default=[])
    ap.add_argument("--structure", action="append", default=[])
    ap.add_argument("--market", action="append", default=[])
    ap.add_argument("--integrity", action="append", default=[])
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    args = ap.parse_args()

    try:
        row = record_decision(
            symbol=args.symbol,
            side=args.side,
            verdict=args.verdict,
            reasons=args.reason,
            signal_time_utc=args.signal_time_utc,
            trade_id=args.trade_id,
            regime_score=args.regime_score,
            regime_tier=args.regime_tier,
            risk_weight_r=args.risk_weight_r,
            entry=args.entry,
            stop=args.stop,
            target=args.target,
            structural_rr=args.structural_rr,
            confluences=parse_kv(args.confluence),
            score_components=parse_kv(args.score_component),
            structure=parse_kv(args.structure),
            market=parse_kv(args.market),
            integrity=parse_kv(args.integrity),
            out_path=Path(args.out),
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(row, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

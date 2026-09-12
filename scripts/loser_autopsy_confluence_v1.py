#!/usr/bin/env python3
"""Retrospective loser autopsy for Structure v3.8's frozen historical trade set.

Research only. This script MUST NOT mutate the frozen v3.8 strategy. It analyzes
pre-specified features/vetoes on the existing v3.7 candidate-trade table to find
repeatable failure correlates across older_history and recent_365d.
"""
from __future__ import annotations

import csv
import json
import math
import random
import statistics
from pathlib import Path

SRC = Path("backtest_results/structure_v3_7/candidate_trades_v37.csv")
SPEC = Path("research_specs/loser_autopsy_confluence_v1.json")
OUT = Path("backtest_results/loser_autopsy_confluence_v1")
SEED = 20260913
BOOT = 10000


def b(v):
    return str(v).strip().lower() in {"1", "true", "yes"}


def f(v):
    try:
        if v is None or v == "":
            return None
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def metrics(rows):
    xs = sorted(rows, key=lambda r: int(float(r["entry_t"])))
    rs = [float(r["net_r"]) for r in xs]
    if not rs:
        return {"trades": 0, "win_rate": None, "avg_r": None, "median_r": None,
                "pf": None, "sum_r": 0.0, "max_dd_r": 0.0, "max_losing_streak": 0}
    gp = sum(x for x in rs if x > 0)
    gl = -sum(x for x in rs if x <= 0)
    eq = peak = maxdd = 0.0
    streak = maxstreak = 0
    for x in rs:
        eq += x
        peak = max(peak, eq)
        maxdd = max(maxdd, peak - eq)
        if x <= 0:
            streak += 1
            maxstreak = max(maxstreak, streak)
        else:
            streak = 0
    return {
        "trades": len(rs),
        "win_rate": sum(x > 0 for x in rs) / len(rs),
        "avg_r": statistics.mean(rs),
        "median_r": statistics.median(rs),
        "pf": gp / gl if gl > 0 else None,
        "sum_r": sum(rs),
        "max_dd_r": maxdd,
        "max_losing_streak": maxstreak,
    }


def boot_mean_diff(a, z):
    if len(a) < 5 or len(z) < 5:
        return None
    rng = random.Random(SEED)
    diffs = []
    for _ in range(BOOT):
        ma = sum(a[rng.randrange(len(a))] for _ in range(len(a))) / len(a)
        mz = sum(z[rng.randrange(len(z))] for _ in range(len(z))) / len(z)
        diffs.append(ma - mz)
    diffs.sort()
    return {
        "p2_5": diffs[int(.025 * (BOOT - 1))],
        "p50": diffs[int(.50 * (BOOT - 1))],
        "p97_5": diffs[int(.975 * (BOOT - 1))],
    }


def confluence_count(row):
    return len([x for x in str(row.get("confluences", "")).split("+") if x])


def veto_hit(name, row):
    if name == "VETO_NO_FVG": return not b(row.get("fvg"))
    if name == "VETO_NO_NECKLINE": return not b(row.get("neckline_retest"))
    if name == "VETO_NO_DOUBLE": return not b(row.get("double_pattern"))
    if name == "VETO_CONF_LT3": return confluence_count(row) < 3
    if name == "VETO_HIGH_VOL": return b(row.get("high_vol"))
    if name == "VETO_STRONG_BTC_MOM": return b(row.get("strong_btc_momentum"))
    if name == "VETO_RISK_OFF": return b(row.get("risk_off"))
    if name == "VETO_RR_LT2": return (f(row.get("target_rr")) or -999) < 2.0
    if name == "VETO_EVENT_LT20": return (f(row.get("event_return")) or -999) < .20
    raise KeyError(name)


def feature_autopsy(rows, continuous, binary):
    losers = [r for r in rows if float(r["net_r"]) <= 0]
    winners = [r for r in rows if float(r["net_r"]) > 0]
    cont = {}
    for feat in continuous:
        lv = [x for r in losers if (x := f(r.get(feat))) is not None]
        wv = [x for r in winners if (x := f(r.get(feat))) is not None]
        cont[feat] = {
            "loser_n": len(lv), "winner_n": len(wv),
            "loser_mean": statistics.mean(lv) if lv else None,
            "winner_mean": statistics.mean(wv) if wv else None,
            "loser_median": statistics.median(lv) if lv else None,
            "winner_median": statistics.median(wv) if wv else None,
            "loser_minus_winner_mean": (statistics.mean(lv)-statistics.mean(wv)) if lv and wv else None,
            "bootstrap_loser_minus_winner_95ci": boot_mean_diff(lv, wv),
        }
    bins = {}
    for feat in binary:
        lr = sum(b(r.get(feat)) for r in losers) / len(losers) if losers else None
        wr = sum(b(r.get(feat)) for r in winners) / len(winners) if winners else None
        bins[feat] = {
            "loser_true_rate": lr,
            "winner_true_rate": wr,
            "loser_minus_winner_rate": (lr-wr) if lr is not None and wr is not None else None,
        }
    return {"losers": len(losers), "winners": len(winners), "continuous": cont, "binary": bins}


def main():
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    with SRC.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    # v3.8 frozen score was only ready after warmup; keep WARMUP rows out of score diagnostics.
    ready = [r for r in rows if b(r.get("v37_ready"))]
    cohorts = {
        "older_history": [r for r in ready if r.get("segment") == "older_history"],
        "recent_365d": [r for r in ready if r.get("segment") == "recent_365d"],
        "all_ready": ready,
    }
    report = {
        "research_only": True,
        "order_placement": False,
        "mutates_v38": False,
        "source_rows": len(rows),
        "ready_rows": len(ready),
        "base": {k: metrics(v) for k, v in cohorts.items()},
        "feature_autopsy": {
            k: feature_autopsy(v, spec["continuous_features"], spec["binary_features"])
            for k, v in cohorts.items()
        },
        "vetoes": {},
        "replication_candidates": [],
    }
    mins = spec["replication_screen"]
    for name in spec["prespecified_vetoes"]:
        block = {}
        for cohort in ("older_history", "recent_365d", "all_ready"):
            base_rows = cohorts[cohort]
            kept = [r for r in base_rows if not veto_hit(name, r)]
            bm, km = metrics(base_rows), metrics(kept)
            block[cohort] = {
                "vetoed": len(base_rows)-len(kept),
                "kept": len(kept),
                "base": bm,
                "kept_metrics": km,
                "delta_avg_r": (km["avg_r"]-bm["avg_r"]) if km["avg_r"] is not None and bm["avg_r"] is not None else None,
                "delta_pf": ((km["pf"] or 0)-(bm["pf"] or 0)) if km["pf"] is not None and bm["pf"] is not None else None,
            }
        report["vetoes"][name] = block
        o, r = block["older_history"], block["recent_365d"]
        passes = (
            o["kept"] >= mins["min_kept_older"] and
            r["kept"] >= mins["min_kept_recent"] and
            (o["delta_avg_r"] or -999) > 0 and (r["delta_avg_r"] or -999) > 0 and
            (o["delta_pf"] or -999) >= 0 and (r["delta_pf"] or -999) >= 0
        )
        if passes:
            report["replication_candidates"].append(name)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    compact = {
        "base": report["base"],
        "replication_candidates": report["replication_candidates"],
        "vetoes": {
            k: {
                "older_delta_avg_r": v["older_history"]["delta_avg_r"],
                "recent_delta_avg_r": v["recent_365d"]["delta_avg_r"],
                "older_delta_pf": v["older_history"]["delta_pf"],
                "recent_delta_pf": v["recent_365d"]["delta_pf"],
                "kept_all": v["all_ready"]["kept"],
            } for k, v in report["vetoes"].items()
        }
    }
    print(json.dumps(compact, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()

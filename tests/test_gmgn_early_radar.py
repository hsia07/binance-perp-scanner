import json
from pathlib import Path

from gmgn_early_radar.config import RadarConfig
from gmgn_early_radar.features import (
    aggregate_smartmoney_buys,
    merge_trending_rows,
)
from gmgn_early_radar.gmgn_cli import _json_from_stdout
from gmgn_early_radar.scoring import evaluate_candidate
from gmgn_early_radar.state import should_emit_alert


def cfg(tmp_path=None):
    kwargs = {}
    if tmp_path is not None:
        kwargs["data_dir"] = Path(tmp_path)
    return RadarConfig(
        min_market_cap=100_000,
        max_market_cap=50_000_000,
        min_liquidity=25_000,
        min_buys_1m=15,
        min_buys_5m=50,
        min_buy_ratio=0.62,
        min_volume_to_mcap_1m=0.002,
        min_volume_to_mcap_5m=0.010,
        min_buy_acceleration=1.50,
        min_volume_acceleration=1.50,
        a_score=10,
        b_score=7,
        **kwargs,
    )


def base_row(**overrides):
    row = {
        "chain": "base",
        "address": "0xabc",
        "symbol": "BASECAT",
        "name": "Basecat",
        "price": 0.026,
        "market_cap": 26_000_000.0,
        "liquidity": 600_000.0,
        "holder_count": 2000,
        "smart_degen_count": 5,
        "buys_1m": 35,
        "sells_1m": 10,
        "buy_ratio_1m": 35 / 45,
        "volume_1m": 180_000.0,
        "buy_volume_1m": 145_000.0,
        "buys_5m": 160,
        "sells_5m": 45,
        "buy_ratio_5m": 160 / 205,
        "volume_5m": 820_000.0,
        "buy_volume_5m": 638_000.0,
        "price_change_5m": 0.12,
        "smartmoney_buy_wallets_15m": 4,
        "smartmoney_buy_usd_15m": 55_000.0,
        "rug_ratio": 0.05,
        "top_10_holder_rate": 0.31,
        "bundler_rate": 0.04,
        "insider_rate": 0.06,
        "is_honeypot": 0,
        "is_wash_trading": False,
    }
    row.update(overrides)
    return row


def previous_row():
    return base_row(
        price=0.024,
        holder_count=1800,
        smart_degen_count=3,
        buys_1m=18,
        sells_1m=8,
        buy_ratio_1m=18 / 26,
        volume_1m=90_000.0,
        buy_volume_1m=70_000.0,
        buys_5m=80,
        sells_5m=35,
        buy_ratio_5m=80 / 115,
        volume_5m=430_000.0,
        buy_volume_5m=346_000.0,
        price_change_5m=0.05,
        smartmoney_buy_wallets_15m=2,
        smartmoney_buy_usd_15m=20_000.0,
    )


def test_raw_json_parser_ignores_harmless_notice_lines():
    payload = _json_from_stdout('gmgn-cli notice\n{"code":0,"data":{"rank":[]}}\n')
    assert payload["code"] == 0


def test_merge_trending_keeps_interval_specific_activity():
    r1 = [{
        "address": "0xAbC", "symbol": "X", "market_cap": "1000000",
        "liquidity": "100000", "buys": 20, "sells": 5, "volume": "20000",
        "price_change_percent": "0.04",
    }]
    r5 = [{
        "address": "0xabc", "symbol": "X", "market_cap": "1000000",
        "liquidity": "100000", "buys": 70, "sells": 20, "volume": "90000",
        "price_change_percent": "0.10",
    }]
    rows = merge_trending_rows("base", r1, r5)
    assert len(rows) == 1
    assert rows[0]["buys_1m"] == 20
    assert rows[0]["buys_5m"] == 70
    assert rows[0]["buy_ratio_1m"] == 0.8
    assert rows[0]["price_change_5m"] == 0.10


def test_first_hot_snapshot_can_never_be_a_grade():
    verdict = evaluate_candidate(base_row(), None, cfg())
    assert verdict["grade"] != "A"
    assert verdict["basecat_like"] is False


def test_basecat_style_second_observation_becomes_a_grade():
    verdict = evaluate_candidate(base_row(), previous_row(), cfg())
    assert verdict["grade"] == "A"
    assert verdict["basecat_like"] is True
    assert verdict["features"]["buy_count_acceleration_5m"] == 2.0
    assert verdict["features"]["buy_usd_acceleration_5m"] > 1.8


def test_low_liquidity_hard_rejects_even_with_extreme_momentum():
    verdict = evaluate_candidate(base_row(liquidity=10.0), previous_row(), cfg())
    assert verdict["grade"] == "REJECT"
    assert "liquidity_too_low" in verdict["reject_reasons"]


def test_honeypot_hard_rejects():
    verdict = evaluate_candidate(base_row(is_honeypot=1), previous_row(), cfg())
    assert verdict["grade"] == "REJECT"
    assert "honeypot" in verdict["reject_reasons"]


def test_wash_trading_hard_rejects():
    verdict = evaluate_candidate(base_row(is_wash_trading=True), previous_row(), cfg())
    assert verdict["grade"] == "REJECT"
    assert "wash_trading" in verdict["reject_reasons"]


def test_already_vertical_five_minute_move_is_rejected():
    verdict = evaluate_candidate(base_row(price_change_5m=0.75), previous_row(), cfg())
    assert verdict["grade"] == "REJECT"
    assert "already_too_extended_5m" in verdict["reject_reasons"]


def test_smartmoney_cluster_counts_distinct_wallets_and_usd():
    rows = [
        {"side": "buy", "timestamp": 995, "base_address": "0xABC", "maker": "0x1", "amount_usd": "1000"},
        {"side": "buy", "timestamp": 996, "base_address": "0xabc", "maker": "0x1", "amount_usd": "500"},
        {"side": "buy", "timestamp": 997, "base_address": "0xABC", "maker": "0x2", "amount_usd": "2000"},
        {"side": "sell", "timestamp": 998, "base_address": "0xABC", "maker": "0x3", "amount_usd": "9000"},
        {"side": "buy", "timestamp": 100, "base_address": "0xABC", "maker": "0x4", "amount_usd": "9000"},
    ]
    result = aggregate_smartmoney_buys(rows, now_ts=1000, window_seconds=30)["0xabc"]
    assert result["smartmoney_buy_wallets_15m"] == 2
    assert result["smartmoney_buy_trades_15m"] == 3
    assert result["smartmoney_buy_usd_15m"] == 3500.0


def test_alert_dedupe_allows_first_a_and_suppresses_identical_repeat():
    c = cfg()
    verdict = {"grade": "A", "score": 14}
    emit, reason = should_emit_alert("base:0xabc", verdict, {}, 1000, c)
    assert emit is True and reason == "first_a_alert"

    alerts = {"base:0xabc": {"timestamp": 1000, "grade": "A", "score": 14}}
    emit, reason = should_emit_alert("base:0xabc", verdict, alerts, 1060, c)
    assert emit is False and reason == "cooldown"


def test_alert_dedupe_allows_material_score_escalation_inside_cooldown():
    c = cfg()
    alerts = {"base:0xabc": {"timestamp": 1000, "grade": "A", "score": 12}}
    emit, reason = should_emit_alert(
        "base:0xabc", {"grade": "A", "score": 14}, alerts, 1060, c
    )
    assert emit is True and reason == "score_escalated"

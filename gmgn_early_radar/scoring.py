from typing import Any, Dict, Mapping, Optional

from .config import RadarConfig
from .features import as_float, as_int


def _ratio(cur: float, prev: float) -> float:
    if prev <= 0:
        return 0.0
    return cur / prev


def _known_and_over(value: float, limit: float) -> bool:
    return value >= 0 and value > limit


def _buy_volume(row: Mapping[str, Any], window: str) -> float:
    exact = as_float(row.get(f"buy_volume_{window}"))
    if exact > 0:
        return exact
    # Fallback for a rank row before token-info enrichment. This is clearly
    # a proxy, never persisted under the exact buy_volume_* field.
    return as_float(row.get(f"volume_{window}")) * as_float(row.get(f"buy_ratio_{window}"))


def evaluate_candidate(
    row: Mapping[str, Any],
    previous: Optional[Mapping[str, Any]],
    cfg: RadarConfig,
) -> Dict[str, Any]:
    """Return a deterministic, inspectable early-momentum verdict.

    Grade A requires a second observation and acceleration; one hot snapshot
    alone can never produce an A alert. This is deliberate: the motivating
    BASECAT example was strong because activity accelerated on a second
    observation, not merely because a token was already trending once.
    """
    reasons = []
    rejects = []
    score = 0

    mcap = as_float(row.get("market_cap"))
    liquidity = as_float(row.get("liquidity"))
    rug = as_float(row.get("rug_ratio"), default=-1.0)
    top10 = as_float(row.get("top_10_holder_rate"), default=-1.0)
    bundler = as_float(row.get("bundler_rate"), default=-1.0)
    insider = as_float(row.get("insider_rate"), default=-1.0)
    price_change_5m = as_float(row.get("price_change_5m"))

    if mcap < cfg.min_market_cap:
        rejects.append("market_cap_too_small")
    if mcap > cfg.max_market_cap:
        rejects.append("market_cap_too_large")
    if liquidity < cfg.min_liquidity:
        rejects.append("liquidity_too_low")
    if as_int(row.get("is_honeypot"), default=-1) == 1:
        rejects.append("honeypot")
    if bool(row.get("is_wash_trading")):
        rejects.append("wash_trading")
    if _known_and_over(rug, cfg.max_rug_ratio):
        rejects.append("rug_ratio")
    if _known_and_over(top10, cfg.max_top10_holder_rate):
        rejects.append("top10_concentration")
    if _known_and_over(bundler, cfg.max_bundler_rate):
        rejects.append("bundler_concentration")
    if _known_and_over(insider, cfg.max_insider_rate):
        rejects.append("insider_concentration")
    if price_change_5m > cfg.max_price_change_5m_for_entry:
        rejects.append("already_too_extended_5m")

    buys_1m = as_int(row.get("buys_1m"))
    buys_5m = as_int(row.get("buys_5m"))
    buy_ratio_1m = as_float(row.get("buy_ratio_1m"))
    buy_ratio_5m = as_float(row.get("buy_ratio_5m"))
    buy_usd_1m = _buy_volume(row, "1m")
    buy_usd_5m = _buy_volume(row, "5m")
    volume_1m = as_float(row.get("volume_1m"))
    volume_5m = as_float(row.get("volume_5m"))
    vol_mcap_1m = volume_1m / mcap if mcap > 0 else 0.0
    vol_mcap_5m = volume_5m / mcap if mcap > 0 else 0.0
    buy_mcap_5m = buy_usd_5m / mcap if mcap > 0 else 0.0

    if buys_1m >= cfg.min_buys_1m:
        score += 1
        reasons.append("1m_buy_activity")
    if buys_5m >= cfg.min_buys_5m:
        score += 1
        reasons.append("5m_buy_activity")
    if buy_ratio_1m >= cfg.min_buy_ratio:
        score += 2
        reasons.append("1m_buy_dominance")
    if buy_ratio_5m >= cfg.min_buy_ratio:
        score += 1
        reasons.append("5m_buy_dominance")
    if vol_mcap_1m >= cfg.min_volume_to_mcap_1m:
        score += 1
        reasons.append("1m_turnover")
    if vol_mcap_5m >= cfg.min_volume_to_mcap_5m:
        score += 2
        reasons.append("5m_turnover")

    smart_wallets = as_int(row.get("smartmoney_buy_wallets_15m"))
    smart_usd = as_float(row.get("smartmoney_buy_usd_15m"))
    if smart_wallets >= 3:
        score += 2
        reasons.append("smartmoney_cluster")
    elif smart_wallets >= 1:
        score += 1
        reasons.append("smartmoney_buy")
    if mcap > 0 and smart_usd / mcap >= 0.001:
        score += 1
        reasons.append("smartmoney_size_material")

    buy_count_accel = 0.0
    buy_usd_accel = 0.0
    volume_accel = 0.0
    holder_delta = 0
    smart_holder_delta = 0
    has_previous = bool(previous)
    if previous:
        buy_count_accel = _ratio(buys_5m, as_int(previous.get("buys_5m")))
        buy_usd_accel = _ratio(buy_usd_5m, _buy_volume(previous, "5m"))
        volume_accel = _ratio(volume_5m, as_float(previous.get("volume_5m")))
        holder_delta = as_int(row.get("holder_count")) - as_int(previous.get("holder_count"))
        smart_holder_delta = as_int(row.get("smart_degen_count")) - as_int(previous.get("smart_degen_count"))

        if buy_count_accel >= cfg.min_buy_acceleration:
            score += 2
            reasons.append("buy_count_accelerating")
        if buy_usd_accel >= cfg.min_volume_acceleration:
            score += 2
            reasons.append("buy_usd_accelerating")
        elif volume_accel >= cfg.min_volume_acceleration:
            score += 1
            reasons.append("total_volume_accelerating")
        if holder_delta > 0:
            score += 1
            reasons.append("holders_growing")
        if smart_holder_delta > 0:
            score += 1
            reasons.append("smart_holders_growing")

    # Modest positive price response confirms the flow is reaching price,
    # but we do not reward already-vertical candles.
    if 0 < price_change_5m <= 0.30:
        score += 1
        reasons.append("price_confirming_without_extension")

    basecat_like = bool(
        has_previous
        and buys_5m >= cfg.min_buys_5m
        and buy_ratio_1m >= cfg.min_buy_ratio
        and vol_mcap_5m >= cfg.min_volume_to_mcap_5m
        and buy_count_accel >= cfg.min_buy_acceleration
        and (buy_usd_accel >= cfg.min_volume_acceleration or volume_accel >= cfg.min_volume_acceleration)
    )

    if rejects:
        grade = "REJECT"
    elif basecat_like and score >= cfg.a_score:
        grade = "A"
    elif score >= cfg.b_score:
        grade = "B"
    else:
        grade = "WATCH"

    return {
        "grade": grade,
        "score": score,
        "basecat_like": basecat_like,
        "reasons": reasons,
        "reject_reasons": rejects,
        "features": {
            "buy_usd_1m": buy_usd_1m,
            "buy_usd_5m": buy_usd_5m,
            "buy_volume_to_mcap_5m": buy_mcap_5m,
            "volume_to_mcap_1m": vol_mcap_1m,
            "volume_to_mcap_5m": vol_mcap_5m,
            "buy_count_acceleration_5m": buy_count_accel,
            "buy_usd_acceleration_5m": buy_usd_accel,
            "volume_acceleration_5m": volume_accel,
            "holder_delta": holder_delta,
            "smart_holder_delta": smart_holder_delta,
        },
    }

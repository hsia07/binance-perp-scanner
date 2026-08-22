from collections import defaultdict
from typing import Any, Dict, Iterable, List, Mapping, Optional


def as_float(value: Any, default: float = 0.0) -> float:
    try:
        if value in (None, ""):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def as_int(value: Any, default: int = 0) -> int:
    try:
        if value in (None, ""):
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default


def buy_ratio(buys: int, sells: int) -> float:
    total = max(0, buys) + max(0, sells)
    return (max(0, buys) / total) if total else 0.0


def _first(*values: Any) -> Any:
    for value in values:
        if value not in (None, ""):
            return value
    return None


def _row_by_address(rows: Iterable[Mapping[str, Any]]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        address = str(row.get("address") or "").strip()
        if address:
            out[address.lower()] = dict(row)
    return out


def merge_trending_rows(
    chain: str,
    rows_1m: Iterable[Mapping[str, Any]],
    rows_5m: Iterable[Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    """Merge 1m and 5m rank items into one stable feature row per token."""
    one = _row_by_address(rows_1m)
    five = _row_by_address(rows_5m)
    keys = set(one) | set(five)
    merged: List[Dict[str, Any]] = []

    for key in keys:
        r1 = one.get(key, {})
        r5 = five.get(key, {})
        base = r5 or r1
        address = str(base.get("address") or r1.get("address") or r5.get("address") or "")
        if not address:
            continue

        mcap = as_float(_first(r5.get("market_cap"), r1.get("market_cap")))
        liq = as_float(_first(r5.get("liquidity"), r1.get("liquidity")))
        buys_1m = as_int(r1.get("buys"))
        sells_1m = as_int(r1.get("sells"))
        buys_5m = as_int(r5.get("buys"))
        sells_5m = as_int(r5.get("sells"))

        merged.append({
            "chain": chain,
            "address": address,
            "symbol": str(_first(r5.get("symbol"), r1.get("symbol"), "") or ""),
            "name": str(_first(r5.get("name"), r1.get("name"), "") or ""),
            "price": as_float(_first(r5.get("price"), r1.get("price"))),
            "market_cap": mcap,
            "liquidity": liq,
            "holder_count": as_int(_first(r5.get("holder_count"), r1.get("holder_count"))),
            "smart_degen_count": as_int(_first(r5.get("smart_degen_count"), r1.get("smart_degen_count"))),
            "renowned_count": as_int(_first(r5.get("renowned_count"), r1.get("renowned_count"))),
            "hot_level": as_int(_first(r5.get("hot_level"), r1.get("hot_level"))),
            "creation_timestamp": as_int(_first(r5.get("creation_timestamp"), r1.get("creation_timestamp"))),
            "open_timestamp": as_int(_first(r5.get("open_timestamp"), r1.get("open_timestamp"))),
            "launchpad_platform": _first(r5.get("launchpad_platform"), r1.get("launchpad_platform")),
            "exchange": _first(r5.get("exchange"), r1.get("exchange")),
            "buys_1m": buys_1m,
            "sells_1m": sells_1m,
            "buy_ratio_1m": buy_ratio(buys_1m, sells_1m),
            "volume_1m": as_float(r1.get("volume")),
            "swaps_1m": as_int(r1.get("swaps")),
            "price_change_1m": as_float(_first(r1.get("price_change_percent"), r1.get("price_change_percent1m"))),
            "buys_5m": buys_5m,
            "sells_5m": sells_5m,
            "buy_ratio_5m": buy_ratio(buys_5m, sells_5m),
            "volume_5m": as_float(r5.get("volume")),
            "swaps_5m": as_int(r5.get("swaps")),
            "price_change_5m": as_float(_first(r5.get("price_change_percent"), r5.get("price_change_percent5m"))),
            "rug_ratio": as_float(_first(r5.get("rug_ratio"), r1.get("rug_ratio")), default=-1.0),
            "top_10_holder_rate": as_float(_first(r5.get("top_10_holder_rate"), r1.get("top_10_holder_rate")), default=-1.0),
            "bundler_rate": as_float(_first(r5.get("bundler_rate"), r1.get("bundler_rate")), default=-1.0),
            "insider_rate": as_float(_first(r5.get("rat_trader_amount_rate"), r1.get("rat_trader_amount_rate")), default=-1.0),
            "is_honeypot": as_int(_first(r5.get("is_honeypot"), r1.get("is_honeypot")), default=-1),
            "is_wash_trading": bool(_first(r5.get("is_wash_trading"), r1.get("is_wash_trading"), False)),
            "is_open_source": as_int(_first(r5.get("is_open_source"), r1.get("is_open_source")), default=-1),
            "is_renounced": as_int(_first(r5.get("is_renounced"), r1.get("is_renounced")), default=-1),
        })
    return merged


def preliminary_rank_score(row: Mapping[str, Any]) -> float:
    """Cheap ranking used only to decide which tokens deserve token-info calls.

    This is not the alert score and therefore cannot itself emit a signal.
    """
    mcap = max(as_float(row.get("market_cap")), 1.0)
    volume_1m = as_float(row.get("volume_1m"))
    volume_5m = as_float(row.get("volume_5m"))
    score = 0.0
    score += min(volume_1m / mcap, 0.10) * 100.0
    score += min(volume_5m / mcap, 0.25) * 40.0
    score += as_float(row.get("buy_ratio_1m")) * 2.0
    score += min(as_int(row.get("smart_degen_count")), 5) * 0.5
    score += min(as_int(row.get("buys_1m")), 100) / 100.0
    return score


def enrich_with_token_info(row: Dict[str, Any], info: Mapping[str, Any]) -> Dict[str, Any]:
    """Overlay token-info fields that expose exact buy/sell USD by window."""
    out = dict(row)
    price_obj = info.get("price") if isinstance(info.get("price"), dict) else {}
    stat = info.get("stat") if isinstance(info.get("stat"), dict) else {}
    wallet_tags = info.get("wallet_tags_stat") if isinstance(info.get("wallet_tags_stat"), dict) else {}

    price = as_float(_first(price_obj.get("price"), info.get("price"), out.get("price")))
    supply = as_float(_first(info.get("circulating_supply"), info.get("total_supply")))
    out["price"] = price
    if price > 0 and supply > 0:
        out["market_cap"] = price * supply
    out["liquidity"] = as_float(_first(info.get("liquidity"), out.get("liquidity")))
    out["holder_count"] = as_int(_first(info.get("holder_count"), out.get("holder_count")))

    for window in ("1m", "5m"):
        buys = as_int(_first(price_obj.get(f"buys_{window}"), out.get(f"buys_{window}")))
        sells = as_int(_first(price_obj.get(f"sells_{window}"), out.get(f"sells_{window}")))
        out[f"buys_{window}"] = buys
        out[f"sells_{window}"] = sells
        out[f"buy_ratio_{window}"] = buy_ratio(buys, sells)
        out[f"volume_{window}"] = as_float(_first(price_obj.get(f"volume_{window}"), out.get(f"volume_{window}")))
        out[f"buy_volume_{window}"] = as_float(price_obj.get(f"buy_volume_{window}"))
        out[f"sell_volume_{window}"] = as_float(price_obj.get(f"sell_volume_{window}"))
        out[f"swaps_{window}"] = as_int(_first(price_obj.get(f"swaps_{window}"), out.get(f"swaps_{window}")))

    out["smart_degen_count"] = as_int(_first(
        wallet_tags.get("smart_wallets"),
        out.get("smart_degen_count"),
    ))
    out["renowned_count"] = as_int(_first(
        wallet_tags.get("renowned_wallets"),
        out.get("renowned_count"),
    ))
    out["rug_ratio"] = as_float(_first(stat.get("rug_ratio"), out.get("rug_ratio")), default=-1.0)
    out["top_10_holder_rate"] = as_float(_first(
        stat.get("top_10_holder_rate"), out.get("top_10_holder_rate")
    ), default=-1.0)
    out["bundler_rate"] = as_float(_first(
        stat.get("bundler_rate"), stat.get("top_bundler_trader_percentage"), out.get("bundler_rate")
    ), default=-1.0)
    out["insider_rate"] = as_float(_first(
        stat.get("rat_trader_amount_rate"), stat.get("top_rat_trader_percentage"), out.get("insider_rate")
    ), default=-1.0)
    return out


def aggregate_smartmoney_buys(
    rows: Iterable[Mapping[str, Any]],
    now_ts: int,
    window_seconds: int = 900,
) -> Dict[str, Dict[str, Any]]:
    """Aggregate distinct Smart Money buyers by token in a recent window."""
    grouped: Dict[str, Dict[str, Any]] = defaultdict(lambda: {
        "smartmoney_buy_wallets_15m": set(),
        "smartmoney_buy_usd_15m": 0.0,
        "smartmoney_buy_trades_15m": 0,
    })
    cutoff = now_ts - window_seconds
    for row in rows:
        if str(row.get("side") or "").lower() != "buy":
            continue
        ts = as_int(row.get("timestamp"))
        if ts < cutoff or ts > now_ts + 30:
            continue
        address = str(row.get("base_address") or "").strip().lower()
        maker = str(row.get("maker") or "").strip().lower()
        if not address:
            continue
        item = grouped[address]
        if maker:
            item["smartmoney_buy_wallets_15m"].add(maker)
        item["smartmoney_buy_usd_15m"] += as_float(row.get("amount_usd"))
        item["smartmoney_buy_trades_15m"] += 1

    result: Dict[str, Dict[str, Any]] = {}
    for address, item in grouped.items():
        result[address] = {
            "smartmoney_buy_wallets_15m": len(item["smartmoney_buy_wallets_15m"]),
            "smartmoney_buy_usd_15m": item["smartmoney_buy_usd_15m"],
            "smartmoney_buy_trades_15m": item["smartmoney_buy_trades_15m"],
        }
    return result


def apply_smartmoney_cluster(row: Dict[str, Any], cluster: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    out = dict(row)
    cluster = cluster or {}
    out["smartmoney_buy_wallets_15m"] = as_int(cluster.get("smartmoney_buy_wallets_15m"))
    out["smartmoney_buy_usd_15m"] = as_float(cluster.get("smartmoney_buy_usd_15m"))
    out["smartmoney_buy_trades_15m"] = as_int(cluster.get("smartmoney_buy_trades_15m"))
    return out

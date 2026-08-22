from typing import Any, Dict, List, Mapping

from .config import RadarConfig
from .features import as_float


def _yes(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "y"}


def _no(value: Any) -> bool:
    if isinstance(value, bool):
        return not value
    return str(value or "").strip().lower() in {"0", "false", "no", "n"}


def final_security_check(
    chain: str,
    security: Mapping[str, Any],
    cfg: RadarConfig,
) -> Dict[str, Any]:
    """Final low-frequency security veto before an A alert is emitted.

    Unknown fields are recorded but are not guessed into a rejection. The
    earlier trending gate already requires verified/not-honeypot on EVM and
    renounced/frozen on SOL; this second endpoint is a confirmation layer.
    """
    rejects: List[str] = []

    honeypot = security.get("is_honeypot")
    open_source = security.get("open_source")
    owner_renounced = security.get("owner_renounced")
    buy_tax = as_float(security.get("buy_tax"))
    sell_tax = as_float(security.get("sell_tax"))
    rug = as_float(security.get("rug_ratio"), default=-1.0)
    top10 = as_float(security.get("top_10_holder_rate"), default=-1.0)
    bundler = as_float(
        security.get("bundler_trader_amount_rate", security.get("top_bundler_trader_percentage")),
        default=-1.0,
    )
    insider = as_float(
        security.get("rat_trader_amount_rate", security.get("top_rat_trader_percentage")),
        default=-1.0,
    )

    if _yes(honeypot):
        rejects.append("security_honeypot")
    if str(open_source or "").strip().lower() == "no":
        rejects.append("security_not_open_source")
    if buy_tax > 0.10:
        rejects.append("security_buy_tax")
    if sell_tax > 0.10:
        rejects.append("security_sell_tax")
    if rug >= 0 and rug > cfg.max_rug_ratio:
        rejects.append("security_rug_ratio")
    if top10 >= 0 and top10 > cfg.max_top10_holder_rate:
        rejects.append("security_top10_concentration")
    if bundler >= 0 and bundler > cfg.max_bundler_rate:
        rejects.append("security_bundler_concentration")
    if insider >= 0 and insider > cfg.max_insider_rate:
        rejects.append("security_insider_concentration")

    if chain == "sol":
        mint = security.get("renounced_mint")
        freeze = security.get("renounced_freeze_account")
        # Explicit false is a veto; unknown / absent is left unknown rather
        # than fabricated. Trending's SOL filter should already have required
        # both, so disagreement is important enough to suppress an A alert.
        if mint is not None and _no(mint):
            rejects.append("security_mint_not_renounced")
        if freeze is not None and _no(freeze):
            rejects.append("security_freeze_not_renounced")

    return {
        "passed": not rejects,
        "reject_reasons": rejects,
        "observed": {
            "is_honeypot": honeypot,
            "open_source": open_source,
            "owner_renounced": owner_renounced,
            "buy_tax": buy_tax,
            "sell_tax": sell_tax,
            "rug_ratio": rug,
            "top_10_holder_rate": top10,
            "bundler_rate": bundler,
            "insider_rate": insider,
            "renounced_mint": security.get("renounced_mint"),
            "renounced_freeze_account": security.get("renounced_freeze_account"),
        },
    }

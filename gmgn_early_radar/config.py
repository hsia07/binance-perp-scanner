import os
from dataclasses import dataclass
from pathlib import Path
from typing import Tuple


def _csv(name: str, default: str) -> Tuple[str, ...]:
    value = os.getenv(name, default)
    return tuple(part.strip().lower() for part in value.split(",") if part.strip())


@dataclass(frozen=True)
class RadarConfig:
    """Runtime configuration for the read-only GMGN radar.

    Thresholds are intentionally explicit and environment-overridable so
    they can later be calibrated from recorded forward outcomes without
    silently changing the historical decision rule.
    """

    chains: Tuple[str, ...] = _csv("GMGN_RADAR_CHAINS", "base,sol")
    poll_seconds: int = int(os.getenv("GMGN_RADAR_POLL_SECONDS", "60"))
    trending_limit: int = int(os.getenv("GMGN_RADAR_TRENDING_LIMIT", "100"))
    max_enrichment_candidates: int = int(os.getenv("GMGN_RADAR_MAX_ENRICH", "15"))
    smartmoney_limit: int = int(os.getenv("GMGN_RADAR_SMARTMONEY_LIMIT", "200"))
    smartmoney_window_seconds: int = int(os.getenv("GMGN_RADAR_SMARTMONEY_WINDOW_SECONDS", "900"))
    state_retention_seconds: int = int(os.getenv("GMGN_RADAR_STATE_RETENTION_SECONDS", "7200"))
    cli_timeout_seconds: int = int(os.getenv("GMGN_RADAR_CLI_TIMEOUT_SECONDS", "30"))
    cli_command: str = os.getenv("GMGN_CLI_COMMAND", "gmgn-cli")

    # Universe / safety guardrails. These are discovery filters, not a claim
    # that a token passing them is safe to buy.
    min_market_cap: float = float(os.getenv("GMGN_RADAR_MIN_MARKET_CAP", "100000"))
    max_market_cap: float = float(os.getenv("GMGN_RADAR_MAX_MARKET_CAP", "50000000"))
    min_liquidity: float = float(os.getenv("GMGN_RADAR_MIN_LIQUIDITY", "25000"))
    max_rug_ratio: float = float(os.getenv("GMGN_RADAR_MAX_RUG_RATIO", "0.30"))
    max_top10_holder_rate: float = float(os.getenv("GMGN_RADAR_MAX_TOP10_HOLDER_RATE", "0.55"))
    max_bundler_rate: float = float(os.getenv("GMGN_RADAR_MAX_BUNDLER_RATE", "0.35"))
    max_insider_rate: float = float(os.getenv("GMGN_RADAR_MAX_INSIDER_RATE", "0.35"))
    max_price_change_5m_for_entry: float = float(os.getenv("GMGN_RADAR_MAX_PRICE_CHANGE_5M", "0.60"))

    # BASECAT-style acceleration criteria. `buys` is a buy-swap count from
    # GMGN trending, not guaranteed to equal GMGN app's proprietary unique
    # "active traders" notification count; we therefore keep the field name
    # precise and treat it as a proxy signal.
    min_buys_1m: int = int(os.getenv("GMGN_RADAR_MIN_BUYS_1M", "15"))
    min_buys_5m: int = int(os.getenv("GMGN_RADAR_MIN_BUYS_5M", "50"))
    min_buy_ratio: float = float(os.getenv("GMGN_RADAR_MIN_BUY_RATIO", "0.62"))
    min_volume_to_mcap_1m: float = float(os.getenv("GMGN_RADAR_MIN_VOL_MCAP_1M", "0.002"))
    min_volume_to_mcap_5m: float = float(os.getenv("GMGN_RADAR_MIN_VOL_MCAP_5M", "0.010"))
    min_buy_acceleration: float = float(os.getenv("GMGN_RADAR_MIN_BUY_ACCEL", "1.50"))
    min_volume_acceleration: float = float(os.getenv("GMGN_RADAR_MIN_VOLUME_ACCEL", "1.50"))

    # Alerting / dedupe.
    a_score: int = int(os.getenv("GMGN_RADAR_A_SCORE", "10"))
    b_score: int = int(os.getenv("GMGN_RADAR_B_SCORE", "7"))
    alert_cooldown_seconds: int = int(os.getenv("GMGN_RADAR_ALERT_COOLDOWN_SECONDS", "600"))
    min_score_improvement_during_cooldown: int = int(os.getenv("GMGN_RADAR_MIN_SCORE_IMPROVEMENT", "2"))

    data_dir: Path = Path(
        os.path.expanduser(
            os.getenv(
                "GMGN_RADAR_DATA_DIR",
                "~/persistent-artifacts/gmgn-early-radar",
            )
        )
    )

    @property
    def state_path(self) -> Path:
        return self.data_dir / "state.json"

    @property
    def events_path(self) -> Path:
        return self.data_dir / "candidate_events.jsonl"

    @property
    def alerts_path(self) -> Path:
        return self.data_dir / "alerts.jsonl"

    @property
    def lock_path(self) -> Path:
        return self.data_dir / "radar.lock"

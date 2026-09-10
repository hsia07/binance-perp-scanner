"""Validated point-in-time market inputs and explicit research assumptions."""
from dataclasses import asdict, dataclass
import hashlib
import json
import math


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


@dataclass(frozen=True)
class Config:
    initial_balance: float = 120.0
    risk_fraction: float = 0.005
    portfolio_risk_fraction: float = 0.02
    max_positions: int = 2
    leverage: float = 1.0
    max_margin_fraction: float = 0.4
    daily_loss_fraction: float = 0.03
    drawdown_fraction: float = 0.10
    fee_rate: float = 0.0005
    slippage_bps: float = 5.0
    max_spread_bps: float = 10.0
    max_quote_age_ms: int = 10_000
    max_gap_ms: int = 120_000
    order_ttl_ms: int = 900_000
    holding_limit_ms: int = 86_400_000
    lookback: int = 20
    atr_period: int = 14
    breakout_buffer_atr: float = 0.1
    retest_tolerance_atr: float = 0.25
    stop_buffer_atr: float = 0.5
    target_r: float = 2.0
    setup_ttl_bars: int = 4
    participation: float = 0.1
    mode: str = "paper"
    strategy_version: str = "breakout-retest-research-v1"

    def __post_init__(self):
        if self.mode != "paper":
            raise ValueError("LIVE_LOCKED: this runtime accepts paper mode only")
        for key, value in asdict(self).items():
            if isinstance(value, (float, int)) and (not math.isfinite(value) or value <= 0):
                raise ValueError("invalid configuration: " + key)
        for key in ("risk_fraction", "portfolio_risk_fraction", "max_margin_fraction",
                    "daily_loss_fraction", "drawdown_fraction", "participation"):
            if getattr(self, key) > 1:
                raise ValueError(key + " must be <= 1")
        if self.risk_fraction > self.portfolio_risk_fraction:
            raise ValueError("single risk exceeds portfolio budget")
        for key in ("lookback", "atr_period", "max_positions", "setup_ttl_bars", "max_quote_age_ms",
                    "max_gap_ms", "order_ttl_ms", "holding_limit_ms"):
            if type(getattr(self, key)) is not int:
                raise ValueError(key + " must be an integer")
        if self.leverage != 1:
            raise ValueError("paper v1 supports 1x only; liquidation accounting is not implemented")


@dataclass(frozen=True)
class Candle:
    open_ms: int
    close_ms: int
    open: float
    high: float
    low: float
    close: float


@dataclass(frozen=True)
class Market:
    symbol: str
    asof_ms: int
    quote_ms: int
    bid: float
    ask: float
    bid_qty: float
    ask_qty: float
    mark: float
    tick_size: float
    step_size: float
    min_qty: float
    min_notional: float
    candles: tuple
    interval_ms: int = 3_600_000

    @classmethod
    def from_dict(cls, data):
        data = dict(data)
        data["candles"] = tuple(Candle(**c) for c in data.get("candles", []))
        obj = cls(**data)
        obj.validate()
        return obj

    def validate(self):
        if not self.symbol or not self.symbol.isalnum():
            raise ValueError("invalid symbol")
        if any(type(getattr(self, key)) is not int for key in ("asof_ms", "quote_ms", "interval_ms")):
            raise ValueError("timestamps and interval must be integer milliseconds")
        for key in ("bid", "ask", "mark", "tick_size", "step_size", "min_qty", "min_notional"):
            val = getattr(self, key)
            if not math.isfinite(val) or val <= 0:
                raise ValueError("invalid " + key)
        for key in ("bid_qty", "ask_qty"):
            if not math.isfinite(getattr(self, key)) or getattr(self, key) < 0:
                raise ValueError("invalid depth")
        if self.bid > self.ask or not 0 < self.quote_ms <= self.asof_ms or self.interval_ms <= 0:
            raise ValueError("invalid quote/time ordering")
        previous = None
        for c in self.candles:
            if type(c.open_ms) is not int or type(c.close_ms) is not int:
                raise ValueError("candle timestamps must be integer milliseconds")
            if any(not math.isfinite(v) or v <= 0 for v in (c.open, c.high, c.low, c.close)):
                raise ValueError("invalid OHLC")
            if not c.low <= min(c.open, c.close) <= max(c.open, c.close) <= c.high:
                raise ValueError("inconsistent OHLC")
            if c.close_ms - c.open_ms + 1 != self.interval_ms:
                raise ValueError("invalid candle interval")
            if previous is not None and c.open_ms != previous + 1:
                raise ValueError("missing or unordered candles")
            previous = c.close_ms

    def closed(self):
        return [c for c in self.candles if c.close_ms < self.asof_ms]

    def to_dict(self):
        return asdict(self)

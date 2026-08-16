import math
from typing import List, Optional

class TechnicalIndicators:
    """Calculate technical indicators"""

    @staticmethod
    def ema(values: List[float], period: int) -> Optional[float]:
        """Calculate Exponential Moving Average"""
        if not values or len(values) < period:
            return None

        multiplier = 2 / (period + 1)
        ema = sum(values[:period]) / period

        for i in range(period, len(values)):
            ema = values[i] * multiplier + ema * (1 - multiplier)

        return round(ema, 8)

    @staticmethod
    def sma(values: List[float], period: int) -> Optional[float]:
        """Calculate Simple Moving Average"""
        if not values or len(values) < period:
            return None
        return round(sum(values[-period:]) / period, 8)

    @staticmethod
    def rsi(values: List[float], period: int = 14) -> Optional[float]:
        """Calculate Relative Strength Index"""
        if not values or len(values) < period + 1:
            return None

        deltas = [values[i] - values[i-1] for i in range(1, len(values))]
        gains = [d if d > 0 else 0 for d in deltas]
        losses = [-d if d < 0 else 0 for d in deltas]

        avg_gain = sum(gains[:period]) / period
        avg_loss = sum(losses[:period]) / period

        for i in range(period, len(deltas)):
            avg_gain = (avg_gain * (period - 1) + gains[i]) / period
            avg_loss = (avg_loss * (period - 1) + losses[i]) / period

        if avg_loss == 0:
            return 100 if avg_gain > 0 else 50

        rs = avg_gain / avg_loss
        rsi = 100 - (100 / (1 + rs))
        return round(rsi, 2)

    @staticmethod
    def atr(highs: List[float], lows: List[float], closes: List[float], period: int = 14) -> Optional[float]:
        """Calculate Average True Range"""
        if not (highs and lows and closes) or len(highs) < period:
            return None

        trs = []
        for i in range(len(highs)):
            if i == 0:
                tr = highs[i] - lows[i]
            else:
                tr = max(
                    highs[i] - lows[i],
                    abs(highs[i] - closes[i-1]),
                    abs(lows[i] - closes[i-1])
                )
            trs.append(tr)

        atr = sum(trs[:period]) / period

        for i in range(period, len(trs)):
            atr = (atr * (period - 1) + trs[i]) / period

        return round(atr, 8)

    @staticmethod
    def rvol(volumes: List[float], period: int = 20) -> Optional[float]:
        """Calculate Relative Volume"""
        if not volumes or len(volumes) < period:
            return None

        current_volume = volumes[-1]
        avg_volume = sum(volumes[-period:]) / period

        if avg_volume == 0:
            return 0

        rvol = current_volume / avg_volume
        return round(rvol, 2)

    @staticmethod
    def bbands(values: List[float], period: int = 20, num_std: float = 2.0) -> Optional[dict]:
        """Calculate Bollinger Bands"""
        if not values or len(values) < period:
            return None

        sma = sum(values[-period:]) / period
        variance = sum((x - sma) ** 2 for x in values[-period:]) / period
        std_dev = math.sqrt(variance)

        upper = sma + (num_std * std_dev)
        lower = sma - (num_std * std_dev)

        return {
            "upper": round(upper, 8),
            "middle": round(sma, 8),
            "lower": round(lower, 8),
        }

    @staticmethod
    def macd(values: List[float]) -> Optional[dict]:
        """Calculate MACD"""
        if not values or len(values) < 26:
            return None

        ema12 = TechnicalIndicators.ema(values, 12)
        ema26 = TechnicalIndicators.ema(values, 26)

        if not (ema12 and ema26):
            return None

        macd_line = ema12 - ema26

        # Signal line (9-period EMA of MACD)
        # Simplified: use last 9 values if available
        macd_values = []
        for i in range(len(values) - 20, len(values)):
            if i >= 0:
                e12 = TechnicalIndicators.ema(values[:i+1], 12)
                e26 = TechnicalIndicators.ema(values[:i+1], 26)
                if e12 and e26:
                    macd_values.append(e12 - e26)

        signal = sum(macd_values[-9:]) / min(9, len(macd_values)) if macd_values else macd_line

        return {
            "macd": round(macd_line, 8),
            "signal": round(signal, 8),
            "histogram": round(macd_line - signal, 8),
        }

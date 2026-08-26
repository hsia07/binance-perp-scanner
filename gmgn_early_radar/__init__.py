"""GMGN early-momentum radar.

This package is deliberately isolated from the production Binance scanner.
It discovers and records early on-chain momentum candidates only; it never
places orders and never changes the production scanner's decisions.
"""

from .config import RadarConfig
from .radar import EarlyRadar

__all__ = ["RadarConfig", "EarlyRadar"]

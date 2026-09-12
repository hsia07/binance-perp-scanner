#!/usr/bin/env python3
"""Balanced-pressure ecology v7 wrapper around the v6 scarce-resource engine."""
from pathlib import Path
import strategy_evolution_ecology_v6 as engine

engine.SPEC = Path("research_specs/evolution_ecology_v7.json")
engine.OUT = Path("backtest_results/strategy_evolution_ecology_v7")

if __name__ == "__main__":
    engine.main()

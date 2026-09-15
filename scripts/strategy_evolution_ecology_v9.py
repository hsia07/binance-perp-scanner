#!/usr/bin/env python3
"""Reproduction-enabled ecology v9 wrapper around the v6 engine."""
from pathlib import Path
import strategy_evolution_ecology_v6 as engine

engine.SPEC = Path("research_specs/evolution_ecology_v9.json")
engine.OUT = Path("backtest_results/strategy_evolution_ecology_v9")

if __name__ == "__main__":
    engine.main()

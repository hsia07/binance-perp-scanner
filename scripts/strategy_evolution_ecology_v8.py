#!/usr/bin/env python3
"""Viable scarce-resource ecology v8 wrapper around the v6 engine."""
from pathlib import Path
import strategy_evolution_ecology_v6 as engine

engine.SPEC = Path("research_specs/evolution_ecology_v8.json")
engine.OUT = Path("backtest_results/strategy_evolution_ecology_v8")

if __name__ == "__main__":
    engine.main()

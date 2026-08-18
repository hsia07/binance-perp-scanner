"""
Stage1 Directional Candidate V2 (SHADOW MODE ONLY).

Runs alongside production scanner.stage1.Stage1Scanner every hourly scan.
Never imports scanner.stage1 / scanner.decision_gate / scanner.deep_scan,
never influences what production Deep Scan sees, and its output feeds
nothing except its own shadow/comparison artifacts.

This package answers "does a directional-candidate-selection layer with
cross-sectional features, execution/alpha separation, and symmetric
LONG/SHORT scoring work correctly and observably?" - it does NOT claim V2
has positive expected value. That requires historical + forward shadow
validation this milestone explicitly does not attempt (see schema.py).
"""

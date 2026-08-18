"""
FrozenDecisionSnapshotV1 pipeline (M1A).

Consumes the scanner's binance_usdm_snapshot.json artifact (the frozen
upstream producer) and turns eligible LONG/SHORT candidates into immutable,
content-hashed FrozenDecisionSnapshotV1 records for downstream AI consumers.

This package never calls Binance or any LLM API. It only reads an
already-produced artifact from disk.
"""

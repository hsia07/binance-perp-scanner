import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple

from .config import RadarConfig


def empty_state() -> Dict[str, Any]:
    return {"version": 1, "tokens": {}, "alerts": {}}


def load_state(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return empty_state()
    try:
        with path.open("r", encoding="utf-8") as f:
            value = json.load(f)
    except (OSError, json.JSONDecodeError):
        # Fail closed for alerting state: a damaged state file must not crash
        # the radar forever. The original file is left untouched for forensic
        # inspection; the next successful atomic save replaces it.
        return empty_state()
    if not isinstance(value, dict):
        return empty_state()
    value.setdefault("version", 1)
    value.setdefault("tokens", {})
    value.setdefault("alerts", {})
    if not isinstance(value["tokens"], dict):
        value["tokens"] = {}
    if not isinstance(value["alerts"], dict):
        value["alerts"] = {}
    return value


def save_state_atomic(path: Path, state: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass


def append_jsonl(path: Path, row: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(dict(row), ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())


def token_key(chain: str, address: str) -> str:
    return f"{chain.lower()}:{address.lower()}"


def should_emit_alert(
    key: str,
    verdict: Mapping[str, Any],
    alerts_state: Mapping[str, Any],
    now_ts: int,
    cfg: RadarConfig,
) -> Tuple[bool, str]:
    """A-grade alert dedupe with an escalation exception.

    A repeat inside the cooldown is suppressed unless its deterministic score
    improves by at least `min_score_improvement_during_cooldown`. This catches
    a genuinely accelerating second leg without spamming identical alerts.
    """
    if verdict.get("grade") != "A":
        return False, "not_a_grade"

    previous = alerts_state.get(key)
    if not isinstance(previous, dict):
        return True, "first_a_alert"

    previous_ts = int(previous.get("timestamp", 0) or 0)
    previous_score = int(previous.get("score", 0) or 0)
    score = int(verdict.get("score", 0) or 0)
    age = now_ts - previous_ts

    if age >= cfg.alert_cooldown_seconds:
        return True, "cooldown_elapsed"
    if score >= previous_score + cfg.min_score_improvement_during_cooldown:
        return True, "score_escalated"
    return False, "cooldown"


def prune_state(state: Dict[str, Any], now_ts: int, retention_seconds: int) -> None:
    cutoff = now_ts - retention_seconds
    tokens = state.setdefault("tokens", {})
    for key in list(tokens):
        row = tokens.get(key)
        observed_at = int(row.get("observed_at", 0) or 0) if isinstance(row, dict) else 0
        if observed_at < cutoff:
            tokens.pop(key, None)

    # Alert dedupe entries do not need to outlive the observation retention by
    # more than the cooldown; pruning keeps the state file bounded forever.
    alert_cutoff = now_ts - max(retention_seconds, 2 * 3600)
    alerts = state.setdefault("alerts", {})
    for key in list(alerts):
        row = alerts.get(key)
        ts = int(row.get("timestamp", 0) or 0) if isinstance(row, dict) else 0
        if ts < alert_cutoff:
            alerts.pop(key, None)

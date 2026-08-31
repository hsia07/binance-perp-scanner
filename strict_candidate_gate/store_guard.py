"""PRODUCTION_EVENT_STORE_ISOLATION_M1: deterministic guard on writes to
the canonical production gate-evaluation store.

This is enforced at the point of the actual file write (dedupe_store.
record_gated), not by caller convention - a caller cannot bypass it by
passing the production path (accidentally or otherwise) unless it also
identifies itself with an explicitly-authorized source_component. The
comparison is done on os.path.realpath() of both the target and the
canonical path, so a relative path, a differently-cased path (on
case-insensitive filesystems), or a symlink pointing at the same file
all still resolve to the same check - none of them bypass the guard.

Deliberately narrow: this repo runs a single self-hosted production
runner, not a multi-tenant service, so a hardcoded allow-list of
source_component strings (rather than a cryptographic/OS-level ACL) is
the appropriately-scoped mechanism per this milestone's own instruction
not to over-architect the event-store design.
"""

import os

from scanner import config as scanner_config

# Computed once, at import time, directly from scanner_config.ARTIFACTS_DIR
# - deliberately NOT read from strict_candidate_gate.config.DUPLICATE_LOG_PATH
# at guard-check time. Tests intentionally monkeypatch DUPLICATE_LOG_PATH
# (and sometimes ARTIFACTS_DIR itself, though that has no effect on an
# already-computed module-level constant) to redirect production code at
# an isolated tmp path; if this guard read that same live, patchable
# attribute as its own "what counts as production" reference, a test's
# redirect would make its own isolated path equal to what the guard
# considers canonical, defeating the guard rather than being caught by
# it. Freezing this constant independently, at import time (before any
# test's monkeypatch has run), keeps it anchored to the real path in
# every process - test or production - regardless of what any later
# monkeypatch does to DUPLICATE_LOG_PATH.
CANONICAL_PRODUCTION_GATE_STORE_PATH = os.path.join(
    scanner_config.ARTIFACTS_DIR, "strict_candidate_gate_seen_ids.jsonl"
)

# The only component authorized to write the real, canonical production
# gate-evaluation store today. real_proposer_shadow/pipeline.py::
# run_shadow_step is the sole scheduled-workflow caller of
# gate_context_binding.evaluate_candidate_with_shared_context; it is the
# only thing that passes this value in. strict_candidate_gate.gate.
# evaluate_candidate (the V1-capable gate) has no automatic production
# caller today (V1 decision_snapshot generation is manual-script-only per
# LINUX_CLOUD_RUNNER_CUTOVER_M1-era investigation) - so it is deliberately
# NOT in this set. If a real automatic V1 production caller is added in
# the future, its own distinct source_component string should be added
# here explicitly, not silently reused.
AUTHORIZED_PRODUCTION_WRITERS = frozenset({
    "scanner_v2_shadow_step8b",
})


class ProductionStoreWriteDenied(Exception):
    """Raised when a write targets the canonical production store from a
    source_component that is not on AUTHORIZED_PRODUCTION_WRITERS (or
    omitted entirely)."""


def guard_write(target_path: str, source_component) -> None:
    """No-op unless target_path resolves to the same file as the frozen
    CANONICAL_PRODUCTION_GATE_STORE_PATH - diagnostic/test writes to their
    own isolated paths are never affected by this check at all. Only once
    a write's destination IS the real production store does
    source_component get checked."""
    if os.path.realpath(target_path) != os.path.realpath(CANONICAL_PRODUCTION_GATE_STORE_PATH):
        return
    if source_component not in AUTHORIZED_PRODUCTION_WRITERS:
        raise ProductionStoreWriteDenied(
            f"write to production store {CANONICAL_PRODUCTION_GATE_STORE_PATH!r} denied: "
            f"source_component={source_component!r} is not in AUTHORIZED_PRODUCTION_WRITERS"
        )

"""Readiness audit, not a certificate. Never reads market data or runs search."""
import json
import sys
import hashlib
from pathlib import Path


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def audit(spec, repo_root=None, allow_diagnostic=False):
    repo_root = Path(repo_root or Path(__file__).resolve().parents[1])
    required = {
        'engine_lock': 'Executable engine, input hashes and regression tests not locked',
        'partition_lock': 'Exact train/selection/validation boundaries not locked',
        'selection_statistic_lock': 'Real winner selection and null multiplicity correction not locked',
        'null_transform_lock': 'Joint outcome/duration/funding mapping and dependence assumptions not locked',
        'fake_experiment_lock': 'Candidate gate rate is not full-pipeline false certification rate',
        'governance_lock': 'Runtime terminal-state enforcement and review provenance not implemented',
        'telemetry_lock': 'Blind publication policy and RNG-equivalence tests not implemented',
    }
    blockers = []
    status = spec.get('status')
    if allow_diagnostic:
        if status != 'NON_CERTIFYING_ENGINEERING_DIAGNOSTIC':
            blockers.append('Engineering diagnostic requires an explicitly non-certifying specification')
    elif status != 'PREREGISTERED_SUCCESSOR_HUMAN_REVIEWED':
        blockers.append('Formal search requires a preregistered, human-reviewed successor specification')
    for key, message in required.items():
        lock = spec.get(key)
        artifacts = lock.get('artifacts') if isinstance(lock, dict) else None
        valid = isinstance(artifacts, list) and bool(artifacts)
        if valid:
            for artifact in artifacts:
                valid = (isinstance(artifact, dict) and set(artifact) == {'path', 'sha256'}
                         and isinstance(artifact['sha256'], str) and len(artifact['sha256']) == 64)
                if not valid:
                    break
                path = repo_root / artifact['path']
                valid = path.is_file() and _sha(path) == artifact['sha256']
                if not valid:
                    break
        if not valid:
            blockers.append(message)
    ready_status = ('READY_FOR_ENGINEERING_DIAGNOSTIC' if allow_diagnostic
                    else 'READY_FOR_DEVELOPMENT_SEARCH')
    return {'status': 'BLOCKED' if blockers else ready_status,
            'search_authorized': not blockers, 'certification_executed': False,
            'final_read_authorized': False, 'blockers': blockers}


if __name__ == '__main__':
    spec = json.loads(Path(sys.argv[1]).read_text())
    result = audit(spec)
    print(json.dumps(result, indent=2))
    sys.exit(2 if result['blockers'] else 0)

"""Readiness audit, not a certificate. Never reads market data or runs search."""
import json
import sys
from pathlib import Path


def audit(spec):
    required = {
        'engine_lock': 'Executable engine, input hashes and regression tests not locked',
        'partition_lock': 'Exact train/selection/validation boundaries not locked',
        'selection_statistic_lock': 'Real winner selection and null multiplicity correction not locked',
        'null_transform_lock': 'Joint outcome/duration/funding mapping and dependence assumptions not locked',
        'fake_experiment_lock': 'Candidate gate rate is not full-pipeline false certification rate',
        'governance_lock': 'Runtime terminal-state enforcement and review provenance not implemented',
        'telemetry_lock': 'Blind publication policy and RNG-equivalence tests not implemented',
    }
    blockers = [message for key, message in required.items()
                if not isinstance(spec.get(key), dict) or not spec[key].get('sha256')]
    return {'status': 'BLOCKED' if blockers else 'REQUIRES_ARTIFACT_VERIFICATION',
            'search_authorized': False, 'certification_executed': False,
            'final_read_authorized': False, 'blockers': blockers}


if __name__ == '__main__':
    spec = json.loads(Path(sys.argv[1]).read_text())
    result = audit(spec)
    print(json.dumps(result, indent=2))
    sys.exit(2 if result['blockers'] else 0)

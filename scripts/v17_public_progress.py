"""Strict public progress projection. Performance events remain private.

No RNG, clock, network or filesystem calls. The caller supplies infrastructure
IDs, never genome-derived IDs. This module does not authorize unsealing results.
"""
import re

STATES = frozenset({'QUEUED', 'RUNNING', 'COMPLETED', 'FAILED'})
FIELDS = frozenset({'worker', 'world', 'island', 'generation', 'evaluations',
                    'budget', 'state', 'run_id', 'commit', 'sequence'})


def public_progress(event):
    if not isinstance(event, dict) or set(event) != FIELDS:
        raise ValueError('Only the exact public progress schema is accepted')
    for key in FIELDS - {'state', 'commit'}:
        if type(event[key]) is not int or event[key] < 0:
            raise ValueError('Nonnegative integer required: ' + key)
    if event['budget'] == 0 or event['evaluations'] > event['budget']:
        raise ValueError('Invalid evaluation budget')
    if not isinstance(event['state'], str) or event['state'] not in STATES:
        raise ValueError('Invalid infrastructure state')
    if not isinstance(event['commit'], str) or not re.fullmatch('[0-9a-f]{40}', event['commit']):
        raise ValueError('Invalid commit')
    if event['state'] == 'COMPLETED' and event['evaluations'] != event['budget']:
        raise ValueError('Incomplete budget cannot be COMPLETED')
    return {key: event[key] for key in sorted(FIELDS)}


def reduce_progress(previous, event):
    current = public_progress(event)
    if previous is not None:
        previous = public_progress(previous)
        for key in ('run_id', 'commit', 'world', 'budget'):
            if previous[key] != current[key]:
                raise ValueError('Mixed run/world identities')
        if current['sequence'] <= previous['sequence']:
            raise ValueError('Duplicate or out-of-order event')
        if current['evaluations'] < previous['evaluations']:
            raise ValueError('Evaluation counter regressed')
        if previous['state'] in {'COMPLETED', 'FAILED'}:
            raise ValueError('Terminal world cannot restart')
        if previous['state'] == 'RUNNING' and current['state'] == 'QUEUED':
            raise ValueError('State regressed')
    return current

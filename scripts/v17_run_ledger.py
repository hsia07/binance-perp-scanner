"""Transactional run ledger primitive. Not a substitute for a shared protected store.

A stopped generation cannot resume through this API. Infrastructure retries must
use a future separately reviewed protocol; missing stores fail closed on claim.
"""
import sqlite3
import hashlib
import json
from pathlib import Path


class Ledger:
    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level=None, timeout=10)
        self.db.execute('CREATE TABLE IF NOT EXISTS generations '
                        '(id TEXT PRIMARY KEY, spec_hash TEXT NOT NULL, state TEXT NOT NULL, '
                        'predecessor TEXT, review_hash TEXT)')
        self.db.execute('CREATE TABLE IF NOT EXISTS events '
                        '(sequence INTEGER PRIMARY KEY, generation TEXT, event TEXT)')

    def register(self, generation, spec_hash):
        if len(spec_hash) != 64 or any(c not in '0123456789abcdef' for c in spec_hash):
            raise ValueError('Invalid spec hash')
        stopped = self.db.execute("SELECT id FROM generations WHERE state='STOPPED' LIMIT 1").fetchone()
        if stopped:
            raise ValueError('A stopped generation exists; reviewed successor registration required')
        self.db.execute('INSERT INTO generations VALUES (?, ?, ?, NULL, NULL)',
                        (generation, spec_hash, 'REGISTERED'))

    def register_successor(self, generation, spec_hash, predecessor, review_path):
        if len(spec_hash) != 64 or any(c not in '0123456789abcdef' for c in spec_hash):
            raise ValueError('Invalid spec hash')
        path = Path(review_path); raw = path.read_bytes(); review = json.loads(raw)
        required = {'predecessor', 'successor', 'reason', 'changed_code',
                    'new_evidence_boundary', 'reviewer', 'reviewed_at_utc', 'successor_spec_sha256'}
        if set(review) != required or review['predecessor'] != predecessor or review['successor'] != generation:
            raise ValueError('Invalid human-review artifact identity')
        if review['successor_spec_sha256'] != spec_hash or not review['reason'].strip() or not review['reviewer'].strip():
            raise ValueError('Invalid human-review artifact content')
        if not isinstance(review['changed_code'], list) or not review['changed_code'] or not review['new_evidence_boundary'].strip():
            raise ValueError('Review must name changed code and the new evidence boundary')
        review_hash = hashlib.sha256(raw).hexdigest()
        self.db.execute('BEGIN IMMEDIATE')
        try:
            row = self.db.execute('SELECT state FROM generations WHERE id=?', (predecessor,)).fetchone()
            if row != ('STOPPED',):
                raise ValueError('Predecessor is not terminal STOPPED')
            self.db.execute('INSERT INTO generations VALUES (?, ?, ?, ?, ?)',
                            (generation, spec_hash, 'REGISTERED', predecessor, review_hash))
            self.db.execute('INSERT INTO events(generation,event) VALUES (?,?)',
                            (generation, 'REVIEWED_SUCCESSOR_REGISTERED'))
            self.db.execute('COMMIT')
        except Exception:
            self.db.execute('ROLLBACK'); raise

    def transition(self, generation, spec_hash, expected, target):
        allowed = {('REGISTERED', 'RUNNING'), ('RUNNING', 'COMPLETED'),
                   ('REGISTERED', 'STOPPED'), ('RUNNING', 'STOPPED')}
        if (expected, target) not in allowed:
            raise ValueError('Forbidden transition; STOPPED is terminal')
        self.db.execute('BEGIN IMMEDIATE')
        try:
            row = self.db.execute('SELECT spec_hash, state FROM generations WHERE id=?',
                                  (generation,)).fetchone()
            if row != (spec_hash, expected):
                raise ValueError('Unknown generation, spec mismatch, or already claimed/stopped')
            self.db.execute('UPDATE generations SET state=? WHERE id=?', (target, generation))
            self.db.execute('INSERT INTO events(generation,event) VALUES (?,?)',
                            (generation, target))
            self.db.execute('COMMIT')
        except Exception:
            self.db.execute('ROLLBACK')
            raise

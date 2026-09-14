"""Transactional local run ledger. Not a substitute for a shared protected store.

A stopped generation cannot resume through this API. Infrastructure retries must
use a future separately reviewed protocol; missing stores fail closed on claim.
"""
import sqlite3


class Ledger:
    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level=None, timeout=10)
        self.db.execute('CREATE TABLE IF NOT EXISTS generations '
                        '(id TEXT PRIMARY KEY, spec_hash TEXT NOT NULL, state TEXT NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS events '
                        '(sequence INTEGER PRIMARY KEY, generation TEXT, event TEXT)')

    def register(self, generation, spec_hash):
        if len(spec_hash) != 64 or any(c not in '0123456789abcdef' for c in spec_hash):
            raise ValueError('Invalid spec hash')
        self.db.execute('INSERT INTO generations VALUES (?, ?, ?)',
                        (generation, spec_hash, 'REGISTERED'))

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

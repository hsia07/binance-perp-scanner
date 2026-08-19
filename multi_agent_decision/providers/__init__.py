"""Provider-agnostic Proposer/Critic implementations. Adding a new
provider means adding one file here that satisfies base.ProposerProvider
or base.CriticProvider - never touching orchestrator.py, reconciliation.py,
audit.py, hashing.py, or contracts.py.
"""

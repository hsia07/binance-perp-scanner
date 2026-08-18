"""
AI Market Context Contract (ai_market_context_v1).

Builds a deterministic, versioned, immutable, hash-verifiable FACT PACKAGE
for one candidate at one point in time, so a future Claude Proposer and GPT
Critic can be guaranteed to reason about byte-identical market facts. This
package never produces a trading conclusion (no BUY/SELL, no confidence, no
stop, no size), never calls an LLM, never calls BingX, and never places any
order.

Fully independent from decision_snapshot/ (M1A, frozen upstream contract -
never imported or modified here) and scanner_v2/calibration/ (the frozen
outcome-measurement experiment - never imported or modified here either).
Reuses only scanner.binance_client.BinanceClient (HTTP) and
scanner.indicators.TechnicalIndicators (pure math), the same reuse
precedent already established by scanner_v2.
"""

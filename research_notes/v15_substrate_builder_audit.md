# v15 Substrate Builder Audit

Status: BLOCKED_BEFORE_BUILD

The scratch v16 substrate package cannot be copied into v15 unchanged.

Findings:

1. The schema validator expects an `anchor_window` object from the v16 overlay spec. The v15 umbrella prereg uses separate development/final windows, so the validator must be bound to the v15 substrate contract explicitly.
2. The unified builder's forbidden-column regex contains a broad `ret` token. That would reject legitimate causal features such as `ret_1h`, `ret_6h`, and `ret_24h`. The rule must distinguish causal feature columns from future-return/outcome columns.
3. Historical orderbook/depth remains unavailable as a point-in-time source; those fields must stay UNKNOWN and must never be backfilled from current snapshots.
4. No real v15 substrate artifact has been produced under this branch.

Required before build authorization:

- Create a v15 substrate-specific prereg contract with explicit development window and required columns.
- Replace broad forbidden-token matching with an explicit outcome/future column allow/deny taxonomy.
- Add synthetic tests for causal `ret_*` acceptance and future/outcome rejection.
- Build the real causal substrate and run environment audit.

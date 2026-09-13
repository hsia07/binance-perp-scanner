#!/usr/bin/env python3
from __future__ import annotations

import csv, json
from collections import Counter, defaultdict
from pathlib import Path

SPEC = Path('research_specs/universal_factor_zoo_v14_prereg.json')
INPUT = Path('backtest_results/structure_v3_7/candidate_trades_v37.csv')
OUT = Path('backtest_results/universal_factor_zoo_v14_readiness')
BLOCK_MS = 6 * 3600 * 1000


def i(x):
    try: return int(float(x))
    except Exception: return 0


def main():
    spec = json.loads(SPEC.read_text())
    with INPUT.open(newline='', encoding='utf-8') as fh:
        rows = list(csv.DictReader(fh))
    rows = [r for r in rows if i(r.get('entry_t')) > 0]
    rows.sort(key=lambda r: i(r.get('entry_t')))

    blocks = defaultdict(list)
    months = set()
    symbols = Counter()
    regime_blocks = defaultdict(set)
    for r in rows:
        t = i(r.get('entry_t'))
        block = t // BLOCK_MS
        blocks[block].append(r)
        months.add((t // 1000) // (86400 * 28))  # conservative month-count proxy only for readiness screening
        sym = r.get('symbol') or 'UNKNOWN'
        symbols[sym] += 1
        regime = (r.get('behavior_regime') or r.get('btc_trend') or 'UNKNOWN').strip()
        regime_blocks[regime].add(block)

    total_blocks = len(blocks)
    top_symbol, top_symbol_n = symbols.most_common(1)[0] if symbols else ('', 0)
    largest_block = max((len(v) for v in blocks.values()), default=0)
    d = spec['data_readiness']
    checks = {
        'minimum_total_effective_market_event_blocks': total_blocks >= int(d['minimum_total_effective_market_event_blocks']),
        'minimum_effective_blocks_per_major_regime': all(len(v) >= int(d['minimum_effective_blocks_per_major_regime']) for v in regime_blocks.values()) if regime_blocks else False,
        'minimum_distinct_calendar_months': len(months) >= int(d['minimum_distinct_calendar_months']),
        'maximum_single_symbol_share': (top_symbol_n / len(rows) if rows else 1.0) <= float(d['maximum_single_symbol_share']),
        'maximum_single_event_block_share': (largest_block / len(rows) if rows else 1.0) <= float(d['maximum_single_event_block_share']),
    }
    summary = {
        'status': 'PASS' if all(checks.values()) else 'FAIL',
        'note': '6h blocks and month proxy are only a provisional screening audit, not final v14 effective-N methodology.',
        'raw_rows': len(rows),
        'provisional_6h_event_blocks': total_blocks,
        'distinct_month_proxy_bins': len(months),
        'top_symbol': top_symbol,
        'top_symbol_share': top_symbol_n / len(rows) if rows else None,
        'largest_event_block_share': largest_block / len(rows) if rows else None,
        'regime_block_counts': {k: len(v) for k, v in sorted(regime_blocks.items())},
        'checks': checks,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / 'summary.json').write_text(json.dumps(summary, indent=2, sort_keys=True), encoding='utf-8')
    (OUT / 'REPORT.md').write_text('# Universal Factor Zoo v14 Readiness Audit\n\n```json\n' + json.dumps(summary, indent=2, sort_keys=True) + '\n```\n', encoding='utf-8')
    print(json.dumps(summary, indent=2, sort_keys=True), flush=True)


if __name__ == '__main__':
    main()

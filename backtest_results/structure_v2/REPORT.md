# Structure Confluence Long/Short Backtest v2

Mechanically generated; no trades hand-picked.

## Frozen v2 changes

- Mandatory completed 1h structure confirmation before entry.
- 4h background veto: reject strongly opposing 4h trend.
- Symmetric SHORT after >=15% pump and LONG after >=15% dump.
- 15m BOS + retest + rejection; >=2 confluences among Fib 50-78.6%, neckline retest, FVG, double-top/bottom.
- Structural target must offer >=1.5R.
- Three management policies use identical entries. PARTIAL_TRAIL takes 40% at +1.5R, moves stop to BE, then trails the remainder behind confirmed 15m swing structure.
- Same-bar ambiguity is adverse-first. Trading friction included.

## Management comparison

| Policy | Slice | Trades | Win rate | Avg R | Avg win | Avg loss | PF | Max DD R | Max loss streak | TP1 hit |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| STATIC | Full | 842 | 35.99% | 0.100 | 2.189 | -1.074 | 1.146 | 19.283 | 12 | 0.00% |
| STATIC | Dev 2/3 | 539 | 36.18% | 0.079 | 2.115 | -1.076 | 1.115 | 19.019 | 12 | 0.00% |
| STATIC | OOS 1/3 | 303 | 35.64% | 0.139 | 2.322 | -1.070 | 1.202 | 19.283 | 11 | 0.00% |
| BE_AFTER_TP1 | Full | 842 | 32.07% | 0.079 | 2.133 | -0.891 | 1.131 | 22.907 | 12 | 44.54% |
| BE_AFTER_TP1 | Dev 2/3 | 539 | 32.84% | 0.076 | 2.060 | -0.895 | 1.126 | 21.928 | 12 | 45.08% |
| BE_AFTER_TP1 | OOS 1/3 | 303 | 30.69% | 0.085 | 2.272 | -0.884 | 1.139 | 17.431 | 11 | 43.56% |
| PARTIAL_TRAIL | Full | 842 | 44.54% | 0.067 | 1.486 | -1.073 | 1.112 | 21.310 | 12 | 44.54% |
| PARTIAL_TRAIL | Dev 2/3 | 539 | 45.08% | 0.072 | 1.470 | -1.076 | 1.122 | 20.013 | 12 | 45.08% |
| PARTIAL_TRAIL | OOS 1/3 | 303 | 43.56% | 0.057 | 1.517 | -1.070 | 1.094 | 19.423 | 11 | 43.56% |

## Side comparison (full sample)

| Policy | Side | Trades | Win rate | Avg R | PF | Max DD R |
|---|---|---:|---:|---:|---:|---:|
| STATIC | SHORT | 481 | 39.29% | 0.174 | 1.266 | 16.613 |
| STATIC | LONG | 361 | 31.58% | 0.003 | 1.004 | 27.269 |
| BE_AFTER_TP1 | SHORT | 481 | 35.97% | 0.171 | 1.301 | 14.773 |
| BE_AFTER_TP1 | LONG | 361 | 26.87% | -0.044 | 0.932 | 29.472 |
| PARTIAL_TRAIL | SHORT | 481 | 48.02% | 0.152 | 1.272 | 14.173 |
| PARTIAL_TRAIL | LONG | 361 | 39.89% | -0.047 | 0.926 | 25.614 |

## Caveats

1. Still uses today's liquid/currently-listed universe: survivorship bias remains.
2. 4h/1h are derived from completed 15m bars; no future bars are used for confirmation.
3. FVG/double-pattern/neckline rules are explicit mechanical approximations of discretionary chart reading.
4. 15m intrabar path is unknowable; adverse-first scoring is intentionally conservative.
5. This is research evidence, not a guarantee of live fills or future performance.

```json
{
  "bars_seen": 2580343,
  "cost_rate": 0.001,
  "data_source": "Binance USD-M 15m klines",
  "days": 365,
  "dump_threshold": 0.15,
  "end_utc": "2026-09-11T21:24:25.907000+00:00",
  "failures": {},
  "generated_at_utc": "2026-09-11T21:47:58.900984+00:00",
  "min_event_quote_volume": 5000000.0,
  "pump_threshold": 0.15,
  "start_utc": "2025-09-11T21:24:25.907000+00:00",
  "strategy_version": "structure_confluence_long_short_v2",
  "symbols": [
    "BTCUSDT",
    "ETHUSDT",
    "ZECUSDT",
    "SOLUSDT",
    "XRPUSDT",
    "HYPEUSDT",
    "\u725b\u6765USDT",
    "DOGEUSDT",
    "RAYSOLUSDT",
    "BNBUSDT",
    "NEARUSDT",
    "SUIUSDT",
    "1000PEPEUSDT",
    "ENAUSDT",
    "VTHOUSDT",
    "UNIUSDT",
    "PUMPUSDT",
    "ADAUSDT",
    "LABUSDT",
    "LINKUSDT",
    "PONSUSDT",
    "MARSCOINUSDT",
    "USELESSUSDT",
    "TAOUSDT",
    "IOSTUSDT",
    "WLDUSDT",
    "METUSDT",
    "TRUMPUSDT",
    "ARBUSDT",
    "VVVUSDT",
    "BCHUSDT",
    "DOTUSDT",
    "AVAXUSDT",
    "ETHFIUSDT",
    "AKEUSDT",
    "PAXGUSDT",
    "\u9f99\u867eUSDT",
    "LITUSDT",
    "LSKUSDT",
    "DASHUSDT",
    "WLFIUSDT",
    "AAVEUSDT",
    "LTCUSDT",
    "ASTERUSDT",
    "ONDOUSDT",
    "FILUSDT",
    "APTUSDT",
    "PENGUUSDT",
    "TRXUSDT",
    "SAGAUSDT",
    "XLMUSDT",
    "UAIUSDT",
    "XAUTUSDT",
    "RIVERUSDT",
    "INJUSDT",
    "ETCUSDT",
    "JUPUSDT",
    "XMRUSDT",
    "FARTCOINUSDT",
    "BEATUSDT",
    "BLURUSDT",
    "1000SHIBUSDT",
    "XPLUSDT",
    "THETAUSDT",
    "\u54c8\u57fa\u7c73USDT",
    "SOPHUSDT",
    "FFUSDT",
    "4USDT",
    "FETUSDT",
    "OPUSDT",
    "AEROUSDT",
    "BULLAUSDT",
    "ICPUSDT",
    "ZENUSDT",
    "MINAUSDT",
    "POLUSDT",
    "TIAUSDT",
    "ATOMUSDT",
    "HBARUSDT",
    "\u6211\u8e0f\u9a6c\u6765\u4e86USDT"
  ],
  "symbols_selected": 80
}
```

# Structure + Fib/FVG Confluence Short Backtest v1

Mechanically generated from Binance USD-M 15m candles; no historical trades are hand-picked.

## Frozen rules

- Universe: today's top liquid, currently-listed crypto USDT perpetuals (survivorship caveat below).
- Pump: >= 15.0% from trailing 24h low and >= $5,000,000 event-day quote volume.
- Structure: confirmed 15m pivot high, prior pivot-low neckline, then 15m close below neckline.
- Pullback: within 6h after BOS, bearish rejection plus >=2 confluences among Fib 50-78.6%, broken-neckline retest, bearish FVG fill, confirmed M/double-top.
- Entry: next 15m open after rejection; SL: actual retest swing high + max(0.15*ATR14, 0.15%) buffer.
- TP: actual breakdown swing low; discard if that real level offers <1.5R.
- Same 15m bar hits TP and SL: count SL first. Time stop: 24h.
- Trading friction: 0.100% round-trip notional.

## Results

| Slice | Trades | Win rate | Avg R | Avg win | Avg loss | PF | Max DD (R) | Max losing streak |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Full | 836 | 29.43% | -0.138 | 2.111 | -1.076 | 0.818 | 128.658 | 21 |
| Development 2/3 | 510 | 30.00% | -0.146 | 2.030 | -1.079 | 0.806 | 76.625 | 17 |
| OOS last 1/3 | 326 | 28.53% | -0.125 | 2.244 | -1.071 | 0.836 | 59.302 | 21 |

## Feature buckets

| Bucket | Trades | Win rate | Avg R | PF |
|---|---:|---:|---:|---:|
| m_top | 634 | 30.44% | -0.116 | 0.846 |
| fvg | 588 | 29.42% | -0.141 | 0.814 |
| fib | 610 | 27.54% | -0.169 | 0.783 |
| neckline_retest | 399 | 31.58% | -0.095 | 0.870 |
| 1h_confirmed | 652 | 34.82% | 0.028 | 1.040 |
| without_1h_confirm | 184 | 10.33% | -0.726 | 0.245 |

## Caveats

1. Survivorship bias: v1 starts from contracts listed and liquid today; delisted contracts are absent.
2. Current-liquidity top-N is not point-in-time. Event-day volume is checked, but historical universe membership is not reconstructed.
3. FVG/M-top/pivot/neckline are explicit approximations of discretionary chart reading, frozen for reproducibility.
4. 15m OHLC does not reveal intrabar path; ambiguous TP/SL bars are conservatively scored SL-first.
5. Leverage is not part of signal generation and cannot improve the strategy's raw win rate.

## Next validation

Build v2 from Binance archive point-in-time universe including delisted contracts, freeze these v1 parameters, and replicate out-of-sample.

## Run metadata

```json
{
  "bars_seen": 2580309,
  "cost_rate": 0.001,
  "data_source": "Binance USD-M /fapi/v1/klines 15m",
  "days": 365,
  "end_utc": "2026-09-11T20:59:29.276000+00:00",
  "failures": {},
  "generated_at_utc": "2026-09-11T21:17:21.234936+00:00",
  "min_current_quote_volume": 10000000.0,
  "min_event_quote_volume": 5000000.0,
  "pump_threshold": 0.15,
  "start_utc": "2025-09-11T20:59:29.276000+00:00",
  "strategy_version": "structure_confluence_short_v1",
  "symbols": [
    "BTCUSDT",
    "ETHUSDT",
    "ZECUSDT",
    "SOLUSDT",
    "XRPUSDT",
    "\u725b\u6765USDT",
    "HYPEUSDT",
    "RAYSOLUSDT",
    "DOGEUSDT",
    "BNBUSDT",
    "NEARUSDT",
    "SUIUSDT",
    "1000PEPEUSDT",
    "ENAUSDT",
    "VTHOUSDT",
    "UNIUSDT",
    "PUMPUSDT",
    "ADAUSDT",
    "LINKUSDT",
    "LABUSDT",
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
    "LITUSDT",
    "\u9f99\u867eUSDT",
    "LSKUSDT",
    "DASHUSDT",
    "WLFIUSDT",
    "AAVEUSDT",
    "ASTERUSDT",
    "LTCUSDT",
    "ONDOUSDT",
    "FILUSDT",
    "SAGAUSDT",
    "APTUSDT",
    "PENGUUSDT",
    "TRXUSDT",
    "XLMUSDT",
    "UAIUSDT",
    "XAUTUSDT",
    "RIVERUSDT",
    "INJUSDT",
    "JUPUSDT",
    "ETCUSDT",
    "XMRUSDT",
    "FARTCOINUSDT",
    "BEATUSDT",
    "1000SHIBUSDT",
    "BLURUSDT",
    "XPLUSDT",
    "THETAUSDT",
    "\u54c8\u57fa\u7c73USDT",
    "SOPHUSDT",
    "FFUSDT",
    "4USDT",
    "FETUSDT",
    "BULLAUSDT",
    "OPUSDT",
    "AEROUSDT",
    "ICPUSDT",
    "ZENUSDT",
    "MINAUSDT",
    "POLUSDT",
    "TIAUSDT",
    "ATOMUSDT",
    "HBARUSDT",
    "\u6211\u8e0f\u9a6c\u6765\u4e86USDT"
  ],
  "symbols_selected": 80,
  "top_symbols_requested": 80
}
```

# Structure Confluence v3.2 — Frozen Robustness + Re-entry Research

## Frozen primary rule

SHORT only; frozen v2 structure setup; baseline structural SL; entry-to-SL distance 1%-3%; STATIC structural target; RR >= 1.5.

This run is a robustness test. The primary rule must not be changed based on these results.

## Important interpretation

- `older_history` is backward robustness evidence, not future forward validation.
- `recent_365d` overlaps the period used to discover the 1%-3% clue and is not independent evidence.
- Re-entry variants are exploratory and require a later frozen validation run.
- Current exchangeInfo omits delisted historical contracts, so survivorship bias remains.
- Research only; no order placement path exists in this script.

## Summary JSON

```json
{
  "cost_stress": {
    "0.0010": {
      "avg_r": 0.07301768432885143,
      "max_dd_r": 47.0955190645111,
      "max_losing_streak": 9,
      "median_r": -1.0469633511559646,
      "pf": 1.108007207816251,
      "sum_r": 36.362806795768066,
      "trades": 498,
      "win_rate": 0.3654618473895582
    },
    "0.0015": {
      "avg_r": 0.03992682037785459,
      "max_dd_r": 54.07375128718369,
      "max_losing_streak": 9,
      "median_r": -1.070445026733947,
      "pf": 1.0573004438576357,
      "sum_r": 19.883556548171594,
      "trades": 498,
      "win_rate": 0.3654618473895582
    },
    "0.0020": {
      "avg_r": 0.00683595642685776,
      "max_dd_r": 61.051983509856306,
      "max_losing_streak": 9,
      "median_r": -1.0939267023119292,
      "pf": 1.009526788905874,
      "sum_r": 3.4043063005751515,
      "trades": 498,
      "win_rate": 0.3654618473895582
    },
    "0.0030": {
      "avg_r": -0.05934577147513593,
      "max_dd_r": 75.01966392996636,
      "max_losing_streak": 9,
      "median_r": -1.1408900534678938,
      "pf": 0.9218164851257472,
      "sum_r": -29.554194194617647,
      "trades": 498,
      "win_rate": 0.3654618473895582
    }
  },
  "frozen_candidate": {
    "bootstrap_avg_r": {
      "iterations": 5000,
      "mean": 0.07301768432885143,
      "n": 498,
      "p2_5": -0.06282770803703287,
      "p50": 0.07214625669694483,
      "p97_5": 0.20696933259248004
    },
    "by_year": {
      "2023": {
        "avg_r": -0.13292575067073256,
        "max_dd_r": 5.610577666353139,
        "max_losing_streak": 4,
        "median_r": -1.052053696541674,
        "pf": 0.8125182731420145,
        "sum_r": -2.7914407640853836,
        "trades": 21,
        "win_rate": 0.3333333333333333
      },
      "2024": {
        "avg_r": -0.19750274729593525,
        "max_dd_r": 30.590898986647474,
        "max_losing_streak": 9,
        "median_r": -1.0543950888978977,
        "pf": 0.7425287400573783,
        "sum_r": -23.897832422808147,
        "trades": 121,
        "win_rate": 0.2809917355371901
      },
      "2025": {
        "avg_r": 0.069956575503548,
        "max_dd_r": 18.263650460099125,
        "max_losing_streak": 8,
        "median_r": -1.0502561538222692,
        "pf": 1.1025947617223044,
        "sum_r": 10.21366002351801,
        "trades": 146,
        "win_rate": 0.363013698630137
      },
      "2026": {
        "avg_r": 0.2516115236149693,
        "max_dd_r": 10.28113267411953,
        "max_losing_streak": 9,
        "median_r": -1.0407515553006625,
        "pf": 1.4083019773568302,
        "sum_r": 52.83841995914354,
        "trades": 210,
        "win_rate": 0.41904761904761906
      }
    },
    "full": {
      "avg_r": 0.07301768432885143,
      "max_dd_r": 47.0955190645111,
      "max_losing_streak": 9,
      "median_r": -1.0469633511559646,
      "pf": 1.108007207816251,
      "sum_r": 36.362806795768066,
      "trades": 498,
      "win_rate": 0.3654618473895582
    },
    "older_history": {
      "avg_r": -0.20914218606759852,
      "max_dd_r": 47.0955190645111,
      "max_losing_streak": 9,
      "median_r": -1.059367615024094,
      "pf": 0.7280639372334069,
      "sum_r": -42.455863771722484,
      "trades": 203,
      "win_rate": 0.28078817733990147
    },
    "recent_365d": {
      "avg_r": 0.2671819341270865,
      "max_dd_r": 10.281132674119533,
      "max_losing_streak": 9,
      "median_r": -1.0416320863518795,
      "pf": 1.4365578769307976,
      "sum_r": 78.81867056749054,
      "trades": 295,
      "win_rate": 0.423728813559322
    }
  },
  "meta": {
    "bars_seen": 6014858,
    "cost_rate": 0.001,
    "days": 1095,
    "dump_threshold": 0.15,
    "end_utc": "2026-09-11T23:46:40.775000+00:00",
    "errors": [],
    "generated_at_utc": "2026-09-12T00:31:32.992117+00:00",
    "min_current_quote_volume": 10000000.0,
    "min_event_quote_volume": 5000000.0,
    "output_dir": "backtest_results/structure_v3_2",
    "primary_rule_frozen_before_run": true,
    "pump_threshold": 0.15,
    "recent_cut_utc": "2025-09-11T23:46:40.775000+00:00",
    "reentry_variants_exploratory": true,
    "start_utc": "2023-09-12T23:46:40.775000+00:00",
    "survivorship_warning": "Today's currently-trading/liquid universe; onboardDate respected, delisted historical contracts missing.",
    "symbols_selected": 80,
    "top_symbols": 80,
    "universe": [
      {
        "current_quote_volume": 16167269702.96,
        "onboard_date": 1567965300000,
        "symbol": "BTCUSDT"
      },
      {
        "current_quote_volume": 16149999804.77,
        "onboard_date": 1574840700000,
        "symbol": "ETHUSDT"
      },
      {
        "current_quote_volume": 3094360834.07,
        "onboard_date": 1580889600000,
        "symbol": "ZECUSDT"
      },
      {
        "current_quote_volume": 2476236352.8507,
        "onboard_date": 1600066800000,
        "symbol": "SOLUSDT"
      },
      {
        "current_quote_volume": 1243007714.0644,
        "onboard_date": 1578298800000,
        "symbol": "XRPUSDT"
      },
      {
        "current_quote_volume": 830274330.36082,
        "onboard_date": 1748601000000,
        "symbol": "HYPEUSDT"
      },
      {
        "current_quote_volume": 758819831.77792,
        "onboard_date": 1788089400000,
        "symbol": "\u725b\u6765USDT"
      },
      {
        "current_quote_volume": 497703662.63518,
        "onboard_date": 1733832000000,
        "symbol": "RAYSOLUSDT"
      },
      {
        "current_quote_volume": 488826908.57986,
        "onboard_date": 1594371600000,
        "symbol": "DOGEUSDT"
      },
      {
        "current_quote_volume": 471454210.214,
        "onboard_date": 1602748800000,
        "symbol": "NEARUSDT"
      },
      {
        "current_quote_volume": 462827512.141,
        "onboard_date": 1581321600000,
        "symbol": "BNBUSDT"
      },
      {
        "current_quote_volume": 330848694.80603,
        "onboard_date": 1683072000000,
        "symbol": "SUIUSDT"
      },
      {
        "current_quote_volume": 325979860.461378,
        "onboard_date": 1683244800000,
        "symbol": "1000PEPEUSDT"
      },
      {
        "current_quote_volume": 268196258.75486,
        "onboard_date": 1712061000000,
        "symbol": "ENAUSDT"
      },
      {
        "current_quote_volume": 250195671.74377,
        "onboard_date": 1760711400000,
        "symbol": "LABUSDT"
      },
      {
        "current_quote_volume": 244972729.389,
        "onboard_date": 1600412400000,
        "symbol": "UNIUSDT"
      },
      {
        "current_quote_volume": 220485154.0932508,
        "onboard_date": 1737538200000,
        "symbol": "VTHOUSDT"
      },
      {
        "current_quote_volume": 216067015.7617,
        "onboard_date": 1580457600000,
        "symbol": "ADAUSDT"
      },
      {
        "current_quote_volume": 215808183.487688,
        "onboard_date": 1752132600000,
        "symbol": "PUMPUSDT"
      },
      {
        "current_quote_volume": 204627231.883,
        "onboard_date": 1579248000000,
        "symbol": "LINKUSDT"
      },
      {
        "current_quote_volume": 198437443.7587,
        "onboard_date": 1788677100000,
        "symbol": "PONSUSDT"
      },
      {
        "current_quote_volume": 183046592.53273,
        "onboard_date": 1755260100000,
        "symbol": "USELESSUSDT"
      },
      {
        "current_quote_volume": 182178698.58065,
        "onboard_date": 1788255900000,
        "symbol": "MARSCOINUSDT"
      },
      {
        "current_quote_volume": 166703191.69,
        "onboard_date": 1712845800000,
        "symbol": "TAOUSDT"
      },
      {
        "current_quote_volume": 157201703.428,
        "onboard_date": 1760185800000,
        "symbol": "METUSDT"
      },
      {
        "current_quote_volume": 152892962.1958,
        "onboard_date": 1690200000000,
        "symbol": "WLDUSDT"
      },
      {
        "current_quote_volume": 151642415.7181158,
        "onboard_date": 1582272300000,
        "symbol": "IOSTUSDT"
      },
      {
        "current_quote_volume": 130761789.84266,
        "onboard_date": 1738138500000,
        "symbol": "VVVUSDT"
      },
      {
        "current_quote_volume": 127399518.53619,
        "onboard_date": 1737205200000,
        "symbol": "TRUMPUSDT"
      },
      {
        "current_quote_volume": 125081067.22,
        "onboard_date": 1576745700000,
        "symbol": "BCHUSDT"
      },
      {
        "current_quote_volume": 121915862.924477,
        "onboard_date": 1773228600000,
        "symbol": "\u9f99\u867eUSDT"
      },
      {
        "current_quote_volume": 121912424.208718,
        "onboard_date": 1679554800000,
        "symbol": "ARBUSDT"
      },
      {
        "current_quote_volume": 121062228.98706,
        "onboard_date": 1598079600000,
        "symbol": "DOTUSDT"
      },
      {
        "current_quote_volume": 115294402.111,
        "onboard_date": 1600844400000,
        "symbol": "AVAXUSDT"
      },
      {
        "current_quote_volume": 109683146.45002,
        "onboard_date": 1710775800000,
        "symbol": "ETHFIUSDT"
      },
      {
        "current_quote_volume": 102186992.1212909,
        "onboard_date": 1758889800000,
        "symbol": "AKEUSDT"
      },
      {
        "current_quote_volume": 100733637.62739,
        "onboard_date": 1706192100000,
        "symbol": "LSKUSDT"
      },
      {
        "current_quote_volume": 96166754.8796,
        "onboard_date": 1743071400000,
        "symbol": "PAXGUSDT"
      },
      {
        "current_quote_volume": 93008367.51191,
        "onboard_date": 1766511000000,
        "symbol": "LITUSDT"
      },
      {
        "current_quote_volume": 91463989.42824,
        "onboard_date": 1755937800000,
        "symbol": "WLFIUSDT"
      },
      {
        "current_quote_volume": 89783475.58,
        "onboard_date": 1580803500000,
        "symbol": "DASHUSDT"
      },
      {
        "current_quote_volume": 88358708.152,
        "onboard_date": 1602831600000,
        "symbol": "AAVEUSDT"
      },
      {
        "current_quote_volume": 85843456.1788,
        "onboard_date": 1758283200000,
        "symbol": "ASTERUSDT"
      },
      {
        "current_quote_volume": 85778007.28,
        "onboard_date": 1578557100000,
        "symbol": "LTCUSDT"
      },
      {
        "current_quote_volume": 80886864.68806,
        "onboard_date": 1705755600000,
        "symbol": "ONDOUSDT"
      },
      {
        "current_quote_volume": 71095463.51372,
        "onboard_date": 1602828000000,
        "symbol": "FILUSDT"
      },
      {
        "current_quote_volume": 62486707.8944,
        "onboard_date": 1760712300000,
        "symbol": "RIVERUSDT"
      },
      {
        "current_quote_volume": 61376347.539669,
        "onboard_date": 1734452100000,
        "symbol": "PENGUUSDT"
      },
      {
        "current_quote_volume": 58831127.50778,
        "onboard_date": 1666076400000,
        "symbol": "APTUSDT"
      },
      {
        "current_quote_volume": 58707247.65949,
        "onboard_date": 1579075500000,
        "symbol": "TRXUSDT"
      },
      {
        "current_quote_volume": 56485519.8703,
        "onboard_date": 1579507200000,
        "symbol": "XLMUSDT"
      },
      {
        "current_quote_volume": 55473657.4538,
        "onboard_date": 1762428600000,
        "symbol": "UAIUSDT"
      },
      {
        "current_quote_volume": 54508336.26,
        "onboard_date": 1774533600000,
        "symbol": "XAUTUSDT"
      },
      {
        "current_quote_volume": 53128403.2821,
        "onboard_date": 1660633200000,
        "symbol": "INJUSDT"
      },
      {
        "current_quote_volume": 48494104.0815,
        "onboard_date": 1762949700000,
        "symbol": "BEATUSDT"
      },
      {
        "current_quote_volume": 48125473.3217,
        "onboard_date": 1706725800000,
        "symbol": "JUPUSDT"
      },
      {
        "current_quote_volume": 45625163.4639,
        "onboard_date": 1734720300000,
        "symbol": "FARTCOINUSDT"
      },
      {
        "current_quote_volume": 44892342.96,
        "onboard_date": 1580716800000,
        "symbol": "XMRUSDT"
      },
      {
        "current_quote_volume": 44470367.641677,
        "onboard_date": 1712658600000,
        "symbol": "SAGAUSDT"
      },
      {
        "current_quote_volume": 43741765.22525,
        "onboard_date": 1682553600000,
        "symbol": "BLURUSDT"
      },
      {
        "current_quote_volume": 43444307.171,
        "onboard_date": 1579161600000,
        "symbol": "ETCUSDT"
      },
      {
        "current_quote_volume": 42308693.695086,
        "onboard_date": 1620630000000,
        "symbol": "1000SHIBUSDT"
      },
      {
        "current_quote_volume": 41565181.18504,
        "onboard_date": 1755855000000,
        "symbol": "XPLUSDT"
      },
      {
        "current_quote_volume": 39438376.8828,
        "onboard_date": 1590566400000,
        "symbol": "THETAUSDT"
      },
      {
        "current_quote_volume": 36880148.38939,
        "onboard_date": 1788678900000,
        "symbol": "\u54c8\u57fa\u7c73USDT"
      },
      {
        "current_quote_volume": 35778389.987739,
        "onboard_date": 1748437200000,
        "symbol": "SOPHUSDT"
      },
      {
        "current_quote_volume": 34500444.205333,
        "onboard_date": 1759923000000,
        "symbol": "4USDT"
      },
      {
        "current_quote_volume": 32807478.21093,
        "onboard_date": 1733321700000,
        "symbol": "AEROUSDT"
      },
      {
        "current_quote_volume": 32542129.5693,
        "onboard_date": 1673766000000,
        "symbol": "FETUSDT"
      },
      {
        "current_quote_volume": 32045611.7016,
        "onboard_date": 1759152600000,
        "symbol": "FFUSDT"
      },
      {
        "current_quote_volume": 31513905.717407,
        "onboard_date": 1654066800000,
        "symbol": "OPUSDT"
      },
      {
        "current_quote_volume": 30587869.856633,
        "onboard_date": 1751619600000,
        "symbol": "BULLAUSDT"
      },
      {
        "current_quote_volume": 30373933.843,
        "onboard_date": 1606201200000,
        "symbol": "ZENUSDT"
      },
      {
        "current_quote_volume": 30064076.536,
        "onboard_date": 1627628400000,
        "symbol": "ICPUSDT"
      },
      {
        "current_quote_volume": 29741949.58205,
        "onboard_date": 1675407600000,
        "symbol": "MINAUSDT"
      },
      {
        "current_quote_volume": 29384119.0641,
        "onboard_date": 1698769800000,
        "symbol": "TIAUSDT"
      },
      {
        "current_quote_volume": 28932855.14576,
        "onboard_date": 1726229700000,
        "symbol": "POLUSDT"
      },
      {
        "current_quote_volume": 27644095.15,
        "onboard_date": 1581077400000,
        "symbol": "ATOMUSDT"
      },
      {
        "current_quote_volume": 27473721.55677,
        "onboard_date": 1615964400000,
        "symbol": "HBARUSDT"
      },
      {
        "current_quote_volume": 25778138.843709,
        "onboard_date": 1769005800000,
        "symbol": "\u6211\u8e0f\u9a6c\u6765\u4e86USDT"
      }
    ]
  },
  "reentry": {
    "reclaim_bos": {
      "campaign_bootstrap_avg_r": {
        "iterations": 5000,
        "mean": 0.055462812252957905,
        "n": 498,
        "p2_5": -0.08469383634264567,
        "p50": 0.05435712447270719,
        "p97_5": 0.1950584816334896
      },
      "campaigns": {
        "avg_r": 0.055462812252957905,
        "max_dd_r": 63.839663260544334,
        "max_losing_streak": 9,
        "median_r": -1.0467006263529002,
        "pf": 1.0781667651396079,
        "sum_r": 27.620480501973034,
        "trades": 498,
        "win_rate": 0.38353413654618473
      },
      "note": "Exploratory only; do not select the better variant from this run and call it validated.",
      "reentry_trades": {
        "avg_r": -0.25712724393514647,
        "max_dd_r": 18.85598569522572,
        "max_losing_streak": 18,
        "median_r": -1.0407779845379148,
        "pf": 0.6664186332085505,
        "sum_r": -8.742326293794983,
        "trades": 34,
        "win_rate": 0.2647058823529412
      },
      "triggered_reentries": 34
    },
    "reclaim_bos_retest": {
      "campaign_bootstrap_avg_r": {
        "iterations": 5000,
        "mean": 0.05656084209192656,
        "n": 498,
        "p2_5": -0.08184535274131664,
        "p50": 0.056009819723122495,
        "p97_5": 0.193973076978998
      },
      "campaigns": {
        "avg_r": 0.05656084209192656,
        "max_dd_r": 55.675078863186286,
        "max_losing_streak": 9,
        "median_r": -1.0468271219701037,
        "pf": 1.0810802509965463,
        "sum_r": 28.167299361779445,
        "trades": 498,
        "win_rate": 0.3714859437751004
      },
      "note": "Exploratory only; do not select the better variant from this run and call it validated.",
      "reentry_trades": {
        "avg_r": -0.4553059685549217,
        "max_dd_r": 10.493194744902613,
        "max_losing_streak": 10,
        "median_r": -1.0406976587986103,
        "pf": 0.44158982951595693,
        "sum_r": -8.19550743398859,
        "trades": 18,
        "win_rate": 0.2222222222222222
      },
      "triggered_reentries": 18
    }
  }
}
```

from pathlib import Path

from gmgn_early_radar.config import RadarConfig
from gmgn_early_radar.radar import EarlyRadar


class FakeGMGNClient:
    def __init__(self):
        self.mode = 0
        self.security_calls = 0

    def trending(self, chain, interval, limit):
        assert chain == "base"
        if self.mode == 0:
            buys, sells, volume, change = (18, 8, 90_000, 0.02) if interval == "1m" else (80, 35, 430_000, 0.05)
            holders, smart = 1800, 3
        else:
            buys, sells, volume, change = (35, 10, 180_000, 0.04) if interval == "1m" else (160, 45, 820_000, 0.12)
            holders, smart = 2000, 5
        return [{
            "address": "0xabc",
            "symbol": "BASECAT",
            "name": "Basecat",
            "price": "0.026",
            "market_cap": "26000000",
            "liquidity": "600000",
            "holder_count": holders,
            "smart_degen_count": smart,
            "rug_ratio": "0.05",
            "top_10_holder_rate": "0.31",
            "bundler_rate": "0.04",
            "rat_trader_amount_rate": "0.06",
            "is_honeypot": 0,
            "is_wash_trading": False,
            "buys": buys,
            "sells": sells,
            "volume": str(volume),
            "price_change_percent": str(change),
        }]

    def token_info(self, chain, address):
        if self.mode == 0:
            p = {
                "price": "0.024",
                "buys_1m": 18, "sells_1m": 8,
                "volume_1m": "90000", "buy_volume_1m": "70000", "sell_volume_1m": "20000", "swaps_1m": 26,
                "buys_5m": 80, "sells_5m": 35,
                "volume_5m": "430000", "buy_volume_5m": "346000", "sell_volume_5m": "84000", "swaps_5m": 115,
            }
            holder_count, smart = 1800, 3
        else:
            p = {
                "price": "0.026",
                "buys_1m": 35, "sells_1m": 10,
                "volume_1m": "180000", "buy_volume_1m": "145000", "sell_volume_1m": "35000", "swaps_1m": 45,
                "buys_5m": 160, "sells_5m": 45,
                "volume_5m": "820000", "buy_volume_5m": "638000", "sell_volume_5m": "182000", "swaps_5m": 205,
            }
            holder_count, smart = 2000, 5
        return {
            "price": p,
            "circulating_supply": "1000000000",
            "liquidity": "600000",
            "holder_count": holder_count,
            "stat": {
                "rug_ratio": "0.05",
                "top_10_holder_rate": "0.31",
                "bundler_rate": "0.04",
                "rat_trader_amount_rate": "0.06",
            },
            "wallet_tags_stat": {"smart_wallets": smart, "renowned_wallets": 2},
        }

    def token_security(self, chain, address):
        self.security_calls += 1
        return {
            "is_honeypot": "no",
            "open_source": "yes",
            "owner_renounced": "unknown",
            "buy_tax": "0",
            "sell_tax": "0",
            "rug_ratio": "0.05",
            "top_10_holder_rate": "0.31",
            "bundler_trader_amount_rate": "0.04",
            "rat_trader_amount_rate": "0.06",
        }

    def smartmoney(self, chain, limit):
        makers = ["0x1", "0x2"] if self.mode == 0 else ["0x1", "0x2", "0x3", "0x4"]
        return [{
            "side": "buy",
            "timestamp": 1000 if self.mode == 0 else 1060,
            "base_address": "0xabc",
            "maker": maker,
            "amount_usd": "15000",
        } for maker in makers]


def test_radar_requires_two_observations_then_emits_security_confirmed_a_alert(tmp_path):
    c = RadarConfig(
        chains=("base",),
        data_dir=Path(tmp_path),
        max_enrichment_candidates=5,
        min_market_cap=100_000,
        max_market_cap=50_000_000,
        min_liquidity=25_000,
        min_buys_1m=15,
        min_buys_5m=50,
        min_buy_ratio=0.62,
        min_volume_to_mcap_1m=0.002,
        min_volume_to_mcap_5m=0.010,
        min_buy_acceleration=1.50,
        min_volume_acceleration=1.50,
        a_score=10,
        b_score=7,
    )
    fake = FakeGMGNClient()
    radar = EarlyRadar(cfg=c, client=fake)

    first = radar.run_once(now_ts=1000)
    assert first["a_count"] == 0
    assert first["alerts"] == []
    assert fake.security_calls == 0

    fake.mode = 1
    second = radar.run_once(now_ts=1060)
    assert second["a_count"] == 1
    assert len(second["alerts"]) == 1
    assert fake.security_calls == 1
    alert = second["alerts"][0]
    assert alert["symbol"] == "BASECAT"
    assert alert["basecat_like"] is True
    assert alert["security"]["passed"] is True
    assert alert["features"]["buy_count_acceleration_5m"] == 2.0
    assert (Path(tmp_path) / "alerts.jsonl").exists()

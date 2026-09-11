"""Offline tests for bingx_execution/symbol_map.py."""
import unittest

from bingx_execution.symbol_map import SymbolMappingError, bingx_to_binance, binance_to_bingx


class TestBinanceToBingx(unittest.TestCase):
    def test_usdt_pair_mapped(self):
        self.assertEqual(binance_to_bingx("BTCUSDT"), "BTC-USDT")
        self.assertEqual(binance_to_bingx("ETHUSDT"), "ETH-USDT")

    def test_unknown_quote_asset_rejected(self):
        with self.assertRaises(SymbolMappingError):
            binance_to_bingx("BTCBUSD")

    def test_lowercase_rejected(self):
        with self.assertRaises(SymbolMappingError):
            binance_to_bingx("btcusdt")

    def test_empty_base_rejected(self):
        with self.assertRaises(SymbolMappingError):
            binance_to_bingx("USDT")

    def test_non_alnum_rejected(self):
        with self.assertRaises(SymbolMappingError):
            binance_to_bingx("BTC-USDT")


class TestBingxToBinance(unittest.TestCase):
    def test_round_trips(self):
        self.assertEqual(bingx_to_binance("BTC-USDT"), "BTCUSDT")
        self.assertEqual(bingx_to_binance(binance_to_bingx("ETHUSDT")), "ETHUSDT")

    def test_missing_separator_rejected(self):
        with self.assertRaises(SymbolMappingError):
            bingx_to_binance("BTCUSDT")

    def test_unknown_quote_rejected(self):
        with self.assertRaises(SymbolMappingError):
            bingx_to_binance("BTC-BUSD")


if __name__ == "__main__":
    unittest.main()

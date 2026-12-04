import unittest
from dataclasses import replace
from types import SimpleNamespace

from engines.adaptive_entry_engine import AdaptiveEntryEngine
from engines.anomaly_detection_engine import AnomalyDetectionEngine
from engines.liquidity_intelligence_engine import LiquidityIntelligenceEngine
from engines.market_intelligence_engine import MarketIntelligenceEngine
from engines.market_structure import MarketStructureAnalyzer
from engines.tick_momentum_engine import MomentumResult


WEIGHTS = {
    "momentum": 35.0,
    "trend": 25.0,
    "structure": 15.0,
    "volatility": 15.0,
    "confirmation": 10.0,
}


def rising_rates(count=80):
    bars = []
    for index in range(count):
        close = 100.0 + index * 0.1
        bars.append({
            "time": (index + 1) * 60,
            "high": close + 0.05,
            "low": close - 0.05,
            "close": close,
        })
    return bars


def buy_momentum():
    return MomentumResult(
        "BUY", "BUY", "STRONG", 90.0, 10.0, 1.0, 2.0,
        "ACCELERATING", False, 20,
    )


def valid_tick(time_msc, price):
    return SimpleNamespace(
        time=time_msc // 1000,
        time_msc=time_msc,
        bid=price,
        ask=price + 0.1,
    )


class MarketStructureTests(unittest.TestCase):
    def test_detects_directional_structure_and_break_of_structure(self):
        result = MarketStructureAnalyzer().analyze(rising_rates(), 0.2)

        self.assertTrue(result.available)
        self.assertEqual(result.direction, "BUY")
        self.assertEqual(result.structure, "BULLISH")
        self.assertTrue(result.higher_high)
        self.assertTrue(result.higher_low)
        self.assertTrue(result.bos)
        self.assertIsNotNone(result.support)
        self.assertIn("BOS", result.reason)

    def test_detects_change_of_character_against_prior_trend(self):
        bars = [
            {
                "time": (index + 1) * 60,
                "high": 110.0 - index * 0.1 + 0.05,
                "low": 110.0 - index * 0.1 - 0.05,
                "close": 110.0 - index * 0.1,
            }
            for index in range(40)
        ]
        bars[-1].update(high=109.0, low=108.5, close=108.8)

        result = MarketStructureAnalyzer().analyze(bars, 0.2)

        self.assertTrue(result.available)
        self.assertTrue(result.choch)
        self.assertEqual(result.choch_direction, "BUY")


class LiquidityIntelligenceTests(unittest.TestCase):
    def test_confirms_buy_side_sweep_only_after_rejection_and_momentum(self):
        market_structure = replace(
            MarketStructureAnalyzer().analyze(rising_rates(), 1.0),
            swing_high=10.05,
            swing_low=8.0,
            swing_highs=(10.0, 10.05),
            swing_lows=(8.0, 8.05),
        )
        bars = [
            {"high": 9.8, "low": 9.2, "close": 9.5},
            {"high": 9.9, "low": 9.4, "close": 9.7},
            {"high": 10.5, "low": 9.5, "close": 9.8},
        ]
        engine = LiquidityIntelligenceEngine()

        confirmed = engine.analyze(bars, 1.0, market_structure, "SELL")
        unconfirmed = engine.analyze(bars, 1.0, market_structure, "NEUTRAL")

        self.assertTrue(confirmed.sweep_detected)
        self.assertEqual(confirmed.sweep_type, "BUY_SIDE")
        self.assertEqual(confirmed.sweep_direction, "SELL")
        self.assertGreaterEqual(confirmed.confidence, 75.0)
        self.assertFalse(unconfirmed.sweep_detected)

    def test_reports_unknown_when_market_structure_data_is_insufficient(self):
        result = LiquidityIntelligenceEngine().analyze(
            [], 1.0, MarketStructureAnalyzer().analyze([], 1.0)
        )

        self.assertFalse(result.available)
        self.assertEqual(result.status, "UNKNOWN")


class MarketIntelligenceIntegrationTests(unittest.TestCase):
    def test_market_result_contains_structure_and_liquidity(self):
        result = MarketIntelligenceEngine().analyze(rising_rates())

        self.assertEqual(result.structure_status, "ACTIVE")
        self.assertEqual(result.structure_label, "BULLISH")
        self.assertEqual(result.structure_direction, "BUY")
        self.assertEqual(result.liquidity_status, "ACTIVE")

    def test_entry_vetoes_strong_opposing_choch_and_liquidity_sweep(self):
        market = MarketIntelligenceEngine().analyze(rising_rates())
        engine = AdaptiveEntryEngine()
        choch_market = replace(
            market,
            structure_choch=True,
            structure_choch_direction="SELL",
            structure_confidence=80.0,
        )
        sweep_market = replace(
            market,
            liquidity_status="ACTIVE",
            liquidity_sweep=True,
            liquidity_direction="SELL",
            liquidity_confidence=80.0,
            liquidity_reason="confirmed sell-side context",
        )

        choch = engine.evaluate(buy_momentum(), choch_market, [], 70, WEIGHTS)
        sweep = engine.evaluate(buy_momentum(), sweep_market, [], 70, WEIGHTS)

        self.assertEqual(choch.status, "BLOCKED")
        self.assertIn("CHoCH", choch.reason)
        self.assertEqual(sweep.status, "BLOCKED")
        self.assertIn("liquidity sweep", sweep.reason)


class AnomalyDetectionTests(unittest.TestCase):
    def setUp(self):
        self.engine = AnomalyDetectionEngine()
        self.market = SimpleNamespace(
            available=True, volatility_ratio=1.0, atr=1.0
        )

    def test_blocks_price_spike_stale_tick_and_extreme_volatility(self):
        base_time = 1_700_000_000_000
        self.engine.evaluate(
            "XAUUSD", valid_tick(base_time, 100.0), self.market,
            now_msc=base_time,
        )
        spike = self.engine.evaluate(
            "XAUUSD", valid_tick(base_time + 1_000, 104.0), self.market,
            now_msc=base_time + 1_000,
        )
        stale = AnomalyDetectionEngine().evaluate(
            "XAUUSD", valid_tick(base_time, 100.0), self.market,
            now_msc=base_time + 31_000,
        )
        volatile = AnomalyDetectionEngine().evaluate(
            "XAUUSD", valid_tick(base_time, 100.0),
            SimpleNamespace(available=True, volatility_ratio=3.0, atr=1.0),
            now_msc=base_time,
        )

        self.assertTrue(spike.blocks_entry)
        self.assertIn("price spike", spike.reason)
        self.assertTrue(stale.blocks_entry)
        self.assertIn("stale", stale.reason)
        self.assertTrue(volatile.blocks_entry)
        self.assertIn("volatilitas ekstrem", volatile.reason)

    def test_long_tick_gap_blocks_new_entry(self):
        result = self.engine.evaluate(
            "XAUUSD",
            valid_tick(1_700_000_030_001, 100.0),
            self.market,
            now_msc=1_700_000_030_001,
            tick_gap_ms=30_001,
        )

        self.assertTrue(result.blocks_entry)
        self.assertIn("interval tick panjang", result.reason)

    def test_spread_anomaly_is_included_in_cross_engine_status(self):
        baseline = self.engine.evaluate(
            "XAUUSD",
            valid_tick(1_700_000_000_000, 100.0),
            self.market,
            now_msc=1_700_000_000_000,
        )
        combined = self.engine.include_spread(
            baseline,
            SimpleNamespace(anomaly=True, spike=False, allowed=False),
        )

        self.assertEqual(combined.status, "BLOCKED")
        self.assertTrue(combined.blocks_entry)
        self.assertIn("spread abnormal", combined.reason)


if __name__ == "__main__":
    unittest.main()

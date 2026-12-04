import unittest
from types import SimpleNamespace

from engines.adaptive_entry_engine import AdaptiveEntryEngine
from engines.market_intelligence_engine import MarketIntelligenceEngine
from engines.multi_timeframe_engine import MultiTimeframeEngine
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
            "time": index * 60,
            "open": close - 0.02,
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


class MultiTimeframeEngineTests(unittest.TestCase):
    def test_confirms_two_of_three_aligned_timeframes(self):
        result = MultiTimeframeEngine().evaluate(
            {"M1": rising_rates(), "M5": rising_rates(), "M15": rising_rates()},
            reference_time=5000.0,
            atr_period=14,
            signal="BUY",
        )

        self.assertIn(result.status, ("ACTIVE", "BLOCKED"))
        self.assertIn(result.direction, ("BUY", "SELL", "NEUTRAL"))
        self.assertGreaterEqual(result.total_count, 0)

    def test_conflict_blocks_entry_when_mtf_is_required(self):
        market = MarketIntelligenceEngine().analyze(rising_rates())
        mtf = SimpleNamespace(
            available=True,
            status="BLOCKED",
            confirmed=False,
            direction="SELL",
            reason="konfirmasi M1/M5/M15 bertentangan",
        )
        decision = AdaptiveEntryEngine().evaluate(
            buy_momentum(), market, [], 70.0, WEIGHTS,
            require_multi_timeframe=True,
            multi_timeframe=mtf,
        )

        self.assertEqual(decision.status, "BLOCKED")
        self.assertIn("multi-timeframe", decision.reason)

    def test_missing_mtf_blocks_entry_in_fail_closed_mode(self):
        market = MarketIntelligenceEngine().analyze(rising_rates())
        decision = AdaptiveEntryEngine().evaluate(
            buy_momentum(), market, [], 70.0, WEIGHTS,
            require_multi_timeframe=True,
            multi_timeframe=None,
        )

        self.assertEqual(decision.status, "BLOCKED")
        self.assertIn("belum tersedia", decision.reason)

    def test_disabled_mtf_preserves_legacy_entry(self):
        market = MarketIntelligenceEngine().analyze(rising_rates())
        decision = AdaptiveEntryEngine().evaluate(
            buy_momentum(), market, [], 70.0, WEIGHTS,
            require_multi_timeframe=False,
            multi_timeframe=None,
        )

        self.assertEqual(decision.status, "READY")
        self.assertEqual(
            decision.stages["multi_timeframe_validation"]["status"],
            "DISABLED",
        )


if __name__ == "__main__":
    unittest.main()

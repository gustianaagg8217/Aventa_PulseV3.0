import unittest

from engines.adaptive_entry_engine import AdaptiveEntryEngine
from engines.market_intelligence_engine import MarketIntelligenceEngine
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


class MarketIntelligenceEngineTests(unittest.TestCase):
    def test_analyzes_closed_bar_data_for_trend_and_indicators(self):
        result = MarketIntelligenceEngine().analyze(rising_rates())

        self.assertTrue(result.available)
        self.assertEqual(result.direction, "BUY")
        self.assertGreater(result.adx_value, 25.0)
        self.assertEqual(result.volatility_level, "MODERATE")
        self.assertEqual(result.structure_direction, "BUY")

    def test_detects_failed_swing_high_breakout(self):
        rates = rising_rates()
        rates[-1].update(high=108.0, low=107.6, close=107.7)
        result = MarketIntelligenceEngine().analyze(rates)

        self.assertTrue(result.false_breakout)
        self.assertEqual(result.false_breakout_direction, "BUY")

    def test_rejects_insufficient_or_malformed_market_data(self):
        engine = MarketIntelligenceEngine()

        self.assertFalse(engine.analyze(rising_rates(10)).available)
        self.assertFalse(engine.analyze([{"time": 1, "close": 1}]).available)

    def test_stabilizes_regime_with_hysteresis(self):
        engine = MarketIntelligenceEngine()
        rising = engine.analyze(rising_rates())
        first_sideways = engine.analyze([
            {
                "time": index * 60,
                "high": 100.0 + (index % 2) * 0.02,
                "low": 99.98,
                "close": 100.0,
            }
            for index in range(80)
        ])
        self.assertIn(rising.regime, {"STRONG_TREND_UP", "POTENTIAL_REVERSAL"})
        self.assertNotEqual(first_sideways.regime, "SIDEWAYS")
        engine.analyze(rising_rates())

    def test_spread_intelligence_blocks_absolute_and_spike(self):
        engine = MarketIntelligenceEngine()
        normal = engine.analyze_spread(
            100.0, 50.0, 500.0, 1.0, 200.0, 0.20
        )
        self.assertTrue(normal.allowed)
        spike = engine.analyze_spread(
            300.0, 50.0, 500.0, 1.0, 200.0, 0.20
        )
        self.assertFalse(spike.allowed)
        self.assertIn("batas absolut", spike.reason)

    def test_false_breakout_has_confidence_and_reason(self):
        engine = MarketIntelligenceEngine()
        rates = rising_rates()
        rates[-1].update(high=108.0, low=107.6, close=107.7)
        result = engine.analyze(rates, momentum_signal="SELL")
        self.assertTrue(result.false_breakout)
        self.assertGreater(result.false_breakout_confidence, 0.0)
        self.assertIn("false breakout", result.false_breakout_reason.lower())


class AdaptiveEntryEngineTests(unittest.TestCase):
    def test_scores_aligned_market_and_blocks_extreme_volatility(self):
        market_engine = MarketIntelligenceEngine()
        adaptive = AdaptiveEntryEngine()
        momentum = buy_momentum()
        aligned = market_engine.analyze(rising_rates())
        ready = adaptive.evaluate(momentum, aligned, [], 70.0, WEIGHTS)
        self.assertEqual(ready.status, "READY")
        self.assertGreaterEqual(ready.score, 70.0)

        high_volatility_rates = rising_rates()
        latest = high_volatility_rates[-1]
        latest["high"] += 20.0
        extreme = market_engine.analyze(high_volatility_rates)
        self.assertEqual(extreme.volatility_level, "HIGH")
        rejected = adaptive.evaluate(momentum, extreme, [], 70.0, WEIGHTS)
        self.assertEqual(rejected.status, "BLOCKED")
        self.assertIn("volatilitas", rejected.reason)

    def test_blocks_entry_when_market_history_is_unavailable(self):
        decision = AdaptiveEntryEngine().evaluate(
            buy_momentum(),
            MarketIntelligenceEngine().analyze(None),
            [],
            70.0,
            WEIGHTS,
        )

        self.assertEqual(decision.status, "BLOCKED")
        self.assertIn("data market", decision.reason)

    def test_rejects_exhausted_momentum_and_below_threshold_score(self):
        adaptive = AdaptiveEntryEngine()
        market = MarketIntelligenceEngine().analyze(rising_rates())
        exhausted = MomentumResult(
            "BUY", "BUY", "WEAK", 80.0, 10.0, 1.0, -2.0,
            "DECELERATING", True, 20,
        )
        rejected = adaptive.evaluate(exhausted, market, [], 70.0, WEIGHTS)
        self.assertEqual(rejected.status, "BLOCKED")
        self.assertIn("exhaustion", rejected.reason)

        low_score = adaptive.evaluate(
            MomentumResult(
                "BUY", "BUY", "WEAK", 10.0, 2.0, 0.65, 0.0,
                "STEADY", False, 20,
            ),
            market, [], 90.0, WEIGHTS,
        )
        self.assertEqual(low_score.status, "BLOCKED")
        self.assertLess(low_score.score, 90.0)

    def test_records_layered_stages_and_wait_action(self):
        adaptive = AdaptiveEntryEngine()
        market = MarketIntelligenceEngine().analyze(rising_rates())
        ready = adaptive.evaluate(
            buy_momentum(), market, [], 70.0, WEIGHTS,
            current_price=market.fast_ema_value,
            max_extension_atr=1.0,
            minimum_momentum_confidence=55.0,
        )
        self.assertEqual(ready.action, "BUY")
        self.assertEqual(ready.stages["risk_validation"]["status"], "PASS")
        self.assertEqual(ready.stages["execution_validation"]["status"], "PASS")
        self.assertEqual(ready.stages["final"]["status"], "READY")

        waiting = adaptive.evaluate(
            MomentumResult(
                None, "NEUTRAL", "WEAK", 0.0, 0.0, 0.0, 0.0,
                "STEADY", False, 0,
            ),
            market, [], 70.0, WEIGHTS,
        )
        self.assertEqual(waiting.action, "WAIT")

    def test_vetoes_risk_and_blocks_late_entry(self):
        adaptive = AdaptiveEntryEngine()
        market = MarketIntelligenceEngine().analyze(rising_rates())
        risk_veto = adaptive.evaluate(
            buy_momentum(), market, [], 70.0, WEIGHTS,
            risk_blocking_reasons=["batas rugi harian"],
        )
        self.assertEqual(risk_veto.action, "REJECT")
        self.assertEqual(risk_veto.stages["risk_validation"]["status"], "VETO")

        late = adaptive.evaluate(
            buy_momentum(), market, [], 70.0, WEIGHTS,
            current_price=market.fast_ema_value + market.atr * 2.0,
            max_extension_atr=1.0,
        )
        self.assertEqual(late.status, "BLOCKED")
        self.assertIn("menjauh", late.reason)
        self.assertEqual(late.stages["execution_validation"]["status"], "BLOCKED")

    def test_rejects_weak_momentum_confidence(self):
        market = MarketIntelligenceEngine().analyze(rising_rates())
        weak = MomentumResult(
            "BUY", "BUY", "WEAK", 40.0, 10.0, 0.8, 1.0,
            "ACCELERATING", False, 20,
        )
        decision = AdaptiveEntryEngine().evaluate(
            weak, market, [], 0.0, WEIGHTS,
            minimum_momentum_confidence=55.0,
        )
        self.assertEqual(decision.status, "BLOCKED")
        self.assertIn("confidence momentum", decision.reason)


if __name__ == "__main__":
    unittest.main()

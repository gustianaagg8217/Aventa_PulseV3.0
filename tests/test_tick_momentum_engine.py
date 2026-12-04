import unittest
from types import SimpleNamespace

from engines.master_coordinator import MasterEngineCoordinator
from engines.market_intelligence_engine import MarketResult
from engines.tick_momentum_engine import TickMomentumEngine


def tick(price):
    return SimpleNamespace(bid=price, ask=price)


def engine_for(prices, minimum=2.0, ratio=0.65):
    engine = TickMomentumEngine(len(prices), minimum, ratio)
    for price in prices:
        engine.push(tick(price))
    return engine


class TickMomentumEngineTests(unittest.TestCase):
    def test_preserves_buy_and_sell_threshold_signal(self):
        buy = engine_for([100.0, 100.3, 100.6, 101.1]).evaluate(0.1)
        sell = engine_for([101.1, 100.6, 100.3, 100.0]).evaluate(0.1)

        self.assertEqual(buy.signal, "BUY")
        self.assertEqual(sell.signal, "SELL")
        self.assertEqual(buy.up_ratio, 1.0)
        self.assertEqual(sell.up_ratio, 0.0)

    def test_reports_acceleration_and_exhaustion(self):
        accelerating = engine_for([100.0, 100.1, 100.3, 101.0]).evaluate(0.1)
        exhausted = engine_for([100.0, 100.5, 101.0, 101.0]).evaluate(0.1)

        self.assertEqual(accelerating.acceleration_state, "ACCELERATING")
        self.assertTrue(exhausted.exhausted)
        self.assertEqual(exhausted.signal, "BUY")
        self.assertLess(exhausted.confidence, 70)

    def test_weak_or_flat_momentum_does_not_create_signal(self):
        flat = engine_for([100.0, 100.0, 100.0, 100.0]).evaluate(0.1)
        weak = engine_for([100.0, 100.1, 100.0, 100.1]).evaluate(0.1)

        self.assertIsNone(flat.signal)
        self.assertIsNone(weak.signal)
        self.assertEqual(flat.direction, "NEUTRAL")

    def test_coordinator_dispatches_only_approved_signals(self):
        coordinator = MasterEngineCoordinator()
        coordinator.set_momentum_engine(TickMomentumEngine(4, 2.0, 0.65))
        for price in [100.0, 100.3, 100.6, 101.1]:
            coordinator.push_tick(tick(price))
        buy = coordinator.evaluate_momentum(0.1, 2.0, 0.65)
        market = MarketResult(
            True, "BUY", "STRONG_TREND", 35.0, "MODERATE", 1.0,
            False, False, "NEUTRAL", "BUY", 90.0, 1.0, 55.0, 35.0,
        )
        weights = {
            "momentum": 35.0, "trend": 25.0, "structure": 15.0,
            "volatility": 15.0, "confirmation": 10.0,
        }
        calls = []

        blocked = coordinator.plan_entry(
            buy, market, ["spread tinggi"], 70.0, weights
        )
        self.assertEqual(blocked.status, "BLOCKED")
        risk_veto = coordinator.plan_entry(
            buy, market, [], 70.0, weights,
            risk_blocking_reasons=["batas rugi harian"],
        )
        self.assertEqual(risk_veto.action, "REJECT")
        self.assertEqual(
            risk_veto.stages["risk_validation"]["status"], "VETO"
        )
        self.assertIsNone(coordinator.execute_entry(
            blocked, lambda side: calls.append(side) or True
        ))
        self.assertIsNone(coordinator.execute_entry(
            risk_veto, lambda side: calls.append(side) or True
        ))

        ready = coordinator.plan_entry(buy, market, [], 70.0, weights)
        self.assertTrue(coordinator.execute_entry(
            ready, lambda side: calls.append(side) or True
        ))
        self.assertEqual(calls, ["BUY"])


if __name__ == "__main__":
    unittest.main()

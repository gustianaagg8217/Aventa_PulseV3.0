import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from engines.central_decision_engine import CentralDecisionEngine
from engines.execution_intelligence_engine import ExecutionIntelligenceEngine
from engines.exposure_intelligence_engine import ExposureIntelligenceEngine
from engines.performance_learning_engine import PerformanceLearningEngine


class Phase4To9ArchitectureTests(unittest.TestCase):
    def test_exposure_blocks_direction_and_correlated_limits(self):
        engine = ExposureIntelligenceEngine()
        position = SimpleNamespace(
            ticket=42, symbol="EURUSD", type=0, volume=1.0
        )
        result = engine.evaluate(
            "GBPUSD", "BUY", 1.0, [position],
            enabled=True,
            max_directional_lots=1.5,
            max_currency_lots=1.5,
            max_correlated_lots=1.0,
        )

        self.assertEqual(result.status, "BLOCKED")
        self.assertFalse(result.allowed)
        self.assertIn("exposure", result.reason)

    def test_exposure_disabled_preserves_legacy_behavior(self):
        result = ExposureIntelligenceEngine().evaluate(
            "EURUSD", "BUY", 0.1, [],
            enabled=False,
        )
        self.assertEqual(result.status, "DISABLED")
        self.assertTrue(result.allowed)

    def test_execution_record_has_slippage_and_summary(self):
        engine = ExecutionIntelligenceEngine()
        record = engine.record(
            kind="ENTRY",
            status="DONE",
            symbol="XAUUSD",
            side="BUY",
            requested_price=2000.0,
            actual_price=2000.5,
            volume=0.1,
            retcode=10009,
            latency_ms=25.0,
            point=0.01,
        )
        summary = engine.summary()

        self.assertAlmostEqual(record.slippage_points, 50.0)
        self.assertEqual(summary["status"], "ACTIVE")
        self.assertEqual(summary["record_count"], 1)

    def test_central_decision_preserves_highest_priority_veto(self):
        engine = CentralDecisionEngine()
        decision = engine.decide(
            direction="BUY",
            entry_allowed=False,
            entry_reason="entry score rendah",
            engine_results={
                "risk": SimpleNamespace(status="ACTIVE", reason="lolos", confidence=90),
                "anomaly": SimpleNamespace(status="BLOCKED", reason="spread anomaly", confidence=95),
                "news": SimpleNamespace(status="ACTIVE", reason="tidak ada berita", confidence=80),
            },
        )

        self.assertEqual(decision.status, "BLOCKED")
        self.assertEqual(decision.action, "REJECT")
        self.assertIn("anomaly", decision.reason)

    def test_learning_is_manual_and_rolls_back_by_version(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            engine = PerformanceLearningEngine(
                Path(temp_dir) / "learning.json"
            )
            snapshot = engine.evaluate({
                "summary": {
                    "trade_count": 20,
                    "net_profit": -15.0,
                    "win_rate_pct": 40.0,
                }
            })
            engine.register_version("candidate-1", {"entry_min_score": 75})
            engine.rollback("baseline")

            self.assertEqual(snapshot.status, "WARNING")
            self.assertEqual(snapshot.recommendation["action"], "REDUCE_RISK")
            self.assertEqual(engine._active_version, "baseline")


if __name__ == "__main__":
    unittest.main()

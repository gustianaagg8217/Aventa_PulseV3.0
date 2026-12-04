import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import aventa_pulse as core
from engines.performance_analytics_engine import PerformanceAnalyticsEngine
from engines.risk_management_engine import (
    RiskManagementEngine,
    StopRisk,
)


def settings(**overrides):
    values = {
        "max_margin_usage_pct": 50.0,
        "min_margin_level_pct": 200.0,
        "max_portfolio_risk_pct": 0.8,
        "consecutive_loss_limit": 3,
        "consecutive_loss_cooldown_sec": 300.0,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class RiskIntelligencePhaseFourTests(unittest.TestCase):
    def setUp(self):
        self.risk_engine = RiskManagementEngine()
        self.account = SimpleNamespace(
            equity=1_000.0, margin=100.0,
            margin_free=900.0, margin_level=1_000.0,
        )

    def test_loss_cooldown_is_fail_closed_until_history_is_available(self):
        decision = self.risk_engine.evaluate_consecutive_losses(
            0, None, 2_000_000, False, settings()
        )
        self.assertFalse(decision.allowed)
        self.assertIn("histori", decision.reason)

    def test_loss_cooldown_activates_at_threshold_and_expires_from_latest_loss(self):
        active = self.risk_engine.evaluate_consecutive_losses(
            3, 1_000_000, 1_100_000, True, settings()
        )
        expired = self.risk_engine.evaluate_consecutive_losses(
            3, 1_000_000, 1_301_000, True, settings()
        )

        self.assertFalse(active.allowed)
        self.assertAlmostEqual(active.cooldown_remaining_sec, 200.0)
        self.assertTrue(expired.allowed)

    def test_loss_cooldown_can_be_disabled_for_legacy_behavior(self):
        decision = self.risk_engine.evaluate_consecutive_losses(
            7, None, 2_000_000, False,
            settings(consecutive_loss_limit=0),
        )
        self.assertTrue(decision.allowed)

    def test_portfolio_stop_risk_caps_candidate_and_fails_closed_on_missing_sl(self):
        open_risk = StopRisk("XAUUSD", 0, 0.02, 2_000.0, 1_900.0)

        def loss_at_stop(order_type, symbol, volume, entry, stop):
            return -volume * 100.0

        allowed = self.risk_engine.validate_order(
            self.account, "XAUUSD", 0, 0.05, 2_000.0, settings(),
            lambda *_: 100.0,
            open_position_risks=[open_risk], stop_loss=1_900.0,
            profit_calculator=loss_at_stop,
        )
        rejected = self.risk_engine.validate_order(
            self.account, "XAUUSD", 0, 0.07, 2_000.0, settings(),
            lambda *_: 100.0,
            open_position_risks=[open_risk], stop_loss=1_900.0,
            profit_calculator=loss_at_stop,
        )
        missing_stop = self.risk_engine.validate_order(
            self.account, "XAUUSD", 0, 0.01, 2_000.0, settings(),
            lambda *_: 100.0,
            open_position_risks=[open_risk], stop_loss=None,
            profit_calculator=loss_at_stop,
        )
        missing_open_stop = self.risk_engine.validate_order(
            self.account, "XAUUSD", 0, 0.01, 2_000.0, settings(),
            lambda *_: 100.0,
            open_position_risks=[
                StopRisk("XAUUSD", 0, 0.02, 2_000.0, 0.0)
            ],
            stop_loss=1_900.0, profit_calculator=loss_at_stop,
        )

        self.assertTrue(allowed.allowed)
        self.assertAlmostEqual(allowed.projected_portfolio_risk_pct, 0.7)
        self.assertFalse(rejected.allowed)
        self.assertIn("batas risiko portofolio", rejected.reason)
        self.assertFalse(missing_stop.allowed)
        self.assertFalse(missing_open_stop.allowed)

    def test_margin_guard_remains_active_when_portfolio_cap_is_disabled(self):
        decision = self.risk_engine.validate_order(
            self.account, "XAUUSD", 0, 0.1, 2_000.0,
            settings(max_portfolio_risk_pct=0.0, max_margin_usage_pct=15.0),
            lambda *_: 100.0,
        )
        self.assertFalse(decision.allowed)
        self.assertIn("margin", decision.reason)

    def test_new_risk_controls_have_legacy_safe_config_defaults(self):
        config = core.Config()
        core._validate_engine_settings(config)
        self.assertEqual(config.max_portfolio_risk_pct, 0.0)
        self.assertEqual(config.consecutive_loss_limit, 0)
        self.assertEqual(config.consecutive_loss_cooldown_sec, 300.0)

    def test_loss_streak_aggregates_partial_close_deals_and_skips_open_positions(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            analytics = PerformanceAnalyticsEngine(
                Path(temp_dir) / "analytics.sqlite3"
            )
            analytics.initialize()
            analytics.record_deals(
                123, "Demo", 77, "XAUUSD",
                [
                    self._deal(1, 101, 0, 100, commission=-1.0),
                    self._deal(2, 101, 1, 200, profit=-2.0),
                    self._deal(3, 101, 1, 300, profit=-2.0),
                    self._deal(4, 102, 0, 400),
                    self._deal(5, 102, 1, 500, profit=-3.0),
                    self._deal(6, 103, 0, 600),
                    self._deal(7, 103, 1, 700, profit=-10.0),
                ],
                {0}, {1},
            )

            restarted = PerformanceAnalyticsEngine(analytics.database_path)
            restarted.initialize()
            streak, latest = restarted.consecutive_loss_streak(
                123, "Demo", 77, "XAUUSD", {103}
            )

        self.assertEqual(streak, 2)
        self.assertEqual(latest, 500)

    def test_profitable_closed_position_breaks_loss_streak(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            analytics = PerformanceAnalyticsEngine(
                Path(temp_dir) / "analytics.sqlite3"
            )
            analytics.initialize()
            analytics.record_deals(
                123, "Demo", 77, "XAUUSD",
                [
                    self._deal(1, 101, 1, 100, profit=-2.0),
                    self._deal(2, 102, 1, 200, profit=1.0),
                ],
                {0}, {1},
            )
            streak, latest = analytics.consecutive_loss_streak(
                123, "Demo", 77, "XAUUSD"
            )

        self.assertEqual(streak, 0)
        self.assertIsNone(latest)

    def test_missing_position_id_fails_closed_for_loss_streak(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            analytics = PerformanceAnalyticsEngine(
                Path(temp_dir) / "analytics.sqlite3"
            )
            analytics.initialize()
            analytics.record_deals(
                123, "Demo", 77, "XAUUSD",
                [self._deal(1, 0, 1, 100, profit=-1.0)],
                {0}, {1},
            )
            with self.assertRaisesRegex(ValueError, "ID posisi"):
                analytics.consecutive_loss_streak(
                    123, "Demo", 77, "XAUUSD"
                )

    @staticmethod
    def _deal(ticket, position_id, entry, time_msc, profit=0.0,
              commission=0.0, magic=77):
        return SimpleNamespace(
            ticket=ticket, position_id=position_id, entry=entry,
            time_msc=time_msc, symbol="XAUUSD", magic=magic,
            order=ticket, volume=0.1, price=2_000.0, profit=profit,
            commission=commission, swap=0.0, fee=0.0,
        )


if __name__ == "__main__":
    unittest.main()

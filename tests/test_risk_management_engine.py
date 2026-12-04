import unittest
from types import SimpleNamespace

from engines.risk_management_engine import PositionRisk, RiskManagementEngine


def settings(**overrides):
    values = {
        "max_daily_loss": 50.0,
        "max_floating_loss": 25.0,
        "global_emergency_floating_loss": 0.0,
        "scalp_max_floating_loss": 0.0,
        "trend_max_floating_loss": 0.0,
        "max_drawdown_pct": 10.0,
        "drawdown_from_high_watermark": True,
        "max_trades_per_day": 3,
        "max_margin_usage_pct": 40.0,
        "min_margin_level_pct": 200.0,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class RiskManagementEngineTests(unittest.TestCase):
    def setUp(self):
        self.engine = RiskManagementEngine()
        self.account = SimpleNamespace(
            equity=900.0, margin=200.0, margin_free=700.0,
            margin_level=450.0,
        )

    def test_portfolio_limits_include_daily_floating_drawdown_and_trade_count(self):
        snapshot = self.engine.evaluate_portfolio(
            self.account, 1_000.0, 1_100.0, -30.0, 3, settings()
        )

        self.assertEqual(snapshot.daily_loss, 100.0)
        self.assertEqual(snapshot.floating_loss, 30.0)
        self.assertAlmostEqual(snapshot.drawdown_pct, 18.1818, places=3)
        self.assertTrue(snapshot.daily_loss_hit)
        self.assertTrue(snapshot.floating_loss_hit)
        self.assertTrue(snapshot.drawdown_hit)
        self.assertTrue(snapshot.daily_trades_hit)
        self.assertEqual(len(snapshot.blocking_reasons), 4)
        self.assertIn("batas rugi harian", snapshot.global_halt_reasons)

    def test_order_is_rejected_if_projected_margin_exceeds_limits(self):
        decision = self.engine.validate_order(
            self.account, "EURUSD", 0, 0.1, 1.1,
            settings(max_margin_usage_pct=30.0),
            lambda *_: 100.0,
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "batas penggunaan margin terlampaui")
        self.assertAlmostEqual(decision.projected_margin_usage_pct, 33.3333, places=3)

    def test_order_is_rejected_when_margin_estimate_is_unavailable(self):
        decision = self.engine.validate_order(
            self.account, "EURUSD", 0, 0.1, 1.1, settings(), lambda *_: None
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "estimasi margin MT5 tidak tersedia")

    def test_order_is_allowed_when_projected_margin_meets_limits(self):
        decision = self.engine.validate_order(
            self.account, "EURUSD", 0, 0.1, 1.1,
            settings(max_margin_usage_pct=40.0, min_margin_level_pct=300.0),
            lambda *_: 100.0,
        )

        self.assertTrue(decision.allowed)
        self.assertEqual(decision.reason, "risiko/margin disetujui")

    def test_trend_uses_its_planned_risk_not_the_legacy_scalp_limit(self):
        snapshot = self.engine.evaluate_portfolio(
            self.account, 900.0, 900.0, -20.0, 0,
            settings(max_floating_loss=15.0,
                     global_emergency_floating_loss=100.0),
            [PositionRisk(101, "TREND", -20.0, 30.0)],
        )

        self.assertFalse(snapshot.floating_loss_hit)
        self.assertFalse(snapshot.global_emergency_hit)
        self.assertEqual(snapshot.profile_risk_limits["TREND"], 30.0)
        self.assertEqual(snapshot.profile_floating_losses["TREND"], 20.0)

    def test_scalp_position_within_its_profile_risk_remains_managed(self):
        snapshot = self.engine.evaluate_portfolio(
            self.account, 900.0, 900.0, -5.0, 0,
            settings(max_floating_loss=15.0),
            [PositionRisk(106, "SCALP", -5.0, 10.0)],
        )

        self.assertFalse(snapshot.floating_loss_hit)
        self.assertFalse(snapshot.profile_risk_hits["SCALP"])
        self.assertEqual(snapshot.profile_close_tickets["SCALP"], [])

    def test_profile_loss_limit_and_initial_risk_overrun_are_detected(self):
        snapshot = self.engine.evaluate_portfolio(
            self.account, 900.0, 900.0, -16.0, 0,
            settings(max_floating_loss=15.0),
            [PositionRisk(102, "SCALP", -16.0, 10.0)],
        )

        self.assertTrue(snapshot.floating_loss_hit)
        self.assertTrue(snapshot.profile_risk_hits["SCALP"])
        self.assertEqual(snapshot.profile_risk_limits["SCALP"], 10.0)
        self.assertEqual(snapshot.profile_close_tickets["SCALP"], [102])
        self.assertEqual(snapshot.position_risk_breached_tickets, [102])

    def test_trend_position_over_its_risk_limit_is_marked_for_close(self):
        snapshot = self.engine.evaluate_portfolio(
            self.account, 900.0, 900.0, -31.0, 0,
            settings(max_floating_loss=15.0),
            [PositionRisk(107, "TREND", -31.0, 30.0)],
        )

        self.assertTrue(snapshot.profile_risk_hits["TREND"])
        self.assertEqual(snapshot.profile_close_tickets["TREND"], [107])
        self.assertIn("batas floating loss TREND",
                      snapshot.blocking_reasons)

    def test_invalid_position_risk_triggers_fail_safe_block(self):
        snapshot = self.engine.evaluate_portfolio(
            self.account, 900.0, 900.0, -1.0, 0,
            settings(trend_max_floating_loss=20.0),
            [PositionRisk(103, "TREND", -1.0, None)],
        )

        self.assertTrue(snapshot.floating_loss_hit)
        self.assertEqual(snapshot.floating_loss, 1.0)
        self.assertEqual(snapshot.profile_floating_losses["TREND"], 1.0)
        self.assertEqual(snapshot.invalid_position_risk_tickets, [103])
        self.assertIn("risiko posisi tidak valid #103",
                      snapshot.blocking_reasons)

    def test_profile_floating_loss_uses_gross_position_losses(self):
        snapshot = self.engine.evaluate_portfolio(
            self.account, 900.0, 900.0, 5.0, 0,
            settings(),
            [
                PositionRisk(104, "SCALP", 20.0, 30.0),
                PositionRisk(105, "TREND", -15.0, 30.0),
            ],
        )

        self.assertEqual(snapshot.floating_loss, 15.0)
        self.assertEqual(snapshot.profile_floating_losses["TREND"], 15.0)
        self.assertEqual(snapshot.profile_floating_losses["SCALP"], 0.0)

    def test_trend_profile_limit_is_independent_and_blocks_at_its_own_cap(self):
        snapshot = self.engine.evaluate_portfolio(
            self.account, 900.0, 900.0, -11.0, 0,
            settings(max_floating_loss=15.0,
                     global_emergency_floating_loss=100.0,
                     trend_max_floating_loss=10.0),
            [PositionRisk(108, "TREND", -11.0, 5.0)],
        )

        self.assertTrue(snapshot.profile_risk_hits["TREND"])
        self.assertFalse(snapshot.profile_risk_hits["SCALP"])
        self.assertEqual(snapshot.profile_risk_limits["TREND"], 10.0)
        self.assertEqual(snapshot.profile_close_tickets["TREND"], [108])
        self.assertFalse(snapshot.global_emergency_hit)

    def test_legacy_floating_limit_remains_global_emergency_fallback(self):
        legacy_settings = settings(max_floating_loss=20.0)
        del legacy_settings.global_emergency_floating_loss
        snapshot = self.engine.evaluate_portfolio(
            self.account, 900.0, 900.0, -21.0, 0,
            legacy_settings,
            [
                PositionRisk(109, "SCALP", -12.0, 30.0),
                PositionRisk(110, "TREND", -9.0, 30.0),
            ],
        )

        self.assertTrue(snapshot.global_emergency_hit)
        self.assertTrue(snapshot.floating_loss_hit)
        self.assertEqual(snapshot.global_emergency_limit, 20.0)
        self.assertEqual(
            snapshot.global_emergency_close_tickets, [109, 110]
        )
        self.assertIn("batas global emergency floating loss",
                      snapshot.blocking_reasons)

    def test_floating_loss_block_recovers_after_triggering_position_closes(self):
        settings_value = settings(
            max_floating_loss=0.0,
            global_emergency_floating_loss=20.0,
            trend_max_floating_loss=10.0,
        )
        active = self.engine.evaluate_portfolio(
            self.account, 900.0, 900.0, -12.0, 0, settings_value,
            [PositionRisk(111, "TREND", -12.0, 5.0)],
        )
        recovered = self.engine.evaluate_portfolio(
            self.account, 900.0, 900.0, 0.0, 0, settings_value, [],
        )

        self.assertTrue(active.profile_risk_hits["TREND"])
        self.assertTrue(active.floating_loss_hit)
        self.assertFalse(recovered.floating_loss_hit)
        self.assertFalse(recovered.global_emergency_hit)
        self.assertEqual(recovered.floating_loss, 0.0)
        self.assertEqual(recovered.profile_floating_losses["TREND"], 0.0)

    def test_daily_loss_halt_is_independent_of_floating_loss_recovery(self):
        floating_active = self.engine.evaluate_portfolio(
            self.account, 1_000.0, 1_000.0, -20.0, 0, settings(),
            [PositionRisk(112, "SCALP", -20.0, 10.0)],
        )
        floating_recovered = self.engine.evaluate_portfolio(
            self.account, 1_000.0, 1_000.0, 0.0, 0, settings(),
            [],
        )
        self.assertTrue(floating_active.daily_loss_hit)
        self.assertTrue(floating_active.floating_loss_hit)
        self.assertTrue(floating_recovered.daily_loss_hit)
        self.assertIn("batas rugi harian",
                      floating_recovered.global_halt_reasons)
        self.assertFalse(floating_recovered.floating_loss_hit)


if __name__ == "__main__":
    unittest.main()

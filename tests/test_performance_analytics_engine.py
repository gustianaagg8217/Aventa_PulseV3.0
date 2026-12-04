import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from engines.performance_analytics_engine import (
    PerformanceAnalyticsEngine,
)


class PerformanceAnalyticsEngineTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.engine = PerformanceAnalyticsEngine(
            Path(self.temp_dir.name) / "analytics.sqlite3"
        )
        self.engine.initialize()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_daily_risk_state_survives_restart_and_resets_at_new_day(self):
        state = self.engine.load_or_create_risk_state(
            123, "Demo", 77, "2026-11-25", 1_000.0
        )
        state = replace(
            state, high_water_equity=1_200.0, trades_today=4,
            halted=True, halt_reason="batas rugi harian",
        )
        self.engine.save_risk_state(123, "Demo", 77, state)

        restarted = PerformanceAnalyticsEngine(self.engine.database_path)
        restarted.initialize()
        restored = restarted.load_or_create_risk_state(
            123, "Demo", 77, "2026-11-25", 900.0
        )
        next_day = restarted.load_or_create_risk_state(
            123, "Demo", 77, "2026-11-26", 1_100.0
        )

        self.assertEqual(restored.day_start_equity, 1_000.0)
        self.assertEqual(restored.high_water_equity, 1_200.0)
        self.assertEqual(restored.trades_today, 4)
        self.assertTrue(restored.halted)
        self.assertEqual(next_day.day_start_equity, 1_100.0)
        self.assertEqual(next_day.high_water_equity, 1_200.0)
        self.assertEqual(next_day.trades_today, 0)
        self.assertFalse(next_day.halted)

    def test_deals_are_deduplicated_and_performance_metrics_are_aggregated(self):
        deals = [
            self._deal(1, entry=0, profit=0.0, commission=-1.0),
            self._deal(2, entry=1, profit=20.0, commission=-1.0),
            self._deal(3, entry=1, profit=-10.0, commission=-1.0),
            self._deal(4, entry=1, profit=500.0, commission=0.0, magic=99),
        ]
        inserted = self.engine.record_deals(
            123, "Demo", 77, "EURUSD", deals, {0}, {1, 2, 3}
        )
        duplicate_inserted = self.engine.record_deals(
            123, "Demo", 77, "EURUSD", deals[:3], {0}, {1, 2, 3}
        )

        self.assertEqual(inserted, 3)
        self.assertEqual(duplicate_inserted, 0)
        summary = self.engine.performance_summary(123, "Demo", 77, "EURUSD")
        self.assertEqual(summary["deal_count"], 3)
        self.assertEqual(summary["closed_deals"], 2)
        self.assertEqual(summary["winning_deals"], 1)
        self.assertEqual(summary["losing_deals"], 1)
        self.assertAlmostEqual(summary["win_rate_pct"], 50.0)
        self.assertAlmostEqual(summary["net_profit"], 7.0)
        self.assertAlmostEqual(summary["profit_factor"], 19.0 / 11.0)

    def test_equity_snapshots_track_peak_to_trough_drawdown(self):
        self._snapshot(1_000, 1_000.0)
        self._snapshot(2_000, 900.0)
        self._snapshot(3_000, 950.0)

        summary = self.engine.performance_summary(123, "Demo", 77, "EURUSD")

        self.assertAlmostEqual(summary["max_equity_drawdown_pct"], 10.0)

    def test_history_cursor_uses_overlap_for_safe_resynchronization(self):
        now_msc = 1_800_000_000_000
        initial = self.engine.history_start_msc(
            123, "Demo", 77, "EURUSD", now_msc
        )
        self.engine.save_history_cursor(
            123, "Demo", 77, "EURUSD", now_msc
        )
        resumed = self.engine.history_start_msc(
            123, "Demo", 77, "EURUSD", now_msc + 30_000
        )

        self.assertLess(initial, now_msc)
        self.assertEqual(resumed, now_msc - 5 * 60 * 1000)

    def test_daily_entry_count_counts_orders_not_partial_fill_deals(self):
        first_fill = self._deal(10, entry=0, profit=0.0, commission=0.0)
        second_fill = self._deal(11, entry=0, profit=0.0, commission=0.0)
        next_order = self._deal(12, entry=0, profit=0.0, commission=0.0)
        first_fill.order = second_fill.order = 500
        next_order.order = 501
        self.engine.record_deals(
            123, "Demo", 77, "EURUSD",
            [first_fill, second_fill, next_order], {0}, {1},
        )

        count = self.engine.entry_order_count_since(
            123, "Demo", 77, "EURUSD", 1_800_000_000_000
        )

        self.assertEqual(count, 2)

    def test_realized_daily_loss_is_net_and_filtered_by_strategy(self):
        losses = self._deal(20, entry=1, profit=-10.0, commission=-1.0)
        gains = self._deal(21, entry=1, profit=7.0, commission=-1.0)
        foreign = self._deal(
            22, entry=1, profit=-50.0, commission=0.0, magic=99
        )
        self.engine.record_deals(
            123, "Demo", 77, "EURUSD",
            [losses, gains, foreign], {0}, {1},
        )

        realized_loss = self.engine.realized_daily_loss_since(
            123, "Demo", 77, "EURUSD", 1_800_000_000_000
        )

        self.assertAlmostEqual(realized_loss, 5.0)

    def test_realized_daily_loss_survives_analytics_restart(self):
        loss = self._deal(30, entry=1, profit=-12.0, commission=-1.0)
        self.engine.record_deals(
            123, "Demo", 77, "EURUSD", [loss], {0}, {1}
        )
        restarted = PerformanceAnalyticsEngine(self.engine.database_path)
        restarted.initialize()

        realized_loss = restarted.realized_daily_loss_since(
            123, "Demo", 77, "EURUSD", 1_800_000_000_000
        )

        self.assertAlmostEqual(realized_loss, 13.0)

    @staticmethod
    def _deal(ticket, entry, profit, commission, magic=77):
        return SimpleNamespace(
            ticket=ticket, entry=entry, time_msc=1_800_000_000_000 + ticket,
            symbol="EURUSD", magic=magic, position_id=10, order=ticket,
            volume=0.1, price=1.1, profit=profit, commission=commission,
            swap=0.0, fee=0.0,
        )

    def _snapshot(self, at_msc, equity):
        self.engine.record_equity_snapshot(
            123, "Demo", 77, "EURUSD", at_msc, equity, equity, 0.0,
            0.0, 0.0, 0.0, 0,
        )


if __name__ == "__main__":
    unittest.main()

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from engines.intelligent_exit_engine import (
    IntelligentExitEngine,
    PositionATRRegistry,
)


def exit_settings(**overrides):
    values = {
        "max_hold_sec": 120,
        "exit_on_opposite_signal": False,
        "exit_on_reversal_warning": False,
        "be_atr_multiplier": 1.0,
        "trailing_start_atr_multiplier": 1.2,
        "trailing_distance_atr_multiplier": 0.8,
        "be_offset_points": 2,
        "trail_step_points": 5,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def position(side, sl):
    return SimpleNamespace(
        ticket=1001, identifier=1234, type=0 if side == "BUY" else 1,
        price_open=100.0, sl=sl, time_msc=999_000, volume=0.1,
    )


class IntelligentExitEngineTests(unittest.TestCase):
    def setUp(self):
        self.engine = IntelligentExitEngine()
        self.info = SimpleNamespace(point=0.01)
        self.tick = SimpleNamespace(time_msc=1_000_000)

    def test_atr_be_and_trailing_use_per_position_atr_without_widening(self):
        buy = self.engine.evaluate(
            position("BUY", 98.0), True, 102.0, 1.0, self.info, self.tick,
            exit_settings(), None, False, "BUY",
        )
        sell = self.engine.evaluate(
            position("SELL", 102.0), False, 98.0, 1.0, self.info, self.tick,
            exit_settings(), None, False, "SELL",
        )
        already_tighter = self.engine.evaluate(
            position("BUY", 101.5), True, 102.0, 1.0, self.info, self.tick,
            exit_settings(), None, False, "BUY",
        )

        self.assertAlmostEqual(buy.new_sl, 101.2)
        self.assertAlmostEqual(sell.new_sl, 98.8)
        self.assertTrue(buy.break_even_active and buy.trailing_active)
        self.assertIsNone(already_tighter.new_sl)

    def test_max_hold_opposite_signal_and_reversal_exit(self):
        p = position("BUY", 98.0)
        settings = exit_settings(exit_on_opposite_signal=True)
        opposite = self.engine.evaluate(
            p, True, 100.1, 1.0, self.info, self.tick, settings,
            "SELL", False, "BUY",
        )
        timed = self.engine.evaluate(
            p, True, 100.1, 1.0, self.info,
            SimpleNamespace(time_msc=1_200_000), exit_settings(),
            None, False, "BUY",
        )
        reversal = self.engine.evaluate(
            p, True, 100.1, 1.0, self.info, self.tick,
            exit_settings(exit_on_reversal_warning=True), None, True, "BUY",
        )

        self.assertEqual(opposite.close_reason, "opposite-signal")
        self.assertEqual(timed.close_reason, "time")
        self.assertEqual(reversal.close_reason, "market-reversal")

    def test_registry_matches_order_and_persists_open_atr(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "position-state.json"
            registry = PositionATRRegistry(path)
            registry.bind_account(123, "Demo")
            registry.register_open(
                SimpleNamespace(order=1234), "BUY", 0.25, 100.0, 999_000
            )
            opened = position("BUY", 98.0)
            values = registry.synchronize(
                [opened], set(), 0.5, 0.2, 1_000_000,
                lambda item: "BUY" if item.type == 0 else "SELL",
            )

            restored_registry = PositionATRRegistry(path)
            restored_registry.bind_account(123, "Demo")
            restored = restored_registry.synchronize(
                [opened], set(), 0.5, 0.2, 1_000_100,
                lambda item: "BUY" if item.type == 0 else "SELL",
            )
            context = restored_registry.context_for(opened)

        self.assertEqual(values[opened.ticket], 0.25)
        self.assertEqual(restored[opened.ticket], 0.25)
        self.assertEqual(context["profile"], "SCALP")

    def test_registry_persists_profile_and_initial_trade_risk(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "position-state.json"
            registry = PositionATRRegistry(path)
            registry.bind_account(123, "Demo")
            registry.register_open(
                SimpleNamespace(order=1234), "BUY", 0.25, 100.0, 999_000,
                profile="TREND", initial_sl=97.0, initial_tp=108.0,
                volume=0.1, initial_risk=3.0,
            )
            opened = position("BUY", 98.0)
            registry.synchronize(
                [opened], set(), 0.5, 0.2, 1_000_000,
                lambda item: "BUY" if item.type == 0 else "SELL",
            )

            restored = PositionATRRegistry(path)
            restored.bind_account(123, "Demo")
            restored.synchronize(
                [opened], set(), 0.5, 0.2, 1_000_100,
                lambda item: "BUY" if item.type == 0 else "SELL",
            )
            context = restored.context_for(opened)

        self.assertEqual(context["profile"], "TREND")
        self.assertEqual(context["initial_sl"], 97.0)
        self.assertEqual(context["initial_tp"], 108.0)
        self.assertEqual(context["volume"], 0.1)
        self.assertEqual(context["initial_risk"], 3.0)

    def test_registry_discards_context_when_account_identity_changes(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "position-state.json"
            registry = PositionATRRegistry(path)
            registry.bind_account(123, "Demo")
            registry.register_open(
                SimpleNamespace(order=1234), "BUY", 0.25, 100.0, 999_000,
                profile="TREND", initial_sl=97.0, volume=0.1,
                initial_risk=3.0,
            )
            opened = position("BUY", 98.0)
            registry.synchronize(
                [opened], set(), 0.5, 0.2, 1_000_000,
                lambda item: "BUY" if item.type == 0 else "SELL",
            )

            restored = PositionATRRegistry(path)
            restored.bind_account(456, "Other-Demo")

        self.assertIsNone(restored.context_for(opened))

    def test_registry_restores_context_by_stable_identifier_after_ticket_change(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "position-state.json"
            registry = PositionATRRegistry(path)
            registry.bind_account(123, "Demo")
            registry._position_atr[1001] = 0.25
            registry._position_contexts[1001] = {
                "profile": "TREND", "entry_price": 100.0,
                "initial_sl": 97.0, "initial_tp": 108.0,
                "volume": 0.1, "initial_risk": 3.0,
                "entry_time_msc": 999_000, "magic": 77,
                "symbol": "EURUSD",
            }
            registry._save()
            opened = position("BUY", 98.0)
            opened.ticket = 2002
            opened.identifier = 1001
            registry.synchronize(
                [opened], set(), 0.5, 0.2, 1_000_000,
                lambda item: "BUY" if item.type == 0 else "SELL",
            )
            context = registry.context_for(opened)

        self.assertEqual(context["profile"], "TREND")
        self.assertEqual(context["initial_risk"], 3.0)

    def test_registry_keeps_legacy_persisted_atr_when_profile_metadata_is_absent(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "position-state.json"
            path.write_text(
                '{"account":{"login":123,"server":"Demo"},'
                '"positions":{"1001":0.25},"pending":[]}',
                encoding="utf-8",
            )
            registry = PositionATRRegistry(path)
            registry.bind_account(123, "Demo")
            opened = position("BUY", 98.0)
            values = registry.synchronize(
                [opened], set(), 0.5, 0.2, 1_000_000,
                lambda item: "BUY" if item.type == 0 else "SELL",
            )

        self.assertEqual(values[opened.ticket], 0.25)
        self.assertIsNone(registry.context_for(opened))


if __name__ == "__main__":
    unittest.main()

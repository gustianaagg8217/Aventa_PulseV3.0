import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import aventa_pulse as core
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
        "adaptive_exit_by_regime": False,
        "trend_exit_atr_factor": 1.25,
        "risk_exit_atr_factor": 0.75,
        "exit_on_momentum_weakening": False,
        "momentum_weakening_min_profit_atr": 0.25,
        "partial_close_enabled": False,
        "partial_close_trigger_atr": 1.5,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def position():
    return SimpleNamespace(
        ticket=51, identifier=5051, type=0, symbol=core.CFG.symbol,
        magic=core.CFG.magic, price_open=100.0, sl=98.0, tp=105.0,
        time_msc=1_000_000, volume=0.1, profit=2.0, swap=0.0,
    )


class AdaptiveExitPhaseThreeTests(unittest.TestCase):
    def setUp(self):
        self.engine = IntelligentExitEngine()
        self.info = SimpleNamespace(
            point=0.01, trade_tick_size=0.01, trade_stops_level=0,
            volume_min=0.01, volume_max=10.0, volume_step=0.01, digits=2,
            filling_mode=2,
        )
        self.tick = SimpleNamespace(
            time_msc=1_001_000, bid=102.0, ask=102.02,
        )

    def test_regime_aware_trailing_gives_trend_more_room_than_risk_regime(self):
        settings = exit_settings(adaptive_exit_by_regime=True)
        p = position()
        with_trend = self.engine.evaluate(
            p, True, 104.0, 1.0, self.info, self.tick, settings,
            None, False, "BUY", "STRONG_TREND_UP",
        )
        with_risk = self.engine.evaluate(
            p, True, 104.0, 1.0, self.info, self.tick, settings,
            None, False, "BUY", "POTENTIAL_REVERSAL",
        )
        self.assertLess(with_trend.new_sl, with_risk.new_sl)

    def test_partial_close_triggers_once_and_is_persisted(self):
        p = position()
        settings = exit_settings(
            partial_close_enabled=True, partial_close_trigger_atr=1.5,
        )
        decision = self.engine.evaluate(
            p, True, 102.0, 1.0, self.info, self.tick, settings,
            None, False, "BUY",
        )
        already_handled = self.engine.evaluate(
            p, True, 102.0, 1.0, self.info, self.tick, settings,
            None, False, "BUY", partial_close_done=True,
        )
        self.assertTrue(decision.partial_close)
        self.assertFalse(already_handled.partial_close)

        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "position-state.json"
            registry = PositionATRRegistry(path)
            registry.mark_partial_close_handled(p)
            restored = PositionATRRegistry(path)
            self.assertTrue(restored.partial_close_handled(p))

    def test_partial_close_volume_obeys_broker_grid_and_minimum(self):
        self.assertAlmostEqual(
            core.partial_close_volume(self.info, 0.1, 0.5), 0.05
        )
        restrictive = SimpleNamespace(
            point=0.01, trade_tick_size=0.01, digits=2,
            trade_stops_level=0, volume_min=0.1,
            volume_max=1.0, volume_step=0.1,
        )
        with self.assertRaisesRegex(ValueError, "minimum broker"):
            core.partial_close_volume(restrictive, 0.15, 0.5)

    def test_partial_close_sends_and_verifies_only_requested_volume(self):
        p = position()
        fake_mt5 = SimpleNamespace(
            POSITION_TYPE_BUY=0, POSITION_TYPE_SELL=1,
            ORDER_TYPE_BUY=0, ORDER_TYPE_SELL=1,
            TRADE_ACTION_DEAL=1,
            ORDER_FILLING_IOC=1, ORDER_FILLING_FOK=2,
            ORDER_FILLING_RETURN=3,
            ORDER_TIME_GTC=0,
            TRADE_RETCODE_POSITION_CLOSED=10036,
            positions_get=lambda symbol: [
                SimpleNamespace(ticket=p.ticket, volume=0.05)
            ],
        )
        result = SimpleNamespace(
            retcode=10009, order=1, deal=2, price=102.0, volume=0.05
        )
        with (
            patch("aventa_pulse.mt5", fake_mt5),
            patch("aventa_pulse.send", return_value=result) as send,
            patch("aventa_pulse._realized_deal_profit", return_value=1.0),
        ):
            closed = core.close_position(
                p, self.info, self.tick, "partial-profit", volume=0.05
            )
        self.assertTrue(closed)
        self.assertEqual(send.call_args.args[0]["volume"], 0.05)

    def test_partial_close_rejects_unexpected_full_position_disappearance(self):
        p = position()
        fake_mt5 = SimpleNamespace(
            POSITION_TYPE_BUY=0, POSITION_TYPE_SELL=1,
            ORDER_TYPE_BUY=0, ORDER_TYPE_SELL=1,
            TRADE_ACTION_DEAL=1,
            ORDER_FILLING_IOC=1, ORDER_FILLING_FOK=2,
            ORDER_FILLING_RETURN=3,
            ORDER_TIME_GTC=0,
            TRADE_RETCODE_POSITION_CLOSED=10036,
            positions_get=lambda symbol: [],
        )
        result = SimpleNamespace(
            retcode=10009, order=1, deal=2, price=102.0, volume=0.05
        )
        with (
            patch("aventa_pulse.mt5", fake_mt5),
            patch("aventa_pulse.send", return_value=result),
            patch("aventa_pulse._record_uncertain_order") as guard,
        ):
            closed = core.close_position(
                p, self.info, self.tick, "partial-profit", volume=0.05
            )
        self.assertFalse(closed)
        guard.assert_called_once()

    def test_sl_modification_respects_broker_freeze_distance(self):
        p = position()
        info = SimpleNamespace(
            **vars(self.info), trade_freeze_level=10,
        )
        tick = SimpleNamespace(bid=100.1, ask=100.12)
        fake_mt5 = SimpleNamespace(
            POSITION_TYPE_BUY=0, POSITION_TYPE_SELL=1,
            order_send=Mock(),
        )
        with patch("aventa_pulse.mt5", fake_mt5):
            modified = core.modify_sl(p, 100.05, info, tick)
        self.assertFalse(modified)
        fake_mt5.order_send.assert_not_called()

    def test_momentum_weakening_exit_requires_configured_profit_threshold(self):
        settings = exit_settings(
            exit_on_momentum_weakening=True,
            momentum_weakening_min_profit_atr=0.5,
        )
        p = position()
        below_threshold = self.engine.evaluate(
            p, True, 100.25, 1.0, self.info, self.tick, settings,
            None, False, "BUY", momentum_acceleration_state="DECELERATING",
        )
        above_threshold = self.engine.evaluate(
            p, True, 100.5, 1.0, self.info, self.tick, settings,
            None, False, "BUY", momentum_acceleration_state="DECELERATING",
        )
        self.assertIsNone(below_threshold.close_reason)
        self.assertEqual(above_threshold.close_reason, "momentum-weakening")

    def test_legacy_config_loads_with_safe_exit_defaults(self):
        config = core.Config()
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "legacy-config.json"
            path.write_text(json.dumps({"symbol": "EURUSD"}), encoding="utf-8")
            with patch.object(core, "CONFIG_FILE", path):
                core.load_config(config)
        self.assertEqual(config.symbol, "EURUSD")
        self.assertFalse(config.adaptive_exit_by_regime)
        self.assertFalse(config.partial_close_enabled)
        core._validate_engine_settings(config)

    def test_manager_does_not_modify_sl_on_partial_close_tick(self):
        p = position()
        with tempfile.TemporaryDirectory() as temp_dir:
            registry = PositionATRRegistry(
                Path(temp_dir) / "position-state.json"
            )
            with (
                patch.object(core.CFG, "partial_close_enabled", True),
                patch.object(core.CFG, "partial_close_trigger_atr", 1.5),
                patch.object(core.CFG, "partial_close_fraction", 0.5),
                patch("aventa_pulse.close_position", return_value=True) as close,
                patch("aventa_pulse.modify_sl") as modify,
            ):
                states = core.manage_positions(
                    self.info, self.tick, [p], set(), atr_value=1.0,
                    partial_close_registry=registry,
                )
        self.assertEqual(close.call_args.kwargs["volume"], 0.05)
        modify.assert_not_called()
        self.assertTrue(states[p.ticket]["partial_close_handled"])


if __name__ == "__main__":
    unittest.main()

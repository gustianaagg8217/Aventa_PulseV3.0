import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import aventa_pulse as core


def symbol_info(**overrides):
    values = {
        "point": 0.01,
        "digits": 2,
        "trade_tick_size": 0.05,
        "trade_tick_value": 1.0,
        "trade_stops_level": 10,
        "volume_min": 0.10,
        "volume_max": 5.0,
        "volume_step": 0.10,
        "filling_mode": 0,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def rates_for_atr():
    return [
        {"time": 1, "high": 2.0, "low": 0.0, "close": 1.0},
        {"time": 2, "high": 3.0, "low": 1.0, "close": 2.0},
        {"time": 3, "high": 4.0, "low": 2.0, "close": 3.0},
    ]


class MT5ExecutionValidationTests(unittest.TestCase):
    def setUp(self):
        self.original_mt5 = core.mt5
        self.original_send = core.send
        self.original_close_position = core.close_position
        self.original_config_file = core.CONFIG_FILE
        self.original_execution_guard_file = core.EXECUTION_GUARD_FILE
        self.original_execution_guard = core.EXECUTION_GUARD
        self.original_guard_loaded = core._EXECUTION_GUARD_LOADED
        self.original_sl_attempts = core.SL_MODIFICATION_ATTEMPTS
        self.original_sl_retry_after = core.SL_MODIFICATION_RETRY_AFTER
        self.original_entry_latencies = list(core.ENTRY_ORDER_LATENCIES)
        self.original_close_latencies = list(core.CLOSE_ORDER_LATENCIES)
        self.original_last_order_seconds = core.LAST_ORDER_SECONDS
        self.original_entry_pause_until = core._ENTRY_PAUSE_UNTIL
        core.SL_MODIFICATION_ATTEMPTS = {}
        core.SL_MODIFICATION_RETRY_AFTER = {}
        core.ENTRY_ORDER_LATENCIES.clear()
        core.CLOSE_ORDER_LATENCIES.clear()
        core.LAST_ORDER_SECONDS = 0.0
        core._ENTRY_PAUSE_UNTIL = 0.0
        self.guard_temp_dir = tempfile.TemporaryDirectory()
        core.EXECUTION_GUARD_FILE = Path(self.guard_temp_dir.name) / "guard.json"
        core.EXECUTION_GUARD = None
        core._EXECUTION_GUARD_LOADED = False
        self.config = {
            "symbol": core.CFG.symbol,
            "allow_live_trading": core.CFG.allow_live_trading,
            "use_risk_pct": core.CFG.use_risk_pct,
            "fixed_lot": core.CFG.fixed_lot,
            "risk_pct": core.CFG.risk_pct,
            "sl_atr_multiplier": core.CFG.sl_atr_multiplier,
            "tp_atr_multiplier": core.CFG.tp_atr_multiplier,
            "atr_timeframe": core.CFG.atr_timeframe,
            "close_all_profit": core.CFG.close_all_profit,
            "broker_utc_offset_hours": core.CFG.broker_utc_offset_hours,
            "session_start_hour": core.CFG.session_start_hour,
            "session_end_hour": core.CFG.session_end_hour,
            "slow_order_warn_sec": core.CFG.slow_order_warn_sec,
            "slow_order_pause_sec": core.CFG.slow_order_pause_sec,
            "hybrid_enabled": core.CFG.hybrid_enabled,
            "hybrid_sl_atr_multiplier": core.CFG.hybrid_sl_atr_multiplier,
            "hybrid_max_hold_sec": core.CFG.hybrid_max_hold_sec,
            "hybrid_be_atr_multiplier": core.CFG.hybrid_be_atr_multiplier,
            "hybrid_trailing_start_atr_multiplier":
                core.CFG.hybrid_trailing_start_atr_multiplier,
            "hybrid_trailing_distance_atr_multiplier":
                core.CFG.hybrid_trailing_distance_atr_multiplier,
        }

    def tearDown(self):
        core.mt5 = self.original_mt5
        core.send = self.original_send
        core.close_position = self.original_close_position
        core.CONFIG_FILE = self.original_config_file
        core.EXECUTION_GUARD_FILE = self.original_execution_guard_file
        core.EXECUTION_GUARD = self.original_execution_guard
        core._EXECUTION_GUARD_LOADED = self.original_guard_loaded
        core.SL_MODIFICATION_ATTEMPTS = self.original_sl_attempts
        core.SL_MODIFICATION_RETRY_AFTER = self.original_sl_retry_after
        core.ENTRY_ORDER_LATENCIES.clear()
        core.ENTRY_ORDER_LATENCIES.extend(self.original_entry_latencies)
        core.CLOSE_ORDER_LATENCIES.clear()
        core.CLOSE_ORDER_LATENCIES.extend(self.original_close_latencies)
        core.LAST_ORDER_SECONDS = self.original_last_order_seconds
        core._ENTRY_PAUSE_UNTIL = self.original_entry_pause_until
        self.guard_temp_dir.cleanup()
        for key, value in self.config.items():
            setattr(core.CFG, key, value)

    def test_volume_is_floored_to_step_and_never_raised_to_broker_minimum(self):
        info = symbol_info(volume_min=0.25, volume_max=2.0, volume_step=0.25)

        self.assertEqual(core.norm_lot(info, 1.13), 1.0)
        self.assertEqual(core.norm_lot(info, 9.0), 2.0)
        with self.assertRaisesRegex(ValueError, "di bawah minimum broker"):
            core.norm_lot(info, 0.24)

    def test_volume_step_grid_is_anchored_at_broker_minimum(self):
        info = symbol_info(volume_min=0.15, volume_max=0.95, volume_step=0.10)

        self.assertEqual(core.norm_lot(info, 0.24), 0.15)
        self.assertEqual(core.norm_lot(info, 0.29), 0.25)
        self.assertEqual(core.norm_lot(info, 2.0), 0.95)

    def test_risk_sizing_rejects_minimum_volume_that_exceeds_risk_budget(self):
        core.CFG.use_risk_pct = True
        core.CFG.risk_pct = 0.1
        core.CFG.symbol = "EURUSD"
        core.mt5 = SimpleNamespace(
            account_info=lambda: SimpleNamespace(equity=1_000.0),
            order_calc_profit=lambda *_: -100.0,
        )

        with self.assertRaisesRegex(ValueError, "di bawah minimum broker"):
            core.calc_lot(
                symbol_info(volume_min=0.10, volume_step=0.10),
                1.0, 1.1, 1.0, 0,
            )

    def test_risk_sizing_requires_mt5_loss_calculation_and_uses_actual_prices(self):
        calls = []
        core.CFG.use_risk_pct = True
        core.CFG.risk_pct = 0.5
        core.CFG.symbol = "EURUSD"
        core.mt5 = SimpleNamespace(
            account_info=lambda: SimpleNamespace(equity=1_000.0),
            order_calc_profit=lambda *args: calls.append(args) or -200.0,
        )

        volume = core.calc_lot(
            symbol_info(volume_min=0.01, volume_step=0.01),
            1.0, 100.0, 99.0, 0,
        )

        self.assertEqual(calls, [(0, "EURUSD", 1.0, 100.0, 99.0)])
        self.assertEqual(volume, 0.02)
        self.assertLessEqual(volume * 200.0, 5.0)

    def test_risk_sizing_fails_closed_when_mt5_calculation_is_unavailable(self):
        core.CFG.use_risk_pct = True
        core.CFG.risk_pct = 0.5
        core.mt5 = SimpleNamespace(
            account_info=lambda: SimpleNamespace(equity=1_000.0),
            order_calc_profit=None,
        )

        with self.assertRaisesRegex(ValueError, "order_calc_profit"):
            core.calc_lot(
                symbol_info(trade_tick_value=1.0),
                1.0, 100.0, 99.0, 0,
            )

    def test_atr_uses_closed_rates_for_requested_symbol_and_timeframe(self):
        calls = []

        def copy_rates(symbol, timeframe, start_pos, count):
            calls.append((symbol, timeframe, start_pos, count))
            return rates_for_atr()

        core.mt5 = SimpleNamespace(copy_rates_from_pos=copy_rates)

        atr = core.calculate_atr("EURUSD", "M5", 2)

        self.assertAlmostEqual(atr, 2.0)
        self.assertEqual(calls, [
            ("EURUSD", core.ATR_TIMEFRAMES["M5"], 1, 102),
        ])

    def test_server_offset_drives_session_time_and_crosses_utc_day(self):
        core.CFG.broker_utc_offset_hours = 2
        core.CFG.session_start_hour = 0
        core.CFG.session_end_hour = 2
        tick = SimpleNamespace(
            time=datetime(2024, 1, 1, 23, tzinfo=timezone.utc).timestamp()
        )

        self.assertTrue(core.in_session(tick))
        self.assertEqual(core.broker_datetime(tick.time).date().isoformat(),
                         "2024-01-02")

    def test_positions_get_failure_is_not_treated_as_no_open_positions(self):
        core.mt5 = SimpleNamespace(
            positions_get=lambda **_: None,
            last_error=lambda: (1, "offline"),
        )

        with self.assertRaisesRegex(RuntimeError, "positions_get.*offline"):
            core.my_positions()

    def test_positions_snapshot_excludes_manual_and_other_magic_positions(self):
        owned = SimpleNamespace(ticket=9, magic=core.CFG.magic)
        foreign = SimpleNamespace(ticket=10, magic=core.CFG.magic + 1)
        core.mt5 = SimpleNamespace(
            positions_get=lambda **_: [owned, foreign],
        )

        self.assertEqual(core.my_positions(), [owned])

    def test_temporary_halt_can_recover_but_global_halt_cannot(self):
        self.assertTrue(core._is_temporary_risk_halt("batas floating loss"))
        self.assertTrue(core._is_temporary_risk_halt(
            "batas global emergency floating loss"
        ))
        self.assertTrue(core._is_temporary_risk_halt(
            "batas trades/hari, batas floating loss TREND"
        ))
        self.assertFalse(core._is_temporary_risk_halt(
            "batas rugi harian, batas floating loss"
        ))

    def test_open_trend_profile_keeps_trend_exit_settings_when_hybrid_is_off(self):
        core.CFG.hybrid_enabled = False
        core.CFG.hybrid_max_hold_sec = 240
        core.CFG.hybrid_be_atr_multiplier = 1.4
        core.CFG.hybrid_sl_atr_multiplier = 2.5

        trend_exit = core.exit_settings_for(core.PROFILE_TREND)

        self.assertEqual(trend_exit.max_hold_sec, 240)
        self.assertEqual(trend_exit.be_atr_multiplier, 1.4)
        self.assertEqual(core.profile_sl_multiplier(core.PROFILE_TREND), 2.5)

    def test_initial_monetary_risk_uses_mt5_profit_conversion(self):
        calls = []

        def order_calc_profit(order_type, symbol, volume, entry, stop):
            calls.append((order_type, symbol, volume, entry, stop))
            return -37.5

        core.mt5 = SimpleNamespace(
            ORDER_TYPE_BUY=0, ORDER_TYPE_SELL=1,
            order_calc_profit=order_calc_profit,
        )

        risk = core._estimate_monetary_risk(
            "BUY", "XAUUSD", 0.2, 2_000.0, 1_990.0
        )

        self.assertEqual(risk, 37.5)
        self.assertEqual(calls, [(0, "XAUUSD", 0.2, 2_000.0, 1_990.0)])

    def test_persisted_initial_risk_scales_to_current_position_volume(self):
        engine = core.PulseEngine(core.SharedState())
        position = SimpleNamespace(
            ticket=91, identifier=191, magic=core.CFG.magic,
            symbol=core.CFG.symbol, volume=0.05, type=0,
        )
        engine.position_atr_registry = SimpleNamespace(
            context_for=lambda _: {
                "profile": core.PROFILE_TREND,
                "magic": core.CFG.magic,
                "symbol": core.CFG.symbol,
                "initial_risk": 20.0,
                "volume": 0.1,
            }
        )

        self.assertEqual(engine._position_initial_risk(position), 10.0)

    def test_persisted_trend_profile_is_not_reclassified_when_hybrid_is_off(self):
        core.CFG.hybrid_enabled = False
        engine = core.PulseEngine(core.SharedState())
        position = SimpleNamespace(
            ticket=91, identifier=191, magic=core.CFG.magic,
            symbol=core.CFG.symbol, comment=core.CFG.comment,
        )
        engine.position_atr_registry = SimpleNamespace(
            context_for=lambda _: {
                "profile": core.PROFILE_TREND,
                "magic": core.CFG.magic,
                "symbol": core.CFG.symbol,
            }
        )

        self.assertEqual(engine._profile_of(position), core.PROFILE_TREND)

    def test_positions_snapshot_failure_reconnects_before_returning_positions(self):
        position = SimpleNamespace(ticket=9, magic=core.CFG.magic)
        calls = []

        def positions_get(**_):
            calls.append(1)
            return None if len(calls) == 1 else [position]

        core.mt5 = SimpleNamespace(
            positions_get=positions_get,
            last_error=lambda: (1, "offline"),
        )
        engine = core.PulseEngine(core.SharedState())
        self.assertFalse(engine.daemon)
        expected_info = symbol_info()
        engine._reconnect = lambda *_: expected_info

        info, positions = engine._positions_or_reconnect(123, "DEMO-SERVER")

        self.assertIs(info, expected_info)
        self.assertEqual(positions, [position])
        self.assertEqual(len(calls), 2)

    def test_engine_shutdown_runs_after_loop_and_preserves_error_status(self):
        events = []
        shared = core.SharedState()
        engine = core.PulseEngine(shared)
        engine._loop = lambda *_: events.append("loop")
        core.connect = lambda: SimpleNamespace(login=123, server="DEMO")
        core.mt5 = SimpleNamespace(shutdown=lambda: events.append("shutdown"))

        engine.run()

        self.assertEqual(events, ["loop", "shutdown"])
        self.assertEqual(shared.snapshot()["status"], "STOPPED")

    def test_connect_shuts_down_and_rejects_non_demo_account(self):
        shutdowns = []
        core.mt5 = SimpleNamespace(
            initialize=lambda **_: True,
            symbol_select=lambda *_: True,
            terminal_info=lambda: SimpleNamespace(connected=True),
            account_info=lambda: SimpleNamespace(trade_mode=2),
            ACCOUNT_TRADE_MODE_DEMO=0,
            ACCOUNT_TRADE_MODE_REAL=2,
            shutdown=lambda: shutdowns.append(True),
        )

        with self.assertRaisesRegex(PermissionError, "Mode akun tidak diizinkan"):
            core.connect()

        self.assertEqual(shutdowns, [True])

    def test_connect_allows_real_account_only_when_explicitly_enabled(self):
        core.CFG.allow_live_trading = True
        core.mt5 = SimpleNamespace(
            initialize=lambda **_: True,
            symbol_select=lambda *_: True,
            terminal_info=lambda: SimpleNamespace(connected=True),
            account_info=lambda: SimpleNamespace(
                trade_mode=2, login=123, server="LIVE", balance=1000.0,
                equity=1000.0,
            ),
            ACCOUNT_TRADE_MODE_DEMO=0,
            ACCOUNT_TRADE_MODE_REAL=2,
            shutdown=lambda: None,
        )

        with self.assertLogs("hft", level="INFO") as logs:
            account = core.connect()

        self.assertEqual(account.trade_mode, core.mt5.ACCOUNT_TRADE_MODE_REAL)
        self.assertTrue(any(
            "Broker trade_mode=REAL" in message
            and "app_allow_live_trading=True" in message
            for message in logs.output
        ))
        self.assertTrue(core.CFG.allow_live_trading)

    def test_connect_logs_actual_account_mode_when_live_account_is_rejected(self):
        core.CFG.allow_live_trading = False
        core.mt5 = SimpleNamespace(
            initialize=lambda **_: True,
            symbol_select=lambda *_: True,
            terminal_info=lambda: SimpleNamespace(connected=True),
            account_info=lambda: SimpleNamespace(
                trade_mode=2, login=123, server="LIVE", balance=1000.0,
                equity=1000.0,
            ),
            ACCOUNT_TRADE_MODE_DEMO=0,
            ACCOUNT_TRADE_MODE_REAL=2,
            shutdown=lambda: None,
        )

        with self.assertLogs("hft", level="INFO") as logs:
            with self.assertRaises(PermissionError):
                core.connect()

        self.assertTrue(any(
            "Broker trade_mode=REAL" in message
            and "app_allow_live_trading=False" in message
            for message in logs.output
        ))
        self.assertFalse(core.CFG.allow_live_trading)

    def test_open_buy_and_sell_use_normalized_atr_stops_and_reward_floor(self):
        requests = []

        def fake_send(request, _reprice):
            requests.append(dict(request))
            return SimpleNamespace(
                price=request["price"], volume=request["volume"],
                order=101, deal=201, retcode=10009, comment="done",
            )

        core.CFG.use_risk_pct = False
        core.CFG.fixed_lot = 0.2
        core.CFG.symbol = "EURUSD"
        core.CFG.sl_atr_multiplier = 1.5
        core.CFG.tp_atr_multiplier = 2.0
        core.mt5 = SimpleNamespace(
            ACCOUNT_TRADE_MODE_DEMO=0,
            account_info=lambda: SimpleNamespace(trade_mode=0),
            ORDER_TYPE_BUY=0, ORDER_TYPE_SELL=1, TRADE_ACTION_DEAL=1,
            ORDER_TIME_GTC=0, ORDER_FILLING_RETURN=2,
            ORDER_FILLING_IOC=1, ORDER_FILLING_FOK=0,
        )
        core.send = fake_send
        info = symbol_info()
        tick = SimpleNamespace(
            bid=100.00, ask=100.02, time_msc=1_800_000_000_000
        )

        self.assertTrue(core.open_trade("BUY", info, tick, 0.5))
        self.assertTrue(core.open_trade("SELL", info, tick, 0.5))

        buy, sell = requests
        self.assertLess(buy["sl"], buy["price"])
        self.assertGreater(buy["tp"], buy["price"])
        self.assertGreater(sell["sl"], sell["price"])
        self.assertLess(sell["tp"], sell["price"])
        stop_gap = info.trade_stops_level * info.point
        self.assertGreaterEqual(tick.bid - buy["sl"], stop_gap)
        self.assertGreaterEqual(buy["tp"] - tick.ask, stop_gap)
        self.assertGreaterEqual(sell["sl"] - tick.ask, stop_gap)
        self.assertGreaterEqual(tick.bid - sell["tp"], stop_gap)
        for request in requests:
            risk = abs(request["price"] - request["sl"])
            reward = abs(request["tp"] - request["price"])
            self.assertGreaterEqual(
                reward + 1e-9, risk * core.MIN_RISK_REWARD
            )
            for name in ("sl", "tp"):
                self.assertAlmostEqual(
                    request[name] / info.trade_tick_size,
                    round(request[name] / info.trade_tick_size),
                )

    def test_open_trade_rejects_invalid_atr_without_sending_order(self):
        core.CFG.use_risk_pct = False
        core.CFG.fixed_lot = 0.2
        core.CFG.symbol = "EURUSD"
        core.mt5 = SimpleNamespace()
        requests = []
        core.send = lambda request, _reprice: requests.append(request)

        self.assertFalse(core.open_trade(
            "BUY", symbol_info(),
            SimpleNamespace(bid=100.0, ask=100.02, time_msc=1_800_000_000_000),
            0.0,
        ))
        self.assertEqual(requests, [])

    def test_open_trade_rejects_non_demo_account_without_sending_order(self):
        core.CFG.use_risk_pct = False
        core.CFG.fixed_lot = 0.2
        core.CFG.symbol = "EURUSD"
        core.mt5 = SimpleNamespace(
            ACCOUNT_TRADE_MODE_DEMO=0,
            account_info=lambda: SimpleNamespace(trade_mode=2),
        )
        requests = []
        core.send = lambda request, _reprice: requests.append(request)

        self.assertFalse(core.open_trade(
            "BUY", symbol_info(),
            SimpleNamespace(bid=100.0, ask=100.02, time_msc=1_800_000_000_000),
            0.5,
        ))
        self.assertEqual(requests, [])

    def test_open_trade_allows_real_account_when_explicitly_enabled(self):
        core.CFG.allow_live_trading = True
        core.CFG.use_risk_pct = False
        core.CFG.fixed_lot = 0.2
        core.CFG.symbol = "EURUSD"
        core.mt5 = SimpleNamespace(
            ACCOUNT_TRADE_MODE_DEMO=0,
            ACCOUNT_TRADE_MODE_REAL=2,
            account_info=lambda: SimpleNamespace(trade_mode=2),
            ORDER_TYPE_BUY=0, ORDER_TYPE_SELL=1, TRADE_ACTION_DEAL=1,
            ORDER_TIME_GTC=0, ORDER_FILLING_RETURN=2,
            ORDER_FILLING_IOC=1, ORDER_FILLING_FOK=0,
        )
        core.send = lambda request, _reprice: SimpleNamespace(
            price=request["price"], volume=request["volume"],
            order=101, deal=201, retcode=10009, comment="done",
        )

        self.assertTrue(core.open_trade(
            "BUY", symbol_info(),
            SimpleNamespace(bid=100.00, ask=100.02, time_msc=1_800_000_000_000),
            0.5,
        ))

    def test_partial_fill_is_not_retried(self):
        calls = []
        core.CFG.symbol = "EURUSD"
        core.mt5 = SimpleNamespace(
            TRADE_ACTION_DEAL=1, ORDER_TYPE_BUY=0, ORDER_TYPE_SELL=1,
            TRADE_RETCODE_DONE=10009,
            TRADE_RETCODE_DONE_PARTIAL=10010,
            TRADE_RETCODE_REQUOTE=10004,
            TRADE_RETCODE_PRICE_CHANGED=10020,
            TRADE_RETCODE_PRICE_OFF=10021,
            order_send=lambda request: calls.append(request) or SimpleNamespace(
                retcode=10010, order=1, deal=2, volume=0.1, comment="partial",
            ),
        )

        result = core.send({
            "action": 1, "symbol": "EURUSD", "volume": 0.2,
            "type": 0, "price": 1.1, "magic": core.CFG.magic,
        })

        self.assertEqual(result.retcode, 10010)
        self.assertEqual(len(calls), 1)

    def test_ambiguous_order_is_persisted_and_blocks_following_entries(self):
        calls = []
        core.CFG.symbol = "EURUSD"
        core.mt5 = SimpleNamespace(
            TRADE_ACTION_DEAL=1, ORDER_TYPE_BUY=0, ORDER_TYPE_SELL=1,
            order_send=lambda request: calls.append(request) or None,
            last_error=lambda: (10031, "connection lost"),
        )
        request = {
            "action": 1, "symbol": "EURUSD", "volume": 0.1,
            "type": 0, "price": 1.1, "magic": core.CFG.magic,
        }

        self.assertIsNone(core.send(request))
        self.assertEqual(len(calls), 1)
        self.assertIsNotNone(core.execution_guard_status())
        self.assertTrue(core.EXECUTION_GUARD_FILE.exists())
        core.EXECUTION_GUARD = None
        core._EXECUTION_GUARD_LOADED = False
        self.assertIsNotNone(core.execution_guard_status())
        self.assertFalse(core.open_trade(
            "BUY", symbol_info(),
            SimpleNamespace(bid=1.0, ask=1.01, time_msc=1_800_000_000_000),
            0.1,
        ))
        core.clear_execution_guard()
        self.assertIsNone(core.execution_guard_status())

    def test_sl_modification_is_validated_verified_and_not_resent_immediately(self):
        requests = []
        core.CFG.symbol = "EURUSD"
        p = SimpleNamespace(
            ticket=42, symbol="EURUSD", type=0, magic=core.CFG.magic,
            price_open=100.0, sl=99.0, tp=105.0, profit=1.0,
        )
        current = SimpleNamespace(ticket=42, sl=101.0)
        core.mt5 = SimpleNamespace(
            POSITION_TYPE_BUY=0, POSITION_TYPE_SELL=1,
            TRADE_ACTION_SLTP=6, TRADE_RETCODE_DONE=10009,
            order_send=lambda request: requests.append(request)
            or SimpleNamespace(retcode=10009, order=1, comment="done"),
            positions_get=lambda **_: [current],
        )
        tick = SimpleNamespace(bid=102.0, ask=102.02)

        self.assertTrue(core.modify_sl(p, 101.0, symbol_info(), tick))
        self.assertFalse(core.modify_sl(p, 101.0, symbol_info(), tick))
        self.assertEqual(len(requests), 1)

    def test_sl_modification_rejects_wider_risk_and_invalid_stop_distance(self):
        core.CFG.symbol = "EURUSD"
        p = SimpleNamespace(
            ticket=42, symbol="EURUSD", type=0, magic=core.CFG.magic,
            price_open=100.0, sl=101.0, tp=105.0,
        )
        core.mt5 = SimpleNamespace(POSITION_TYPE_BUY=0, POSITION_TYPE_SELL=1)
        tick = SimpleNamespace(bid=102.0, ask=102.02)

        self.assertFalse(core.modify_sl(p, 100.5, symbol_info(), tick))
        self.assertFalse(core.modify_sl(p, 101.95, symbol_info(), tick))

    def test_sl_position_closed_retcode_is_confirmed_and_not_logged_as_error(self):
        core.CFG.symbol = "EURUSD"
        p = SimpleNamespace(
            ticket=42, symbol="EURUSD", type=0, magic=core.CFG.magic,
            price_open=100.0, sl=99.0, tp=105.0,
        )
        core.mt5 = SimpleNamespace(
            POSITION_TYPE_BUY=0, POSITION_TYPE_SELL=1,
            TRADE_ACTION_SLTP=6, TRADE_RETCODE_DONE=10009,
            TRADE_RETCODE_POSITION_CLOSED=10036,
            order_send=lambda _: SimpleNamespace(
                retcode=10036, order=0, comment="Position doesn't exist",
            ),
            positions_get=lambda **_: [],
        )
        tick = SimpleNamespace(bid=102.0, ask=102.02)

        with self.assertLogs("hft", level="INFO") as captured:
            self.assertFalse(core.modify_sl(p, 101.0, symbol_info(), tick))

        self.assertTrue(any("posisi sudah tertutup" in line
                            for line in captured.output))
        self.assertFalse(any("ERROR" in line for line in captured.output))
        self.assertNotIn(p.ticket, core.SL_MODIFICATION_ATTEMPTS)
        self.assertNotIn(p.ticket, core.SL_MODIFICATION_RETRY_AFTER)

    def test_frozen_sl_modification_is_throttled_and_position_is_refreshed(self):
        calls = []
        p = SimpleNamespace(
            ticket=42, symbol="EURUSD", type=0, magic=core.CFG.magic,
            price_open=100.0, sl=99.0, tp=105.0,
        )
        core.CFG.symbol = "EURUSD"
        core.mt5 = SimpleNamespace(
            POSITION_TYPE_BUY=0, POSITION_TYPE_SELL=1,
            TRADE_ACTION_SLTP=6, TRADE_RETCODE_DONE=10009,
            TRADE_RETCODE_FROZEN=10029,
            order_send=lambda _: calls.append("send") or SimpleNamespace(
                retcode=10029, order=0, comment="frozen",
            ),
            positions_get=lambda **_: calls.append("refresh") or [p],
        )
        tick = SimpleNamespace(bid=102.0, ask=102.02)

        with self.assertLogs("hft", level="WARNING") as captured:
            self.assertFalse(core.modify_sl(p, 101.0, symbol_info(), tick))
            self.assertFalse(core.modify_sl(p, 101.05, symbol_info(), tick))

        self.assertEqual(calls, ["send", "refresh"])
        self.assertEqual(len([line for line in captured.output
                             if "retry ditahan" in line]), 1)

    def test_slow_entry_latency_logs_rolling_stats_and_pauses_new_entries(self):
        core.CFG.slow_order_warn_sec = 3.0
        core.CFG.slow_order_pause_sec = 10.0

        with self.assertLogs("hft", level="WARNING") as captured:
            core._note_order_latency(
                3.5, {"symbol": "EURUSD", "action": "entry"},
            )

        self.assertIn("rata-rata 3.50 dtk", captured.output[0])
        self.assertIn("maks 3.50 dtk", captured.output[0])
        self.assertGreater(core.entry_pause_remaining(), 0.0)
        self.assertEqual(list(core.ENTRY_ORDER_LATENCIES), [3.5])

    def test_close_position_requires_mt5_confirmation(self):
        core.CFG.symbol = "EURUSD"
        position = SimpleNamespace(
            ticket=42, symbol="EURUSD", magic=core.CFG.magic, type=0,
            volume=0.1, profit=1.0,
        )
        core.mt5 = SimpleNamespace(
            POSITION_TYPE_BUY=0, POSITION_TYPE_SELL=1,
            ORDER_TYPE_BUY=0, ORDER_TYPE_SELL=1,
            TRADE_ACTION_DEAL=1, ORDER_TIME_GTC=0,
            ORDER_FILLING_RETURN=2, TRADE_RETCODE_DONE=10009,
            order_send=lambda _: SimpleNamespace(
                retcode=10009, order=1, deal=2, comment="done",
            ),
            positions_get=lambda **_: [position],
        )
        tick = SimpleNamespace(bid=100.0, ask=100.02)

        self.assertFalse(core.close_position(
            position, symbol_info(), tick, "test",
        ))

    def test_basket_close_reports_failure_and_verifies_remaining_positions(self):
        position = SimpleNamespace(
            ticket=42, magic=core.CFG.magic, profit=2.0, swap=0.0
        )
        core.CFG.close_all_profit = 1.0
        core.CFG.symbol = "EURUSD"
        core.close_position = lambda *_: False
        core.mt5 = SimpleNamespace(
            positions_get=lambda **_: [position], last_error=lambda: (1, "offline")
        )

        triggered, closed = core.close_on_basket_profit(
            symbol_info(), SimpleNamespace(), [position], set()
        )

        self.assertTrue(triggered)
        self.assertFalse(closed)

    def test_basket_close_reports_success_only_after_positions_are_gone(self):
        position = SimpleNamespace(
            ticket=42, magic=core.CFG.magic, profit=2.0, swap=0.0
        )
        core.CFG.close_all_profit = 1.0
        core.CFG.symbol = "EURUSD"
        core.close_position = lambda *_: True
        core.mt5 = SimpleNamespace(
            positions_get=lambda **_: [], last_error=lambda: (1, "offline")
        )

        triggered, closed = core.close_on_basket_profit(
            symbol_info(), SimpleNamespace(), [position], set()
        )

        self.assertTrue(triggered)
        self.assertTrue(closed)

    def test_basket_close_does_not_claim_success_when_positions_unavailable(self):
        position = SimpleNamespace(
            ticket=42, magic=core.CFG.magic, profit=2.0, swap=0.0
        )
        core.CFG.close_all_profit = 1.0
        core.CFG.symbol = "EURUSD"
        core.close_position = lambda *_: True
        core.mt5 = SimpleNamespace(
            positions_get=lambda **_: None, last_error=lambda: (1, "offline")
        )

        triggered, closed = core.close_on_basket_profit(
            symbol_info(), SimpleNamespace(), [position], set()
        )

        self.assertTrue(triggered)
        self.assertFalse(closed)

    def test_config_boolean_strings_are_parsed_and_invalid_values_retained(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.json"
            core.CONFIG_FILE = config_path
            config = core.Config()
            config.preserve_positions_on_start = True
            config.use_risk_pct = False
            config_path.write_text(json.dumps({
                "preserve_positions_on_start": "false",
                "use_risk_pct": "true",
                "broker_utc_offset_hours": 5.5,
                "exit_on_reversal_warning": "invalid",
            }), encoding="utf-8")

            core.load_config(config)
            core.save_config(config)
            reloaded = core.Config()
            core.load_config(reloaded)

        self.assertFalse(config.preserve_positions_on_start)
        self.assertTrue(config.use_risk_pct)
        self.assertFalse(config.exit_on_reversal_warning)
        self.assertEqual(reloaded.broker_utc_offset_hours, 5.5)

    def test_invalid_cross_field_config_is_rejected_without_partial_changes(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            core.CONFIG_FILE = Path(temp_dir) / "config.json"
            config = core.Config()
            config.fixed_lot = 0.04
            core.CONFIG_FILE.write_text(json.dumps({
                "fixed_lot": 0.08,
                "session_start_hour": 21,
                "session_end_hour": 4,
            }), encoding="utf-8")

            core.load_config(config)

        self.assertEqual(config.fixed_lot, 0.04)
        self.assertEqual(config.session_start_hour, 7)
        self.assertEqual(config.session_end_hour, 20)


if __name__ == "__main__":
    unittest.main()

import contextlib
import io
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from backtest_tuner import (
    Candidate,
    DEFAULT_CANDIDATE_COUNT,
    Tick,
    _progress_ticks,
    default_settings,
    fetch_mt5_ticks,
    iter_ticks,
    main,
    run_backtest,
)


class BacktestInputTests(unittest.TestCase):
    def test_default_parameter_grid_fits_candidate_limit(self):
        self.assertEqual(DEFAULT_CANDIDATE_COUNT, 32)
        self.assertLessEqual(DEFAULT_CANDIDATE_COUNT, 64)

    def test_reads_tick_csv_in_order(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ticks.csv"
            path.write_text(
                "time_msc,bid,ask\n1000,1.0,1.1\n2000,1.1,1.2\n",
                encoding="utf-8",
            )

            self.assertEqual(
                list(iter_ticks(path)),
                [Tick(1000, 1.0, 1.1), Tick(2000, 1.1, 1.2)],
            )

    def test_progress_iterator_reports_completion(self):
        output = io.StringIO()
        ticks = [Tick(1000, 1.0, 1.1), Tick(2000, 1.1, 1.2)]

        with contextlib.redirect_stdout(output):
            self.assertEqual(list(_progress_ticks(ticks, 2, "Training")), ticks)

        self.assertIn("100%", output.getvalue())

    def test_rejects_out_of_order_ticks(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ticks.csv"
            path.write_text(
                "time_msc,bid,ask\n2000,1.0,1.1\n1000,1.1,1.2\n",
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, "baris 3"):
                list(iter_ticks(path))

    def test_fetches_mt5_ticks_in_utc_and_skips_invalid_quotes(self):
        class FakeMT5:
            COPY_TICKS_ALL = 0

            @staticmethod
            def copy_ticks_range(symbol, start, end, flags):
                if (symbol != "XAUUSD" or flags != FakeMT5.COPY_TICKS_ALL
                        or start >= end):
                    return []
                start_msc = int(start.timestamp() * 1000)
                end_msc = int(end.timestamp() * 1000)
                return [
                    {"time_msc": start_msc, "bid": 1.0, "ask": 1.1},
                    {"time_msc": start_msc + 100, "bid": 0.0, "ask": 1.1},
                    {"time_msc": start_msc + 200, "bid": 1.1, "ask": 1.2},
                    {"time_msc": end_msc, "bid": 1.2, "ask": 1.3},
                ]

        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "ticks.csv"
            start = datetime(2026, 1, 1, tzinfo=timezone.utc)
            end = start + timedelta(hours=1)

            count, skipped, last_tick = fetch_mt5_ticks(
                FakeMT5(), "XAUUSD", start, end, destination
            )

            self.assertEqual((count, skipped), (2, 1))
            self.assertEqual(last_tick, Tick(
                int(start.timestamp() * 1000) + 200, 1.1, 1.2
            ))
            self.assertEqual(len(list(iter_ticks(destination))), 2)

    def test_cli_fetches_mt5_data_without_a_csv(self):
        class FakeMT5:
            COPY_TICKS_ALL = 0
            ORDER_TYPE_BUY = 0

            def __init__(self):
                self.initialized_path = None
                self.selected_symbol = None
                self.was_shutdown = False

            def initialize(self, *, path):
                self.initialized_path = path
                return True

            def shutdown(self):
                self.was_shutdown = True

            @staticmethod
            def last_error():
                return (0, "ok")

            def symbol_select(self, symbol, enable):
                if not enable:
                    return False
                self.selected_symbol = symbol
                return True

            @staticmethod
            def symbol_info(symbol):
                if symbol != "XAUUSD":
                    return None
                return SimpleNamespace(point=0.01)

            @staticmethod
            def account_info():
                return SimpleNamespace(equity=1_000.0)

            @staticmethod
            def symbol_info_tick(symbol):
                if symbol != "XAUUSD":
                    return None
                return SimpleNamespace(ask=2_000.0)

            @staticmethod
            def copy_ticks_range(symbol, start, end, flags):
                if symbol != "XAUUSD" or flags != FakeMT5.COPY_TICKS_ALL:
                    return None
                start_msc = int(start.timestamp() * 1000)
                end_msc = int(end.timestamp() * 1000)
                return [
                    {"time_msc": start_msc, "bid": 1_999.9, "ask": 2_000.0},
                    {"time_msc": min(start_msc + 100, end_msc - 1),
                     "bid": 1_999.9, "ask": 2_000.0},
                ]

            @staticmethod
            def order_calc_profit(order_type, symbol, volume, price_open,
                                  price_close):
                if (order_type != FakeMT5.ORDER_TYPE_BUY or symbol != "XAUUSD"
                        or volume != 1.0 or price_close <= price_open):
                    return None
                return 100.0

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            terminal = root / "terminal64.exe"
            terminal.touch()
            config = root / "config.json"
            config.write_text("{}", encoding="utf-8")
            report = root / "results.csv"
            fake_mt5 = FakeMT5()
            args = [
                "--path", str(terminal), "--days", "1",
                "--config", str(config), "--report", str(report),
                "--min-trades", "0", "--max-drawdown-pct", "100",
                "--min-move-points", "20", "--min-tick-ratio", "0.6",
                "--entry-min-score", "70", "--sl-atr-multipliers", "1.5",
                "--tp-atr-multipliers", "2.25",
            ]
            console = io.StringIO()

            with patch("backtest_tuner.import_module", return_value=fake_mt5):
                with contextlib.redirect_stdout(console):
                    status = main(args)

            self.assertEqual(status, 0)
            self.assertEqual(fake_mt5.initialized_path, str(terminal))
            self.assertEqual(fake_mt5.selected_symbol, "XAUUSD")
            self.assertTrue(fake_mt5.was_shutdown)
            self.assertTrue(report.is_file())
            output = console.getvalue()
            self.assertIn("Download tick MT5", output)
            self.assertIn("Validasi tick selesai", output)
            self.assertIn("Training", output)
            self.assertIn("Out-of-sample", output)


class BacktestSimulationTests(unittest.TestCase):
    def test_empty_market_history_produces_no_trades_and_preserves_equity(self):
        settings = default_settings({})
        candidate = Candidate(30.0, 0.65, 70.0, 1.5, 2.25)
        ticks = [Tick(index * 1000, 100.0, 100.01) for index in range(10)]

        result = run_backtest(
            ticks, settings, candidate, 0.01, 100.0, 1_000.0
        )

        self.assertEqual(result["trades"], 0)
        self.assertEqual(result["net_profit"], 0.0)
        self.assertEqual(result["return_pct"], 0.0)
        self.assertEqual(
            result["entry_block_reasons"],
            {"data market/ATR belum tersedia": 10},
        )

    def test_rejects_missing_contract_value(self):
        with self.assertRaisesRegex(ValueError, "tidak valid"):
            run_backtest(
                [], default_settings({}),
                Candidate(30.0, 0.65, 70.0, 1.5, 2.25),
                0.01, 0.0, 1_000.0,
            )

    def test_runs_entry_and_exit_on_a_synthetic_trend(self):
        settings = default_settings({
            "session_start_hour": 0,
            "session_end_hour": 24,
            "max_hold_sec": 30,
            "max_spread_points": 10,
            "max_spread_tp_ratio": 0.5,
            "blocked_market_conditions": "SIDEWAYS,FALSE_BREAKOUT",
        })
        start = 1_700_000_000_000
        ticks = []
        for minute in range(100):
            for sub_tick in range(20):
                midpoint = 100.0 + minute * 0.2 + sub_tick * 0.01
                ticks.append(Tick(
                    start + minute * 60_000 + sub_tick * 2_000,
                    midpoint - 0.005,
                    midpoint + 0.005,
                ))

        result = run_backtest(
            ticks, settings, Candidate(5.0, 0.6, 50.0, 1.5, 2.25),
            0.01, 100.0, 1_000.0,
        )

        self.assertGreater(result["trades"], 0)
        self.assertEqual(result["trades"], len(result["closed_trades"]))
        self.assertGreater(result["net_profit"], 0.0)
        self.assertGreater(result["momentum_signals"], 0)
        self.assertGreater(result["entry_ready_signals"], 0)

    def test_records_spread_as_the_entry_blocking_reason(self):
        settings = default_settings({
            "session_start_hour": 0,
            "session_end_hour": 24,
            "max_spread_points": 1,
            "max_spread_tp_ratio": 0.0,
            "entry_min_adx": 0.0,
            "blocked_market_conditions": "",
        })
        start = 1_700_000_000_000
        ticks = []
        for minute in range(100):
            for sub_tick in range(20):
                midpoint = 100.0 + minute * 0.2 + sub_tick * 0.01
                ticks.append(Tick(
                    start + minute * 60_000 + sub_tick * 2_000,
                    midpoint - 0.5,
                    midpoint + 0.5,
                ))

        result = run_backtest(
            ticks, settings, Candidate(5.0, 0.6, 50.0, 1.5, 2.25),
            0.01, 100.0, 1_000.0,
        )

        self.assertEqual(result["trades"], 0)
        self.assertGreater(result["momentum_signals"], 0)
        self.assertEqual(
            result["entry_block_reasons"]["spread melebihi max_spread_points"],
            result["momentum_signals"],
        )


if __name__ == "__main__":
    unittest.main()

import unittest
from types import SimpleNamespace

import aventa_pulse as core
from engines.data_pipeline import (
    CandleDataManager,
    IndicatorCache,
    MarketDataValidator,
    MultiTimeframeDataSynchronizer,
    TickDataManager,
)


def rates_for(times):
    return [
        {
            "time": candle_time,
            "open": 1.0,
            "high": 2.0,
            "low": 0.5,
            "close": 1.5,
        }
        for candle_time in times
    ]


class MarketDataPipelineTests(unittest.TestCase):
    def test_tick_manager_rejects_invalid_quote_and_tracks_latest(self):
        manager = TickDataManager()
        tick = SimpleNamespace(
            time=1_700_000_000, time_msc=1_700_000_000_000,
            bid=1.1, ask=1.2,
        )

        self.assertIs(manager.record("EURUSD", tick), tick)
        self.assertIs(manager.latest("EURUSD"), tick)
        with self.assertRaisesRegex(ValueError, "bid/ask"):
            manager.record(
                "EURUSD",
                SimpleNamespace(
                    time=1_700_000_000,
                    time_msc=1_700_000_000_001, bid=1.3, ask=1.2
                ),
            )

    def test_rate_validator_rejects_duplicate_or_malformed_candles(self):
        duplicate_times = rates_for([60, 60])
        invalid_ohlc = rates_for([60])
        invalid_ohlc[0]["close"] = 3.0

        self.assertIn(
            "duplikat",
            MarketDataValidator.rates_error(duplicate_times),
        )
        self.assertIn(
            "OHLC",
            MarketDataValidator.rates_error(invalid_ohlc),
        )

    def test_candle_cache_refreshes_per_bar_and_retries_unavailable_data(self):
        now = [0.0]
        manager = CandleDataManager(
            clock=lambda: now[0], retry_after_sec=5.0
        )
        calls = []

        def fetch_rates():
            calls.append(now[0])
            return rates_for([60, 120])

        first = manager.get_closed_rates(
            "EURUSD", "M1", 1, 120, fetch_rates
        )
        cached = manager.get_closed_rates(
            "EURUSD", "M1", 1, 125, fetch_rates
        )
        refreshed = manager.get_closed_rates(
            "EURUSD", "M1", 1, 180, fetch_rates
        )
        self.assertIs(first, cached)
        self.assertIsNot(first, refreshed)
        self.assertEqual(len(calls), 2)

        unavailable_calls = []
        unavailable = lambda: unavailable_calls.append(True) or None
        self.assertIsNone(manager.get_closed_rates(
            "GBPUSD", "M1", 1, 120, unavailable
        ))
        self.assertIsNone(manager.get_closed_rates(
            "GBPUSD", "M1", 1, 121, unavailable
        ))
        self.assertEqual(len(unavailable_calls), 1)
        now[0] += 5.0
        self.assertIsNone(manager.get_closed_rates(
            "GBPUSD", "M1", 1, 122, unavailable
        ))
        self.assertEqual(len(unavailable_calls), 2)

    def test_indicator_cache_reuses_values_but_does_not_cache_unknown(self):
        cache = IndicatorCache()
        calls = []

        self.assertEqual(
            cache.get_or_compute("atr", lambda: calls.append(1) or 2.5), 2.5
        )
        self.assertEqual(
            cache.get_or_compute("atr", lambda: calls.append(2) or 3.5), 2.5
        )
        self.assertIsNone(cache.get_or_compute("unknown", lambda: None))
        self.assertEqual(
            cache.get_or_compute("unknown", lambda: 4.0), 4.0
        )
        self.assertEqual(calls, [1])

    def test_atr_tracker_uses_validated_candle_and_indicator_caches(self):
        original_mt5 = core.mt5
        calls = []
        rates = [
            {"time": 60, "open": 2.0, "high": 3.0, "low": 1.0, "close": 2.0},
            {"time": 120, "open": 3.0, "high": 4.0, "low": 2.0, "close": 3.0},
            {"time": 180, "open": 4.0, "high": 5.0, "low": 3.0, "close": 4.0},
        ]
        core.mt5 = SimpleNamespace(
            copy_rates_from_pos=lambda *args: calls.append(args) or rates
        )
        try:
            tracker = core.ATRTracker()

            first = tracker.get("EURUSD", "M1", 2, 180)
            second = tracker.get("EURUSD", "M1", 2, 185)

            self.assertAlmostEqual(first, 2.0)
            self.assertEqual(second, first)
            self.assertEqual(
                calls, [("EURUSD", core.ATR_TIMEFRAMES["M1"], 1, 102)]
            )
        finally:
            core.mt5 = original_mt5

    def test_timeframe_sync_rejects_stale_or_incomplete_data(self):
        synchronizer = MultiTimeframeDataSynchronizer()
        synchronized = synchronizer.synchronize(
            {
                "M1": rates_for([540, 600]),
                "M5": rates_for([300]),
            },
            reference_time=660,
        )
        stale = synchronizer.synchronize(
            {"M1": rates_for([60])},
            reference_time=300,
        )
        future = synchronizer.synchronize(
            {"M5": rates_for([600])},
            reference_time=650,
        )

        self.assertTrue(synchronized.synchronized)
        self.assertFalse(stale.synchronized)
        self.assertIn("stale", stale.reason)
        self.assertFalse(future.synchronized)
        self.assertIn("belum selesai", future.reason)


if __name__ == "__main__":
    unittest.main()

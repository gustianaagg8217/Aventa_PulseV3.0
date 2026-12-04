"""Validated, cached market-data access shared by trading engines."""

import logging
import math
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable, Mapping, Optional


log = logging.getLogger("hft")

TIMEFRAME_SECONDS = {"M1": 60, "M5": 300, "M15": 900}


class MarketDataValidator:
    @staticmethod
    def tick_error(tick) -> Optional[str]:
        if tick is None:
            return "tick tidak tersedia"
        try:
            raw_time = tick.time
            raw_time_msc = tick.time_msc
            time_seconds = int(raw_time)
            bid = float(tick.bid)
            ask = float(tick.ask)
            time_msc = int(raw_time_msc)
            numeric_time = float(raw_time)
            numeric_time_msc = float(raw_time_msc)
        except (AttributeError, TypeError, ValueError, OverflowError):
            return "timestamp atau quote tick tidak valid"
        if (isinstance(raw_time, bool) or isinstance(raw_time_msc, bool)
                or not math.isfinite(numeric_time) or numeric_time != time_seconds
                or time_seconds <= 0
                or not math.isfinite(numeric_time_msc)
                or numeric_time_msc != time_msc or time_msc <= 0):
            return "timestamp tick tidak valid"
        if time_seconds != time_msc // 1000:
            return "timestamp tick tidak sinkron"
        if (not math.isfinite(bid) or not math.isfinite(ask)
                or bid <= 0 or ask < bid):
            return "quote bid/ask tick tidak valid"
        return None

    @classmethod
    def validate_tick(cls, tick) -> None:
        reason = cls.tick_error(tick)
        if reason:
            raise ValueError(reason)

    @staticmethod
    def rates_error(rates, minimum_count: int = 1) -> Optional[str]:
        if (isinstance(minimum_count, bool)
                or not isinstance(minimum_count, int) or minimum_count < 1):
            raise ValueError("minimum_count harus bilangan bulat positif")
        if rates is None:
            return "rates tidak tersedia"
        try:
            count = len(rates)
        except TypeError:
            return "format rates tidak valid"
        if count < minimum_count:
            return f"jumlah candle kurang dari minimum {minimum_count}"

        previous_time = 0
        try:
            for row in rates:
                raw_time = row["time"]
                candle_time = int(raw_time)
                numeric_time = float(raw_time)
                values = {
                    name: float(row[name])
                    for name in ("open", "high", "low", "close")
                }
                if (isinstance(raw_time, bool)
                        or not math.isfinite(numeric_time)
                        or numeric_time != candle_time or candle_time <= 0):
                    return "timestamp candle tidak valid"
                if candle_time <= previous_time:
                    return "timestamp candle tidak urut atau duplikat"
                if not all(math.isfinite(value) for value in values.values()):
                    return "nilai OHLC candle tidak finite"
                low = values["low"]
                high = values["high"]
                if (low <= 0 or high < low
                        or not low <= values["open"] <= high
                        or not low <= values["close"] <= high):
                    return "rentang OHLC candle tidak valid"
                previous_time = candle_time
        except (KeyError, TypeError, ValueError, OverflowError):
            return "format candle tidak valid"
        return None

    @classmethod
    def validate_rates(cls, rates, minimum_count: int = 1) -> None:
        reason = cls.rates_error(rates, minimum_count)
        if reason:
            raise ValueError(reason)


class TickDataManager:
    def __init__(self):
        self._latest = {}
        self._lock = threading.RLock()

    def record(self, symbol: str, tick):
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError("symbol tick tidak valid")
        MarketDataValidator.validate_tick(tick)
        with self._lock:
            self._latest[symbol] = tick
        return tick

    def latest(self, symbol: str):
        with self._lock:
            return self._latest.get(symbol)

    def clear(self, symbol: Optional[str] = None) -> None:
        with self._lock:
            if symbol is None:
                self._latest.clear()
            else:
                self._latest.pop(symbol, None)


class HistoricalDataManager:
    def fetch_closed_rates(
        self, fetcher: Callable[[], object], minimum_count: int
    ) -> tuple[Optional[object], str]:
        rates = fetcher()
        reason = MarketDataValidator.rates_error(rates, minimum_count)
        return (None, reason) if reason else (rates, "")


@dataclass(frozen=True)
class _CandleCacheEntry:
    rates: Optional[object]
    attempted_at: float


class CandleDataManager:
    def __init__(
        self,
        historical_data: Optional[HistoricalDataManager] = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        retry_after_sec: float = 5.0,
        max_entries: int = 256,
    ):
        if (isinstance(retry_after_sec, bool)
                or not isinstance(retry_after_sec, (int, float))
                or not math.isfinite(retry_after_sec) or retry_after_sec < 0
                or isinstance(max_entries, bool)
                or not isinstance(max_entries, int) or max_entries < 1):
            raise ValueError("Konfigurasi cache candle tidak valid")
        self.historical_data = historical_data or HistoricalDataManager()
        self._clock = clock
        self._retry_after_sec = retry_after_sec
        self._max_entries = max_entries
        self._entries = OrderedDict()
        self._lock = threading.RLock()

    def get_closed_rates(
        self,
        symbol: str,
        timeframe: str,
        period: int,
        tick_time: int,
        fetcher: Callable[[], object],
    ):
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError("symbol candle tidak valid")
        if timeframe not in TIMEFRAME_SECONDS:
            raise ValueError(f"Timeframe candle tidak didukung: {timeframe}")
        if isinstance(period, bool) or not isinstance(period, int) or period <= 0:
            raise ValueError("period candle harus bilangan bulat positif")
        if (isinstance(tick_time, bool)
                or not isinstance(tick_time, (int, float))
                or not math.isfinite(tick_time) or tick_time <= 0):
            raise ValueError("tick_time untuk cache candle tidak valid")
        if not callable(fetcher):
            raise ValueError("fetcher candle harus callable")

        seconds = TIMEFRAME_SECONDS[timeframe]
        bucket = int(tick_time) // seconds
        key = (symbol, timeframe, period, bucket)
        now = self._clock()
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None:
                self._entries.move_to_end(key)
                if entry.rates is not None:
                    return entry.rates
                if now - entry.attempted_at < self._retry_after_sec:
                    return None
            self._entries[key] = _CandleCacheEntry(None, now)
            self._entries.move_to_end(key)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)

        rates, reason = self.historical_data.fetch_closed_rates(
            fetcher, period + 1
        )
        with self._lock:
            self._entries[key] = _CandleCacheEntry(rates, now)
            self._entries.move_to_end(key)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)
        if reason:
            log.warning(
                "Candle data belum valid/tersedia | symbol=%s timeframe=%s "
                "period=%s | %s",
                symbol, timeframe, period, reason,
            )
        return rates


class IndicatorCache:
    def __init__(self, max_entries: int = 512):
        if (isinstance(max_entries, bool)
                or not isinstance(max_entries, int) or max_entries < 1):
            raise ValueError("Ukuran cache indikator tidak valid")
        self._max_entries = max_entries
        self._values = OrderedDict()
        self._lock = threading.RLock()

    def get_or_compute(self, key, compute: Callable[[], object]):
        if not callable(compute):
            raise ValueError("compute indikator harus callable")
        with self._lock:
            if key in self._values:
                self._values.move_to_end(key)
                return self._values[key]
            value = compute()
            if value is not None:
                self._values[key] = value
                self._values.move_to_end(key)
                while len(self._values) > self._max_entries:
                    self._values.popitem(last=False)
            return value

    def clear(self) -> None:
        with self._lock:
            self._values.clear()


@dataclass(frozen=True)
class TimeframeSyncResult:
    synchronized: bool
    latest_closed_times: Mapping[str, int]
    reason: str


class MultiTimeframeDataSynchronizer:
    def synchronize(
        self, rates_by_timeframe: Mapping[str, object], reference_time: float
    ) -> TimeframeSyncResult:
        if (isinstance(reference_time, bool)
                or not isinstance(reference_time, (int, float))
                or not math.isfinite(reference_time) or reference_time <= 0):
            return TimeframeSyncResult(False, {}, "waktu referensi tidak valid")
        if not rates_by_timeframe:
            return TimeframeSyncResult(False, {}, "data timeframe tidak tersedia")

        latest_closed_times = {}
        for timeframe, rates in rates_by_timeframe.items():
            seconds = TIMEFRAME_SECONDS.get(timeframe)
            if seconds is None:
                return TimeframeSyncResult(
                    False, latest_closed_times,
                    f"timeframe {timeframe} tidak didukung",
                )
            reason = MarketDataValidator.rates_error(rates)
            if reason:
                return TimeframeSyncResult(
                    False, latest_closed_times,
                    f"data {timeframe} tidak valid: {reason}",
                )
            candle_time = int(rates[-1]["time"])
            if candle_time % seconds:
                return TimeframeSyncResult(
                    False, latest_closed_times,
                    f"timestamp candle {timeframe} tidak sejajar",
                )
            close_time = candle_time + seconds
            if close_time > reference_time:
                return TimeframeSyncResult(
                    False, latest_closed_times,
                    f"candle {timeframe} belum selesai",
                )
            if reference_time - close_time > seconds:
                return TimeframeSyncResult(
                    False, latest_closed_times,
                    f"data {timeframe} sudah stale",
                )
            latest_closed_times[timeframe] = close_time

        latest = max(latest_closed_times.values())
        earliest = min(latest_closed_times.values())
        maximum_frame = max(
            TIMEFRAME_SECONDS[timeframe]
            for timeframe in latest_closed_times
        )
        if latest - earliest > maximum_frame:
            return TimeframeSyncResult(
                False, latest_closed_times,
                "waktu candle antar-timeframe tidak sinkron",
            )
        return TimeframeSyncResult(
            True, latest_closed_times, "data candle tertutup tersinkron",
        )


class MarketDataPipeline:
    def __init__(self):
        self.ticks = TickDataManager()
        self.historical = HistoricalDataManager()
        self.candles = CandleDataManager(self.historical)
        self.indicators = IndicatorCache()
        self.timeframes = MultiTimeframeDataSynchronizer()

"""Multi-timeframe confirmation for M1, M5, and M15 closed candles."""

import math
from dataclasses import dataclass
from typing import Mapping, Optional

from engines.data_pipeline import MarketDataValidator, MultiTimeframeDataSynchronizer
from engines.market_intelligence_engine import MarketIntelligenceEngine


@dataclass(frozen=True)
class MultiTimeframeResult:
    status: str
    available: bool
    confirmed: bool
    direction: str
    aligned_count: int
    total_count: int
    confidence: float
    reason: str
    timeframe_results: dict


class MultiTimeframeEngine:
    SUPPORTED_TIMEFRAMES = ("M1", "M5", "M15")
    MINIMUM_ALIGNED = 2

    def __init__(self):
        self.synchronizer = MultiTimeframeDataSynchronizer()

    def evaluate(
        self,
        rates_by_timeframe: Mapping[str, object],
        reference_time: float,
        atr_period: int,
        signal: str,
    ) -> MultiTimeframeResult:
        if (isinstance(atr_period, bool) or not isinstance(atr_period, int)
                or atr_period <= 0):
            return self._blocked("periode ATR multi-timeframe tidak valid")
        if signal not in ("BUY", "SELL", "NEUTRAL"):
            return self._blocked("sinyal multi-timeframe tidak valid")

        sync = self.synchronizer.synchronize(
            rates_by_timeframe, reference_time
        )
        if not sync.synchronized:
            return self._blocked(sync.reason)

        timeframe_results = {}
        directions = []
        for timeframe in self.SUPPORTED_TIMEFRAMES:
            rates = rates_by_timeframe.get(timeframe)
            reason = MarketDataValidator.rates_error(rates, atr_period + 1)
            if reason:
                timeframe_results[timeframe] = {
                    "available": False,
                    "direction": "NEUTRAL",
                    "reason": reason,
                }
                continue
            result = MarketIntelligenceEngine().analyze(
                rates, atr_period, signal
            )
            direction = (
                result.direction
                if result.available and result.direction in ("BUY", "SELL")
                else "NEUTRAL"
            )
            timeframe_results[timeframe] = {
                "available": result.available,
                "direction": direction,
                "condition": result.condition,
                "trend_strength": result.trend_strength,
                "confidence": result.confidence,
                "reason": result.reason,
            }
            if result.available and direction in ("BUY", "SELL"):
                directions.append(direction)

        available_count = sum(
            1 for item in timeframe_results.values() if item["available"]
        )
        buy_count = directions.count("BUY")
        sell_count = directions.count("SELL")
        aligned_direction = (
            "BUY" if buy_count >= sell_count and buy_count >= self.MINIMUM_ALIGNED
            else "SELL" if sell_count >= buy_count and sell_count >= self.MINIMUM_ALIGNED
            else "NEUTRAL"
        )
        aligned_count = buy_count if aligned_direction == "BUY" else (
            sell_count if aligned_direction == "SELL" else 0
        )
        confidence = (
            aligned_count / available_count * 100.0
            if available_count > 0 else 0.0
        )

        if aligned_direction != "NEUTRAL":
            confirmed = aligned_direction == signal
            if confirmed:
                return MultiTimeframeResult(
                    "ACTIVE", True, True, aligned_direction,
                    aligned_count, available_count, confidence,
                    f"{aligned_count}/{available_count} timeframe mengonfirmasi {signal}",
                    timeframe_results,
                )
            return MultiTimeframeResult(
                "BLOCKED", True, False, aligned_direction,
                aligned_count, available_count, confidence,
                f"{aligned_count}/{available_count} timeframe mengarah {aligned_direction}, "
                f"bertentangan dengan sinyal {signal}",
                timeframe_results,
            )

        return MultiTimeframeResult(
            "BLOCKED", True, False, "NEUTRAL",
            0, available_count, confidence,
            f"konfirmasi M1/M5/M15 belum mencapai {self.MINIMUM_ALIGNED} timeframe",
            timeframe_results,
        )

    @staticmethod
    def _blocked(reason: str) -> "MultiTimeframeResult":
        return MultiTimeframeResult(
            "BLOCKED", False, False, "NEUTRAL",
            0, 0, 0.0, reason, {},
        )

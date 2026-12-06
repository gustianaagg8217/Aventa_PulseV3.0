"""Market and data-quality anomaly detection."""

import math
import time
from dataclasses import dataclass
from typing import Optional

from engines.data_pipeline import MarketDataValidator


@dataclass(frozen=True)
class AnomalyResult:
    status: str
    blocks_entry: bool
    reason: str
    anomalies: tuple[str, ...]
    confidence: float


class AnomalyDetectionEngine:
    MAX_TICK_AGE_MS = 30_000
    MAX_TICK_GAP_MS = 30_000
    MAX_VOLATILITY_RATIO = 2.5
    MAX_PRICE_SPIKE_ATR = 3.0

    def __init__(self):
        self._previous_midpoints = {}

    def evaluate(
        self,
        symbol: str,
        tick,
        market,
        spread=None,
        *,
        connection_ok: bool = True,
        now_msc: Optional[int] = None,
        tick_gap_ms: Optional[int] = None,
    ) -> AnomalyResult:
        if not connection_ok:
            return self._blocked("koneksi market data tidak tersedia", "ERROR")
        tick_error = MarketDataValidator.tick_error(tick)
        if tick_error:
            return self._blocked(f"tick tidak valid: {tick_error}", "UNKNOWN")
        if not isinstance(symbol, str) or not symbol.strip():
            return self._blocked("symbol anomaly tidak valid", "ERROR")
        if market is None or not getattr(market, "available", False):
            return self._blocked("data market tidak tersedia", "UNKNOWN")

        if now_msc is None:
            now_msc = int(time.time() * 1000)
        if (isinstance(now_msc, bool) or not isinstance(now_msc, int)
                or now_msc <= 0):
            return self._blocked("timestamp pemeriksaan anomaly tidak valid", "ERROR")
        age_ms = now_msc - int(tick.time_msc)
        if age_ms < -1000:
            return self._blocked(
                "timestamp tick berada di masa depan "
                f"(tick_time_msc={tick.time_msc}, now_msc={now_msc}, "
                f"selisih={-age_ms} ms)",
                "BLOCKED",
            )
        if age_ms > self.MAX_TICK_AGE_MS:
            return self._blocked(
                f"tick stale ({age_ms / 1000:.1f} detik)", "BLOCKED"
            )
        if tick_gap_ms is not None and (
                isinstance(tick_gap_ms, bool)
                or not isinstance(tick_gap_ms, int)):
            return self._blocked("interval tick tidak valid", "ERROR")
        if tick_gap_ms is not None and tick_gap_ms <= 0:
            return self._blocked("timestamp tick tidak maju", "BLOCKED")

        anomalies = []
        blocking = []
        volatility_ratio = getattr(market, "volatility_ratio", math.nan)
        if (not isinstance(volatility_ratio, (int, float))
                or not math.isfinite(volatility_ratio) or volatility_ratio < 0):
            return self._blocked("rasio volatilitas tidak valid", "UNKNOWN")
        if volatility_ratio > self.MAX_VOLATILITY_RATIO:
            message = (
                f"volatilitas ekstrem ({volatility_ratio:.2f}x baseline)"
            )
            anomalies.append(message)
            blocking.append(message)
        if tick_gap_ms is not None and tick_gap_ms > self.MAX_TICK_GAP_MS:
            message = (
                f"interval tick panjang ({tick_gap_ms / 1000:.1f} detik)"
            )
            anomalies.append(message)
            blocking.append(message)

        midpoint = (float(tick.bid) + float(tick.ask)) / 2.0
        previous_midpoint = self._previous_midpoints.get(symbol)
        if previous_midpoint is not None:
            price_change = abs(midpoint - previous_midpoint)
            atr = getattr(market, "atr", math.nan)
            if (not isinstance(atr, (int, float))
                    or not math.isfinite(atr) or atr <= 0):
                return self._blocked("ATR untuk deteksi price spike tidak valid", "UNKNOWN")
            if price_change > atr * self.MAX_PRICE_SPIKE_ATR:
                message = (
                    f"price spike {price_change / atr:.2f} ATR "
                    f"melewati batas {self.MAX_PRICE_SPIKE_ATR:.2f} ATR"
                )
                anomalies.append(message)
                blocking.append(message)
        self._previous_midpoints[symbol] = midpoint

        if spread is not None and (
                getattr(spread, "anomaly", False)
                or getattr(spread, "spike", False)):
            anomalies.append(
                "spread abnormal terdeteksi oleh Spread Intelligence"
            )
            if getattr(spread, "allowed", True):
                blocking.append(
                    "spread abnormal; entry ditahan oleh Anomaly Detection"
                )
        if blocking:
            return AnomalyResult(
                "BLOCKED", True, "; ".join(blocking),
                tuple(anomalies), 95.0,
            )
        if anomalies:
            return AnomalyResult(
                "WARNING", False, "; ".join(anomalies),
                tuple(anomalies), 70.0,
            )
        return AnomalyResult(
            "ACTIVE", False, "tidak ada anomaly market/data", (), 90.0,
        )

    @staticmethod
    def include_spread(
        result: AnomalyResult, spread
    ) -> AnomalyResult:
        if spread is None or not (
                getattr(spread, "anomaly", False)
                or getattr(spread, "spike", False)):
            return result
        issue = "spread abnormal terdeteksi oleh Spread Intelligence"
        anomalies = result.anomalies + (issue,)
        blocked = True
        reason = "; ".join(
            item for item in (result.reason, issue) if item
        )
        return AnomalyResult(
            "BLOCKED" if blocked else "WARNING",
            blocked,
            reason,
            anomalies,
            95.0 if blocked else 70.0,
        )

    @staticmethod
    def _blocked(reason: str, status: str) -> AnomalyResult:
        return AnomalyResult(status, True, reason, (reason,), 100.0)

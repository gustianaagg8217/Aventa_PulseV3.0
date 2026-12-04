"""Structured execution intelligence without replacing MT5 safety guards."""

from collections import deque
from dataclasses import dataclass, field
from typing import Optional
import math
import time


@dataclass(frozen=True)
class ExecutionRecord:
    kind: str
    status: str
    symbol: str
    side: str
    requested_price: float
    actual_price: Optional[float]
    volume: float
    retcode: Optional[int]
    latency_ms: float
    slippage_points: float
    reason: str
    recorded_at_msc: int


class ExecutionIntelligenceEngine:
    def __init__(self, history_limit: int = 200):
        if isinstance(history_limit, bool) or not isinstance(history_limit, int):
            raise ValueError("history_limit execution tidak valid")
        if history_limit < 1:
            raise ValueError("history_limit execution harus positif")
        self.records = deque(maxlen=history_limit)

    def record(
        self,
        *,
        kind: str,
        status: str,
        symbol: str,
        side: str,
        requested_price: float,
        actual_price: Optional[float],
        volume: float,
        retcode: Optional[int],
        latency_ms: float,
        point: float,
        reason: str = "",
    ) -> ExecutionRecord:
        if kind not in ("ENTRY", "CLOSE", "MODIFY") or status not in (
                "DONE", "PARTIAL", "REJECTED", "AMBIGUOUS", "ERROR"):
            raise ValueError("record eksekusi tidak valid")
        if (not isinstance(symbol, str) or not symbol.strip()
                or side not in ("BUY", "SELL", "CLOSE", "MODIFY")
                or not isinstance(requested_price, (int, float))
                or not math.isfinite(requested_price) or requested_price <= 0
                or not isinstance(volume, (int, float))
                or not math.isfinite(volume) or volume < 0
                or not isinstance(latency_ms, (int, float))
                or not math.isfinite(latency_ms) or latency_ms < 0
                or not isinstance(point, (int, float))
                or not math.isfinite(point) or point <= 0):
            raise ValueError("nilai record eksekusi tidak valid")

        slippage_points = 0.0
        if isinstance(actual_price, (int, float)) and math.isfinite(actual_price):
            slippage_points = abs(actual_price - requested_price) / point
        record = ExecutionRecord(
            kind=kind,
            status=status,
            symbol=symbol,
            side=side,
            requested_price=float(requested_price),
            actual_price=float(actual_price) if actual_price is not None else None,
            volume=float(volume),
            retcode=int(retcode) if isinstance(retcode, int) else None,
            latency_ms=float(latency_ms),
            slippage_points=float(slippage_points),
            reason=reason,
            recorded_at_msc=int(time.time() * 1000),
        )
        self.records.append(record)
        return record

    def summary(self) -> dict:
        records = list(self.records)
        if not records:
            return {
                "status": "WAITING",
                "confidence": 0.0,
                "record_count": 0,
                "reason": "belum ada rekaman eksekusi",
                "average_latency_ms": 0.0,
                "maximum_latency_ms": 0.0,
                "average_slippage_points": 0.0,
            }
        latencies = [record.latency_ms for record in records]
        slippages = [record.slippage_points for record in records]
        ambiguous = sum(
            1 for record in records if record.status in ("AMBIGUOUS", "REJECTED", "ERROR")
        )
        status = "WARNING" if ambiguous else "ACTIVE"
        confidence = max(0.0, 100.0 - ambiguous / len(records) * 100.0)
        return {
            "status": status,
            "confidence": confidence,
            "record_count": len(records),
            "reason": (
                f"{ambiguous} dari {len(records)} rekaman memerlukan perhatian"
            ),
            "average_latency_ms": sum(latencies) / len(latencies),
            "maximum_latency_ms": max(latencies),
            "average_slippage_points": sum(slippages) / len(slippages),
        }

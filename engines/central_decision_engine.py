"""Aggregates engine outputs into one final decision."""

from dataclasses import dataclass, field
from typing import Iterable


@dataclass(frozen=True)
class CentralDecision:
    status: str
    action: str
    direction: str
    confidence: float
    reason: str
    vetoes: tuple[str, ...]
    engine_results: dict = field(default_factory=dict)


class CentralDecisionEngine:
    PRIORITY = (
        "risk", "anomaly", "execution", "news",
        "multi_timeframe", "entry", "exposure",
        "market", "spread", "structure", "liquidity",
        "exit", "performance",
    )

    def decide(
        self,
        *,
        direction: str,
        entry_allowed: bool,
        entry_reason: str,
        engine_results: dict,
    ) -> CentralDecision:
        if direction not in ("BUY", "SELL", "NEUTRAL"):
            return CentralDecision(
                "ERROR", "REJECT", "NEUTRAL", 0.0,
                "arah keputusan central tidak valid", ("INVALID_DIRECTION",),
                engine_results,
            )

        vetoes = []
        confidences = []
        for name in self.PRIORITY:
            result = engine_results.get(name)
            if result is None:
                continue
            status = getattr(result, "status", result.get("status") if isinstance(result, dict) else "UNKNOWN")
            reason = getattr(result, "reason", result.get("reason") if isinstance(result, dict) else "")
            confidence = getattr(result, "confidence", result.get("confidence") if isinstance(result, dict) else 0.0)
            if isinstance(confidence, (int, float)):
                confidences.append(float(confidence))
            if status in ("BLOCKED", "ERROR", "TERHALANG", "GANGGUAN"):
                vetoes.append(f"{name}: {reason}")

        if vetoes:
            return CentralDecision(
                "BLOCKED", "REJECT", direction,
                min(confidences) if confidences else 0.0,
                vetoes[0], tuple(vetoes), engine_results,
            )
        if not entry_allowed:
            return CentralDecision(
                "BLOCKED", "REJECT", direction,
                min(confidences) if confidences else 0.0,
                entry_reason, ("entry",), engine_results,
            )
        return CentralDecision(
            "READY", direction, direction,
            (sum(confidences) / len(confidences)) if confidences else 100.0,
            entry_reason or "seluruh engine final menyetujui entry",
            tuple(), engine_results,
        )

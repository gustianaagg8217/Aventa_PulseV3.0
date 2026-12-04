from dataclasses import dataclass, field
import math
from typing import Dict, List, Optional

from engines.market_intelligence_engine import (
    MarketIntelligenceEngine,
    MarketResult,
)
from engines.tick_momentum_engine import MomentumResult


@dataclass(frozen=True)
class AdaptiveEntryDecision:
    status: str
    direction: Optional[str]
    score: float
    reason: str
    components: dict = field(default_factory=dict)

    @property
    def allowed(self) -> bool:
        return self.status == "READY" and self.direction in ("BUY", "SELL")


def _ramp(value: float, low: float, high: float) -> float:
    """Skala linear 0..100: <= low -> 0, >= high -> 100."""
    if not math.isfinite(value) or high <= low:
        return 0.0
    return max(0.0, min(100.0, (value - low) / (high - low) * 100.0))


class AdaptiveEntryEngine:
    # Komponen trend: 0 poin pada ADX <= ADX_FLOOR, penuh pada ADX >= ADX_FULL.
    ADX_FLOOR = 15.0
    ADX_FULL = 30.0
    NEUTRAL_TREND_FACTOR = 0.4   # EMA netral hanya mendapat sebagian poin
    # Komponen volatilitas: penuh pada rasio ATR ideal, menurun ke 0 di
    # batas LOW/HIGH (di luar batas itu entry sudah diblokir keras).
    VOL_IDEAL_LOW = 0.80
    VOL_IDEAL_HIGH = 1.40

    def evaluate(self, momentum: MomentumResult, market: MarketResult,
                 blocking_reasons: List[str], minimum_score: float,
                 weights: Dict[str, float],
                 neutral_min_adx: float = 0.0) -> AdaptiveEntryDecision:
        if blocking_reasons:
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, 0.0, ", ".join(blocking_reasons)
            )
        if momentum.signal not in ("BUY", "SELL"):
            return AdaptiveEntryDecision(
                "WAITING", None, 0.0, "menunggu sinyal momentum"
            )
        if not market.available:
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, 0.0, "data market belum valid"
            )
        if blocking_reasons:
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, 0.0, ", ".join(blocking_reasons)
            )

        components = self._components(momentum, market)
        expected_weights = set(components)
        if set(weights) != expected_weights:
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, 0.0, "konfigurasi bobot entry tidak lengkap",
                components,
            )
        try:
            valid_weights = {key: float(weights[key]) for key in components}
        except (TypeError, ValueError, OverflowError):
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, 0.0, "bobot entry tidak valid",
                components,
            )
        if any(not math.isfinite(value) or value <= 0
               for value in valid_weights.values()):
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, 0.0, "bobot entry tidak valid",
                components,
            )
        total_weight = sum(valid_weights.values())
        score = sum(
            components[key] * valid_weights.get(key, 0.0)
            for key in components
        ) / total_weight
        score = max(0.0, min(100.0, score))

        if market.volatility_level in ("LOW", "HIGH"):
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, score,
                f"volatilitas {market.volatility_level.lower()} tidak layak",
                components,
            )
        if momentum.exhausted:
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, score,
                "momentum mengalami exhaustion", components,
            )
        if (math.isfinite(neutral_min_adx) and neutral_min_adx > 0
                and market.direction == "NEUTRAL"
                and market.trend_strength < neutral_min_adx):
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, score,
                f"pasar netral dengan ADX {market.trend_strength:.1f} "
                f"< {neutral_min_adx:.1f}", components,
            )
        if (market.direction in ("BUY", "SELL")
                and market.direction != momentum.signal
                and market.trend_strength >= 25):
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, score,
                "arah sinyal berlawanan dengan tren kuat", components,
            )
        if (market.false_breakout
                and market.false_breakout_direction == momentum.signal):
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, score,
                "terdeteksi false breakout pada arah sinyal", components,
            )
        if not math.isfinite(minimum_score) or not 0 <= minimum_score <= 100:
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, score,
                "ambang entry score tidak valid", components,
            )
        if score < minimum_score:
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, score,
                f"entry score {score:.1f} di bawah ambang {minimum_score:.1f}",
                components,
            )
        return AdaptiveEntryDecision(
            "READY", momentum.signal, score,
            f"entry score {score:.1f} memenuhi ambang {minimum_score:.1f}",
            components,
        )

    @staticmethod
    def _components(momentum: MomentumResult, market: MarketResult):
        direction = momentum.signal
        adx_score = _ramp(
            market.trend_strength,
            AdaptiveEntryEngine.ADX_FLOOR, AdaptiveEntryEngine.ADX_FULL,
        )
        trend = (
            adx_score
            if market.direction == direction else
            adx_score * AdaptiveEntryEngine.NEUTRAL_TREND_FACTOR
            if market.direction == "NEUTRAL" else 0.0
        )
        structure = (
            100.0 if market.structure_direction == direction else
            50.0 if market.structure_direction == "NEUTRAL" else 0.0
        )
        ratio = market.volatility_ratio
        low_limit = MarketIntelligenceEngine.LOW_VOLATILITY_RATIO
        high_limit = MarketIntelligenceEngine.HIGH_VOLATILITY_RATIO
        if (not math.isfinite(ratio) or ratio <= low_limit
                or ratio >= high_limit):
            volatility = 0.0
        elif ratio < AdaptiveEntryEngine.VOL_IDEAL_LOW:
            volatility = _ramp(
                ratio, low_limit, AdaptiveEntryEngine.VOL_IDEAL_LOW
            )
        elif ratio <= AdaptiveEntryEngine.VOL_IDEAL_HIGH:
            volatility = 100.0
        else:
            volatility = _ramp(
                high_limit - ratio, 0.0,
                high_limit - AdaptiveEntryEngine.VOL_IDEAL_HIGH,
            )
        if momentum.exhausted:
            confirmation = 0.0
        elif momentum.acceleration_state == "ACCELERATING":
            confirmation = 100.0
        elif momentum.acceleration_state == "DECELERATING":
            confirmation = 40.0
        else:
            confirmation = 75.0
        if market.reversal_warning:
            confirmation *= 0.5
        return {
            "momentum": momentum.confidence,
            "trend": trend,
            "structure": structure,
            "volatility": volatility,
            "confirmation": confirmation,
        }

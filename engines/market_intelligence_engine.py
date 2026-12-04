from dataclasses import dataclass
from collections import deque
import math
from typing import Optional

from engines.indicators import (
    adx,
    bars_from_rates,
    ema,
    median_positive,
    rsi,
    wilder_atr_series,
)
from engines.liquidity_intelligence_engine import (
    LiquidityIntelligenceEngine,
)
from engines.market_structure import MarketStructureAnalyzer


@dataclass(frozen=True)
class MarketResult:
    available: bool
    direction: str
    condition: str
    trend_strength: float
    volatility_level: str
    volatility_ratio: float
    reversal_warning: bool
    false_breakout: bool
    false_breakout_direction: str
    structure_direction: str
    market_quality_score: float
    atr: float
    rsi_value: float
    adx_value: float
    regime: str = "UNKNOWN"
    confidence: float = 0.0
    reason: str = "data market belum valid"
    false_breakout_confidence: float = 0.0
    false_breakout_reason: str = "UNKNOWN"
    fast_ema_value: float = 0.0
    last_close: float = 0.0
    structure_status: str = "UNKNOWN"
    structure_label: str = "UNKNOWN"
    structure_bos: bool = False
    structure_choch: bool = False
    structure_choch_direction: str = "UNKNOWN"
    structure_support: Optional[float] = None
    structure_resistance: Optional[float] = None
    structure_confidence: float = 0.0
    structure_reason: str = "UNKNOWN"
    liquidity_status: str = "UNKNOWN"
    liquidity_sweep: bool = False
    liquidity_direction: str = "UNKNOWN"
    liquidity_sweep_type: str = "UNKNOWN"
    liquidity_confidence: float = 0.0
    liquidity_reason: str = "UNKNOWN"
    buy_side_liquidity: Optional[float] = None
    sell_side_liquidity: Optional[float] = None


@dataclass(frozen=True)
class SpreadIntelligenceResult:
    status: str
    allowed: bool
    current_spread: float
    average_spread: float
    maximum_spread: float
    atr_ratio: float
    tp_ratio: float
    anomaly: bool
    spike: bool
    reason: str


class MarketIntelligenceEngine:
    EMA_FAST_PERIOD = 9
    EMA_SLOW_PERIOD = 21
    INDICATOR_PERIOD = 14
    SWING_LOOKBACK = 10
    LOW_VOLATILITY_RATIO = 0.55
    HIGH_VOLATILITY_RATIO = 1.8
    REGIME_CONFIRMATIONS = 3
    FALSE_BREAKOUT_MIN_PENETRATION_ATR = 0.05
    FALSE_BREAKOUT_MIN_REENTRY_ATR = 0.05

    def __init__(self):
        self._confirmed_regime = "UNKNOWN"
        self._candidate_regime = "UNKNOWN"
        self._candidate_count = 0
        self._recent_spreads = deque(maxlen=60)
        self.structure_engine = MarketStructureAnalyzer()
        self.liquidity_engine = LiquidityIntelligenceEngine()

    def analyze(self, rates, atr_period=14,
                momentum_signal: str = "NEUTRAL") -> MarketResult:
        bars = bars_from_rates(rates)
        required_bars = max(
            2 * self.INDICATOR_PERIOD + 1,
            2 * self.SWING_LOOKBACK + 1,
            self.EMA_SLOW_PERIOD,
            atr_period + 1,
        )
        if len(bars) < required_bars:
            return self._unavailable()

        closes = [bar["close"] for bar in bars]
        fast_ema = ema(closes, self.EMA_FAST_PERIOD)
        slow_ema = ema(closes, self.EMA_SLOW_PERIOD)
        atr_values = wilder_atr_series(bars, atr_period)
        valid_atr = [value for value in atr_values if value is not None]
        current_atr = valid_atr[-1] if valid_atr else None
        baseline_atr = median_positive(valid_atr[-20:])
        adx_value = adx(bars, self.INDICATOR_PERIOD)
        rsi_value = rsi(closes, self.INDICATOR_PERIOD)
        if (fast_ema is None or slow_ema is None or current_atr is None
                or adx_value is None or rsi_value is None):
            return self._unavailable()
        if not all(math.isfinite(value) for value in (
                fast_ema, slow_ema, current_atr, adx_value, rsi_value)):
            return self._unavailable()

        last_close = closes[-1]
        if fast_ema > slow_ema and last_close >= fast_ema:
            direction = "BUY"
        elif fast_ema < slow_ema and last_close <= fast_ema:
            direction = "SELL"
        else:
            direction = "NEUTRAL"

        volatility_ratio = (
            current_atr / baseline_atr
            if baseline_atr is not None and baseline_atr > 0
            else 0.0
        )
        if not math.isfinite(volatility_ratio):
            return self._unavailable()
        volatility_level = (
            "LOW" if volatility_ratio < self.LOW_VOLATILITY_RATIO else
            "HIGH" if volatility_ratio > self.HIGH_VOLATILITY_RATIO else
            "MODERATE"
        )
        legacy_structure_direction, false_breakout, false_breakout_direction = (
            self._market_structure(bars, current_atr)
        )
        structure_result = self.structure_engine.analyze(bars, current_atr)
        liquidity_result = self.liquidity_engine.analyze(
            bars, current_atr, structure_result, momentum_signal
        )
        structure_direction = (
            structure_result.direction if structure_result.available
            and structure_result.direction in ("BUY", "SELL")
            else legacy_structure_direction
        )
        reversal_warning = (
            (direction == "BUY" and rsi_value >= 70)
            or (direction == "SELL" and rsi_value <= 30)
        )

        if volatility_level == "LOW":
            condition = "LOW_VOLATILITY"
            regime = "LOW_VOLATILITY"
        elif volatility_level == "HIGH":
            condition = "HIGH_VOLATILITY"
            regime = "HIGH_VOLATILITY"
        elif false_breakout:
            condition = "FALSE_BREAKOUT"
            regime = "POTENTIAL_REVERSAL"
        elif reversal_warning:
            condition = "POTENTIAL_REVERSAL"
            regime = "POTENTIAL_REVERSAL"
        elif adx_value < 18:
            condition = "SIDEWAYS"
            regime = "SIDEWAYS"
        elif adx_value >= 25:
            condition = "STRONG_TREND"
            regime = (
                "STRONG_TREND_UP" if direction == "BUY"
                else "STRONG_TREND_DOWN" if direction == "SELL"
                else "WEAK_TREND"
            )
        else:
            condition = "WEAK_TREND"
            regime = "WEAK_TREND"

        if direction == "NEUTRAL" and adx_value < 18:
            regime = "SIDEWAYS"
        regime = self._apply_regime_hysteresis(regime)

        volatility_score = 100.0 if volatility_level == "MODERATE" else 0.0
        quality = min(100.0, adx_value / 40.0 * 65.0) + volatility_score * 0.35
        if direction == "NEUTRAL":
            quality *= 0.75
        if reversal_warning or false_breakout:
            quality *= 0.7
        confidence = max(0.0, min(100.0, quality))
        if false_breakout:
            false_confidence, false_reason = self._false_breakout_confidence(
                bars, false_breakout_direction, momentum_signal
            )
            reason = false_reason
        else:
            false_confidence = 0.0
            false_reason = "tidak terdeteksi"
            if regime.startswith("STRONG_TREND"):
                reason = f"Trend ADX {adx_value:.1f} dan struktur mendukung {direction}"
            elif regime == "SIDEWAYS":
                reason = f"ADX {adx_value:.1f} dan arah EMA belum menunjukkan trend kuat"
            elif regime in ("LOW_VOLATILITY", "HIGH_VOLATILITY"):
                reason = f"Volatilitas ATR {volatility_level.lower()} menjadi kondisi dominan"
            elif regime == "POTENTIAL_REVERSAL":
                reason = "RSI atau momentum menunjukkan potensi pembalikan"
            else:
                reason = f"ADX {adx_value:.1f} menunjukkan trend lemah"
        if structure_result.available and structure_result.choch:
            reason = f"{reason}; {structure_result.reason}"
        if liquidity_result.sweep_detected:
            reason = f"{reason}; {liquidity_result.reason}"
        return MarketResult(
            available=all(math.isfinite(value) for value in (
                current_atr, adx_value, rsi_value, quality
            )),
            direction=direction,
            condition=condition,
            trend_strength=max(0.0, min(100.0, adx_value)),
            volatility_level=volatility_level,
            volatility_ratio=volatility_ratio,
            reversal_warning=reversal_warning,
            false_breakout=false_breakout,
            false_breakout_direction=false_breakout_direction,
            structure_direction=structure_direction,
            market_quality_score=max(0.0, min(100.0, quality)),
            atr=current_atr,
            rsi_value=rsi_value,
            adx_value=adx_value,
            regime=regime,
            confidence=confidence,
            reason=reason,
            false_breakout_confidence=false_confidence,
            false_breakout_reason=false_reason,
            fast_ema_value=fast_ema,
            last_close=last_close,
            structure_status=(
                "ACTIVE" if structure_result.available else "UNKNOWN"
            ),
            structure_label=structure_result.structure,
            structure_bos=structure_result.bos,
            structure_choch=structure_result.choch,
            structure_choch_direction=structure_result.choch_direction,
            structure_support=structure_result.support,
            structure_resistance=structure_result.resistance,
            structure_confidence=structure_result.confidence,
            structure_reason=structure_result.reason,
            liquidity_status=liquidity_result.status,
            liquidity_sweep=liquidity_result.sweep_detected,
            liquidity_direction=liquidity_result.sweep_direction,
            liquidity_sweep_type=liquidity_result.sweep_type,
            liquidity_confidence=liquidity_result.confidence,
            liquidity_reason=liquidity_result.reason,
            buy_side_liquidity=liquidity_result.buy_side_liquidity,
            sell_side_liquidity=liquidity_result.sell_side_liquidity,
        )

    def _market_structure(self, bars, atr):
        lookback = self.SWING_LOOKBACK
        comparison = bars[-(2 * lookback + 1):-1]
        previous, recent = comparison[:lookback], comparison[lookback:]
        previous_high = max(bar["high"] for bar in previous)
        previous_low = min(bar["low"] for bar in previous)
        recent_high = max(bar["high"] for bar in recent)
        recent_low = min(bar["low"] for bar in recent)
        swing_high = max(bar["high"] for bar in comparison)
        swing_low = min(bar["low"] for bar in comparison)
        latest = bars[-1]

        minimum_penetration = atr * self.FALSE_BREAKOUT_MIN_PENETRATION_ATR
        minimum_reentry = atr * self.FALSE_BREAKOUT_MIN_REENTRY_ATR
        false_up = (
            latest["high"] >= swing_high + minimum_penetration
            and latest["close"] <= swing_high - minimum_reentry
        )
        false_down = (
            latest["low"] <= swing_low - minimum_penetration
            and latest["close"] >= swing_low + minimum_reentry
        )
        if false_up:
            false_direction = "BUY"
        elif false_down:
            false_direction = "SELL"
        else:
            false_direction = "NEUTRAL"

        if latest["close"] > swing_high or (
                recent_high > previous_high and recent_low > previous_low):
            structure = "BUY"
        elif latest["close"] < swing_low or (
                recent_high < previous_high and recent_low < previous_low):
            structure = "SELL"
        else:
            structure = "NEUTRAL"
        return structure, false_up or false_down, false_direction

    def _apply_regime_hysteresis(self, candidate: str) -> str:
        if candidate == self._confirmed_regime:
            self._candidate_regime = candidate
            self._candidate_count = 0
            return self._confirmed_regime
        if candidate == self._candidate_regime:
            self._candidate_count += 1
        else:
            self._candidate_regime = candidate
            self._candidate_count = 1
        if self._candidate_count >= self.REGIME_CONFIRMATIONS:
            self._confirmed_regime = candidate
            self._candidate_count = 0
            return candidate
        return self._confirmed_regime if self._confirmed_regime != "UNKNOWN" else candidate

    def _false_breakout_confidence(self, bars, direction: str,
                                   momentum_signal: str) -> tuple[float, str]:
        lookback = self.SWING_LOOKBACK
        comparison = bars[-(2 * lookback + 1):-1]
        swing_high = max(bar["high"] for bar in comparison)
        swing_low = min(bar["low"] for bar in comparison)
        latest = bars[-1]
        if direction == "BUY":
            excess = max(0.0, latest["high"] - swing_high)
            reentry = max(0.0, swing_high - latest["close"])
            base = 60.0 if latest["close"] < swing_high else 20.0
            reason = "Bullish false breakout: harga menembus resistance lalu tutup kembali di bawahnya"
        elif direction == "SELL":
            excess = max(0.0, swing_low - latest["low"])
            reentry = max(0.0, latest["close"] - swing_low)
            base = 60.0 if latest["close"] > swing_low else 20.0
            reason = "Bearish false breakout: harga menembus support lalu tutup kembali di atasnya"
        else:
            return 0.0, "UNKNOWN"
        atr_values = wilder_atr_series(bars, self.INDICATOR_PERIOD)
        atr = next((value for value in reversed(atr_values) if value is not None), 0.0)
        if atr <= 0:
            return 0.0, "UNKNOWN"
        confidence = base
        confidence += min(20.0, excess / atr * 20.0)
        confidence += min(20.0, reentry / atr * 20.0)
        if momentum_signal == direction:
            confidence -= 15.0
        elif momentum_signal in ("BUY", "SELL"):
            confidence += 10.0
        confidence = max(0.0, min(100.0, confidence))
        return confidence, reason

    def analyze_spread(self, current_spread: float, atr: float,
                       tp_distance: float, point: float,
                       absolute_max_points: float,
                       tp_ratio_limit: float = 0.0,
                       average_multiplier: float = 1.5,
                       anomaly_ratio: float = 2.0) -> SpreadIntelligenceResult:
        values = (current_spread, atr, tp_distance, point)
        if (any(not math.isfinite(value) for value in values)
                or current_spread < 0 or atr < 0 or tp_distance < 0
                or point <= 0 or absolute_max_points < 0
                or tp_ratio_limit < 0 or average_multiplier <= 0
                or anomaly_ratio <= 1):
            return SpreadIntelligenceResult(
                "ERROR", False, 0.0, 0.0, float(absolute_max_points),
                0.0, 0.0, False, False, "data spread atau setting spread tidak valid",
            )
        spread_points = current_spread / point
        prior_spreads = list(self._recent_spreads)
        average = (
            sum(prior_spreads) / len(prior_spreads)
            if self._recent_spreads else current_spread
        )
        if current_spread > 0:
            self._recent_spreads.append(current_spread)
        average_points = average / point
        maximum_points = min(
            float(absolute_max_points),
            average_points * average_multiplier,
        )
        anomaly = (
            average_points > 0
            and spread_points > average_points * anomaly_ratio
        )
        spike = (
            len(self._recent_spreads) >= 3
            and spread_points > average_points * 1.5
        )
        atr_ratio = current_spread / atr if atr > 0 else math.inf
        tp_ratio = current_spread / tp_distance if tp_distance > 0 else math.inf
        blocked = []
        if spread_points > absolute_max_points:
            blocked.append(f"spread {spread_points:.1f} pts melewati batas absolut {absolute_max_points:.1f} pts")
        if spread_points > maximum_points:
            blocked.append(f"spread melewati batas dinamis {maximum_points:.1f} pts")
        if anomaly:
            blocked.append("spread anomaly terdeteksi")
        if spike:
            blocked.append("spread spike terdeteksi")
        if tp_ratio_limit > 0 and tp_ratio > tp_ratio_limit:
            blocked.append(
                f"spread {tp_ratio * 100:.1f}% dari TP (maks {tp_ratio_limit * 100:.1f}%)"
            )
        if blocked:
            status = "BLOCKED"
            allowed = False
            reason = ", ".join(blocked)
        elif anomaly or spike:
            status = "WARNING"
            allowed = True
            reason = "spread tidak normal tetapi masih di bawah batas entry"
        else:
            status = "ACTIVE"
            allowed = True
            reason = f"spread normal {spread_points:.1f} pts"
        return SpreadIntelligenceResult(
            status, allowed, spread_points, average_points,
            maximum_points, atr_ratio, tp_ratio,
            anomaly, spike, reason,
        )

    @staticmethod
    def _unavailable() -> MarketResult:
        return MarketResult(
            available=False,
            direction="NEUTRAL",
            condition="NO_DATA",
            trend_strength=0.0,
            volatility_level="UNKNOWN",
            volatility_ratio=0.0,
            reversal_warning=False,
            false_breakout=False,
            false_breakout_direction="NEUTRAL",
            structure_direction="NEUTRAL",
            market_quality_score=0.0,
            atr=0.0,
            rsi_value=50.0,
            adx_value=0.0,
        )

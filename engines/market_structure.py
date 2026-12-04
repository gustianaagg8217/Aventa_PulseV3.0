"""Closed-candle market-structure analysis."""

import math
from dataclasses import dataclass
from typing import Optional, Tuple


@dataclass(frozen=True)
class MarketStructureResult:
    available: bool
    direction: str
    structure: str
    trend: str
    higher_high: bool
    higher_low: bool
    lower_high: bool
    lower_low: bool
    bos: bool
    choch: bool
    choch_direction: str
    support: Optional[float]
    resistance: Optional[float]
    swing_high: Optional[float]
    swing_low: Optional[float]
    swing_highs: Tuple[float, ...]
    swing_lows: Tuple[float, ...]
    confidence: float
    reason: str


class MarketStructureAnalyzer:
    def __init__(
        self,
        *,
        lookback: int = 10,
        pivot_width: int = 2,
        tolerance_atr: float = 0.1,
        minimum_level_spacing_atr: float = 0.2,
    ):
        numeric_parameters = (tolerance_atr, minimum_level_spacing_atr)
        if (isinstance(lookback, bool) or not isinstance(lookback, int)
                or lookback < 2 or isinstance(pivot_width, bool)
                or not isinstance(pivot_width, int) or pivot_width < 1
                or any(isinstance(value, bool)
                       or not isinstance(value, (int, float))
                       or not math.isfinite(value) or value < 0
                       for value in numeric_parameters)):
            raise ValueError("Parameter Market Structure tidak valid")
        self.lookback = lookback
        self.pivot_width = pivot_width
        self.tolerance_atr = tolerance_atr
        self.minimum_level_spacing_atr = minimum_level_spacing_atr

    def analyze(self, bars, atr: float) -> MarketStructureResult:
        if (isinstance(atr, bool) or not isinstance(atr, (int, float))
                or not math.isfinite(atr) or atr <= 0):
            return self._unavailable()
        try:
            if len(bars) < 2 * self.lookback + 1:
                return self._unavailable()
        except TypeError:
            return self._unavailable()
        if not self._valid_bars(bars):
            return self._unavailable()

        tolerance = atr * self.tolerance_atr
        highs = [bar["high"] for bar in bars]
        lows = [bar["low"] for bar in bars]
        high_indices = self._pivot_indices(highs, is_high=True)
        low_indices = self._pivot_indices(lows, is_high=False)
        swing_highs = tuple(highs[index] for index in high_indices[-8:])
        swing_lows = tuple(lows[index] for index in low_indices[-8:])

        higher_high = lower_high = False
        higher_low = lower_low = False
        pivot_trend = "NEUTRAL"
        if len(swing_highs) >= 2 and len(swing_lows) >= 2:
            higher_high = swing_highs[-1] > swing_highs[-2] + tolerance
            lower_high = swing_highs[-1] < swing_highs[-2] - tolerance
            higher_low = swing_lows[-1] > swing_lows[-2] + tolerance
            lower_low = swing_lows[-1] < swing_lows[-2] - tolerance
            if higher_high and higher_low:
                pivot_trend = "BUY"
            elif lower_high and lower_low:
                pivot_trend = "SELL"

        comparison = bars[-(2 * self.lookback + 1):-1]
        previous = comparison[:self.lookback]
        recent = comparison[self.lookback:]
        previous_high = max(bar["high"] for bar in previous)
        previous_low = min(bar["low"] for bar in previous)
        recent_high = max(bar["high"] for bar in recent)
        recent_low = min(bar["low"] for bar in recent)
        if pivot_trend == "NEUTRAL":
            higher_high = recent_high > previous_high + tolerance
            lower_high = recent_high < previous_high - tolerance
            higher_low = recent_low > previous_low + tolerance
            lower_low = recent_low < previous_low - tolerance
            if higher_high and higher_low:
                pivot_trend = "BUY"
            elif lower_high and lower_low:
                pivot_trend = "SELL"

        latest_close = bars[-1]["close"]
        reference_high = swing_highs[-1] if swing_highs else recent_high
        reference_low = swing_lows[-1] if swing_lows else recent_low
        break_up = latest_close > reference_high + tolerance
        break_down = latest_close < reference_low - tolerance
        choch_direction = "NEUTRAL"
        if pivot_trend == "SELL" and break_up:
            choch_direction = "BUY"
        elif pivot_trend == "BUY" and break_down:
            choch_direction = "SELL"
        choch = choch_direction in ("BUY", "SELL")
        bos = (break_up or break_down) and not choch

        direction = (
            choch_direction if choch else
            "BUY" if pivot_trend == "BUY" or (break_up and not break_down) else
            "SELL" if pivot_trend == "SELL" or (break_down and not break_up) else
            "NEUTRAL"
        )
        structure = (
            "BULLISH" if direction == "BUY" else
            "BEARISH" if direction == "SELL" else "RANGE"
        )
        trend = (
            "UPTREND" if direction == "BUY" else
            "DOWNTREND" if direction == "SELL" else "UNCONFIRMED"
        )

        high_levels = list(swing_highs) or [recent_high]
        low_levels = list(swing_lows) or [recent_low]
        support_candidates = [level for level in low_levels if level <= latest_close]
        resistance_candidates = [
            level for level in high_levels if level >= latest_close
        ]
        support = max(support_candidates) if support_candidates else None
        resistance = (
            min(resistance_candidates) if resistance_candidates else None
        )
        if (support is not None and resistance is not None
                and resistance - support < atr * self.minimum_level_spacing_atr):
            if latest_close - support <= resistance - latest_close:
                resistance = None
            else:
                support = None

        confidence = 80.0 if len(swing_highs) >= 2 and len(swing_lows) >= 2 else 60.0
        if direction == "NEUTRAL":
            confidence = 35.0
        if bos or choch:
            confidence = min(100.0, confidence + 10.0)
        reason = self._reason(
            direction, higher_high, higher_low, lower_high, lower_low, bos, choch
        )
        return MarketStructureResult(
            available=True,
            direction=direction,
            structure=structure,
            trend=trend,
            higher_high=higher_high,
            higher_low=higher_low,
            lower_high=lower_high,
            lower_low=lower_low,
            bos=bos,
            choch=choch,
            choch_direction=choch_direction,
            support=support,
            resistance=resistance,
            swing_high=high_levels[-1] if high_levels else None,
            swing_low=low_levels[-1] if low_levels else None,
            swing_highs=swing_highs,
            swing_lows=swing_lows,
            confidence=confidence,
            reason=reason,
        )

    def _pivot_indices(self, values, *, is_high: bool) -> list[int]:
        width = self.pivot_width
        indices = []
        for index in range(width, len(values) - width):
            left = values[index - width:index]
            right = values[index + 1:index + width + 1]
            value = values[index]
            if is_high:
                pivot = all(value > other for other in left) and all(
                    value >= other for other in right
                )
            else:
                pivot = all(value < other for other in left) and all(
                    value <= other for other in right
                )
            if pivot:
                indices.append(index)
        return indices

    @staticmethod
    def _valid_bars(bars) -> bool:
        try:
            for bar in bars:
                values = (bar["high"], bar["low"], bar["close"])
                if (not all(math.isfinite(value) for value in values)
                        or bar["high"] < bar["low"]
                        or not bar["low"] <= bar["close"] <= bar["high"]):
                    return False
        except (KeyError, TypeError):
            return False
        return True

    @staticmethod
    def _reason(direction, hh, hl, lh, ll, bos, choch) -> str:
        if choch:
            return f"CHoCH terkonfirmasi ke arah {direction}"
        if bos:
            return f"BOS terkonfirmasi ke arah {direction}"
        if direction == "BUY":
            label = "HH/HL mengonfirmasi struktur bullish"
        elif direction == "SELL":
            label = "LH/LL mengonfirmasi struktur bearish"
        else:
            label = "belum ada struktur arah yang terkonfirmasi"
        return label

    @staticmethod
    def _unavailable() -> MarketStructureResult:
        return MarketStructureResult(
            False, "NEUTRAL", "UNKNOWN", "UNKNOWN",
            False, False, False, False, False, False, "UNKNOWN",
            None, None, None, None, (), (), 0.0,
            "data candle/ATR belum cukup untuk market structure",
        )

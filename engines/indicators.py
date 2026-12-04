import math
from statistics import median
from typing import Dict, Iterable, List, Optional


Bar = Dict[str, float]


def bars_from_rates(rates) -> List[Bar]:
    if rates is None:
        return []
    try:
        bars = sorted(rates, key=lambda row: int(row["time"]))
        normalized = []
        for row in bars:
            high = float(row["high"])
            low = float(row["low"])
            close = float(row["close"])
            if (not all(math.isfinite(value) for value in (high, low, close))
                    or high < low):
                return []
            normalized.append({
                "time": int(row["time"]),
                "high": high,
                "low": low,
                "close": close,
            })
        return normalized
    except (KeyError, TypeError, ValueError, OverflowError):
        return []


def true_ranges(bars: List[Bar]) -> List[float]:
    result = []
    for previous, current in zip(bars, bars[1:]):
        result.append(max(
            current["high"] - current["low"],
            abs(current["high"] - previous["close"]),
            abs(current["low"] - previous["close"]),
        ))
    return result


def wilder_atr_series(bars: List[Bar], period: int) -> List[Optional[float]]:
    ranges = true_ranges(bars)
    if period <= 0 or len(ranges) < period:
        return []
    atr = sum(ranges[:period]) / period
    result = [None] * (period - 1) + [atr]
    for true_range in ranges[period:]:
        atr = ((atr * (period - 1)) + true_range) / period
        result.append(atr)
    return result


def wilder_atr(bars: List[Bar], period: int) -> Optional[float]:
    values = wilder_atr_series(bars, period)
    return values[-1] if values else None


def ema(values: List[float], period: int) -> Optional[float]:
    if period <= 0 or len(values) < period:
        return None
    current = sum(values[:period]) / period
    multiplier = 2.0 / (period + 1)
    for value in values[period:]:
        current = (value - current) * multiplier + current
    return current


def rsi(values: List[float], period: int) -> Optional[float]:
    if period <= 0 or len(values) <= period:
        return None
    changes = [current - previous
               for previous, current in zip(values, values[1:])]
    gains = [max(change, 0.0) for change in changes]
    losses = [max(-change, 0.0) for change in changes]
    average_gain = sum(gains[:period]) / period
    average_loss = sum(losses[:period]) / period
    for gain, loss in zip(gains[period:], losses[period:]):
        average_gain = ((average_gain * (period - 1)) + gain) / period
        average_loss = ((average_loss * (period - 1)) + loss) / period
    if average_loss == 0:
        return 50.0 if average_gain == 0 else 100.0
    relative_strength = average_gain / average_loss
    return 100.0 - 100.0 / (1.0 + relative_strength)


def adx(bars: List[Bar], period: int) -> Optional[float]:
    if period <= 0 or len(bars) < (2 * period + 1):
        return None

    ranges = []
    positive_moves = []
    negative_moves = []
    for previous, current in zip(bars, bars[1:]):
        up_move = current["high"] - previous["high"]
        down_move = previous["low"] - current["low"]
        positive_moves.append(up_move if up_move > down_move and up_move > 0 else 0.0)
        negative_moves.append(down_move if down_move > up_move and down_move > 0 else 0.0)
        ranges.append(max(
            current["high"] - current["low"],
            abs(current["high"] - previous["close"]),
            abs(current["low"] - previous["close"]),
        ))

    smooth_range = sum(ranges[:period])
    smooth_positive = sum(positive_moves[:period])
    smooth_negative = sum(negative_moves[:period])
    dx_values = []
    for index in range(period - 1, len(ranges)):
        if index >= period:
            smooth_range += ranges[index] - smooth_range / period
            smooth_positive += positive_moves[index] - smooth_positive / period
            smooth_negative += negative_moves[index] - smooth_negative / period
        if smooth_range <= 0:
            dx_values.append(0.0)
            continue
        positive_di = 100.0 * smooth_positive / smooth_range
        negative_di = 100.0 * smooth_negative / smooth_range
        denominator = positive_di + negative_di
        dx_values.append(
            0.0 if denominator <= 0 else
            100.0 * abs(positive_di - negative_di) / denominator
        )

    if len(dx_values) < period:
        return None
    current_adx = sum(dx_values[:period]) / period
    for dx_value in dx_values[period:]:
        current_adx = ((current_adx * (period - 1)) + dx_value) / period
    return current_adx


def median_positive(values: Iterable[Optional[float]]) -> Optional[float]:
    positive = [value for value in values
                if value is not None and math.isfinite(value) and value > 0]
    return median(positive) if positive else None

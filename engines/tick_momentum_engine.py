from collections import deque
from dataclasses import dataclass
import math
from typing import Optional


@dataclass(frozen=True)
class MomentumResult:
    signal: Optional[str]
    direction: str
    strength: str
    confidence: float
    move_points: float
    up_ratio: float
    acceleration_points: float
    acceleration_state: str
    exhausted: bool
    tick_activity: int


class TickMomentumEngine:
    def __init__(self, window_ticks: int, min_move_points: float,
                 min_tick_ratio: float):
        if window_ticks < 2:
            raise ValueError("Tick window minimal 2")
        self.window_ticks = window_ticks
        self.mid = deque(maxlen=window_ticks)
        self.min_move_points = min_move_points
        self.min_tick_ratio = min_tick_ratio

    def push(self, tick) -> None:
        self.mid.append((tick.bid + tick.ask) / 2.0)

    def reset(self) -> None:
        self.mid.clear()

    def evaluate(self, point: float, min_move_points=None,
                 min_tick_ratio=None) -> MomentumResult:
        if not math.isfinite(point) or point <= 0:
            raise ValueError("Point symbol harus valid dan lebih besar dari nol")
        move_threshold = (self.min_move_points if min_move_points is None
                          else min_move_points)
        ratio_threshold = (self.min_tick_ratio if min_tick_ratio is None
                           else min_tick_ratio)
        if (not math.isfinite(move_threshold) or move_threshold < 0
                or not math.isfinite(ratio_threshold)
                or not 0.5 < ratio_threshold <= 1):
            raise ValueError("Ambang momentum atau rasio tick tidak valid")
        if len(self.mid) < self.window_ticks:
            return self._empty_result()

        values = list(self.mid)
        move = (values[-1] - values[0]) / point
        diffs = [b - a for a, b in zip(values, values[1:]) if b != a]
        if not diffs:
            return self._empty_result()

        up_ratio = sum(1 for diff in diffs if diff > 0) / len(diffs)
        direction = "BUY" if move > 0 else "SELL" if move < 0 else "NEUTRAL"
        directional_ratio = up_ratio if direction == "BUY" else 1 - up_ratio
        signal = None
        if move >= move_threshold and up_ratio >= ratio_threshold:
            signal = "BUY"
        elif move <= -move_threshold and directional_ratio >= ratio_threshold:
            signal = "SELL"

        midpoint = len(values) // 2
        previous_move = (values[midpoint] - values[0]) / point
        recent_move = (values[-1] - values[midpoint]) / point
        acceleration = recent_move - previous_move
        direction_sign = 1 if direction == "BUY" else -1 if direction == "SELL" else 0
        directional_acceleration = acceleration * direction_sign
        epsilon = max(move_threshold * 0.05, 0.5)
        if directional_acceleration > epsilon:
            acceleration_state = "ACCELERATING"
        elif directional_acceleration < -epsilon:
            acceleration_state = "DECELERATING"
        else:
            acceleration_state = "STEADY"

        previous_directional_move = previous_move * direction_sign
        recent_directional_move = recent_move * direction_sign
        exhausted = bool(
            direction_sign
            and previous_directional_move > 0
            and (
                recent_directional_move <= 0
                or recent_directional_move < previous_directional_move * 0.25
            )
        )

        move_score = min(abs(move) / max(move_threshold, 1e-12), 2.0) / 2.0
        confidence = min(100.0, 100.0 * (0.5 * move_score
                                         + 0.5 * directional_ratio))
        if acceleration_state == "DECELERATING":
            confidence *= 0.8
        if exhausted:
            confidence *= 0.5

        strength = ("STRONG" if confidence >= 85 else
                    "MODERATE" if confidence >= 70 else "WEAK")
        return MomentumResult(
            signal=signal,
            direction=direction,
            strength=strength,
            confidence=confidence,
            move_points=move,
            up_ratio=up_ratio,
            acceleration_points=acceleration,
            acceleration_state=acceleration_state,
            exhausted=exhausted,
            tick_activity=len(self.mid),
        )

    def _empty_result(self) -> MomentumResult:
        return MomentumResult(
            signal=None,
            direction="NEUTRAL",
            strength="WEAK",
            confidence=0.0,
            move_points=0.0,
            up_ratio=0.0,
            acceleration_points=0.0,
            acceleration_state="STEADY",
            exhausted=False,
            tick_activity=len(self.mid),
        )

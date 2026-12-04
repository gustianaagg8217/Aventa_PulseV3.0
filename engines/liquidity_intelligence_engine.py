"""Liquidity-pool and confirmed sweep analysis."""

import math
from dataclasses import dataclass
from typing import Optional

from engines.market_structure import MarketStructureResult


@dataclass(frozen=True)
class LiquidityResult:
    available: bool
    status: str
    equal_highs: bool
    equal_lows: bool
    buy_side_liquidity: Optional[float]
    sell_side_liquidity: Optional[float]
    sweep_detected: bool
    sweep_direction: str
    sweep_type: str
    confidence: float
    reason: str


class LiquidityIntelligenceEngine:
    def __init__(
        self,
        *,
        equal_level_tolerance_atr: float = 0.15,
        minimum_sweep_atr: float = 0.05,
    ):
        values = (equal_level_tolerance_atr, minimum_sweep_atr)
        if any(isinstance(value, bool)
               or not isinstance(value, (int, float))
               or not math.isfinite(value) or value <= 0 for value in values):
            raise ValueError("Parameter Liquidity Intelligence tidak valid")
        self.equal_level_tolerance_atr = equal_level_tolerance_atr
        self.minimum_sweep_atr = minimum_sweep_atr

    def analyze(
        self,
        bars,
        atr: float,
        structure: MarketStructureResult,
        momentum_signal: str = "NEUTRAL",
    ) -> LiquidityResult:
        if (not structure.available or isinstance(atr, bool)
                or not isinstance(atr, (int, float))
                or not math.isfinite(atr) or atr <= 0
                or not self._has_enough_bars(bars)
                or not self._valid_bars(bars)):
            return self._unknown()

        tolerance = atr * self.equal_level_tolerance_atr
        equal_high_pool = self._equal_pool(structure.swing_highs, tolerance)
        equal_low_pool = self._equal_pool(structure.swing_lows, tolerance)
        buy_side = (
            equal_high_pool if equal_high_pool is not None
            else structure.swing_high
        )
        sell_side = (
            equal_low_pool if equal_low_pool is not None
            else structure.swing_low
        )
        latest = bars[-1]
        previous = bars[-2]
        penetration = atr * self.minimum_sweep_atr
        buy_side_sweep = (
            buy_side is not None
            and latest["high"] > buy_side + penetration
            and latest["close"] < buy_side
            and (
                momentum_signal == "SELL"
                or latest["close"] < previous["close"]
            )
        )
        sell_side_sweep = (
            sell_side is not None
            and latest["low"] < sell_side - penetration
            and latest["close"] > sell_side
            and (
                momentum_signal == "BUY"
                or latest["close"] > previous["close"]
            )
        )

        if buy_side_sweep and sell_side_sweep:
            return LiquidityResult(
                True, "WARNING", equal_high_pool is not None,
                equal_low_pool is not None, buy_side, sell_side, True,
                "UNKNOWN", "CONFLICTING", 0.0,
                "sweep dua sisi terdeteksi; arah tetap UNKNOWN",
            )
        if buy_side_sweep:
            confidence = self._sweep_confidence(
                latest["high"] - buy_side,
                buy_side - latest["close"], atr,
                momentum_signal == "SELL",
            )
            return LiquidityResult(
                True, "ACTIVE", equal_high_pool is not None,
                equal_low_pool is not None, buy_side, sell_side, True,
                "SELL", "BUY_SIDE", confidence,
                "buy-side liquidity tersapu lalu harga ditutup kembali di bawah level",
            )
        if sell_side_sweep:
            confidence = self._sweep_confidence(
                sell_side - latest["low"],
                latest["close"] - sell_side, atr,
                momentum_signal == "BUY",
            )
            return LiquidityResult(
                True, "ACTIVE", equal_high_pool is not None,
                equal_low_pool is not None, buy_side, sell_side, True,
                "BUY", "SELL_SIDE", confidence,
                "sell-side liquidity tersapu lalu harga ditutup kembali di atas level",
            )

        pool_detail = []
        if equal_high_pool is not None:
            pool_detail.append("equal highs")
        if equal_low_pool is not None:
            pool_detail.append("equal lows")
        detail = ", ".join(pool_detail) if pool_detail else "belum ada equal-level pool"
        return LiquidityResult(
            True, "ACTIVE", equal_high_pool is not None,
            equal_low_pool is not None, buy_side, sell_side, False,
            "NEUTRAL", "NONE", 0.0,
            f"{detail}; belum ada sweep terkonfirmasi",
        )

    def _equal_pool(self, levels, tolerance: float) -> Optional[float]:
        if len(levels) < 2:
            return None
        best = []
        for index, level in enumerate(levels):
            cluster = [
                candidate for candidate in levels[index:]
                if abs(candidate - level) <= tolerance
            ]
            if len(cluster) > len(best):
                best = cluster
        return sum(best) / len(best) if len(best) >= 2 else None

    @staticmethod
    def _sweep_confidence(
        penetration: float, rejection: float, atr: float, momentum_confirmed: bool
    ) -> float:
        score = 55.0 + min(20.0, penetration / atr * 20.0)
        score += min(15.0, rejection / atr * 15.0)
        if momentum_confirmed:
            score += 10.0
        return min(100.0, score)

    @staticmethod
    def _has_enough_bars(bars) -> bool:
        try:
            return len(bars) >= 3
        except TypeError:
            return False

    @staticmethod
    def _valid_bars(bars) -> bool:
        try:
            return all(
                all(math.isfinite(bar[key]) for key in ("high", "low", "close"))
                and bar["high"] >= bar["low"]
                and bar["low"] <= bar["close"] <= bar["high"]
                for bar in bars
            )
        except (KeyError, TypeError):
            return False

    @staticmethod
    def _unknown() -> LiquidityResult:
        return LiquidityResult(
            False, "UNKNOWN", False, False, None, None, False,
            "UNKNOWN", "UNKNOWN", 0.0,
            "data liquidity/market structure tidak cukup atau tidak valid",
        )

"""Select one compatible entry profile from market and confirmation state."""

from dataclasses import dataclass


PROFILE_SCALP = "SCALP"
PROFILE_TREND = "TREND"


@dataclass(frozen=True)
class StrategySelection:
    profile: str
    reason: str


class StrategySelector:
    def select(
        self,
        side,
        market,
        trend_open: int,
        *,
        hybrid_enabled: bool,
        minimum_adx: float,
        maximum_trend_positions: int,
        multi_timeframe=None,
        require_multi_timeframe: bool = False,
    ) -> StrategySelection:
        if (not hybrid_enabled or side not in ("BUY", "SELL")
                or market is None or not market.available):
            return StrategySelection(PROFILE_SCALP, "profil SCALP aktif")
        if (market.condition != "STRONG_TREND"
                or market.direction != side
                or market.adx_value < minimum_adx
                or trend_open >= maximum_trend_positions):
            return StrategySelection(
                PROFILE_SCALP,
                "syarat trend/ADX/slot untuk profil TREND belum terpenuhi",
            )
        if require_multi_timeframe and (
                multi_timeframe is None
                or not multi_timeframe.confirmed
                or multi_timeframe.direction != side):
            return StrategySelection(
                PROFILE_SCALP,
                "profil TREND menunggu konfirmasi multi-timeframe",
            )
        return StrategySelection(
            PROFILE_TREND, f"trend {side} terkonfirmasi untuk profil TREND"
        )

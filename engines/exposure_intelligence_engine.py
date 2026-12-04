"""Directional and currency exposure checks for multi-symbol readiness."""

import math
from dataclasses import dataclass, field
from typing import Iterable, Optional


@dataclass(frozen=True)
class ExposureResult:
    status: str
    allowed: bool
    direction: str
    gross_lots: float
    directional_lots: dict
    currency_lots: dict
    correlated_lots: float
    confidence: float
    reason: str
    blocked_positions: tuple[int, ...] = ()


class ExposureIntelligenceEngine:
    """Best-effort correlation/currency exposure with fail-closed opt-in."""

    CURRENCY_BASE = {
        "EURUSD": ("EUR", "USD"),
        "GBPUSD": ("GBP", "USD"),
        "USDJPY": ("USD", "JPY"),
        "USDCAD": ("USD", "CAD"),
        "AUDUSD": ("AUD", "USD"),
        "NZDUSD": ("NZD", "USD"),
        "USDCHF": ("USD", "CHF"),
        "XAUUSD": ("XAU", "USD"),
    }
    CORRELATED = {
        frozenset(("EURUSD", "GBPUSD")): 0.65,
        frozenset(("AUDUSD", "NZDUSD")): 0.70,
        frozenset(("EURUSD", "AUDUSD")): 0.55,
        frozenset(("GBPUSD", "AUDUSD")): 0.50,
        frozenset(("USDJPY", "USDCAD")): 0.45,
    }

    def evaluate(
        self,
        symbol: str,
        candidate_side: str,
        candidate_volume: float,
        open_positions: Iterable,
        *,
        enabled: bool,
        max_directional_lots: float = 0.0,
        max_currency_lots: float = 0.0,
        max_correlated_lots: float = 0.0,
    ) -> ExposureResult:
        if not enabled:
            return ExposureResult(
                "DISABLED", True, "NEUTRAL", 0.0, {}, {}, 0.0,
                100.0, "exposure intelligence nonaktif",
            )
        if candidate_side not in ("BUY", "SELL"):
            return ExposureResult(
                "WAITING", True, "NEUTRAL", 0.0, {}, {}, 0.0,
                100.0, "menunggu sinyal arah untuk exposure",
            )
        if (not isinstance(symbol, str) or symbol.upper() not in self.CURRENCY_BASE
                or candidate_side not in ("BUY", "SELL")
                or isinstance(candidate_volume, bool)
                or not isinstance(candidate_volume, (int, float))
                or not math.isfinite(candidate_volume) or candidate_volume <= 0):
            return ExposureResult(
                "BLOCKED", False, "NEUTRAL", 0.0, {}, {}, 0.0,
                100.0, "symbol, arah, atau volume exposure tidak valid",
            )

        symbol = symbol.upper()
        directional = {"BUY": 0.0, "SELL": 0.0}
        currencies = {}
        gross = 0.0
        correlated_lots = candidate_volume
        blocked_positions = []

        for position in open_positions:
            ticket = getattr(position, "ticket", None)
            position_symbol = getattr(position, "symbol", None)
            position_type = getattr(position, "type", None)
            volume = getattr(position, "volume", None)
            if (not isinstance(ticket, int) or isinstance(ticket, bool) or ticket <= 0
                    or not isinstance(position_symbol, str)
                    or position_symbol.upper() not in self.CURRENCY_BASE
                    or position_type not in (0, 1)
                    or isinstance(volume, bool)
                    or not isinstance(volume, (int, float))
                    or not math.isfinite(volume) or volume <= 0):
                if isinstance(ticket, int) and ticket > 0:
                    blocked_positions.append(ticket)
                continue
            position_symbol = position_symbol.upper()
            side = "BUY" if position_type == 0 else "SELL"
            directional[side] += float(volume)
            gross += float(volume)
            for currency in self.CURRENCY_BASE[position_symbol]:
                currencies[currency] = currencies.get(currency, 0.0) + float(volume)
            pair_key = frozenset((symbol, position_symbol))
            if pair_key in self.CORRELATED:
                correlated_lots += float(volume) * self.CORRELATED[pair_key]

        candidate_directional = candidate_volume
        if candidate_side == "BUY":
            directional["BUY"] += candidate_directional
        else:
            directional["SELL"] += candidate_directional
        gross += candidate_volume
        for currency in self.CURRENCY_BASE[symbol]:
            currencies[currency] = currencies.get(currency, 0.0) + candidate_volume

        if blocked_positions:
            return ExposureResult(
                "BLOCKED", False, candidate_side, gross,
                directional, currencies, correlated_lots, 100.0,
                "posisi terbuka memiliki data exposure tidak valid",
                tuple(sorted(set(blocked_positions))),
            )

        reasons = []
        if max_directional_lots > 0:
            candidate_net = directional[candidate_side]
            if candidate_net > max_directional_lots:
                reasons.append(
                    f"exposure arah {candidate_side} {candidate_net:.2f} lot "
                    f"melewati batas {max_directional_lots:.2f}"
                )
        if max_currency_lots > 0:
            for currency in self.CURRENCY_BASE[symbol]:
                value = currencies.get(currency, 0.0)
                if value > max_currency_lots:
                    reasons.append(
                        f"exposure mata uang {currency} {value:.2f} lot "
                        f"melewati batas {max_currency_lots:.2f}"
                    )
        if max_correlated_lots > 0 and correlated_lots > max_correlated_lots:
            reasons.append(
                f"exposure terkorelasi {correlated_lots:.2f} lot "
                f"melewati batas {max_correlated_lots:.2f}"
            )
        if reasons:
            return ExposureResult(
                "BLOCKED", False, candidate_side, gross,
                directional, currencies, correlated_lots, 95.0,
                "; ".join(reasons), tuple(blocked_positions),
            )
        return ExposureResult(
            "ACTIVE", True, candidate_side, gross,
            directional, currencies, correlated_lots, 90.0,
            "exposure directional/currency/correlation dalam batas",
            tuple(blocked_positions),
        )

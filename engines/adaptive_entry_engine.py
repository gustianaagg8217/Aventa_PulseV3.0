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
    stages: dict = field(default_factory=dict)

    @property
    def allowed(self) -> bool:
        return self.status == "READY" and self.direction in ("BUY", "SELL")

    @property
    def action(self) -> str:
        if self.allowed:
            return self.direction or "REJECT"
        return "WAIT" if self.status == "WAITING" else "REJECT"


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
    STRUCTURE_CONFLICT_CONFIDENCE = 75.0
    LIQUIDITY_CONFLICT_CONFIDENCE = 75.0

    def evaluate(self, momentum: MomentumResult, market: MarketResult,
                 blocking_reasons: List[str], minimum_score: float,
                 weights: Dict[str, float],
                 neutral_min_adx: float = 0.0,
                 current_price: Optional[float] = None,
                 max_extension_atr: float = 0.0,
                 minimum_momentum_confidence: float = 0.0,
                 risk_blocking_reasons: Optional[List[str]] = None,
                 multi_timeframe=None,
                 require_multi_timeframe: bool = False,
                 ) -> AdaptiveEntryDecision:
        stages = {
            "initial_signal": {"status": "WAITING", "reason": "menunggu sinyal"},
            "market_validation": {"status": "WAITING", "reason": "belum diperiksa"},
            "trend_validation": {"status": "WAITING", "reason": "belum diperiksa"},
            "momentum_validation": {"status": "WAITING", "reason": "belum diperiksa"},
            "structure_validation": {"status": "WAITING", "reason": "belum diperiksa"},
            "liquidity_validation": {"status": "WAITING", "reason": "belum diperiksa"},
            "multi_timeframe_validation": {"status": "WAITING", "reason": "belum diperiksa"},
            "execution_validation": {"status": "WAITING", "reason": "belum diperiksa"},
            "risk_validation": {"status": "WAITING", "reason": "belum diperiksa"},
            "final": {"status": "WAITING", "reason": "belum diputuskan"},
        }
        if momentum.signal not in ("BUY", "SELL"):
            stages["initial_signal"] = {
                "status": "WAITING", "reason": "menunggu sinyal momentum"
            }
            return AdaptiveEntryDecision(
                "WAITING", None, 0.0, "menunggu sinyal momentum", {}, stages
            )
        stages["initial_signal"] = {
            "status": "PASS", "reason": f"sinyal awal {momentum.signal}"
        }
        if risk_blocking_reasons:
            stages["risk_validation"] = {
                "status": "VETO", "reason": ", ".join(risk_blocking_reasons)
            }
            stages["final"] = {
                "status": "REJECT",
                "reason": stages["risk_validation"]["reason"],
            }
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, 0.0,
                stages["risk_validation"]["reason"], {}, stages,
            )
        stages["risk_validation"] = {
            "status": "PASS",
            "reason": "batas portfolio lolos; margin order tetap divalidasi sebelum kirim",
        }
        if not market.available:
            stages["market_validation"] = {
                "status": "BLOCKED", "reason": "data market belum valid"
            }
            stages["final"] = {"status": "REJECT", "reason": "data market belum valid"}
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, 0.0, "data market belum valid", {}, stages
            )
        if (not math.isfinite(market.confidence)
                or not 0 <= market.confidence <= 100
                or not math.isfinite(market.trend_strength)
                or not math.isfinite(market.volatility_ratio)):
            stages["market_validation"] = {
                "status": "BLOCKED", "reason": "data market tidak valid"
            }
            stages["final"] = {
                "status": "REJECT", "reason": "data market tidak valid"
            }
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, 0.0, "data market tidak valid", {}, stages
            )
        stages["market_validation"] = {
            "status": "PASS",
            "reason": f"regime {market.regime} · confidence {market.confidence:.0f}%",
        }
        if (not math.isfinite(minimum_momentum_confidence)
                or not 0 <= minimum_momentum_confidence <= 100
                or not math.isfinite(momentum.confidence)
                or not 0 <= momentum.confidence <= 100):
            stages["momentum_validation"] = {
                "status": "BLOCKED", "reason": "confidence momentum tidak valid"
            }
            stages["final"] = {
                "status": "REJECT", "reason": stages["momentum_validation"]["reason"]
            }
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, 0.0,
                stages["momentum_validation"]["reason"], {}, stages,
            )

        components = self._components(momentum, market)
        expected_weights = set(components)
        if set(weights) != expected_weights:
            stages["final"] = {
                "status": "REJECT", "reason": "konfigurasi bobot entry tidak lengkap"
            }
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, 0.0, "konfigurasi bobot entry tidak lengkap",
                components, stages,
            )
        try:
            valid_weights = {key: float(weights[key]) for key in components}
        except (TypeError, ValueError, OverflowError):
            stages["final"] = {"status": "REJECT", "reason": "bobot entry tidak valid"}
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, 0.0, "bobot entry tidak valid", components,
                stages,
            )
        if any(not math.isfinite(value) or value <= 0
               for value in valid_weights.values()):
            stages["final"] = {"status": "REJECT", "reason": "bobot entry tidak valid"}
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, 0.0, "bobot entry tidak valid", components,
                stages,
            )
        total_weight = sum(valid_weights.values())
        score = sum(
            components[key] * valid_weights.get(key, 0.0)
            for key in components
        ) / total_weight
        score = max(0.0, min(100.0, score))

        if market.volatility_level in ("LOW", "HIGH"):
            stages["market_validation"] = {
                "status": "BLOCKED",
                "reason": f"volatilitas {market.volatility_level.lower()} tidak layak",
            }
            stages["final"] = {
                "status": "REJECT", "reason": stages["market_validation"]["reason"]
            }
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, score,
                stages["market_validation"]["reason"], components, stages,
            )
        if momentum.exhausted:
            stages["momentum_validation"] = {
                "status": "BLOCKED", "reason": "momentum mengalami exhaustion"
            }
            stages["final"] = {
                "status": "REJECT", "reason": stages["momentum_validation"]["reason"]
            }
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, score, stages["momentum_validation"]["reason"],
                components, stages,
            )
        if momentum.confidence < minimum_momentum_confidence:
            stages["momentum_validation"] = {
                "status": "BLOCKED",
                "reason": (
                    f"confidence momentum {momentum.confidence:.1f} di bawah "
                    f"minimum {minimum_momentum_confidence:.1f}"
                ),
            }
            stages["final"] = {
                "status": "REJECT", "reason": stages["momentum_validation"]["reason"]
            }
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, score,
                stages["momentum_validation"]["reason"], components, stages,
            )
        stages["momentum_validation"] = {
            "status": "PASS",
            "reason": f"confidence {momentum.confidence:.1f}%",
        }
        if (math.isfinite(neutral_min_adx) and neutral_min_adx > 0
                and market.direction == "NEUTRAL"
                and market.trend_strength < neutral_min_adx):
            stages["trend_validation"] = {
                "status": "BLOCKED",
                "reason": (
                    f"pasar netral dengan ADX {market.trend_strength:.1f} "
                    f"< {neutral_min_adx:.1f}"
                ),
            }
            stages["final"] = {
                "status": "REJECT", "reason": stages["trend_validation"]["reason"]
            }
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, score,
                stages["trend_validation"]["reason"], components, stages,
            )
        if (market.direction in ("BUY", "SELL")
                and market.direction != momentum.signal
                and market.trend_strength >= 25):
            stages["trend_validation"] = {
                "status": "BLOCKED", "reason": "arah sinyal berlawanan dengan tren kuat"
            }
            stages["final"] = {
                "status": "REJECT", "reason": stages["trend_validation"]["reason"]
            }
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, score,
                stages["trend_validation"]["reason"], components, stages,
            )
        stages["trend_validation"] = {
            "status": "PASS", "reason": f"trend {market.direction}/{market.trend_strength:.1f}"
        }
        if (not math.isfinite(market.false_breakout_confidence)
                or not 0 <= market.false_breakout_confidence <= 100):
            stages["structure_validation"] = {
                "status": "BLOCKED",
                "reason": "confidence false breakout tidak valid",
            }
            stages["final"] = {
                "status": "REJECT",
                "reason": stages["structure_validation"]["reason"],
            }
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, score,
                stages["structure_validation"]["reason"], components, stages,
            )
        if (market.false_breakout
                and market.false_breakout_direction == momentum.signal
                and market.false_breakout_confidence >= 75.0):
            stages["structure_validation"] = {
                "status": "BLOCKED",
                "reason": (
                    f"false breakout terdeteksi "
                    f"(confidence {market.false_breakout_confidence:.0f}%)"
                ),
            }
            stages["final"] = {
                "status": "REJECT",
                "reason": stages["structure_validation"]["reason"],
            }
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, score,
                stages["structure_validation"]["reason"], components, stages,
            )
        if (market.structure_status == "ACTIVE"
                and market.structure_choch
                and market.structure_choch_direction in ("BUY", "SELL")):
            if (not math.isfinite(market.structure_confidence)
                    or not 0 <= market.structure_confidence <= 100):
                stages["structure_validation"] = {
                    "status": "BLOCKED",
                    "reason": "confidence Change of Character tidak valid",
                }
                stages["final"] = {
                    "status": "REJECT",
                    "reason": stages["structure_validation"]["reason"],
                }
                return AdaptiveEntryDecision(
                    "BLOCKED", momentum.signal, score,
                    stages["structure_validation"]["reason"], components, stages,
                )
            if (market.structure_confidence
                    >= self.STRUCTURE_CONFLICT_CONFIDENCE
                    and market.structure_choch_direction != momentum.signal):
                stages["structure_validation"] = {
                    "status": "BLOCKED",
                    "reason": (
                        f"CHoCH {market.structure_choch_direction} "
                        f"bertentangan dengan momentum {momentum.signal}"
                    ),
                }
                stages["final"] = {
                    "status": "REJECT",
                    "reason": stages["structure_validation"]["reason"],
                }
                return AdaptiveEntryDecision(
                    "BLOCKED", momentum.signal, score,
                    stages["structure_validation"]["reason"], components, stages,
                )
        stages["structure_validation"] = {
            "status": (
                "PASS" if market.structure_status == "ACTIVE" else "UNKNOWN"
            ),
            "reason": (
                f"{market.structure_label} / {market.structure_direction} · "
                f"{market.structure_reason}"
                if market.structure_status == "ACTIVE"
                else f"struktur {market.structure_direction}; data detail UNKNOWN"
            ),
        }
        if market.liquidity_status == "ACTIVE" and market.liquidity_sweep:
            if (not math.isfinite(market.liquidity_confidence)
                    or not 0 <= market.liquidity_confidence <= 100):
                stages["liquidity_validation"] = {
                    "status": "BLOCKED",
                    "reason": "confidence liquidity sweep tidak valid",
                }
                stages["final"] = {
                    "status": "REJECT",
                    "reason": stages["liquidity_validation"]["reason"],
                }
                return AdaptiveEntryDecision(
                    "BLOCKED", momentum.signal, score,
                    stages["liquidity_validation"]["reason"], components, stages,
                )
            if market.liquidity_direction not in ("BUY", "SELL"):
                stages["liquidity_validation"] = {
                    "status": "UNKNOWN",
                    "reason": market.liquidity_reason,
                }
            elif (market.liquidity_confidence
                  >= self.LIQUIDITY_CONFLICT_CONFIDENCE
                  and market.liquidity_direction != momentum.signal):
                stages["liquidity_validation"] = {
                    "status": "BLOCKED",
                    "reason": (
                        f"liquidity sweep {market.liquidity_direction} "
                        f"(confidence {market.liquidity_confidence:.0f}%) "
                        f"bertentangan dengan momentum {momentum.signal}"
                    ),
                }
                stages["final"] = {
                    "status": "REJECT",
                    "reason": stages["liquidity_validation"]["reason"],
                }
                return AdaptiveEntryDecision(
                    "BLOCKED", momentum.signal, score,
                    stages["liquidity_validation"]["reason"], components, stages,
                )
            else:
                stages["liquidity_validation"] = {
                    "status": "PASS",
                    "reason": market.liquidity_reason,
                }
        elif market.liquidity_status == "ACTIVE":
            stages["liquidity_validation"] = {
                "status": "PASS",
                "reason": market.liquidity_reason,
            }
        else:
            stages["liquidity_validation"] = {
                "status": "UNKNOWN",
                "reason": market.liquidity_reason,
            }
        if require_multi_timeframe:
            if multi_timeframe is None:
                stages["multi_timeframe_validation"] = {
                    "status": "BLOCKED",
                    "reason": "data multi-timeframe belum tersedia",
                }
            elif (not getattr(multi_timeframe, "available", True)
                  or getattr(multi_timeframe, "status", "UNKNOWN") not in
                  ("ACTIVE", "BLOCKED")):
                stages["multi_timeframe_validation"] = {
                    "status": "BLOCKED",
                    "reason": getattr(
                        multi_timeframe, "reason",
                        "data multi-timeframe tidak valid",
                    ),
                }
            elif getattr(multi_timeframe, "confirmed", False):
                if getattr(multi_timeframe, "direction", "NEUTRAL") == momentum.signal:
                    stages["multi_timeframe_validation"] = {
                        "status": "PASS",
                        "reason": getattr(multi_timeframe, "reason", "arah M1/M5/M15 searah"),
                    }
                else:
                    stages["multi_timeframe_validation"] = {
                        "status": "BLOCKED",
                        "reason": (
                            "konfirmasi multi-timeframe bertentangan "
                            f"dengan sinyal momentum {momentum.signal}"
                        ),
                    }
            else:
                stages["multi_timeframe_validation"] = {
                    "status": "BLOCKED",
                    "reason": "konfirmasi multi-timeframe: " + getattr(
                        multi_timeframe, "reason",
                        "konfirmasi multi-timeframe belum terpenuhi",
                    ),
                }
            if stages["multi_timeframe_validation"]["status"] == "BLOCKED":
                stages["final"] = {
                    "status": "REJECT",
                    "reason": stages["multi_timeframe_validation"]["reason"],
                }
                return AdaptiveEntryDecision(
                    "BLOCKED", momentum.signal, score,
                    stages["multi_timeframe_validation"]["reason"], components, stages,
                )
        else:
            stages["multi_timeframe_validation"] = {
                "status": "DISABLED",
                "reason": "konfirmasi multi-timeframe nonaktif",
            }
        if max_extension_atr < 0 or not math.isfinite(max_extension_atr):
            stages["execution_validation"] = {
                "status": "BLOCKED", "reason": "batas entry extension tidak valid"
            }
            stages["final"] = {
                "status": "REJECT",
                "reason": stages["execution_validation"]["reason"],
            }
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, score,
                stages["execution_validation"]["reason"], components, stages,
            )
        if max_extension_atr > 0 and current_price is not None:
            if (not math.isfinite(current_price) or current_price <= 0
                    or not math.isfinite(market.fast_ema_value)
                    or market.fast_ema_value <= 0
                    or not math.isfinite(market.atr) or market.atr <= 0):
                stages["execution_validation"] = {
                    "status": "BLOCKED", "reason": "data harga/EMA/ATR untuk entry tidak valid"
                }
                stages["final"] = {
                    "status": "REJECT",
                    "reason": stages["execution_validation"]["reason"],
                }
                return AdaptiveEntryDecision(
                    "BLOCKED", momentum.signal, score,
                    stages["execution_validation"]["reason"], components, stages,
                )
            extension = (
                (current_price - market.fast_ema_value)
                if momentum.signal == "BUY"
                else (market.fast_ema_value - current_price)
            ) / market.atr
            if extension > max_extension_atr:
                stages["execution_validation"] = {
                    "status": "BLOCKED",
                    "reason": (
                        f"harga sudah menjauh {extension:.2f} ATR dari EMA cepat "
                        f"(maks {max_extension_atr:.2f})"
                    ),
                }
                stages["final"] = {
                    "status": "REJECT",
                    "reason": stages["execution_validation"]["reason"],
                }
                return AdaptiveEntryDecision(
                    "BLOCKED", momentum.signal, score,
                    stages["execution_validation"]["reason"], components, stages,
                )
        stages["execution_validation"] = {
            "status": "PASS", "reason": "harga dan eksekusi layak"
        }
        if blocking_reasons:
            stages["execution_validation"] = {
                "status": "BLOCKED", "reason": ", ".join(blocking_reasons)
            }
            stages["final"] = {
                "status": "REJECT",
                "reason": stages["execution_validation"]["reason"],
            }
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, score,
                stages["execution_validation"]["reason"], components, stages,
            )
        if not math.isfinite(minimum_score) or not 0 <= minimum_score <= 100:
            stages["final"] = {
                "status": "REJECT", "reason": "ambang entry score tidak valid"
            }
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, score,
                stages["final"]["reason"], components, stages,
            )
        if score < minimum_score:
            stages["final"] = {
                "status": "REJECT",
                "reason": f"entry score {score:.1f} di bawah ambang {minimum_score:.1f}",
            }
            return AdaptiveEntryDecision(
                "BLOCKED", momentum.signal, score,
                stages["final"]["reason"], components, stages,
            )
        stages["final"] = {
            "status": "READY",
            "reason": f"entry score {score:.1f} memenuhi ambang {minimum_score:.1f}",
        }
        return AdaptiveEntryDecision(
            "READY", momentum.signal, score,
            stages["final"]["reason"], components, stages,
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

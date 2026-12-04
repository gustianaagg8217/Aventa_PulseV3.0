from dataclasses import dataclass
import math
from typing import List


@dataclass(frozen=True)
class RiskSnapshot:
    daily_loss: float
    floating_loss: float
    drawdown_pct: float
    margin_usage_pct: float
    margin_level_pct: float
    daily_loss_hit: bool
    floating_loss_hit: bool
    drawdown_hit: bool
    daily_trades_hit: bool
    blocking_reasons: List[str]


@dataclass(frozen=True)
class OrderRiskDecision:
    allowed: bool
    reason: str
    projected_margin_usage_pct: float
    projected_margin_level_pct: float


class RiskManagementEngine:
    def evaluate_portfolio(self, account, day_start_equity: float,
                           high_water_equity: float, floating_profit: float,
                           trades_today: int, settings) -> RiskSnapshot:
        equity = getattr(account, "equity", None)
        margin = getattr(account, "margin", None)
        margin_level = getattr(account, "margin_level", None)
        if (equity is None or not math.isfinite(equity) or equity <= 0
                or not math.isfinite(day_start_equity)
                or day_start_equity <= 0
                or not math.isfinite(high_water_equity)
                or high_water_equity <= 0
                or not math.isfinite(floating_profit)):
            raise ValueError("Data equity/floating tidak valid")
        if (margin is None or not math.isfinite(margin) or margin < 0
                or (margin_level is not None
                    and not math.isfinite(margin_level))
                or (margin > 0 and margin_level is None)):
            raise ValueError("Data margin akun tidak valid")
        if (isinstance(trades_today, bool) or not isinstance(trades_today, int)
                or trades_today < 0):
            raise ValueError("Jumlah transaksi harian tidak valid")

        daily_loss = max(0.0, day_start_equity - equity)
        floating_loss = max(0.0, -floating_profit)
        drawdown_base = (
            high_water_equity if settings.drawdown_from_high_watermark
            else day_start_equity
        )
        drawdown_pct = (
            max(0.0, (drawdown_base - equity) / drawdown_base * 100.0)
            if drawdown_base > 0 else 0.0
        )
        margin_usage_pct = margin / equity * 100.0
        current_margin_level = margin_level if margin_level is not None else 0.0

        daily_hit = daily_loss >= settings.max_daily_loss
        floating_hit = (
            settings.max_floating_loss > 0
            and floating_loss >= settings.max_floating_loss
        )
        drawdown_hit = (
            settings.max_drawdown_pct > 0
            and drawdown_pct >= settings.max_drawdown_pct
        )
        daily_trades_hit = trades_today >= settings.max_trades_per_day
        reasons = []
        if daily_hit:
            reasons.append("batas rugi harian")
        if floating_hit:
            reasons.append("batas floating loss")
        if drawdown_hit:
            reasons.append("batas maximum drawdown")
        if daily_trades_hit:
            reasons.append("batas trades/hari")
        return RiskSnapshot(
            daily_loss=daily_loss,
            floating_loss=floating_loss,
            drawdown_pct=drawdown_pct,
            margin_usage_pct=margin_usage_pct,
            margin_level_pct=current_margin_level,
            daily_loss_hit=daily_hit,
            floating_loss_hit=floating_hit,
            drawdown_hit=drawdown_hit,
            daily_trades_hit=daily_trades_hit,
            blocking_reasons=reasons,
        )

    def validate_order(self, account, symbol: str, order_type: int,
                       volume: float, price: float, settings,
                       margin_calculator) -> OrderRiskDecision:
        equity = getattr(account, "equity", None) if account is not None else None
        free_margin = getattr(account, "margin_free", None) if account is not None else None
        current_margin = getattr(account, "margin", None) if account is not None else None
        if (equity is None or free_margin is None or current_margin is None
                or not math.isfinite(equity)
                or not math.isfinite(free_margin)
                or not math.isfinite(current_margin)
                or not math.isfinite(volume) or not math.isfinite(price)):
            return self._reject("data akun/order tidak valid")
        if equity <= 0 or volume <= 0 or price <= 0 or current_margin < 0:
            return self._reject("equity, volume, atau margin tidak valid")

        required_margin = margin_calculator(order_type, symbol, volume, price)
        if (required_margin is None or not math.isfinite(required_margin)
                or required_margin <= 0):
            return self._reject("estimasi margin MT5 tidak tersedia")
        if free_margin < required_margin:
            return self._reject("free margin tidak mencukupi")

        projected_margin = current_margin + required_margin
        usage_pct = projected_margin / equity * 100.0
        projected_level = equity / projected_margin * 100.0
        if usage_pct > settings.max_margin_usage_pct:
            return OrderRiskDecision(
                False, "batas penggunaan margin terlampaui",
                usage_pct, projected_level,
            )
        if projected_level < settings.min_margin_level_pct:
            return OrderRiskDecision(
                False, "projected margin level di bawah batas minimum",
                usage_pct, projected_level,
            )
        return OrderRiskDecision(True, "risiko/margin disetujui",
                                 usage_pct, projected_level)

    @staticmethod
    def _reject(reason: str) -> OrderRiskDecision:
        return OrderRiskDecision(False, reason, 0.0, 0.0)

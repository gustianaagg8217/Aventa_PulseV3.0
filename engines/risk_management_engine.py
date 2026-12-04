from dataclasses import dataclass, field
import math
from typing import Iterable, List, Optional


@dataclass(frozen=True)
class PositionRisk:
    ticket: int
    profile: str
    floating_profit: float
    initial_risk: Optional[float]


@dataclass(frozen=True)
class StopRisk:
    symbol: str
    order_type: int
    volume: float
    entry_price: float
    stop_loss: float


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
    global_halt_reasons: List[str] = field(default_factory=list)
    global_emergency_hit: bool = False
    global_emergency_limit: float = 0.0
    global_emergency_close_tickets: List[int] = field(default_factory=list)
    profile_risk_limits: dict = field(default_factory=dict)
    profile_floating_losses: dict = field(default_factory=dict)
    profile_risk_hits: dict = field(default_factory=dict)
    profile_close_tickets: dict = field(default_factory=dict)
    position_risk_breached_tickets: List[int] = field(default_factory=list)
    invalid_position_risk_tickets: List[int] = field(default_factory=list)


@dataclass(frozen=True)
class OrderRiskDecision:
    allowed: bool
    reason: str
    projected_margin_usage_pct: float
    projected_margin_level_pct: float
    projected_portfolio_risk_pct: float = 0.0


@dataclass(frozen=True)
class ConsecutiveLossDecision:
    allowed: bool
    loss_streak: int
    cooldown_remaining_sec: float
    reason: str


class RiskManagementEngine:
    def evaluate_portfolio(self, account, day_start_equity: float,
                           high_water_equity: float, floating_profit: float,
                           trades_today: int, settings,
                           positions: Iterable[PositionRisk] = ()) -> RiskSnapshot:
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
        positions = list(positions)
        profile_names = ("SCALP", "TREND")
        profile_floating_losses = {name: 0.0 for name in profile_names}
        profile_positions = {name: [] for name in profile_names}
        profile_risk_totals = {name: 0.0 for name in profile_names}
        invalid_position_risk_tickets = []
        position_risk_breached_tickets = []
        gross_floating_loss = 0.0

        for position in positions:
            ticket = getattr(position, "ticket", 0)
            valid_ticket = (
                isinstance(ticket, int) and not isinstance(ticket, bool)
                and ticket > 0
            )
            if not valid_ticket:
                raise ValueError("Ticket posisi untuk evaluasi risiko tidak valid")
            profile = getattr(position, "profile", None)
            profit = getattr(position, "floating_profit", None)
            initial_risk = getattr(position, "initial_risk", None)
            if (not isinstance(profit, (int, float))
                    or isinstance(profit, bool) or not math.isfinite(profit)):
                invalid_position_risk_tickets.append(ticket)
                continue
            loss = max(0.0, -profit)
            gross_floating_loss += loss
            if profile not in profile_names:
                invalid_position_risk_tickets.append(ticket)
                continue
            profile_floating_losses[profile] += loss
            profile_positions[profile].append(position)
            if (not isinstance(initial_risk, (int, float))
                    or isinstance(initial_risk, bool)
                    or not math.isfinite(initial_risk) or initial_risk <= 0):
                invalid_position_risk_tickets.append(ticket)
                continue
            profile_risk_totals[profile] += initial_risk
            if loss > initial_risk:
                position_risk_breached_tickets.append(ticket)

        if positions:
            floating_loss = gross_floating_loss
        else:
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
        global_emergency_limit = getattr(
            settings, "global_emergency_floating_loss", 0.0
        )
        if (isinstance(global_emergency_limit, bool)
                or not isinstance(global_emergency_limit, (int, float))
                or not math.isfinite(global_emergency_limit)
                or global_emergency_limit < 0):
            raise ValueError("Batas global emergency floating loss tidak valid")
        if global_emergency_limit <= 0:
            global_emergency_limit = settings.max_floating_loss
        global_emergency_hit = (
            global_emergency_limit > 0
            and floating_loss >= global_emergency_limit
        )
        profile_risk_limits = {}
        profile_risk_hits = {}
        profile_close_tickets = {}
        for profile in profile_names:
            configured_limit = getattr(
                settings, f"{profile.lower()}_max_floating_loss", 0.0
            )
            if (isinstance(configured_limit, bool)
                    or not isinstance(configured_limit, (int, float))
                    or not math.isfinite(configured_limit)
                    or configured_limit < 0):
                raise ValueError(
                    f"Batas floating loss {profile} tidak valid"
                )
            limit = (
                float(configured_limit) if configured_limit > 0
                else profile_risk_totals[profile]
            )
            invalid_profile_tickets = [
                getattr(position, "ticket", 0)
                for position in positions
                if getattr(position, "profile", None) == profile
                and getattr(position, "ticket", 0)
                in invalid_position_risk_tickets
            ]
            hit = (
                (limit > 0
                 and profile_floating_losses[profile] >= limit)
                or bool(invalid_profile_tickets)
            )
            profile_risk_limits[profile] = limit
            profile_risk_hits[profile] = hit
            profile_close_tickets[profile] = (
                sorted({
                    getattr(position, "ticket", 0)
                    for position in profile_positions[profile]
                } | set(invalid_profile_tickets))
                if hit else []
            )
        invalid_position_risk_tickets = sorted(set(
            invalid_position_risk_tickets
        ))
        position_risk_breached_tickets = sorted(set(
            position_risk_breached_tickets
        ))
        global_emergency_close_tickets = (
            sorted({
                getattr(position, "ticket", 0)
                for position in positions
                if isinstance(getattr(position, "ticket", None), int)
                and not isinstance(getattr(position, "ticket", None), bool)
                and getattr(position, "ticket", 0) > 0
            })
            if global_emergency_hit else []
        )
        floating_hit = (
            global_emergency_hit
            or any(profile_risk_hits.values())
            or bool(invalid_position_risk_tickets)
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
            if global_emergency_hit:
                reasons.append("batas global emergency floating loss")
            for profile in profile_names:
                if profile_risk_hits[profile]:
                    reasons.append(f"batas floating loss {profile}")
            reasons.extend(
                f"risiko posisi tidak valid #{ticket}"
                for ticket in invalid_position_risk_tickets
            )
        if drawdown_hit:
            reasons.append("batas maximum drawdown")
        if daily_trades_hit:
            reasons.append("batas trades/hari")
        global_halt_reasons = []
        if daily_hit:
            global_halt_reasons.append("batas rugi harian")
        if drawdown_hit:
            global_halt_reasons.append("batas maximum drawdown")
        if daily_trades_hit:
            global_halt_reasons.append("batas trades/hari")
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
            global_halt_reasons=global_halt_reasons,
            global_emergency_hit=global_emergency_hit,
            global_emergency_limit=float(global_emergency_limit),
            global_emergency_close_tickets=global_emergency_close_tickets,
            profile_risk_limits=profile_risk_limits,
            profile_floating_losses=profile_floating_losses,
            profile_risk_hits=profile_risk_hits,
            profile_close_tickets=profile_close_tickets,
            position_risk_breached_tickets=position_risk_breached_tickets,
            invalid_position_risk_tickets=invalid_position_risk_tickets,
        )

    def validate_order(self, account, symbol: str, order_type: int,
                       volume: float, price: float, settings,
                       margin_calculator,
                       open_position_risks: Iterable[StopRisk] = (),
                       stop_loss: Optional[float] = None,
                       profit_calculator=None) -> OrderRiskDecision:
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
        max_portfolio_risk_pct = getattr(
            settings, "max_portfolio_risk_pct", 0.0
        )
        if (isinstance(max_portfolio_risk_pct, bool)
                or not isinstance(max_portfolio_risk_pct, (int, float))
                or not math.isfinite(max_portfolio_risk_pct)
                or not 0 <= max_portfolio_risk_pct <= 100):
            return OrderRiskDecision(
                False, "batas risiko portofolio tidak valid",
                usage_pct, projected_level,
            )
        projected_portfolio_risk_pct = 0.0
        if max_portfolio_risk_pct > 0:
            if (isinstance(stop_loss, bool)
                    or not isinstance(stop_loss, (int, float))
                    or not math.isfinite(stop_loss)
                    or stop_loss <= 0
                    or not callable(profit_calculator)):
                return OrderRiskDecision(
                    False, "data SL/estimasi risiko portofolio tidak tersedia",
                    usage_pct, projected_level,
                )
            total_risk = 0.0
            for position in open_position_risks:
                position_risk = self._stop_risk(
                    position, profit_calculator, require_loss=False
                )
                if position_risk is None:
                    return OrderRiskDecision(
                        False,
                        "risiko posisi terbuka tidak dapat dihitung",
                        usage_pct, projected_level,
                    )
                total_risk += position_risk
            requested_risk = self._stop_risk(
                StopRisk(symbol, order_type, volume, price, stop_loss),
                profit_calculator,
                require_loss=True,
            )
            if requested_risk is None:
                return OrderRiskDecision(
                    False, "estimasi risiko order berdasarkan SL tidak valid",
                    usage_pct, projected_level,
                )
            projected_portfolio_risk_pct = (
                (total_risk + requested_risk) / equity * 100.0
            )
            if (not math.isfinite(projected_portfolio_risk_pct)
                    or projected_portfolio_risk_pct
                    > max_portfolio_risk_pct):
                return OrderRiskDecision(
                    False, "batas risiko portofolio berdasarkan SL terlampaui",
                    usage_pct, projected_level,
                    projected_portfolio_risk_pct,
                )
        return OrderRiskDecision(True, "risiko/margin disetujui",
                                 usage_pct, projected_level,
                                 projected_portfolio_risk_pct)

    @staticmethod
    def _stop_risk(position: StopRisk, profit_calculator,
                   require_loss: bool) -> Optional[float]:
        if not isinstance(position, StopRisk):
            return None
        values = (
            position.volume, position.entry_price, position.stop_loss,
        )
        if (not isinstance(position.symbol, str) or not position.symbol
                or isinstance(position.order_type, bool)
                or not isinstance(position.order_type, int)
                or any(isinstance(value, bool)
                       or not isinstance(value, (int, float))
                       or not math.isfinite(value) or value <= 0
                       for value in values)):
            return None
        try:
            result = profit_calculator(
                position.order_type, position.symbol, position.volume,
                position.entry_price, position.stop_loss,
            )
        except (TypeError, ValueError, ArithmeticError, RuntimeError):
            return None
        if (not isinstance(result, (int, float))
                or isinstance(result, bool) or not math.isfinite(result)
                or (require_loss and result >= 0)):
            return None
        return max(0.0, -float(result))

    def evaluate_consecutive_losses(
        self, loss_streak: int, latest_loss_msc: Optional[int],
        now_msc: int, history_available: bool, settings,
    ) -> ConsecutiveLossDecision:
        limit = getattr(settings, "consecutive_loss_limit", 0)
        cooldown_sec = getattr(settings, "consecutive_loss_cooldown_sec", 300.0)
        if (isinstance(limit, bool) or not isinstance(limit, int) or limit < 0
                or isinstance(cooldown_sec, bool)
                or not isinstance(cooldown_sec, (int, float))
                or not math.isfinite(cooldown_sec) or cooldown_sec <= 0):
            raise ValueError("Pengaturan consecutive loss tidak valid")
        if limit == 0:
            return ConsecutiveLossDecision(True, loss_streak, 0.0, "")
        if (isinstance(loss_streak, bool)
                or not isinstance(loss_streak, int) or loss_streak < 0):
            raise ValueError("Jumlah consecutive loss tidak valid")
        if not history_available:
            return ConsecutiveLossDecision(
                False, loss_streak, 0.0,
                "histori posisi untuk consecutive loss belum tersedia",
            )
        if loss_streak < limit:
            return ConsecutiveLossDecision(True, loss_streak, 0.0, "")
        if (latest_loss_msc is None or isinstance(latest_loss_msc, bool)
                or not isinstance(latest_loss_msc, int)
                or latest_loss_msc <= 0
                or isinstance(now_msc, bool) or not isinstance(now_msc, int)
                or now_msc <= 0):
            return ConsecutiveLossDecision(
                False, loss_streak, 0.0,
                "waktu loss terakhir untuk cooldown tidak valid",
            )
        remaining_sec = max(
            0.0, (latest_loss_msc + cooldown_sec * 1000 - now_msc) / 1000
        )
        if remaining_sec > 0:
            return ConsecutiveLossDecision(
                False, loss_streak, remaining_sec,
                f"cooldown setelah {loss_streak} loss berturut-turut",
            )
        return ConsecutiveLossDecision(True, loss_streak, 0.0, "")

    @staticmethod
    def _reject(reason: str) -> OrderRiskDecision:
        return OrderRiskDecision(False, reason, 0.0, 0.0)

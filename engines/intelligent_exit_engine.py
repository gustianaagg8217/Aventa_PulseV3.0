import json
import logging
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional


log = logging.getLogger("hft")


@dataclass(frozen=True)
class ExitDecision:
    close_reason: Optional[str]
    new_sl: Optional[float]
    break_even_active: bool
    trailing_active: bool
    partial_close: bool = False


class PositionATRRegistry:
    def __init__(self, path: Path):
        self.path = path
        self._position_atr: Dict[int, float] = {}
        self._position_contexts: Dict[int, dict] = {}
        self._pending: List[dict] = []
        self._partial_close_handled: set[int] = set()
        self._account_identity = None
        self._stored_account_identity = None
        self._load()

    @staticmethod
    def _position_key(position) -> int:
        return int(getattr(position, "identifier", 0) or position.ticket)

    def bind_account(self, login: int, server: str) -> None:
        identity = {"login": int(login), "server": str(server)}
        if self._stored_account_identity != identity:
            self._position_atr.clear()
            self._position_contexts.clear()
            self._pending.clear()
            self._partial_close_handled.clear()
        self._account_identity = identity
        self._stored_account_identity = identity
        self._save()

    def context_for(self, position) -> Optional[dict]:
        for key in (int(position.ticket), self._position_key(position)):
            context = self._position_contexts.get(key)
            if context is not None:
                return dict(context)
        return None

    def partial_close_handled(self, position) -> bool:
        return self._position_key(position) in self._partial_close_handled

    def mark_partial_close_handled(self, position) -> None:
        self._partial_close_handled.add(self._position_key(position))
        self._save()

    def register_open(self, result, side: str, atr: float, price: float,
                      time_msc: int, profile: str = "SCALP",
                      initial_sl: Optional[float] = None,
                      initial_tp: Optional[float] = None,
                      volume: Optional[float] = None,
                      initial_risk: Optional[float] = None,
                      magic: Optional[int] = None,
                      symbol: Optional[str] = None) -> None:
        order_id = int(getattr(result, "order", 0) or 0)
        if (side not in ("BUY", "SELL") or not math.isfinite(atr) or atr <= 0
                or not math.isfinite(price) or price <= 0
                or profile not in ("SCALP", "TREND")):
            raise ValueError("Konteks posisi baru tidak valid")
        context = {
            "profile": profile,
            "entry_price": float(price),
            "entry_time_msc": int(time_msc),
        }
        for name, value in (
                ("initial_sl", initial_sl), ("initial_tp", initial_tp),
                ("volume", volume), ("initial_risk", initial_risk)):
            if value is not None:
                if (isinstance(value, bool) or not isinstance(value, (int, float))
                        or not math.isfinite(value) or value <= 0):
                    raise ValueError(f"{name} posisi baru tidak valid")
                context[name] = float(value)
        if magic is not None:
            context["magic"] = int(magic)
        if symbol is not None:
            context["symbol"] = str(symbol)
        self._pending.append({
            "order_id": order_id,
            "side": side,
            "atr": atr,
            "price": price,
            "time_msc": int(time_msc),
            "context": context,
        })
        self._save()

    def synchronize(self, positions, protected_tickets: set,
                    current_atr: Optional[float], tolerance: float,
                    now_msc: int, side_of) -> Dict[int, Optional[float]]:
        active_tickets = {int(position.ticket) for position in positions}
        active_position_keys = active_tickets | {
            self._position_key(position) for position in positions
        }
        changed = False
        for position in positions:
            ticket = int(position.ticket)
            stable_key = self._position_key(position)
            if ticket not in self._position_atr and stable_key in self._position_atr:
                self._position_atr[ticket] = self._position_atr.pop(stable_key)
                changed = True
            if (ticket not in self._position_contexts
                    and stable_key in self._position_contexts):
                self._position_contexts[ticket] = self._position_contexts.pop(
                    stable_key
                )
                changed = True
            if ticket in self._position_atr:
                continue
            side = side_of(position)
            order_ids = {
                ticket,
                stable_key,
            }
            matches = []
            for index, pending in enumerate(self._pending):
                time_delta = abs(int(position.time_msc) - pending["time_msc"])
                id_match = pending["order_id"] > 0 and pending["order_id"] in order_ids
                price_match = (
                    pending["side"] == side
                    and abs(float(position.price_open) - pending["price"]) <= tolerance
                    and time_delta <= 120_000
                )
                if id_match or price_match:
                    matches.append((time_delta, index))
            if matches:
                _, index = min(matches)
                pending = self._pending.pop(index)
                self._position_atr[ticket] = pending["atr"]
                self._position_contexts[ticket] = pending.get("context", {
                    "profile": "SCALP",
                    "entry_price": pending["price"],
                    "entry_time_msc": pending["time_msc"],
                })
                changed = True
            elif (ticket not in protected_tickets and current_atr is not None
                  and math.isfinite(current_atr) and current_atr > 0):
                self._position_atr[ticket] = current_atr
                log.warning(
                    "ATR awal posisi #%s tidak ditemukan; memakai ATR saat ini",
                    ticket,
                )
                changed = True

        stale = set(self._position_atr) - active_tickets
        if stale:
            for ticket in stale:
                del self._position_atr[ticket]
            changed = True
        stale_contexts = set(self._position_contexts) - active_tickets
        if stale_contexts:
            for ticket in stale_contexts:
                del self._position_contexts[ticket]
            changed = True
        stale_partial = self._partial_close_handled - active_position_keys
        if stale_partial:
            self._partial_close_handled.difference_update(stale_partial)
            changed = True

        retained = []
        for pending in self._pending:
            if now_msc - pending["time_msc"] > 120_000:
                log.warning(
                    "Konteks ATR order #%s kedaluwarsa sebelum posisi terdeteksi",
                    pending["order_id"],
                )
                changed = True
            else:
                retained.append(pending)
        self._pending = retained

        if changed:
            self._save()
        return {
            ticket: self._position_atr.get(ticket)
            for ticket in active_tickets
        }

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("Gagal membaca konteks posisi ATR: %s", exc)
            return
        try:
            contexts = data.get("positions", {})
            position_contexts = data.get("position_contexts", {})
            pending = data.get("pending", [])
            partial_close_handled = data.get("partial_close_handled", [])
            account = data.get("account")
            if (not isinstance(contexts, dict)
                    or not isinstance(position_contexts, dict)
                    or not isinstance(pending, list)
                    or not isinstance(partial_close_handled, list)):
                raise ValueError("format konteks posisi tidak valid")
            if account is not None:
                if (not isinstance(account, dict)
                        or "login" not in account or "server" not in account):
                    raise ValueError("identitas akun posisi tidak valid")
                self._stored_account_identity = {
                    "login": int(account["login"]),
                    "server": str(account["server"]),
                }
            for ticket, atr in contexts.items():
                value = float(atr)
                if value > 0 and math.isfinite(value):
                    self._position_atr[int(ticket)] = value
            for ticket, context in position_contexts.items():
                if isinstance(context, dict):
                    self._position_contexts[int(ticket)] = dict(context)
            for event in pending:
                if not isinstance(event, dict):
                    log.warning("Konteks pending posisi ATR tidak valid; diabaikan")
                    continue
                try:
                    normalized = {
                        "order_id": int(event.get("order_id", 0) or 0),
                        "side": str(event["side"]),
                        "atr": float(event["atr"]),
                        "price": float(event["price"]),
                        "time_msc": int(event["time_msc"]),
                        "context": dict(event.get("context", {})),
                    }
                except (KeyError, TypeError, ValueError, OverflowError):
                    log.warning("Konteks pending posisi ATR tidak valid; diabaikan")
                    continue
                if (normalized["side"] in ("BUY", "SELL")
                        and math.isfinite(normalized["atr"])
                        and normalized["atr"] > 0
                        and math.isfinite(normalized["price"])
                        and normalized["price"] > 0):
                    self._pending.append(normalized)
                else:
                    log.warning("Konteks pending posisi ATR tidak valid; diabaikan")
            for position_key in partial_close_handled:
                try:
                    value = int(position_key)
                except (TypeError, ValueError, OverflowError):
                    log.warning("Status partial close tidak valid; diabaikan")
                    continue
                if value > 0:
                    self._partial_close_handled.add(value)
        except (AttributeError, TypeError, ValueError, OverflowError) as exc:
            self._position_atr.clear()
            self._position_contexts.clear()
            self._pending.clear()
            self._partial_close_handled.clear()
            self._stored_account_identity = None
            log.warning("Konteks posisi ATR diabaikan: %s", exc)

    def _save(self) -> None:
        try:
            self.path.write_text(json.dumps({
                "account": self._account_identity,
                "positions": self._position_atr,
                "position_contexts": self._position_contexts,
                "pending": self._pending,
                "partial_close_handled": sorted(self._partial_close_handled),
            }, indent=2), encoding="utf-8")
        except OSError as exc:
            log.error("Gagal menyimpan konteks posisi ATR: %s", exc)


class IntelligentExitEngine:
    def evaluate(self, position, is_buy: bool, current_price: float,
                 atr_value: Optional[float], info, tick, settings,
                 momentum_signal: Optional[str], reversal_warning: bool,
                 market_direction: str, market_regime: str = "UNKNOWN",
                 partial_close_done: bool = False,
                 momentum_exhausted: bool = False,
                 momentum_acceleration_state: str = "STEADY") -> ExitDecision:
        age_seconds = (tick.time_msc - position.time_msc) / 1000.0
        if age_seconds >= settings.max_hold_sec:
            return ExitDecision("time", None, False, False)

        position_direction = "BUY" if is_buy else "SELL"
        if (settings.exit_on_opposite_signal
                and momentum_signal in ("BUY", "SELL")
                and momentum_signal != position_direction):
            return ExitDecision("opposite-signal", None, False, False)
        if (settings.exit_on_reversal_warning and reversal_warning
                and market_direction == position_direction):
            return ExitDecision("market-reversal", None, False, False)

        if (atr_value is None or not math.isfinite(atr_value) or atr_value <= 0
                or not math.isfinite(info.point) or info.point <= 0):
            return ExitDecision(None, None, False, False)

        profit_distance = (
            current_price - position.price_open if is_buy
            else position.price_open - current_price
        )
        if (getattr(settings, "exit_on_momentum_weakening", False)
                and (momentum_exhausted
                     or momentum_acceleration_state == "DECELERATING")):
            minimum_profit_atr = getattr(
                settings, "momentum_weakening_min_profit_atr", 0.25
            )
            if profit_distance >= atr_value * minimum_profit_atr:
                return ExitDecision(
                    "momentum-weakening", None, False, False
                )

        be_multiplier = settings.be_atr_multiplier
        trailing_start_multiplier = settings.trailing_start_atr_multiplier
        trailing_distance_multiplier = (
            settings.trailing_distance_atr_multiplier
        )
        if getattr(settings, "adaptive_exit_by_regime", False):
            position_direction = "BUY" if is_buy else "SELL"
            trend_regime = (
                "STRONG_TREND_UP" if position_direction == "BUY"
                else "STRONG_TREND_DOWN"
            )
            risk_regimes = {
                "POTENTIAL_REVERSAL", "HIGH_VOLATILITY",
                "LOW_VOLATILITY",
            }
            if market_regime == trend_regime:
                factor = getattr(settings, "trend_exit_atr_factor", 1.25)
            elif (market_regime in risk_regimes
                  or market_regime in ("STRONG_TREND_UP", "STRONG_TREND_DOWN")):
                factor = getattr(settings, "risk_exit_atr_factor", 0.75)
            else:
                factor = 1.0
            if not math.isfinite(factor) or factor <= 0:
                return ExitDecision(None, None, False, False)
            be_multiplier *= factor
            trailing_start_multiplier *= factor
            trailing_distance_multiplier *= factor

        break_even_active = (
            profit_distance >= atr_value * be_multiplier
        )
        trailing_active = (
            profit_distance >= atr_value * trailing_start_multiplier
        )
        new_sl = None

        if break_even_active:
            candidate = (
                position.price_open + settings.be_offset_points * info.point
                if is_buy else
                position.price_open - settings.be_offset_points * info.point
            )
            # toleransi 1/2 tick: tanpa ini selisih desimal float (mis. 59307.86
            # vs 59307.860000000004) dianggap 'perbaikan' di setiap tick
            tolerance = max(
                float(getattr(info, "trade_tick_size", 0.0) or 0.0), info.point
            ) / 2.0
            if ((position.sl == 0) or
                    (is_buy and candidate > position.sl + tolerance) or
                    (not is_buy and candidate < position.sl - tolerance)):
                new_sl = candidate

        if trailing_active:
            trailing_distance = atr_value * trailing_distance_multiplier
            candidate = (
                current_price - trailing_distance if is_buy
                else current_price + trailing_distance
            )
            step = settings.trail_step_points * info.point
            better = (
                position.sl == 0
                or (is_buy and candidate > position.sl + step)
                or (not is_buy and candidate < position.sl - step)
            )
            if better and (
                    new_sl is None
                    or (is_buy and candidate > new_sl)
                    or (not is_buy and candidate < new_sl)):
                new_sl = candidate

        if new_sl is not None:
            if (is_buy and new_sl < position.price_open) or (
                    not is_buy and new_sl > position.price_open):
                new_sl = None
        partial_close = False
        trigger_atr = getattr(settings, "partial_close_trigger_atr", 1.5)
        if (getattr(settings, "partial_close_enabled", False)
                and not partial_close_done
                and math.isfinite(trigger_atr) and trigger_atr > 0):
            partial_close = profit_distance >= atr_value * trigger_atr
        return ExitDecision(
            None, new_sl, break_even_active, trailing_active, partial_close
        )

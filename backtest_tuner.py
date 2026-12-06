"""Offline parameter backtest for Aventa Pulse tick strategy."""

import argparse
import csv
import ctypes
import itertools
import json
import math
import os
import queue
import re
import sys
import threading
import tempfile
from collections import Counter, deque
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from importlib import import_module
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any, Callable, Iterable, Optional, Protocol, cast

import customtkinter as ctk

from engines.adaptive_entry_engine import AdaptiveEntryEngine
from engines.market_intelligence_engine import MarketIntelligenceEngine
from engines.tick_momentum_engine import TickMomentumEngine
from engines.app_paths import get_app_data_dir


DEFAULT_CONFIG_PATH = get_app_data_dir() / "aventa_pulse_config.json"

MIN_RISK_REWARD = 1.5
DEFAULT_MIN_MOVE_POINTS = (30.0, 40.0)
DEFAULT_MIN_TICK_RATIO = (0.65, 0.7)
DEFAULT_ENTRY_MIN_SCORE = (70.0, 80.0)
DEFAULT_SL_ATR_MULTIPLIERS = (1.0, 1.5)
DEFAULT_TP_ATR_MULTIPLIERS = (2.25, 3.0)
DEFAULT_CANDIDATE_COUNT = math.prod((
    len(DEFAULT_MIN_MOVE_POINTS),
    len(DEFAULT_MIN_TICK_RATIO),
    len(DEFAULT_ENTRY_MIN_SCORE),
    len(DEFAULT_SL_ATR_MULTIPLIERS),
    len(DEFAULT_TP_ATR_MULTIPLIERS),
))


@dataclass(frozen=True)
class Tick:
    time_msc: int
    bid: float
    ask: float


@dataclass(frozen=True)
class Candidate:
    min_move_points: float
    min_tick_ratio: float
    entry_min_score: float
    sl_atr_multiplier: float
    tp_atr_multiplier: float


@dataclass
class Position:
    side: str
    entry_price: float
    stop: float
    target: float
    atr: float
    opened_msc: int
    volume: float
    risk_cash: float
    profile: str


class MetaTrader5Api(Protocol):
    COPY_TICKS_ALL: int
    ORDER_TYPE_BUY: int

    def initialize(self, *, path: str) -> bool: ...
    def shutdown(self) -> None: ...
    def last_error(self) -> Any: ...
    def symbol_select(self, symbol: str, enable: bool) -> bool: ...
    def symbol_info(self, symbol: str) -> Any: ...
    def account_info(self) -> Any: ...
    def symbol_info_tick(self, symbol: str) -> Any: ...
    def copy_ticks_range(self, symbol: str, date_from: datetime,
                         date_to: datetime, flags: int) -> Any: ...
    def order_calc_profit(self, order_type: int, symbol: str, volume: float,
                          price_open: float, price_close: float) -> Any: ...


def iter_ticks(path: Path) -> Iterable[Tick]:
    previous_time = -1
    with path.open(newline="", encoding="utf-8-sig") as source:
        reader = csv.DictReader(source)
        required = {"time_msc", "bid", "ask"}
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise ValueError(
                "CSV harus memiliki kolom time_msc,bid,ask (header wajib)"
            )
        for line, row in enumerate(reader, start=2):
            try:
                time_msc = int(row["time_msc"])
                bid = float(row["bid"])
                ask = float(row["ask"])
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"Data tick tidak valid pada baris {line}") from exc
            if (time_msc < previous_time or time_msc < 0
                    or not math.isfinite(bid) or not math.isfinite(ask)
                    or bid <= 0 or ask < bid):
                raise ValueError(f"Data tick tidak valid pada baris {line}")
            previous_time = time_msc
            yield Tick(time_msc, bid, ask)


def tick_count(path: Path, show_progress: bool = False) -> int:
    count = 0
    for _ in iter_ticks(path):
        count += 1
        if show_progress and count % 100_000 == 0:
            print(f"\rValidasi tick: {count:,}", end="", flush=True)
    if show_progress:
        print(f"\rValidasi tick selesai: {count:,} tick")
    return count


def fetch_mt5_ticks(mt5, symbol: str, start: datetime, end: datetime,
                    destination: Path,
                    progress: Optional[Callable[[datetime, int], None]] = None
                    ) -> tuple[int, int, Optional[Tick]]:
    if start.tzinfo is None or end.tzinfo is None or start >= end:
        raise ValueError("Rentang waktu MT5 harus valid dan memakai timezone")
    count = 0
    skipped = 0
    previous_time = -1
    latest_tick = None
    cursor = start.astimezone(timezone.utc)
    end = end.astimezone(timezone.utc)
    with destination.open("w", newline="", encoding="utf-8") as output:
        writer = csv.writer(output)
        writer.writerow(("time_msc", "bid", "ask"))
        while cursor < end:
            chunk_end = min(cursor + timedelta(days=1), end)
            rates = mt5.copy_ticks_range(
                symbol, cursor, chunk_end, mt5.COPY_TICKS_ALL
            )
            if rates is None:
                raise ValueError(
                    f"MT5 gagal mengambil tick {symbol} mulai "
                    f"{cursor.isoformat()}: {mt5.last_error()}"
                )
            chunk_start_msc = int(cursor.timestamp() * 1000)
            chunk_end_msc = int(chunk_end.timestamp() * 1000)
            for row in rates:
                try:
                    time_msc = int(row["time_msc"])
                    bid = float(row["bid"])
                    ask = float(row["ask"])
                except (KeyError, TypeError, ValueError, OverflowError) as exc:
                    raise ValueError(
                        f"Format tick MT5 {symbol} tidak dikenal"
                    ) from exc
                if time_msc < chunk_start_msc or time_msc >= chunk_end_msc:
                    continue
                if time_msc < previous_time:
                    raise ValueError("Urutan tick dari MT5 tidak kronologis")
                previous_time = time_msc
                if (not math.isfinite(bid) or not math.isfinite(ask)
                        or bid <= 0 or ask < bid):
                    skipped += 1
                    continue
                writer.writerow((time_msc, bid, ask))
                latest_tick = Tick(time_msc, bid, ask)
                count += 1
            cursor = chunk_end
            if progress is not None:
                progress(cursor, count)
    if count < 2:
        raise ValueError(
            f"Data tick MT5 untuk {symbol} tidak cukup "
            f"({count} tick valid). Periksa simbol dan histori broker."
        )
    return count, skipped, latest_tick


def _progress_ticks(ticks: Iterable[Tick], total: int, label: str):
    step = max(1, total // 100)
    for processed, tick in enumerate(ticks, start=1):
        if processed == 1 or processed % step == 0 or processed == total:
            percent = min(100.0, processed / total * 100.0)
            print(
                f"\r{label}: {processed:,}/{total:,} tick ({percent:.0f}%)",
                end="",
                flush=True,
            )
        yield tick
    print()


def _write_report(rows: list[dict], report_path: Path) -> None:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    columns = [
        "rank", "min_move_points", "min_tick_ratio", "entry_min_score",
        "sl_atr_multiplier", "tp_atr_multiplier", "train_trades",
        "train_return_pct", "train_max_drawdown_pct", "train_profit_factor",
        "test_trades", "test_return_pct", "test_max_drawdown_pct",
        "test_profit_factor", "test_expectancy",
    ]
    with report_path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=columns)
        writer.writeheader()
        for rank, row in enumerate(rows, start=1):
            writer.writerow({
                "rank": rank,
                **{key: row[key] for key in (
                    "min_move_points", "min_tick_ratio",
                    "entry_min_score", "sl_atr_multiplier",
                    "tp_atr_multiplier",
                )},
                "train_trades": row["train"]["trades"],
                "train_return_pct": row["train"]["return_pct"],
                "train_max_drawdown_pct": row["train"]["max_drawdown_pct"],
                "train_profit_factor": row["train"]["profit_factor"],
                "test_trades": row["test"]["trades"],
                "test_return_pct": row["test"]["return_pct"],
                "test_max_drawdown_pct": row["test"]["max_drawdown_pct"],
                "test_profit_factor": row["test"]["profit_factor"],
                "test_expectancy": row["test"]["expectancy"],
            })


def default_settings(config: dict) -> dict:
    defaults = {
        "window_ticks": 20,
        "min_move_points": 30.0,
        "min_tick_ratio": 0.65,
        "max_spread_points": 100.0,
        "max_spread_tp_ratio": 0.2,
        "atr_period": 14,
        "atr_timeframe": "M1",
        "sl_atr_multiplier": 1.5,
        "tp_atr_multiplier": 2.25,
        "be_atr_multiplier": 1.0,
        "trailing_start_atr_multiplier": 1.2,
        "trailing_distance_atr_multiplier": 0.8,
        "entry_min_score": 70.0,
        "neutral_market_min_adx": 25.0,
        "entry_min_adx": 20.0,
        "blocked_market_conditions": "SIDEWAYS,FALSE_BREAKOUT,POTENTIAL_REVERSAL",
        "entry_weight_momentum": 35.0,
        "entry_weight_trend": 25.0,
        "entry_weight_structure": 15.0,
        "entry_weight_volatility": 15.0,
        "entry_weight_confirmation": 10.0,
        "exit_on_opposite_signal": False,
        "exit_on_reversal_warning": False,
        "be_offset_points": 2,
        "trail_step_points": 5,
        "max_hold_sec": 120,
        "hybrid_enabled": False,
        "hybrid_min_adx": 25.0,
        "hybrid_sl_atr_multiplier": 0.0,
        "hybrid_tp_atr_multiplier": 3.5,
        "hybrid_max_hold_sec": 300,
        "hybrid_be_atr_multiplier": 1.2,
        "hybrid_trailing_start_atr_multiplier": 1.8,
        "hybrid_trailing_distance_atr_multiplier": 1.0,
        "max_daily_loss": 50.0,
        "max_drawdown_pct": 0.0,
        "max_floating_loss": 0.0,
        "global_emergency_floating_loss": 0.0,
        "close_positions_on_daily_loss": False,
        "close_positions_on_drawdown": False,
        "close_positions_on_floating_loss": False,
        "max_trades_per_day": 100,
        "max_trades_per_hour": 120,
        "cooldown_sec": 3.0,
        "session_start_hour": 7,
        "session_end_hour": 20,
        "broker_utc_offset_hours": 0.0,
        "fixed_lot": 0.01,
        "use_risk_pct": False,
        "risk_pct": 0.5,
    }
    defaults.update(config)
    if defaults["atr_timeframe"] not in ("M1", "M5", "M15"):
        raise ValueError("atr_timeframe harus M1, M5, atau M15")
    if int(defaults["window_ticks"]) < 2 or int(defaults["atr_period"]) <= 0:
        raise ValueError("window_ticks minimal 2 dan atr_period harus positif")
    if not 0 <= defaults["session_start_hour"] < defaults["session_end_hour"] <= 24:
        raise ValueError("Jam sesi harus memenuhi 0 <= mulai < selesai <= 24")
    if defaults["risk_pct"] <= 0 or defaults["fixed_lot"] <= 0:
        raise ValueError("risk_pct dan fixed_lot harus positif")
    return defaults


def _cash_pnl(position: Position, price: float, cash_per_price_unit: float,
              commission_per_lot: float = 0.0) -> float:
    sign = 1.0 if position.side == "BUY" else -1.0
    return (
        (price - position.entry_price) * sign
        * cash_per_price_unit * position.volume
        - commission_per_lot * position.volume
    )


def _top_block_reasons(reasons: dict[str, int], limit: int = 3) -> str:
    if not reasons:
        return "tidak ada sampel filter"
    return ", ".join(
        f"{reason}={count:,}"
        for reason, count in sorted(
            reasons.items(), key=lambda item: item[1], reverse=True
        )[:limit]
    )


def _close(position: Position, tick: Tick, reason: str, equity: float,
           point: float, cash_per_price_unit: float, commission: float,
           slippage_points: float) -> tuple[float, dict]:
    quote = tick.bid if position.side == "BUY" else tick.ask
    sign = 1.0 if position.side == "BUY" else -1.0
    exit_price = quote - sign * slippage_points * point
    pnl = _cash_pnl(position, exit_price, cash_per_price_unit, commission)
    record = {
        "side": position.side,
        "profile": position.profile,
        "opened_time_msc": position.opened_msc,
        "closed_time_msc": tick.time_msc,
        "entry_price": position.entry_price,
        "exit_price": exit_price,
        "reason": reason,
        "volume": position.volume,
        "net_pnl": pnl,
    }
    return equity + pnl, record


def run_backtest(
    ticks: Iterable[Tick],
    settings: dict,
    candidate: Candidate,
    point: float,
    cash_per_price_unit: float,
    initial_equity: float,
    commission_per_lot: float = 0.0,
    slippage_points: float = 0.0,
    trade_start_index: int = 0,
    trade_end_index: Optional[int] = None,
) -> dict:
    """Run one chronological simulation; only one open position is modeled."""
    monetary_inputs = (
        point, cash_per_price_unit, initial_equity,
        commission_per_lot, slippage_points,
    )
    if (any(isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) for value in monetary_inputs)
            or point <= 0 or cash_per_price_unit <= 0 or initial_equity <= 0
            or commission_per_lot < 0 or slippage_points < 0):
        raise ValueError("Point, nilai kontrak, equity, atau biaya tidak valid")

    window = int(settings["window_ticks"])
    timeframe_seconds = {"M1": 60, "M5": 300, "M15": 900}[
        settings["atr_timeframe"]
    ]
    market_engine = MarketIntelligenceEngine()
    entry_engine = AdaptiveEntryEngine()
    momentum_engine = TickMomentumEngine(window, candidate.min_move_points,
                                         candidate.min_tick_ratio)
    weights = {
        "momentum": settings["entry_weight_momentum"],
        "trend": settings["entry_weight_trend"],
        "structure": settings["entry_weight_structure"],
        "volatility": settings["entry_weight_volatility"],
        "confirmation": settings["entry_weight_confirmation"],
    }
    blocked_conditions = {
        value.strip().upper()
        for value in settings["blocked_market_conditions"].replace(";", ",").split(",")
        if value.strip()
    }
    bars = deque(maxlen=int(settings["atr_period"]) + 100)
    current_bar = None
    current_bucket = None
    market = market_engine.analyze([], int(settings["atr_period"]))
    position = None
    equity = initial_equity
    high_water = initial_equity
    daily_start = initial_equity
    active_day = None
    daily_trades = 0
    hourly_entries = deque()
    last_entry_msc = None
    peak_equity = initial_equity
    max_drawdown = 0.0
    max_daily_loss = 0.0
    daily_risk_halt = False
    trades = []
    started = False
    entry_blocks: Counter[str] = Counter()
    market_available_ticks = 0
    momentum_signals = 0
    entry_ready_signals = 0
    last_processed_tick: Optional[Tick] = None

    def close_position(tick: Tick, reason: str) -> None:
        nonlocal equity, position, peak_equity, max_drawdown, max_daily_loss
        if position is None:
            raise RuntimeError("Tidak ada posisi untuk ditutup")
        equity, record = _close(
            position, tick, reason, equity, point, cash_per_price_unit,
            commission_per_lot, slippage_points,
        )
        trades.append(record)
        position = None
        peak_equity = max(peak_equity, equity)
        max_drawdown = max(
            max_drawdown,
            (peak_equity - equity) / peak_equity * 100.0,
        )
        max_daily_loss = max(max_daily_loss, max(0.0, daily_start - equity))

    for index, tick in enumerate(ticks):
        if trade_end_index is not None and index >= trade_end_index:
            break
        last_processed_tick = tick
        midpoint = (tick.bid + tick.ask) / 2.0
        momentum_engine.push(tick)
        bucket = tick.time_msc // 1000 // timeframe_seconds
        if current_bucket is None:
            current_bucket = bucket
            current_bar = {
                "time": bucket * timeframe_seconds,
                "high": midpoint, "low": midpoint, "close": midpoint,
            }
        elif bucket != current_bucket:
            bars.append(current_bar)
            current_bucket = bucket
            current_bar = {
                "time": bucket * timeframe_seconds,
                "high": midpoint, "low": midpoint, "close": midpoint,
            }
            market = market_engine.analyze(
                list(bars), int(settings["atr_period"])
            )
        else:
            if current_bar is None:
                raise RuntimeError("Candle berjalan tidak terinisialisasi")
            current_bar["high"] = max(current_bar["high"], midpoint)
            current_bar["low"] = min(current_bar["low"], midpoint)
            current_bar["close"] = midpoint

        momentum = momentum_engine.evaluate(
            point, candidate.min_move_points, candidate.min_tick_ratio
        )
        if index < trade_start_index or (
                trade_end_index is not None and index >= trade_end_index):
            continue

        local_time = datetime.fromtimestamp(
            tick.time_msc / 1000.0, timezone.utc
        ) + timedelta(hours=float(settings["broker_utc_offset_hours"]))
        trade_day = local_time.date()
        mark_price = None
        floating = 0.0
        if position is not None:
            mark_price = tick.bid if position.side == "BUY" else tick.ask
            floating = _cash_pnl(position, mark_price, cash_per_price_unit)
        account_equity = equity + floating
        if not started or trade_day != active_day:
            active_day = trade_day
            daily_start = account_equity
            daily_trades = 0
            daily_risk_halt = False
            started = True
        high_water = max(high_water, account_equity)
        peak_equity = max(peak_equity, account_equity)
        max_drawdown = max(
            max_drawdown,
            (peak_equity - account_equity) / peak_equity * 100.0,
        )
        daily_loss = max(0.0, daily_start - account_equity)
        max_daily_loss = max(max_daily_loss, daily_loss)
        drawdown = (
            (high_water - account_equity) / high_water * 100.0
            if high_water > 0 else 0.0
        )
        if position is not None:
            if mark_price is None:
                raise RuntimeError("Harga mark posisi tidak tersedia")
            stop_hit = (
                mark_price <= position.stop if position.side == "BUY"
                else mark_price >= position.stop
            )
            target_hit = (
                mark_price >= position.target if position.side == "BUY"
                else mark_price <= position.target
            )
            if stop_hit:
                close_position(tick, "stop_loss")
            elif target_hit:
                close_position(tick, "take_profit")
            elif ((tick.time_msc - position.opened_msc) / 1000.0
                  >= (settings["hybrid_max_hold_sec"]
                      if position.profile == "TREND"
                      else settings["max_hold_sec"])):
                close_position(tick, "time")
            elif (settings["exit_on_opposite_signal"]
                  and momentum.signal in ("BUY", "SELL")
                  and momentum.signal != position.side):
                close_position(tick, "opposite_signal")
            elif (settings["exit_on_reversal_warning"]
                  and market.reversal_warning
                  and market.direction == position.side):
                close_position(tick, "market_reversal")
            else:
                is_trend = position.profile == "TREND"
                be_multiplier = (
                    settings["hybrid_be_atr_multiplier"] if is_trend
                    else settings["be_atr_multiplier"]
                )
                trail_start = (
                    settings["hybrid_trailing_start_atr_multiplier"]
                    if is_trend else settings["trailing_start_atr_multiplier"]
                )
                trail_distance = (
                    settings["hybrid_trailing_distance_atr_multiplier"]
                    if is_trend else settings["trailing_distance_atr_multiplier"]
                )
                profit_distance = (
                    mark_price - position.entry_price
                    if position.side == "BUY"
                    else position.entry_price - mark_price
                )
                next_stop = position.stop
                if profit_distance >= position.atr * be_multiplier:
                    be = position.entry_price + (
                        1 if position.side == "BUY" else -1
                    ) * settings["be_offset_points"] * point
                    if position.side == "BUY":
                        next_stop = max(next_stop, be)
                    else:
                        next_stop = min(next_stop, be)
                if profit_distance >= position.atr * trail_start:
                    trail = mark_price + (
                        -1 if position.side == "BUY" else 1
                    ) * position.atr * trail_distance
                    step = settings["trail_step_points"] * point
                    if position.side == "BUY" and trail > next_stop + step:
                        next_stop = trail
                    elif position.side == "SELL" and trail < next_stop - step:
                        next_stop = trail
                if position.side == "BUY" and next_stop >= position.entry_price:
                    position.stop = max(position.stop, next_stop)
                elif position.side == "SELL" and next_stop <= position.entry_price:
                    position.stop = min(position.stop, next_stop)

            if position is None:
                account_equity = equity
                high_water = max(high_water, account_equity)
                peak_equity = max(peak_equity, account_equity)
                max_drawdown = max(
                    max_drawdown,
                    (peak_equity - account_equity) / peak_equity * 100.0,
                )
                daily_loss = max(0.0, daily_start - account_equity)
                max_daily_loss = max(max_daily_loss, daily_loss)
                drawdown = (
                    (high_water - account_equity) / high_water * 100.0
                    if high_water > 0 else 0.0
                )

            if position is not None:
                emergency_loss = (
                    settings["global_emergency_floating_loss"]
                    or settings["max_floating_loss"]
                )
                if emergency_loss > 0 and -floating >= emergency_loss:
                    if settings["close_positions_on_floating_loss"]:
                        close_position(tick, "max_floating_loss")
            if position is not None and settings["close_positions_on_daily_loss"]:
                if daily_loss >= settings["max_daily_loss"]:
                    close_position(tick, "max_daily_loss")
            if position is not None and settings["close_positions_on_drawdown"]:
                if (settings["max_drawdown_pct"] > 0
                        and drawdown >= settings["max_drawdown_pct"]):
                    close_position(tick, "max_drawdown")

        daily_halt = daily_loss >= settings["max_daily_loss"]
        drawdown_halt = (
            settings["max_drawdown_pct"] > 0
            and drawdown >= settings["max_drawdown_pct"]
        )
        if daily_halt or drawdown_halt:
            daily_risk_halt = True
        floating_halt = (
            position is not None
            and (settings["global_emergency_floating_loss"]
                 or settings["max_floating_loss"]) > 0
            and -floating >= (
                settings["global_emergency_floating_loss"]
                or settings["max_floating_loss"]
            )
        )
        if position is not None:
            continue
        if not market.available:
            entry_blocks["data market/ATR belum tersedia"] += 1
            continue
        market_available_ticks += 1
        if daily_risk_halt:
            entry_blocks["batas rugi harian/drawdown"] += 1
            continue
        if floating_halt:
            entry_blocks["batas floating loss"] += 1
            continue
        hour = local_time.hour
        if not (settings["session_start_hour"] <= hour
                < settings["session_end_hour"]):
            entry_blocks["di luar jam sesi"] += 1
            continue
        if momentum.signal not in ("BUY", "SELL"):
            entry_blocks["tidak ada sinyal momentum"] += 1
            continue
        momentum_signals += 1
        if market.condition in blocked_conditions:
            entry_blocks[f"kondisi market diblokir: {market.condition}"] += 1
            continue
        if tick.ask - tick.bid > settings["max_spread_points"] * point:
            entry_blocks["spread melebihi max_spread_points"] += 1
            continue
        if (settings["entry_min_adx"] > 0
                and market.adx_value < settings["entry_min_adx"]):
            entry_blocks["ADX di bawah entry_min_adx"] += 1
            continue
        if daily_trades >= settings["max_trades_per_day"]:
            entry_blocks["batas transaksi harian"] += 1
            continue
        if (last_entry_msc is not None
                and (tick.time_msc - last_entry_msc) / 1000.0
                < settings["cooldown_sec"]):
            entry_blocks["cooldown"] += 1
            continue
        while hourly_entries and tick.time_msc - hourly_entries[0] > 3_600_000:
            hourly_entries.popleft()
        if len(hourly_entries) >= settings["max_trades_per_hour"]:
            entry_blocks["batas transaksi per jam"] += 1
            continue

        decision = entry_engine.evaluate(
            momentum, market, [], candidate.entry_min_score, weights,
            settings["neutral_market_min_adx"],
        )
        if not decision.allowed:
            entry_blocks[f"filter entry: {decision.reason}"] += 1
            continue
        entry_ready_signals += 1
        side = decision.direction
        if side not in ("BUY", "SELL"):
            entry_blocks["arah entry tidak valid"] += 1
            continue
        profile = "SCALP"
        if (settings["hybrid_enabled"]
                and market.condition == "STRONG_TREND"
                and market.direction == side
                and market.adx_value >= settings["hybrid_min_adx"]):
            profile = "TREND"
        sl_multiplier = candidate.sl_atr_multiplier
        tp_multiplier = candidate.tp_atr_multiplier
        if profile == "TREND":
            sl_multiplier = (
                settings["hybrid_sl_atr_multiplier"]
                if settings["hybrid_sl_atr_multiplier"] > 0 else sl_multiplier
            )
            tp_multiplier = settings["hybrid_tp_atr_multiplier"]
        spread = tick.ask - tick.bid
        sl_distance = max(market.atr * sl_multiplier, spread)
        tp_distance = max(
            market.atr * tp_multiplier, sl_distance * MIN_RISK_REWARD
        )
        if (settings["max_spread_tp_ratio"] > 0
                and spread / tp_distance > settings["max_spread_tp_ratio"]):
            entry_blocks["rasio spread/TP melebihi max_spread_tp_ratio"] += 1
            continue
        entry_price = (
            tick.ask if side == "BUY" else tick.bid
        ) + (1 if side == "BUY" else -1) * slippage_points * point
        if settings["use_risk_pct"]:
            risk_budget = equity * settings["risk_pct"] / 100.0
            volume = risk_budget / (sl_distance * cash_per_price_unit)
        else:
            volume = float(settings["fixed_lot"])
        if not math.isfinite(volume) or volume <= 0:
            continue
        stop = entry_price + (
            -1 if side == "BUY" else 1
        ) * sl_distance
        target = entry_price + (
            1 if side == "BUY" else -1
        ) * tp_distance
        risk_cash = sl_distance * cash_per_price_unit * volume
        position = Position(
            side, entry_price, stop, target, market.atr,
            tick.time_msc, volume, risk_cash, profile,
        )
        daily_trades += 1
        last_entry_msc = tick.time_msc
        hourly_entries.append(tick.time_msc)

    if position is not None and last_processed_tick is not None:
        close_position(last_processed_tick, "end_of_period")
    wins = [trade["net_pnl"] for trade in trades if trade["net_pnl"] > 0]
    losses = [-trade["net_pnl"] for trade in trades if trade["net_pnl"] < 0]
    total_profit = sum(trade["net_pnl"] for trade in trades)
    return {
        "trades": len(trades),
        "wins": len(wins),
        "win_rate_pct": 100.0 * len(wins) / len(trades) if trades else 0.0,
        "net_profit": total_profit,
        "profit_factor": sum(wins) / sum(losses) if losses else (
            math.inf if wins else 0.0
        ),
        "expectancy": total_profit / len(trades) if trades else 0.0,
        "max_drawdown_pct": max_drawdown,
        "max_daily_loss": max_daily_loss,
        "return_pct": (equity - initial_equity) / initial_equity * 100.0,
        "closed_trades": trades,
        "entry_block_reasons": dict(entry_blocks),
        "market_available_ticks": market_available_ticks,
        "momentum_signals": momentum_signals,
        "entry_ready_signals": entry_ready_signals,
    }


def _parse_values(text: str, name: str) -> list[float]:
    try:
        values = [float(value.strip()) for value in text.split(",")]
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Nilai {name} harus numerik") from exc
    if not values or any(not math.isfinite(value) for value in values):
        raise argparse.ArgumentTypeError(f"Nilai {name} tidak valid")
    return values


def search(path: Path, settings: dict, args) -> list[dict]:
    count = tick_count(path, show_progress=True)
    if count < 2:
        raise ValueError("CSV minimal harus berisi dua baris tick")
    split_index = max(1, min(count - 1, int(count * args.train_fraction)))
    candidates = [
        Candidate(move, ratio, score, sl, tp)
        for move, ratio, score, sl, tp in itertools.product(
            args.min_move_points, args.min_tick_ratio, args.entry_min_score,
            args.sl_atr_multipliers, args.tp_atr_multipliers,
        )
    ]
    if len(candidates) > args.max_candidates:
        raise ValueError(
            f"Kombinasi {len(candidates)} melebihi --max-candidates "
            f"{args.max_candidates}; kecilkan daftar pencarian."
        )
    if any(not 0.5 < value <= 1 for value in args.min_tick_ratio):
        raise ValueError("min_tick_ratio harus > 0.5 dan <= 1")
    if (any(value < 0 for value in args.min_move_points)
            or any(not 0 <= value <= 100 for value in args.entry_min_score)
            or any(value <= 0 for value in (
                *args.sl_atr_multipliers, *args.tp_atr_multipliers
            ))):
        raise ValueError("Move, score, serta multiplier SL/TP tidak valid")
    rows = []
    rejected_reasons: Counter[str] = Counter()
    print(f"Memulai backtest: {len(candidates)} kombinasi, {count:,} tick.")
    for candidate_index, candidate in enumerate(candidates, start=1):
        train_label = f"[{candidate_index}/{len(candidates)}] Training"
        training = run_backtest(
            _progress_ticks(
                itertools.islice(iter_ticks(path), split_index),
                split_index,
                train_label,
            ),
            settings, candidate, args.point,
            args.cash_per_price_unit_per_lot, args.initial_equity,
            args.commission_per_lot, args.slippage_points,
            trade_end_index=split_index,
        )
        if (training["trades"] < args.min_trades
                or training["max_drawdown_pct"] > args.max_drawdown_pct):
            rejected_reasons.update(training["entry_block_reasons"])
            print(
                f"[{candidate_index}/{len(candidates)}] Kandidat dilewati: "
                f"trade={training['trades']}, "
                f"DD={training['max_drawdown_pct']:.2f}% | "
                f"alasan dominan: "
                f"{_top_block_reasons(training['entry_block_reasons'])}"
            )
            continue
        test_label = f"[{candidate_index}/{len(candidates)}] Out-of-sample"
        testing = run_backtest(
            _progress_ticks(iter_ticks(path), count, test_label),
            settings, candidate, args.point,
            args.cash_per_price_unit_per_lot, args.initial_equity,
            args.commission_per_lot, args.slippage_points,
            trade_start_index=split_index,
        )
        row = {
            **asdict(candidate),
            "train": training,
            "test": testing,
        }
        drawdown = max(training["max_drawdown_pct"], 0.5)
        row["rank_score"] = training["return_pct"] / drawdown
        rows.append(row)
        print(
            f"[{candidate_index}/{len(candidates)}] Selesai | "
            f"train {training['trades']} trade, "
            f"test {testing['trades']} trade | "
            f"test tertahan: "
            f"{_top_block_reasons(testing['entry_block_reasons'])}"
        )
    if not rows and rejected_reasons:
        print(
            "Alasan penolakan paling sering pada periode training "
            "(diagregasi lintas kandidat): "
            f"{_top_block_reasons(dict(rejected_reasons), limit=5)}"
        )
    return sorted(rows, key=lambda row: row["rank_score"], reverse=True)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Backtest Aventa Pulse memakai tick historis dari MT5 atau CSV.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--ticks", type=Path,
                        help="CSV opsional; tanpa ini, data diambil langsung dari MT5")
    parser.add_argument("--path", type=Path,
                        default=Path(r"C:\Program Files\XM Global MT5\terminal64.exe"),
                        help="Path terminal MT5")
    parser.add_argument("--symbol", default="XAUUSD", help="Simbol MT5")
    parser.add_argument("--days", type=int, default=30,
                        help="Jumlah hari histori tick yang diambil")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--report", type=Path, default=Path("backtest_results.csv"))
    parser.add_argument("--point", type=float,
                        help="Nilai point symbol, misalnya 0.01")
    parser.add_argument("--cash-per-price-unit-per-lot", type=float,
                        help="Nilai uang akun per perubahan harga 1.0 untuk 1 lot")
    parser.add_argument("--initial-equity", type=float)
    parser.add_argument("--commission-per-lot", type=float, default=0.0,
                        help="Komisi round-turn per lot dalam mata uang akun")
    parser.add_argument("--slippage-points", type=float, default=0.0)
    parser.add_argument("--train-fraction", type=float, default=0.7)
    parser.add_argument("--min-trades", type=int, default=10)
    parser.add_argument("--max-drawdown-pct", type=float, default=10.0,
                        help="Batas drawdown maksimum untuk kandidat training")
    parser.add_argument("--max-candidates", type=int, default=64)
    parser.add_argument("--min-move-points", type=lambda s: _parse_values(s, "min-move"),
                        default=list(DEFAULT_MIN_MOVE_POINTS))
    parser.add_argument("--min-tick-ratio", type=lambda s: _parse_values(s, "tick-ratio"),
                        default=list(DEFAULT_MIN_TICK_RATIO))
    parser.add_argument("--entry-min-score", type=lambda s: _parse_values(s, "entry-score"),
                        default=list(DEFAULT_ENTRY_MIN_SCORE))
    parser.add_argument("--sl-atr-multipliers", type=lambda s: _parse_values(s, "SL"),
                        default=list(DEFAULT_SL_ATR_MULTIPLIERS))
    parser.add_argument("--tp-atr-multipliers", type=lambda s: _parse_values(s, "TP"),
                        default=list(DEFAULT_TP_ATR_MULTIPLIERS))
    parser.add_argument("--pause-on-exit", action="store_true",
                        help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if (not 0 < args.train_fraction < 1 or args.min_trades < 0
            or args.max_candidates < 1 or args.max_drawdown_pct < 0
            or args.days < 1 or not args.symbol.strip()):
        parser.error("train-fraction, min-trades, max-candidates, atau drawdown invalid")

    mt5: Optional[MetaTrader5Api] = None
    mt5_initialized = False
    try:
        raw_config = json.loads(args.config.read_text(encoding="utf-8"))
        if not isinstance(raw_config, dict):
            raise ValueError("Config JSON harus object")
        settings = default_settings(raw_config)
        if args.ticks is not None:
            if (args.point is None
                    or args.cash_per_price_unit_per_lot is None
                    or args.initial_equity is None):
                raise ValueError(
                    "Mode CSV memerlukan --point, "
                    "--cash-per-price-unit-per-lot, dan --initial-equity"
                )
            tick_path = args.ticks
        else:
            try:
                mt5 = cast(MetaTrader5Api, import_module("MetaTrader5"))
            except ImportError as exc:
                raise ValueError(
                    "Paket MetaTrader5 belum terpasang. Install requirements.txt."
                ) from exc
            if not args.path.is_file():
                raise ValueError(f"File terminal MT5 tidak ditemukan: {args.path}")
            if not mt5.initialize(path=str(args.path)):
                raise ValueError(
                    f"MT5 gagal diinisialisasi: {mt5.last_error()}"
                )
            mt5_initialized = True
            if not mt5.symbol_select(args.symbol, True):
                raise ValueError(
                    f"Simbol {args.symbol} tidak tersedia di MT5: {mt5.last_error()}"
                )
            symbol_info = mt5.symbol_info(args.symbol)
            if symbol_info is None:
                raise ValueError(
                    f"Metadata simbol {args.symbol} tidak tersedia: "
                    f"{mt5.last_error()}"
                )
            account = mt5.account_info()
            if account is None and args.initial_equity is None:
                raise ValueError(
                    f"Equity akun MT5 tidak tersedia: {mt5.last_error()}"
                )
            if args.point is None:
                args.point = symbol_info.point
            if (isinstance(args.point, bool)
                    or not isinstance(args.point, (int, float))
                    or not math.isfinite(args.point) or args.point <= 0):
                raise ValueError("Point symbol MT5 tidak valid")
            if args.initial_equity is None:
                if account is None:
                    raise ValueError("Equity akun MT5 tidak tersedia")
                args.initial_equity = account.equity
            if (isinstance(args.initial_equity, bool)
                    or not isinstance(args.initial_equity, (int, float))
                    or not math.isfinite(args.initial_equity)
                    or args.initial_equity <= 0):
                raise ValueError("Equity akun MT5 tidak valid")
            with tempfile.TemporaryDirectory(prefix="aventa_backtest_") as folder:
                tick_path = Path(folder) / "mt5_ticks.csv"
                utc_end = datetime.now(timezone.utc)
                utc_start = utc_end - timedelta(days=args.days)
                duration = (utc_end - utc_start).total_seconds()

                def show_download_progress(completed: datetime,
                                           tick_total: int) -> None:
                    elapsed = (completed - utc_start).total_seconds()
                    percent = min(100.0, max(0.0, elapsed / duration * 100.0))
                    print(
                        f"\rDownload tick MT5: {percent:.0f}% | "
                        f"{tick_total:,} tick",
                        end="",
                        flush=True,
                    )

                print(
                    f"Mengambil histori {args.symbol} dari MT5 "
                    f"({utc_start:%Y-%m-%d} s.d. {utc_end:%Y-%m-%d} UTC)..."
                )
                try:
                    tick_total, skipped, last_tick = fetch_mt5_ticks(
                        mt5, args.symbol, utc_start, utc_end, tick_path,
                        show_download_progress,
                    )
                finally:
                    print()
                if skipped:
                    print(f"Peringatan: {skipped} tick dengan quote invalid dilewati.")
                if args.cash_per_price_unit_per_lot is None:
                    quote = mt5.symbol_info_tick(args.symbol)
                    reference_price = (
                        getattr(quote, "ask", 0.0) if quote is not None else 0.0
                    )
                    if (isinstance(reference_price, bool)
                            or not isinstance(reference_price, (int, float))
                            or not math.isfinite(reference_price)
                            or reference_price <= 0):
                        if last_tick is None:
                            raise ValueError(
                                "Harga referensi tidak tersedia dari histori MT5"
                            )
                        reference_price = last_tick.ask
                    calculator = getattr(mt5, "order_calc_profit", None)
                    if not callable(calculator):
                        raise ValueError(
                            "Fungsi order_calc_profit MT5 tidak tersedia"
                        )
                    profit = calculator(
                        mt5.ORDER_TYPE_BUY, args.symbol, 1.0,
                        reference_price, reference_price + 1.0,
                    )
                    if (profit is None or isinstance(profit, bool)
                            or not isinstance(profit, (int, float))
                            or not math.isfinite(profit)
                            or profit <= 0):
                        raise ValueError(
                            "Nilai kontrak otomatis tidak tersedia. Isi "
                            "--cash-per-price-unit-per-lot secara manual."
                        )
                    args.cash_per_price_unit_per_lot = profit
                rows = search(tick_path, settings, args)
                _write_report(rows, args.report)
                print(
                    f"Data MT5: {args.symbol}, {tick_total} tick valid "
                    f"({args.days} hari, UTC)."
                )
        if args.ticks is not None:
            rows = search(tick_path, settings, args)
            _write_report(rows, args.report)
        if rows:
            best = rows[0]
            columns = [
                "rank", "min_move_points", "min_tick_ratio", "entry_min_score",
                "sl_atr_multiplier", "tp_atr_multiplier",
            ]
            print(
                "Kandidat terbaik (peringkat berdasarkan training; cek hasil test):\n"
                f"  parameter: {json.dumps({key: best[key] for key in columns[1:6]})}\n"
                f"  training: trades={best['train']['trades']}, "
                f"net={best['train']['net_profit']:.2f}, "
                f"DD={best['train']['max_drawdown_pct']:.2f}%\n"
                f"  test: trades={best['test']['trades']}, "
                f"net={best['test']['net_profit']:.2f}, "
                f"DD={best['test']['max_drawdown_pct']:.2f}%"
            )
        else:
            print(
                "Tidak ada kandidat yang memenuhi filter training. "
                "Lihat alasan penolakan dan counter filter di atas."
            )
        print(f"Laporan: {args.report}")
    except (OSError, json.JSONDecodeError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    finally:
        if mt5_initialized and mt5 is not None:
            mt5.shutdown()
    return 0


class _GuiOutput:
    def __init__(self, events: queue.Queue) -> None:
        self.events = events

    def write(self, text: str) -> int:
        if text:
            self.events.put(("output", text))
        return len(text)

    def flush(self) -> None:
        return None


class BacktestTunerApp(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        self.title("AVENTA PULSE  ·  Backtest Tuner")
        self.geometry("1120x820")
        self.minsize(980, 720)
        self.configure(fg_color="#0A0D13")

        self._events: queue.Queue = queue.Queue()
        self._worker: Optional[threading.Thread] = None
        self._log_chars = 0
        self._variables: dict[str, ctk.StringVar] = {}
        self._source = ctk.StringVar(value="MT5")

        self._build_ui()
        self.after(100, self._drain_events)

    def _build_ui(self) -> None:
        bg = "#0A0D13"
        panel = "#111620"
        card = "#171D2B"
        border = "#242C40"
        text = "#E7EAF2"
        muted = "#8691A8"
        gold = "#D9B44A"
        font = "Segoe UI"

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(self, fg_color=panel, corner_radius=14,
                              border_width=1, border_color=border)
        header.grid(row=0, column=0, sticky="ew", padx=18, pady=(18, 12))
        header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            header, text="AVENTA  PULSE", font=ctk.CTkFont(font, 13, "bold"),
            text_color=gold,
        ).grid(row=0, column=0, sticky="w", padx=20, pady=(15, 2))
        ctk.CTkLabel(
            header, text="Backtest Tuner",
            font=ctk.CTkFont(font, 24, "bold"), text_color=text,
        ).grid(row=1, column=0, sticky="w", padx=20, pady=(0, 3))
        ctk.CTkLabel(
            header,
            text="Uji tick historis dan temukan kombinasi parameter terbaik.",
            font=ctk.CTkFont(font, 12), text_color=muted,
        ).grid(row=2, column=0, sticky="w", padx=20, pady=(0, 15))

        content = ctk.CTkFrame(self, fg_color="transparent")
        content.grid(row=1, column=0, sticky="nsew", padx=18, pady=(0, 18))
        content.grid_columnconfigure(0, weight=4, uniform="content")
        content.grid_columnconfigure(1, weight=5, uniform="content")
        content.grid_rowconfigure(0, weight=1)

        self.form = ctk.CTkScrollableFrame(
            content, fg_color=panel, corner_radius=14,
            border_width=1, border_color=border, width=410,
        )
        self.form.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        self.form.grid_columnconfigure(1, weight=1)
        self._build_form(card, border, text, muted, gold, font)

        right = ctk.CTkFrame(content, fg_color="transparent")
        right.grid(row=0, column=1, sticky="nsew", padx=(10, 0))
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(2, weight=1)

        self.result_panel = ctk.CTkFrame(
            right, fg_color=panel, corner_radius=14,
            border_width=1, border_color=border,
        )
        self.result_panel.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        self.result_panel.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            self.result_panel, text="HASIL TERBAIK",
            font=ctk.CTkFont(font, 11, "bold"), text_color=gold,
        ).grid(row=0, column=0, sticky="w", padx=16, pady=(14, 4))
        self.result_text = ctk.CTkTextbox(
            self.result_panel, height=132, fg_color=card, border_width=0,
            text_color=text, font=ctk.CTkFont(font, 12), wrap="word",
        )
        self.result_text.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 12))
        self.result_text.insert("1.0", "Hasil backtest akan tampil di sini.")
        self.result_text.configure(state="disabled")

        progress_panel = ctk.CTkFrame(
            right, fg_color=panel, corner_radius=14,
            border_width=1, border_color=border,
        )
        progress_panel.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        progress_panel.grid_columnconfigure(0, weight=1)
        self.status_label = ctk.CTkLabel(
            progress_panel, text="Siap dijalankan",
            font=ctk.CTkFont(font, 12), text_color=muted, anchor="w",
        )
        self.status_label.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 6))
        self.progress = ctk.CTkProgressBar(
            progress_panel, height=8, corner_radius=5,
            progress_color=gold, fg_color=card,
        )
        self.progress.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 12))
        self.progress.set(0)

        log_panel = ctk.CTkFrame(
            right, fg_color=panel, corner_radius=14,
            border_width=1, border_color=border,
        )
        log_panel.grid(row=2, column=0, sticky="nsew")
        log_panel.grid_columnconfigure(0, weight=1)
        log_panel.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(
            log_panel, text="AKTIVITAS",
            font=ctk.CTkFont(font, 11, "bold"), text_color=gold,
        ).grid(row=0, column=0, sticky="w", padx=16, pady=(14, 7))
        self.log = ctk.CTkTextbox(
            log_panel, fg_color=card, border_width=0, text_color="#C5CCDA",
            font=ctk.CTkFont("Consolas", 11), wrap="word",
        )
        self.log.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))

    def _build_form(self, card: str, border: str, text: str, muted: str,
                    gold: str, font: str) -> None:
        self._section("SUMBER DATA", muted, font, 0)
        source = ctk.CTkSegmentedButton(
            self.form, values=["MT5", "CSV"], variable=self._source,
            selected_color=gold, selected_hover_color="#C4A13F",
            text_color="#15110A",
        )
        source.grid(row=1, column=0, columnspan=3, sticky="ew",
                    padx=14, pady=(0, 8))

        self._entry_row("Simbol", "symbol", "XAUUSD", card, border, text, muted, font, 2)
        self._entry_row("Hari histori", "days", "30", card, border, text, muted, font, 3)
        self._entry_row(
            "Terminal MT5", "path",
            r"C:\Program Files\XM Global MT5\terminal64.exe",
            card, border, text, muted, font, 4, browse="terminal",
        )
        self._entry_row(
            "File CSV tick", "ticks", "", card, border, text, muted, font, 5,
            browse="csv",
        )
        self._entry_row(
            "Konfigurasi JSON", "config", str(DEFAULT_CONFIG_PATH),
            card, border, text, muted, font, 6, browse="json",
        )
        self._entry_row(
            "Simpan laporan", "report", str(Path.cwd() / "backtest_results.csv"),
            card, border, text, muted, font, 7, browse="save",
        )
        self._section("PARAMETER CSV", muted, font, 8)
        self._entry_row("Point", "point", "", card, border, text, muted, font, 9)
        self._entry_row(
            "Nilai kontrak / lot", "cash", "", card, border, text, muted, font, 10,
        )
        self._entry_row(
            "Equity awal", "equity", "", card, border, text, muted, font, 11,
        )

        self._section("PENCARIAN & RISIKO", muted, font, 12)
        fields = (
            ("Min move", "min_move", ",".join(map(str, DEFAULT_MIN_MOVE_POINTS))),
            ("Min tick ratio", "tick_ratio", ",".join(map(str, DEFAULT_MIN_TICK_RATIO))),
            ("Entry min score", "entry_score", ",".join(map(str, DEFAULT_ENTRY_MIN_SCORE))),
            ("SL ATR multiplier", "sl_atr", ",".join(map(str, DEFAULT_SL_ATR_MULTIPLIERS))),
            ("TP ATR multiplier", "tp_atr", ",".join(map(str, DEFAULT_TP_ATR_MULTIPLIERS))),
            ("Training fraction", "train_fraction", "0.7"),
            ("Trade minimum", "min_trades", "10"),
            ("Batas drawdown %", "max_drawdown", "10"),
            ("Maks. kombinasi", "max_candidates", str(DEFAULT_CANDIDATE_COUNT)),
            ("Komisi / lot", "commission", "0"),
            ("Slippage (point)", "slippage", "0"),
        )
        for offset, (label, key, default) in enumerate(fields, start=13):
            self._entry_row(label, key, default, card, border, text, muted, font, offset)

        actions = ctk.CTkFrame(self.form, fg_color="transparent")
        actions.grid(row=24, column=0, columnspan=3, sticky="ew", padx=14, pady=(14, 16))
        actions.grid_columnconfigure(0, weight=1)
        self.run_button = ctk.CTkButton(
            actions, text="▶   Jalankan backtest", height=42, corner_radius=10,
            font=ctk.CTkFont(font, 13, "bold"), fg_color=gold,
            hover_color="#C4A13F", text_color="#171204",
            command=self._start_backtest,
        )
        self.run_button.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        ctk.CTkButton(
            actions, text="Buka laporan CSV", height=36, corner_radius=9,
            fg_color=card, hover_color=border, text_color=text,
            command=self._open_report,
        ).grid(row=1, column=0, sticky="ew")

    def _section(self, title: str, muted: str, font: str, row: int) -> None:
        ctk.CTkLabel(
            self.form, text=title, font=ctk.CTkFont(font, 10, "bold"),
            text_color=muted, anchor="w",
        ).grid(row=row, column=0, columnspan=3, sticky="ew",
               padx=14, pady=(12, 7))

    def _entry_row(self, label: str, key: str, value: str, card: str,
                   border: str, text: str, muted: str, font: str, row: int,
                   browse: Optional[str] = None) -> None:
        variable = ctk.StringVar(value=value)
        self._variables[key] = variable
        ctk.CTkLabel(
            self.form, text=label, font=ctk.CTkFont(font, 11),
            text_color=muted, anchor="w",
        ).grid(row=row, column=0, sticky="w", padx=(14, 8), pady=4)
        entry = ctk.CTkEntry(
            self.form, textvariable=variable, height=31,
            fg_color=card, border_color=border, text_color=text,
            font=ctk.CTkFont(font, 11),
        )
        entry.grid(row=row, column=1, sticky="ew", padx=(0, 6), pady=4)
        if browse:
            ctk.CTkButton(
                self.form, text="…", width=34, height=30, corner_radius=7,
                fg_color=card, hover_color=border, text_color=text,
                command=lambda k=key, kind=browse: self._browse(k, kind),
            ).grid(row=row, column=2, padx=(0, 12), pady=4)

    def _browse(self, key: str, kind: str) -> None:
        choices = {
            "terminal": lambda: filedialog.askopenfilename(
                parent=self, title="Pilih terminal MT5",
                filetypes=[("Terminal MT5", "*.exe"), ("Semua file", "*.*")],
            ),
            "csv": lambda: filedialog.askopenfilename(
                parent=self, title="Pilih data tick CSV",
                filetypes=[("CSV", "*.csv"), ("Semua file", "*.*")],
            ),
            "json": lambda: filedialog.askopenfilename(
                parent=self, title="Pilih konfigurasi",
                filetypes=[("JSON", "*.json"), ("Semua file", "*.*")],
            ),
            "save": lambda: filedialog.asksaveasfilename(
                parent=self, title="Simpan laporan",
                defaultextension=".csv",
                filetypes=[("CSV", "*.csv"), ("Semua file", "*.*")],
            ),
        }
        selected = choices[kind]()
        if selected:
            self._variables[key].set(selected)

    def _build_args(self) -> list[str]:
        value = lambda key: self._variables[key].get().strip()
        args = [
            "--symbol", value("symbol"),
            "--days", value("days"),
            "--path", value("path"),
            "--config", value("config"),
            "--report", value("report"),
            "--train-fraction", value("train_fraction"),
            "--min-trades", value("min_trades"),
            "--max-drawdown-pct", value("max_drawdown"),
            "--max-candidates", value("max_candidates"),
            "--commission-per-lot", value("commission"),
            "--slippage-points", value("slippage"),
            "--min-move-points", value("min_move"),
            "--min-tick-ratio", value("tick_ratio"),
            "--entry-min-score", value("entry_score"),
            "--sl-atr-multipliers", value("sl_atr"),
            "--tp-atr-multipliers", value("tp_atr"),
        ]
        if not value("symbol") or not value("config") or not value("report"):
            raise ValueError("Simbol, file konfigurasi, dan laporan harus diisi.")
        for key in ("min_move", "tick_ratio", "entry_score", "sl_atr", "tp_atr"):
            _parse_values(value(key), key.replace("_", "-"))

        if self._source.get() == "CSV":
            if not value("ticks"):
                raise ValueError("Pilih file CSV tick untuk mode CSV.")
            args.extend(["--ticks", value("ticks")])
            for key, option in (
                ("point", "--point"),
                ("cash", "--cash-per-price-unit-per-lot"),
                ("equity", "--initial-equity"),
            ):
                if not value(key):
                    raise ValueError(f"Nilai {key} wajib diisi untuk mode CSV.")
                args.extend([option, value(key)])
        return args

    def _start_backtest(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        try:
            args = self._build_args()
        except (ValueError, argparse.ArgumentTypeError) as exc:
            messagebox.showerror("Input belum valid", str(exc), parent=self)
            return

        self.run_button.configure(state="disabled", text="Backtest berjalan…")
        self.status_label.configure(text="Menyiapkan data…", text_color="#F2B84B")
        self.progress.set(0)
        self._set_result("Backtest sedang berjalan. Hasil akan muncul di sini.")
        self._worker = threading.Thread(
            target=self._run_worker, args=(args,), daemon=True,
        )
        self._worker.start()

    def _run_worker(self, args: list[str]) -> None:
        output = _GuiOutput(self._events)
        try:
            with redirect_stdout(output), redirect_stderr(output):
                status = main(args)
        except SystemExit as exc:
            status = int(exc.code) if isinstance(exc.code, int) else 1
        except Exception as exc:
            self._events.put(("error", f"{type(exc).__name__}: {exc}"))
            status = 1
        self._events.put(("done", status))

    def _drain_events(self) -> None:
        while True:
            try:
                kind, payload = self._events.get_nowait()
            except queue.Empty:
                break
            if kind == "output":
                self._append_log(payload)
                download = re.search(r"Download tick MT5:\s*(\d{1,3})%", payload)
                stage = re.search(
                    r"\[(\d+)/(\d+)\]\s+(Training|Out-of-sample):"
                    r"\s+\d+/\d+ tick \((\d{1,3})%\)",
                    payload,
                )
                if download:
                    self.progress.set(int(download.group(1)) / 1000)
                elif stage:
                    candidate = int(stage.group(1))
                    total = int(stage.group(2))
                    phase_progress = int(stage.group(4)) / 100
                    stage_weight = 0.5 if stage.group(3) == "Training" else 1.0
                    overall = ((candidate - 1) + phase_progress * stage_weight) / total
                    self.progress.set(
                        0.1 + 0.9 * min(1.0, overall)
                    )
                line = payload.replace("\r", "").strip().splitlines()
                if line:
                    self.status_label.configure(text=line[-1][-100:])
            elif kind == "error":
                self._append_log(f"\nERROR: {payload}\n")
                self.status_label.configure(text="Backtest gagal.", text_color="#F0506E")
            elif kind == "done":
                self.run_button.configure(state="normal", text="▶   Jalankan backtest")
                if payload == 0:
                    self.progress.set(1)
                    self.status_label.configure(text="Backtest selesai.", text_color="#2ECC8F")
                    self._show_report()
                else:
                    self.status_label.configure(text="Backtest gagal. Periksa aktivitas.", text_color="#F0506E")
        self.after(100, self._drain_events)

    def _append_log(self, text: str) -> None:
        normalized = text.replace("\r", "\n")
        self.log.configure(state="normal")
        self.log.insert("end", normalized)
        self._log_chars += len(normalized)
        if self._log_chars > 30000:
            self.log.delete("1.0", "500.0")
            self._log_chars = 15000
        self.log.see("end")
        self.log.configure(state="disabled")

    def _set_result(self, value: str) -> None:
        self.result_text.configure(state="normal")
        self.result_text.delete("1.0", "end")
        self.result_text.insert("1.0", value)
        self.result_text.configure(state="disabled")

    def _show_report(self) -> None:
        report = Path(self._variables["report"].get().strip())
        if not report.is_file():
            self._set_result("Laporan belum dibuat.")
            return
        with report.open(newline="", encoding="utf-8") as source:
            rows = list(csv.DictReader(source))
        if not rows:
            self._set_result(
                "Tidak ada kandidat yang memenuhi filter training.\n"
                "Periksa aktivitas untuk melihat alasan penolakan."
            )
            return
        lines = ["TOP 5 KANDIDAT  ·  urut berdasarkan skor training"]
        for row in rows[:5]:
            lines.append(
                f"#{row['rank']}  test net {float(row['test_return_pct']):+.2f}%  ·  "
                f"{row['test_trades']} trade  ·  DD "
                f"{float(row['test_max_drawdown_pct']):.2f}%  ·  "
                f"move {row['min_move_points']} / score {row['entry_min_score']}"
            )
        lines.append(f"\nLaporan lengkap: {report}")
        self._set_result("\n".join(lines))

    def _open_report(self) -> None:
        report = Path(self._variables["report"].get().strip())
        if not report.is_file():
            messagebox.showinfo("Laporan", "Laporan belum tersedia.", parent=self)
            return
        try:
            os.startfile(str(report))
        except OSError as exc:
            messagebox.showerror("Laporan", str(exc), parent=self)


def launch_gui() -> None:
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        ctypes.windll.kernel32.FreeConsole()
    BacktestTunerApp().mainloop()


def _pause_on_exit() -> None:
    try:
        input("Backtest selesai/gagal. Tekan Enter untuk menutup console...")
    except EOFError:
        pass


if __name__ == "__main__":
    if len(sys.argv) == 1:
        launch_gui()
        raise SystemExit(0)
    try:
        exit_code = main()
    except SystemExit:
        if "--pause-on-exit" in sys.argv:
            _pause_on_exit()
        raise
    if "--pause-on-exit" in sys.argv:
        _pause_on_exit()
    raise SystemExit(exit_code)

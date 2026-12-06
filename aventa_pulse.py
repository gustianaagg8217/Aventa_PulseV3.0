"""
AVENTA PULSE - Engine (HFT-style Tick Scalper untuk MetaTrader 5)
=================================================================
Install  : pip install MetaTrader5 customtkinter
Mode GUI : python aventa_pulse_gui.py      (butuh file aventa_pulse_gui.py)
Mode CLI : python aventa_pulse.py          (tanpa GUI, Ctrl+C untuk berhenti)
Syarat   : Akun sudah login di terminal MT5 pada path konfigurasi,
           "Algo Trading" aktif (Windows).

PENTING: Uji di akun DEMO dulu. Akun REAL hanya diizinkan bila diaktifkan
secara eksplisit di pengaturan. Python + MT5 bukan HFT sejati (latensi
puluhan-ratusan ms); ini scalping frekuensi tinggi berbasis tick.

Strategi : momentum tick (arah harga N tick terakhir + rasio uptick/downtick)
           dengan filter spread, sesi, cooldown, dan batas risiko harian.
"""

import json
import logging
import math
import queue
import re
import sqlite3
import sys
import threading
import time
import argparse
from collections import deque
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from pathlib import Path

import MetaTrader5 as mt5
from engines.data_pipeline import MarketDataPipeline
from engines.indicators import bars_from_rates, wilder_atr
from engines.master_coordinator import MasterEngineCoordinator
from engines.strategy_selector import StrategySelector
from engines.intelligent_exit_engine import (
    IntelligentExitEngine,
    PositionATRRegistry,
)
from engines.risk_management_engine import PositionRisk, StopRisk
from engines.tick_momentum_engine import TickMomentumEngine
from engines.app_paths import get_app_data_dir, migrate_legacy_app_data

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = get_app_data_dir()
CONFIG_FILE = DATA_DIR / "aventa_pulse_config.json"
LOG_FILE = DATA_DIR / "aventa_pulse.log"
POSITION_STATE_FILE = DATA_DIR / "aventa_pulse_positions.json"
EXECUTION_GUARD_FILE = DATA_DIR / "aventa_pulse_execution_guard.json"
EXECUTION_JOURNAL_FILE = DATA_DIR / "aventa_pulse_execution_journal.jsonl"
_EXECUTION_JOURNAL_LOCK = threading.Lock()
LEGACY_DATA_FILES = (
    "aventa_pulse_config.json", "aventa_pulse.log",
    "aventa_pulse_positions.json", "aventa_pulse_execution_guard.json",
    "aventa_pulse_analytics.sqlite3", "aventa_pulse_analytics.sqlite3-wal",
    "aventa_pulse_analytics.sqlite3-shm", "aventa_pulse_learning.json",
)
_LEGACY_DATA_MIGRATED = False
LIVE_TRADING_STARTUP_AUTHORIZED = False
LIVE_ACCOUNT_AUTHORIZATION = None
EXECUTION_GUARD = None
_EXECUTION_GUARD_LOADED = False
SL_MODIFICATION_ATTEMPTS = {}
SL_MODIFICATION_RETRY_AFTER = SL_MODIFICATION_ATTEMPTS


# ======================= KONFIGURASI =======================
@dataclass
class Config:
    symbol: str = "XAUUSD"
    magic: int = 202612061143
    comment: str = "Aventa-Pulse"
    terminal_path: str = r"C:\Program Files\XM Global MT5\terminal64.exe"
    preserve_positions_on_start: bool = True
    allow_live_trading: bool = False

    # Ukuran posisi
    use_risk_pct: bool = False      # True = lot dihitung dari % equity
    fixed_lot: float = 0.01
    risk_pct: float = 0.5           # % equity per trade (jika use_risk_pct)

    # Sinyal (satuan: points)
    window_ticks: int = 20          # jumlah tick untuk momentum
    min_move_points: float = 30     # minimal pergerakan dalam window
    min_tick_ratio: float = 0.65    # dominasi uptick/downtick
    max_spread_points: float = 200  # batas mutlak spread (pts)
    max_spread_tp_ratio: float = 0.20  # spread maks = fraksi jarak TP; 0 = nonaktif
    spread_average_multiplier: float = 1.50
    spread_anomaly_ratio: float = 2.00

    # Exit dinamis berbasis ATR (jarak dalam satuan harga symbol)
    atr_period: int = 14
    atr_timeframe: str = "M1"
    multi_timeframe_enabled: bool = False
    sl_atr_multiplier: float = 1.5
    tp_atr_multiplier: float = 2.25
    be_atr_multiplier: float = 1.0
    trailing_start_atr_multiplier: float = 1.2
    trailing_distance_atr_multiplier: float = 0.8
    adaptive_exit_by_regime: bool = False
    trend_exit_atr_factor: float = 1.25
    risk_exit_atr_factor: float = 0.75
    exit_on_momentum_weakening: bool = False
    momentum_weakening_min_profit_atr: float = 0.25
    partial_close_enabled: bool = False
    partial_close_trigger_atr: float = 1.5
    partial_close_fraction: float = 0.5
    entry_min_score: float = 70.0
    entry_min_momentum_confidence: float = 55.0
    max_entry_extension_atr: float = 1.0
    neutral_market_min_adx: float = 25.0  # EMA netral: entry hanya jika ADX >= ini; 0 = off
    entry_min_adx: float = 20.0     # ADX minimum untuk entry apa pun; 0 = off
    blocked_market_conditions: str = "SIDEWAYS,FALSE_BREAKOUT,POTENTIAL_REVERSAL"  # pisah koma; kosong = off
    entry_weight_momentum: float = 35.0
    entry_weight_trend: float = 25.0
    entry_weight_structure: float = 15.0
    entry_weight_volatility: float = 15.0
    entry_weight_confirmation: float = 10.0
    exit_on_opposite_signal: bool = False
    exit_on_reversal_warning: bool = False
    be_offset_points: int = 2
    trail_step_points: int = 5
    max_hold_sec: int = 120         # tutup paksa jika terlalu lama

    # Kontrol eksekusi & risiko
    deviation_points: int = 20      # toleransi deviasi harga saat eksekusi
    slow_order_warn_sec: float = 3.0   # peringatan bila order_send lebih lama dari ini; 0 = off
    slow_order_pause_sec: float = 60.0  # jeda entry baru setelah order lambat; 0 = off
    max_entry_slippage_atr: float = 0.75  # tutup segera bila harga isi menyimpang > x ATR dari sinyal; 0 = off
    hybrid_enabled: bool = False    # mode Hybrid: profil TREND di tren kuat, SCALP di lainnya
    hybrid_min_adx: float = 25.0    # ADX minimum untuk profil TREND
    hybrid_sl_atr_multiplier: float = 0.0  # 0 = warisi SL profil SCALP
    hybrid_tp_atr_multiplier: float = 3.5   # TP profil TREND (x ATR)
    hybrid_max_hold_sec: int = 300  # hold maksimum profil TREND
    hybrid_be_atr_multiplier: float = 1.2
    hybrid_trailing_start_atr_multiplier: float = 1.8
    hybrid_trailing_distance_atr_multiplier: float = 1.0
    hybrid_max_trend_positions: int = 2   # maks posisi TREND bersamaan
    hybrid_exempt_from_basket: bool = True  # posisi TREND tidak ikut Close All Basket
    max_positions: int = 5          # jumlah maksimum posisi terbuka
    max_positions_per_side: int = 3  # maks posisi searah (di luar posisi terlindungi)
    min_entry_distance_atr: float = 0.5  # jarak min antar entry searah (x ATR); 0 = off
    cooldown_sec: float = 3.0       # jeda minimum antar entry (detik)
    max_trades_per_hour: int = 120  # batas entry dalam satu jam
    max_daily_loss: float = 50.0    # equity seluruh akun, dalam mata uang akun
    close_positions_on_daily_loss: bool = False
    max_floating_loss: float = 0.0  # fallback legacy untuk emergency global
    scalp_max_floating_loss: float = 0.0
    trend_max_floating_loss: float = 0.0
    global_emergency_floating_loss: float = 0.0
    close_positions_on_floating_loss: bool = False
    max_drawdown_pct: float = 0.0    # 0 = nonaktif
    close_positions_on_drawdown: bool = False
    drawdown_from_high_watermark: bool = True
    max_trades_per_day: int = 100
    max_margin_usage_pct: float = 50.0
    min_margin_level_pct: float = 200.0
    max_portfolio_risk_pct: float = 0.0  # 0 = nonaktif; risiko total sampai SL
    consecutive_loss_limit: int = 0      # 0 = nonaktif
    consecutive_loss_cooldown_sec: float = 300.0
    exposure_enabled: bool = False
    max_directional_exposure_lots: float = 0.0
    max_currency_exposure_lots: float = 0.0
    max_correlated_exposure_lots: float = 0.0
    news_filter_enabled: bool = False
    news_data_required: bool = False
    news_pre_block_minutes: int = 15
    news_post_block_minutes: int = 15
    news_refresh_interval_sec: int = 300
    close_all_profit: float = 5.0   # profit basket untuk close all; 0 = mati
    session_start_hour: int = 7     # jam server broker
    session_end_hour: int = 20
    broker_utc_offset_hours: float = 0.0
    progress_interval_sec: float = 10.0
    reconnect_interval_sec: float = 5.0
    loop_sleep: float = 0.002       # jeda polling tick (detik)


CFG = Config()
CFG_LOCK = threading.RLock()

# Parameter yang tidak boleh diubah saat bot sedang berjalan
LOCKED_WHEN_RUNNING = {"symbol", "magic", "terminal_path",
                       "window_ticks", "preserve_positions_on_start",
                       "broker_utc_offset_hours", "allow_live_trading",
                       "news_filter_enabled", "news_data_required",
                       "news_refresh_interval_sec"}


def _is_temporary_risk_halt(reason: str) -> bool:
    parts = [part.strip().lower() for part in reason.split(",") if part.strip()]
    return (
        any("floating loss" in part for part in parts)
        and not any(
            "batas rugi harian" in part or "maximum drawdown" in part
            for part in parts
        )
    )


def _can_reset_temporary_risk_halt(
    halt_reason: str, blocking_reasons: list[str]
) -> bool:
    return _is_temporary_risk_halt(halt_reason) and not blocking_reasons


def load_config(cfg: Config = CFG) -> None:
    """Muat pengaturan dari aventa_pulse_config.json (jika ada)."""
    global _LEGACY_DATA_MIGRATED
    if not _LEGACY_DATA_MIGRATED:
        copied = migrate_legacy_app_data(APP_DIR, DATA_DIR, LEGACY_DATA_FILES)
        if copied:
            log.warning(
                "Data lama disalin ke %s; file sumber tetap dipertahankan: %s",
                DATA_DIR, ", ".join(path.name for path in copied),
            )
        _LEGACY_DATA_MIGRATED = True
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return
    except Exception as exc:
        log.warning("Gagal membaca %s: %s", CONFIG_FILE.name, exc)
        return
    if not isinstance(data, dict):
        log.warning("Format %s tidak valid: konfigurasi harus berupa object",
                    CONFIG_FILE.name)
        return
    candidate = Config(**asdict(cfg))
    for f in fields(cfg):
        if f.name == "allow_live_trading" or f.name not in data:
            continue
        try:
            raw = data[f.name]
            if f.type is bool:
                if isinstance(raw, bool):
                    val = raw
                elif isinstance(raw, int) and raw in (0, 1):
                    val = bool(raw)
                elif isinstance(raw, str) and raw.strip().lower() in (
                        "true", "1", "yes", "on"):
                    val = True
                elif isinstance(raw, str) and raw.strip().lower() in (
                        "false", "0", "no", "off"):
                    val = False
                else:
                    raise ValueError("nilai boolean tidak dikenal")
            elif f.type is int:
                if isinstance(raw, bool):
                    raise ValueError("boolean bukan integer")
                val = int(raw)
                if isinstance(raw, float) and not raw.is_integer():
                    raise ValueError("integer tidak boleh pecahan")
            elif f.type is float:
                if isinstance(raw, bool):
                    raise ValueError("boolean bukan angka")
                val = float(raw)
                if not math.isfinite(val):
                    raise ValueError("angka harus finite")
            else:
                if not isinstance(raw, str):
                    raise ValueError("nilai teks harus berupa string")
                val = raw
            setattr(candidate, f.name, val)
        except (TypeError, ValueError, OverflowError) as exc:
            log.warning("Config %s tidak valid; nilai sebelumnya dipertahankan: %s",
                        f.name, exc)
    try:
        _validate_engine_settings(candidate)
    except ValueError as exc:
        log.warning(
            "Konfigurasi %s ditolak seluruhnya; nilai aktif sebelumnya "
            "dipertahankan: %s",
            CONFIG_FILE.name, exc,
        )
        return
    for f in fields(cfg):
        if f.name != "allow_live_trading":
            setattr(cfg, f.name, getattr(candidate, f.name))
    cfg.allow_live_trading = False


def save_config(cfg: Config = CFG) -> None:
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    values = asdict(cfg)
    values.pop("allow_live_trading", None)
    CONFIG_FILE.write_text(json.dumps(values, indent=2, ensure_ascii=False),
                           encoding="utf-8")
    log.info("Pengaturan disimpan ke %s", CONFIG_FILE.name)


def execution_guard_status() -> dict | None:
    global EXECUTION_GUARD, _EXECUTION_GUARD_LOADED
    if _EXECUTION_GUARD_LOADED:
        return EXECUTION_GUARD
    _EXECUTION_GUARD_LOADED = True
    try:
        data = json.loads(EXECUTION_GUARD_FILE.read_text(encoding="utf-8"))
        if (not isinstance(data, dict) or not isinstance(data.get("reason"), str)
                or not isinstance(data.get("request"), dict)):
            raise ValueError("format guard order tidak valid")
        EXECUTION_GUARD = data
    except FileNotFoundError:
        EXECUTION_GUARD = None
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        EXECUTION_GUARD = {
            "reason": f"file guard transaksi tidak dapat dibaca: {exc}",
            "request": {},
        }
        log.error("%s; entry tetap diblokir", EXECUTION_GUARD["reason"])
    return EXECUTION_GUARD


def _append_execution_journal(
    request: dict, outcome: str, *, response=None, error: str = "",
    latency_ms: float | None = None, verification: str = "",
) -> None:
    record = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "outcome": outcome,
        "request": dict(request),
        "response": None,
        "error": error,
        "latency_ms": latency_ms,
        "verification": verification,
    }
    if response is not None:
        record["response"] = {
            key: getattr(response, key, None)
            for key in ("retcode", "order", "deal", "volume", "price", "comment")
        }
    try:
        EXECUTION_JOURNAL_FILE.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False, allow_nan=False)
        with _EXECUTION_JOURNAL_LOCK:
            with EXECUTION_JOURNAL_FILE.open("a", encoding="utf-8") as journal:
                journal.write(line + "\n")
    except (OSError, TypeError, ValueError):
        log.exception("Gagal menulis execution journal; order tetap diproses")


def _record_uncertain_order(request: dict, reason: str) -> None:
    global EXECUTION_GUARD, _EXECUTION_GUARD_LOADED
    guard = {
        "reason": reason,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "request": dict(request),
    }
    temporary_file = EXECUTION_GUARD_FILE.with_suffix(".tmp")
    temporary_file.write_text(
        json.dumps(guard, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    temporary_file.replace(EXECUTION_GUARD_FILE)
    EXECUTION_GUARD = guard
    _EXECUTION_GUARD_LOADED = True


def clear_execution_guard() -> None:
    global EXECUTION_GUARD, _EXECUTION_GUARD_LOADED
    try:
        EXECUTION_GUARD_FILE.unlink(missing_ok=True)
    except OSError as exc:
        log.error("Gagal menghapus guard transaksi: %s", exc)
        raise
    EXECUTION_GUARD = None
    _EXECUTION_GUARD_LOADED = True
    log.warning("Guard transaksi ambigu dibersihkan setelah konfirmasi operator")


# ======================= LOGGING =======================
log = logging.getLogger("hft")
LOG_QUEUE = queue.Queue()   # (levelname, teks) -> dibaca oleh GUI


class _QueueHandler(logging.Handler):
    def emit(self, record):
        try:
            LOG_QUEUE.put_nowait((record.levelname, self.format(record)))
        except Exception:
            self.handleError(record)


_logging_ready = False


def setup_logging(console: bool = True) -> None:
    global _logging_ready
    if _logging_ready:
        return
    _logging_ready = True
    fmt = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    log.setLevel(logging.INFO)
    log.propagate = False
    handlers = [logging.FileHandler(LOG_FILE, encoding="utf-8"), _QueueHandler()]
    if console and sys.stdout is not None:
        handlers.append(logging.StreamHandler(sys.stdout))
    for h in handlers:
        h.setFormatter(fmt)
        log.addHandler(h)


# ======================= STATE BERSAMA (untuk GUI) =======================
def _default_state() -> dict:
    return {
        "status": "STOPPED",    # STOPPED | CONNECTING | RUNNING | HALTED | ERROR
        "symbol": CFG.symbol, "login": 0, "server": "-", "digits": 2,
        "bid": 0.0, "ask": 0.0, "spread": 0.0,
        "equity": 0.0, "balance": 0.0, "floating": 0.0,
        "dd": 0.0, "start_equity": 0.0,
        "daily_loss": 0.0, "floating_loss": 0.0, "drawdown_pct": 0.0,
        "margin_usage_pct": 0.0, "margin_level_pct": 0.0,
        "trades_day": 0, "risk_reasons": [],
        "execution_guard_reason": "",
        "signal": "-", "session": False, "broker_time": "-", "entry_status": "-",
        "momentum_direction": "NEUTRAL", "momentum_strength": "WEAK",
        "momentum_confidence": 0.0, "momentum_acceleration": 0.0,
        "momentum_acceleration_state": "STEADY", "momentum_exhausted": False,
        "coordinator_status": "WAITING", "coordinator_reason": "-",
        "engine_status": {
            "market": "WAITING", "spread": "WAITING",
            "entry": "WAITING", "exit": "WAITING",
            "risk": "WAITING", "false_breakout": "WAITING",
            "news": "WAITING", "analytics": "WAITING",
            "mtf": "WAITING", "exposure": "WAITING",
            "execution": "WAITING", "central": "WAITING",
        },
        "news_status": "MENUNGGU", "news_detail": "Menunggu data kalender",
        "market_direction": "NEUTRAL", "market_condition": "NO_DATA",
        "trend_strength": 0.0, "volatility_level": "UNKNOWN",
        "reversal_warning": False, "false_breakout": False,
        "market_regime": "UNKNOWN", "market_confidence": 0.0,
        "market_reason": "-", "false_breakout_confidence": 0.0,
        "false_breakout_reason": "UNKNOWN",
        "structure_status": "UNKNOWN", "structure_label": "UNKNOWN",
        "structure_bos": False, "structure_choch": False,
        "structure_choch_direction": "UNKNOWN",
        "structure_support": None, "structure_resistance": None,
        "structure_confidence": 0.0, "structure_reason": "UNKNOWN",
        "liquidity_status": "UNKNOWN", "liquidity_sweep": False,
        "liquidity_direction": "UNKNOWN", "liquidity_sweep_type": "UNKNOWN",
        "liquidity_confidence": 0.0, "liquidity_reason": "UNKNOWN",
        "buy_side_liquidity": None, "sell_side_liquidity": None,
        "exposure_status": "DISABLED", "exposure_reason": "exposure nonaktif",
        "exposure_confidence": 100.0, "exposure_gross_lots": 0.0,
        "exposure_directional": {}, "exposure_currency": {},
        "execution_status": "WAITING", "execution_reason": "belum ada eksekusi",
        "execution_confidence": 0.0, "execution_records": 0,
        "learning_status": "WAITING", "learning_reason": "menunggu performa",
        "learning_confidence": 0.0, "learning_version": "baseline",
        "central_status": "WAITING", "central_reason": "-",
        "central_action": "WAIT", "central_confidence": 0.0,
        "multi_timeframe_status": "DISABLED",
        "multi_timeframe_reason": "konfirmasi multi-timeframe nonaktif",
        "anomaly_status": "UNKNOWN", "anomaly_reason": "-",
        "spread_status": "MENUNGGU", "spread_reason": "-",
        "spread_average": 0.0, "spread_maximum": 0.0,
        "spread_atr_ratio": 0.0, "spread_tp_ratio": 0.0,
        "market_quality_score": 0.0, "entry_score": 0.0,
        "entry_decision": "WAITING", "entry_reason": "-",
        "entry_action": "WAIT", "active_strategy_profile": "SCALP",
        "entry_stages": {},
        "ticks": 0, "trades_hour": 0, "positions": [],
        "performance": {}, "performance_report": {},
    }


class SharedState:
    def __init__(self):
        self._lock = threading.Lock()
        self._data = _default_state()
        self.cmds = queue.Queue()

    def reset(self) -> None:
        with self._lock:
            self._data = _default_state()
        while not self.cmds.empty():
            try:
                self.cmds.get_nowait()
            except queue.Empty:
                break

    def publish(self, **kw) -> None:
        with self._lock:
            self._data.update(kw)

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._data)


# ======================= KONEKSI =======================
def _account_mode_allowed(account) -> bool:
    if account is None:
        return False
    mode = getattr(account, "trade_mode", None)
    if mode == mt5.ACCOUNT_TRADE_MODE_DEMO:
        return True
    real_mode = getattr(mt5, "ACCOUNT_TRADE_MODE_REAL", None)
    if (not CFG.allow_live_trading or real_mode is None or mode != real_mode):
        return False
    if LIVE_TRADING_STARTUP_AUTHORIZED:
        return True
    return LIVE_ACCOUNT_AUTHORIZATION == (
        getattr(account, "login", None), getattr(account, "server", None), CFG.symbol
    )


def inspect_account_identity() -> dict:
    """Inspect the connected MT5 account before live-session confirmation."""
    initialized = (
        mt5.initialize(path=CFG.terminal_path) if CFG.terminal_path
        else mt5.initialize()
    )
    if not initialized:
        raise RuntimeError(f"MT5 initialize gagal: {mt5.last_error()}")
    try:
        terminal = mt5.terminal_info()
        if terminal is None or not getattr(terminal, "connected", False):
            raise RuntimeError("Terminal MT5 belum terhubung ke server broker")
        account = mt5.account_info()
        if account is None:
            raise RuntimeError(f"Data akun MT5 tidak tersedia: {mt5.last_error()}")
        real_mode = getattr(mt5, "ACCOUNT_TRADE_MODE_REAL", None)
        demo_mode = getattr(mt5, "ACCOUNT_TRADE_MODE_DEMO", None)
        mode = ("REAL" if real_mode is not None and account.trade_mode == real_mode else
                "DEMO" if demo_mode is not None and account.trade_mode == demo_mode
                else "UNKNOWN")
        return {
            "login": getattr(account, "login", None),
            "server": getattr(account, "server", None),
            "symbol": CFG.symbol, "mode": mode,
        }
    finally:
        mt5.shutdown()


def authorize_live_account(identity: dict) -> None:
    global LIVE_ACCOUNT_AUTHORIZATION
    if (not isinstance(identity, dict) or identity.get("mode") != "REAL"
            or identity.get("login") is None
            or not isinstance(identity.get("server"), str)
            or not identity["server"].strip()
            or identity.get("symbol") != CFG.symbol):
        raise ValueError("Identitas akun REAL untuk otorisasi tidak valid")
    LIVE_ACCOUNT_AUTHORIZATION = (
        identity["login"], identity["server"], identity["symbol"]
    )


def get_build_info() -> dict:
    info_path = Path(getattr(sys, "_MEIPASS", APP_DIR)) / "build_info.json"
    try:
        info = json.loads(info_path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {"version": "3.0", "commit": "source", "built_at_utc": "unknown"}
    if not isinstance(info, dict):
        raise ValueError("Metadata build aplikasi tidak valid")
    return info


def parse_startup_options(argv=None):
    info = get_build_info()
    commit = info.get("commit", "unknown")
    if info.get("dirty"):
        commit = f"{commit}-dirty"
    version = "{version} ({commit})".format(
        version=info.get("version", "3.0"), commit=commit,
    )
    parser = argparse.ArgumentParser(description="AVENTA PULSE")
    parser.add_argument("--version", action="version", version=version)
    parser.add_argument(
        "--allow-live-trading", action="store_true",
        help="izinkan akun REAL untuk proses ini saja",
    )
    return parser.parse_args(argv)


def connect():
    ok = (mt5.initialize(path=CFG.terminal_path) if CFG.terminal_path
          else mt5.initialize())
    if not ok:
        raise RuntimeError(f"MT5 initialize gagal: {mt5.last_error()}")
    if not mt5.symbol_select(CFG.symbol, True):
        error = mt5.last_error()
        mt5.shutdown()
        raise RuntimeError(f"Symbol {CFG.symbol} tidak ditemukan: {error}")
    terminal = mt5.terminal_info()
    if terminal is None or not getattr(terminal, "connected", False):
        mt5.shutdown()
        raise RuntimeError("Terminal MT5 belum terhubung ke server broker")
    acc = mt5.account_info()
    if acc is None:
        error = mt5.last_error()
        mt5.shutdown()
        raise RuntimeError(f"Data akun MT5 tidak tersedia: {error}")
    mode_name = ("REAL" if acc.trade_mode == getattr(
        mt5, "ACCOUNT_TRADE_MODE_REAL", None) else "DEMO")
    log.info(
        "Broker trade_mode=%s app_allow_live_trading=%s startup_live_flag=%s",
        mode_name, CFG.allow_live_trading, LIVE_TRADING_STARTUP_AUTHORIZED,
    )
    if not _account_mode_allowed(acc):
        mt5.shutdown()
        raise PermissionError(
            "Mode akun tidak diizinkan. Akun REAL memerlukan otorisasi "
            "eksplisit untuk sesi ini."
        )
    log.info("Terhubung | mode=%s akun=%s server=%s balance=%.2f equity=%.2f",
             mode_name, acc.login, acc.server, acc.balance, acc.equity)
    return acc


# ======================= UTILITAS =======================
def filling_mode(info) -> int:
    modes = info.filling_mode
    if modes & 2:
        return mt5.ORDER_FILLING_IOC
    if modes & 1:
        return mt5.ORDER_FILLING_FOK
    return mt5.ORDER_FILLING_RETURN


def norm_lot(info, lot: float) -> float:
    step = info.volume_step
    if (not math.isfinite(step) or step <= 0
            or not math.isfinite(info.volume_min) or info.volume_min <= 0
            or not math.isfinite(info.volume_max) or info.volume_max < info.volume_min
            or not math.isfinite(lot) or lot <= 0):
        raise ValueError("Metadata volume symbol atau ukuran lot tidak valid")
    step_dec = Decimal(str(step))
    minimum = Decimal(str(info.volume_min))
    maximum = Decimal(str(info.volume_max))
    lot_dec = Decimal(str(lot))
    max_steps = (
        (maximum - minimum) / step_dec
    ).to_integral_value(rounding=ROUND_FLOOR)
    if max_steps < 0:
        raise ValueError("Rentang volume broker tidak sesuai dengan volume_step")
    min_lot = minimum
    max_lot = min_lot + max_steps * step_dec
    if lot_dec < min_lot:
        raise ValueError(
            "Lot hasil perhitungan di bawah minimum broker; order ditolak "
            "agar risiko tidak terlampaui"
        )
    bounded_lot = min(lot_dec, max_lot)
    steps = (
        (bounded_lot - min_lot) / step_dec
    ).to_integral_value(rounding=ROUND_FLOOR)
    normalized = min_lot + steps * step_dec
    if normalized < min_lot:
        raise ValueError("Lot setelah normalisasi di bawah minimum broker")
    step_exponent = step_dec.as_tuple().exponent
    minimum_exponent = min_lot.as_tuple().exponent
    digits = max(
        0,
        -step_exponent if isinstance(step_exponent, int) else 0,
        -minimum_exponent if isinstance(minimum_exponent, int) else 0,
    )
    return float(normalized.quantize(Decimal(1).scaleb(-digits)))


def calc_lot(info, sl_dist_price: float, entry_price=None, sl_price=None,
             order_type=None) -> float:
    if (not math.isfinite(info.trade_tick_size) or info.trade_tick_size <= 0
            or not math.isfinite(sl_dist_price) or sl_dist_price <= 0):
        raise ValueError("Metadata tick atau jarak SL tidak valid untuk menghitung lot")
    if not CFG.use_risk_pct:
        return norm_lot(info, CFG.fixed_lot)
    account = mt5.account_info()
    if account is None or not math.isfinite(account.equity) or account.equity <= 0:
        raise ValueError("Equity akun tidak tersedia untuk menghitung lot berbasis risiko")
    if (isinstance(CFG.risk_pct, bool)
            or not isinstance(CFG.risk_pct, (int, float))
            or not math.isfinite(CFG.risk_pct)
            or not 0 < CFG.risk_pct <= 100):
        raise ValueError("Persentase risiko harus di antara 0 dan 100")
    if (entry_price is None or sl_price is None or order_type is None
            or not math.isfinite(entry_price) or entry_price <= 0
            or not math.isfinite(sl_price) or sl_price <= 0):
        raise ValueError("Harga entry/SL dan arah order wajib valid untuk sizing risiko")

    profit_calculator = getattr(mt5, "order_calc_profit", None)
    if not callable(profit_calculator):
        raise ValueError("order_calc_profit MT5 tidak tersedia; order berbasis risiko ditolak")
    try:
        estimated_loss = profit_calculator(
            order_type, CFG.symbol, 1.0, entry_price, sl_price
        )
    except (TypeError, ValueError, ArithmeticError, RuntimeError) as exc:
        raise ValueError(f"order_calc_profit MT5 gagal: {exc}") from exc
    if (not isinstance(estimated_loss, (int, float))
            or isinstance(estimated_loss, bool)
            or not math.isfinite(estimated_loss)
            or estimated_loss >= 0):
        raise ValueError(
            "order_calc_profit tidak menghasilkan estimasi kerugian valid; "
            "order berbasis risiko ditolak"
        )

    risk_money = account.equity * CFG.risk_pct / 100.0
    loss_per_lot = abs(estimated_loss)
    if (not math.isfinite(risk_money) or risk_money <= 0
            or not math.isfinite(loss_per_lot) or loss_per_lot <= 0):
        raise ValueError("Anggaran risiko atau estimasi kerugian per lot tidak valid")
    volume = norm_lot(info, risk_money / loss_per_lot)
    if volume * loss_per_lot > risk_money * (1.0 + 1e-12):
        raise ValueError("Lot hasil normalisasi melampaui anggaran risiko; order ditolak")
    return volume


def _estimate_monetary_risk(side: str, symbol: str, volume: float,
                            entry_price: float, stop_loss: float):
    if side not in ("BUY", "SELL"):
        raise ValueError("Arah posisi untuk estimasi risiko tidak valid")
    values = (volume, entry_price, stop_loss)
    if any(isinstance(value, bool)
           or not isinstance(value, (int, float))
           or not math.isfinite(value) or value <= 0
           for value in values):
        raise ValueError("Volume atau harga untuk estimasi risiko tidak valid")
    order_type = (
        getattr(mt5, "ORDER_TYPE_BUY", None) if side == "BUY"
        else getattr(mt5, "ORDER_TYPE_SELL", None)
    )
    profit_calculator = getattr(mt5, "order_calc_profit", None)
    if order_type is None or not callable(profit_calculator):
        return None
    result = profit_calculator(
        order_type, symbol, volume, entry_price, stop_loss
    )
    if (not isinstance(result, (int, float))
            or isinstance(result, bool) or not math.isfinite(result)
            or result >= 0):
        return None
    return abs(float(result))


class MT5DataUnavailable(RuntimeError):
    pass


def my_positions():
    pos = mt5.positions_get(symbol=CFG.symbol)
    if pos is None:
        raise MT5DataUnavailable(
            f"positions_get({CFG.symbol}) gagal: {mt5.last_error()}"
        )
    return [p for p in pos if p.magic == CFG.magic]


def in_session(tick) -> bool:
    h = broker_datetime(tick.time).hour
    return CFG.session_start_hour <= h < CFG.session_end_hour


def broker_datetime(timestamp=None) -> datetime:
    """Waktu dinding server broker.

    Timestamp dari MT5 (tick.time, deal.time, dst) SUDAH dalam waktu server
    (epoch "palsu"), jadi cukup dibaca sebagai UTC tanpa menambah offset lagi.
    Offset hanya dipakai bila tidak ada timestamp (jam sekarang dari UTC).
    """
    if timestamp is not None:
        return datetime.fromtimestamp(timestamp, timezone.utc)
    return datetime.now(timezone.utc) + timedelta(
        hours=CFG.broker_utc_offset_hours
    )


class ServerClockOffset:
    """Estimasi selisih waktu server broker terhadap UTC dari tick live.

    MT5 mengisi tick.time_msc dengan waktu SERVER broker (mis. GMT+2 / GMT+3
    saat DST), bukan UTC epoch. Membandingkannya langsung dengan time.time()
    membuat tick tampak "di masa depan" sebesar offset server. Offset dipelajari
    otomatis (snap ke kelipatan 15 menit) dan baru dikunci setelah beberapa tick
    BERBEDA konsisten, supaya tick basi (market tutup) tidak salah dianggap offset.
    """

    SNAP_MS = 15 * 60 * 1000
    MAX_ABS_MS = 14 * 3600 * 1000
    RESIDUAL_MS = 5_000          # toleransi latensi tick vs jam lokal
    CONFIRM_TICKS = 3            # tick berbeda berturut-turut untuk mengunci
    RELOCK_TICKS = 30            # konfirmasi untuk ganti offset (DST berubah)

    def __init__(self):
        self.offset_ms = None
        self._cand = None
        self._cand_count = 0
        self._last_tick_msc = None

    def observe(self, tick_msc: int, now_utc_msc: int) -> None:
        if tick_msc == self._last_tick_msc:
            return
        self._last_tick_msc = tick_msc
        raw = tick_msc - now_utc_msc
        snapped = round(raw / self.SNAP_MS) * self.SNAP_MS
        if (abs(snapped) > self.MAX_ABS_MS
                or abs(raw - snapped) > self.RESIDUAL_MS):
            self._cand, self._cand_count = None, 0
            return
        if snapped == self._cand:
            self._cand_count += 1
        else:
            self._cand, self._cand_count = snapped, 1
        need = (self.CONFIRM_TICKS if self.offset_ms is None
                else self.RELOCK_TICKS)
        if snapped == self.offset_ms:
            self._cand_count = 0
        elif self._cand_count >= need:
            if self.offset_ms is None or self.offset_ms != snapped:
                log.info(
                    "Offset waktu server broker terdeteksi: UTC%+.2f jam",
                    snapped / 3_600_000,
                )
            self.offset_ms = snapped
            self._cand_count = 0

    def to_server_msc(self, now_utc_msc: int) -> int:
        """UTC epoch ms -> basis waktu server (sebanding dgn tick/deal time_msc)."""
        return now_utc_msc + (self.offset_ms or 0)

    def offset_hours(self, fallback: float) -> float:
        """Offset server terdeteksi (jam); fallback ke config bila belum ada."""
        return fallback if self.offset_ms is None else self.offset_ms / 3_600_000


# ======================= EKSEKUSI =======================
ATR_TIMEFRAMES = {
    "M1": mt5.TIMEFRAME_M1,
    "M5": mt5.TIMEFRAME_M5,
    "M15": mt5.TIMEFRAME_M15,
}
MIN_RISK_REWARD = 1.5


def calculate_atr(symbol: str, timeframe: str, period: int):
    """Hitung ATR Wilder dari candle yang sudah selesai saja."""
    if timeframe not in ATR_TIMEFRAMES:
        raise ValueError(f"Timeframe ATR tidak didukung: {timeframe}")
    if isinstance(period, bool) or not isinstance(period, int) or period <= 0:
        raise ValueError("Periode ATR harus bilangan bulat positif")

    rates = mt5.copy_rates_from_pos(
        symbol, ATR_TIMEFRAMES[timeframe], 1, period + 100
    )
    if rates is None or len(rates) < period + 1:
        return None
    atr = wilder_atr(bars_from_rates(rates), period)
    return atr if atr is not None and math.isfinite(atr) and atr > 0 else None


class ATRTracker:
    """Refresh ATR once per configured timeframe bar; retry unavailable data."""

    def __init__(self, data_pipeline=None):
        self.data_pipeline = data_pipeline or MarketDataPipeline()
        self._atr = None

    def get_rates(self, symbol: str, timeframe: str, period: int, tick_time: int):
        if timeframe not in ATR_TIMEFRAMES:
            raise ValueError(f"Timeframe ATR tidak didukung: {timeframe}")
        return self.data_pipeline.candles.get_closed_rates(
            symbol, timeframe, period, tick_time,
            lambda: mt5.copy_rates_from_pos(
                symbol, ATR_TIMEFRAMES[timeframe], 1, period + 100
            ),
        )

    def get(self, symbol: str, timeframe: str, period: int, tick_time: int):
        rates = self.get_rates(symbol, timeframe, period, tick_time)
        seconds = {"M1": 60, "M5": 300, "M15": 900}[timeframe]
        key = (symbol, timeframe, period, int(tick_time) // seconds)
        atr = self.data_pipeline.indicators.get_or_compute(
            key,
            lambda: (
                wilder_atr(bars_from_rates(rates), period)
                if rates is not None else None
            ),
        )
        self._atr = (
            atr if atr is not None and math.isfinite(atr) and atr > 0 else None
        )
        return self._atr


def _validate_symbol_info(info) -> None:
    if (not math.isfinite(info.point) or info.point <= 0
            or not math.isfinite(info.trade_tick_size)
            or info.trade_tick_size <= 0
            or not isinstance(info.digits, int) or info.digits < 0
            or not isinstance(info.trade_stops_level, int)
            or info.trade_stops_level < 0):
        raise ValueError("Metadata harga/stops_level symbol tidak valid")
    freeze_level = getattr(info, "trade_freeze_level", 0)
    if (isinstance(freeze_level, bool) or not isinstance(freeze_level, int)
            or freeze_level < 0):
        raise ValueError("Metadata freeze_level symbol tidak valid")
    if (not math.isfinite(info.volume_step) or info.volume_step <= 0
            or not math.isfinite(info.volume_min) or info.volume_min <= 0
            or not math.isfinite(info.volume_max)
            or info.volume_max < info.volume_min):
        raise ValueError("Metadata volume symbol tidak valid")


def _validate_engine_settings(settings: Config = CFG) -> None:
    if (not isinstance(settings.symbol, str) or not settings.symbol.strip()
            or isinstance(settings.magic, bool)
            or not isinstance(settings.magic, int) or settings.magic <= 0):
        raise ValueError("Symbol atau magic number tidak valid")
    if (settings.atr_timeframe not in ATR_TIMEFRAMES
            or isinstance(settings.atr_period, bool)
            or not isinstance(settings.atr_period, int) or settings.atr_period <= 0):
        raise ValueError("Pengaturan periode/timeframe ATR tidak valid")
    multipliers = (
        settings.sl_atr_multiplier,
        settings.tp_atr_multiplier,
        settings.be_atr_multiplier,
        settings.trailing_start_atr_multiplier,
        settings.trailing_distance_atr_multiplier,
    )
    if any(not math.isfinite(value) or value <= 0
           for value in multipliers):
        raise ValueError("Semua ATR multiplier harus berupa angka positif")
    if (any(not math.isfinite(value) or not 0 < value <= 5
            for value in (settings.trend_exit_atr_factor,
                          settings.risk_exit_atr_factor))
            or not math.isfinite(settings.momentum_weakening_min_profit_atr)
            or settings.momentum_weakening_min_profit_atr < 0
            or not math.isfinite(settings.partial_close_trigger_atr)
            or settings.partial_close_trigger_atr <= 0
            or not math.isfinite(settings.partial_close_fraction)
            or not 0 < settings.partial_close_fraction < 1):
        raise ValueError("Pengaturan adaptive exit atau partial close tidak valid")
    if (isinstance(settings.be_offset_points, bool)
            or not isinstance(settings.be_offset_points, int)
            or settings.be_offset_points < 0
            or isinstance(settings.trail_step_points, bool)
            or not isinstance(settings.trail_step_points, int)
            or settings.trail_step_points < 0):
        raise ValueError("Offset break-even dan trailing step tidak boleh negatif")
    weights = (
        settings.entry_weight_momentum,
        settings.entry_weight_trend,
        settings.entry_weight_structure,
        settings.entry_weight_volatility,
        settings.entry_weight_confirmation,
    )
    if (not math.isfinite(settings.entry_min_score)
            or not 0 < settings.entry_min_score <= 100
            or not math.isfinite(settings.entry_min_momentum_confidence)
            or not 0 <= settings.entry_min_momentum_confidence <= 100
            or not math.isfinite(settings.max_entry_extension_atr)
            or settings.max_entry_extension_atr < 0
            or any(not math.isfinite(weight) or weight <= 0 for weight in weights)):
        raise ValueError("Ambang entry, extension, dan bobot engine harus valid")
    if (not math.isfinite(settings.min_move_points)
            or settings.min_move_points < 0
            or not math.isfinite(settings.min_tick_ratio)
            or not 0.5 < settings.min_tick_ratio <= 1.0
            or not math.isfinite(settings.max_spread_points)
            or settings.max_spread_points < 0):
        raise ValueError("Ambang sinyal momentum tidak valid")
    if (isinstance(settings.max_spread_tp_ratio, bool)
            or not isinstance(settings.max_spread_tp_ratio, (int, float))
            or not math.isfinite(settings.max_spread_tp_ratio)
            or not 0 <= settings.max_spread_tp_ratio < 1):
        raise ValueError("Rasio spread terhadap TP harus 0 (nonaktif) sampai < 1")
    if (isinstance(settings.spread_average_multiplier, bool)
            or not isinstance(settings.spread_average_multiplier, (int, float))
            or not math.isfinite(settings.spread_average_multiplier)
            or settings.spread_average_multiplier <= 1
            or isinstance(settings.spread_anomaly_ratio, bool)
            or not isinstance(settings.spread_anomaly_ratio, (int, float))
            or not math.isfinite(settings.spread_anomaly_ratio)
            or settings.spread_anomaly_ratio <= 1):
        raise ValueError("Pengaturan spread dinamis harus > 1")
    if (isinstance(settings.max_positions_per_side, bool)
            or not isinstance(settings.max_positions_per_side, int)
            or settings.max_positions_per_side < 1):
        raise ValueError("Maksimum posisi searah harus bilangan bulat >= 1")
    if (isinstance(settings.min_entry_distance_atr, bool)
            or not isinstance(settings.min_entry_distance_atr, (int, float))
            or not math.isfinite(settings.min_entry_distance_atr)
            or settings.min_entry_distance_atr < 0):
        raise ValueError("Jarak minimum entry searah harus >= 0 (x ATR)")
    if (isinstance(settings.neutral_market_min_adx, bool)
            or not isinstance(settings.neutral_market_min_adx, (int, float))
            or not math.isfinite(settings.neutral_market_min_adx)
            or not 0 <= settings.neutral_market_min_adx <= 100):
        raise ValueError("ADX minimum pasar netral harus di antara 0 dan 100")
    if (isinstance(settings.entry_min_adx, bool)
            or not isinstance(settings.entry_min_adx, (int, float))
            or not math.isfinite(settings.entry_min_adx)
            or not 0 <= settings.entry_min_adx <= 100):
        raise ValueError("ADX minimum entry harus di antara 0 dan 100")
    if not isinstance(settings.blocked_market_conditions, str):
        raise ValueError("Kondisi pasar yang diblokir harus berupa teks")
    unknown = (parse_blocked_conditions(settings.blocked_market_conditions)
               - KNOWN_MARKET_CONDITIONS)
    if unknown:
        raise ValueError(
            "Kondisi pasar tidak dikenal: " + ", ".join(sorted(unknown))
            + ". Pilihan: " + ", ".join(sorted(KNOWN_MARKET_CONDITIONS))
        )
    for label, value in (
            ("Batas order lambat (dtk)", settings.slow_order_warn_sec),
            ("Jeda entry setelah order lambat (dtk)", settings.slow_order_pause_sec),
            ("Batas slippage entry (x ATR)", settings.max_entry_slippage_atr)):
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value < 0):
            raise ValueError(f"{label} harus angka >= 0")
    for label, value in (("Mode Hybrid", settings.hybrid_enabled),
                         ("Konfirmasi multi-timeframe",
                          settings.multi_timeframe_enabled),
                         ("Basket dikecualikan untuk TREND",
                          settings.hybrid_exempt_from_basket)):
        if not isinstance(value, bool):
            raise ValueError(f"{label} harus bernilai ya/tidak")
    if (isinstance(settings.hybrid_min_adx, bool)
            or not isinstance(settings.hybrid_min_adx, (int, float))
            or not math.isfinite(settings.hybrid_min_adx)
            or not 0 <= settings.hybrid_min_adx <= 100):
        raise ValueError("ADX minimum profil TREND harus di antara 0 dan 100")
    for label, value in (
            ("TP profil TREND (x ATR)", settings.hybrid_tp_atr_multiplier),
            ("BE profil TREND (x ATR)", settings.hybrid_be_atr_multiplier),
            ("Trailing start profil TREND (x ATR)",
             settings.hybrid_trailing_start_atr_multiplier),
            ("Trailing distance profil TREND (x ATR)",
             settings.hybrid_trailing_distance_atr_multiplier)):
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value <= 0):
            raise ValueError(f"{label} harus angka > 0")
    if (isinstance(settings.hybrid_sl_atr_multiplier, bool)
            or not isinstance(settings.hybrid_sl_atr_multiplier, (int, float))
            or not math.isfinite(settings.hybrid_sl_atr_multiplier)
            or settings.hybrid_sl_atr_multiplier < 0):
        raise ValueError("SL profil TREND harus angka >= 0 (0 = mengikuti SCALP)")
    for label, value in (
            ("Hold maksimum profil TREND (dtk)", settings.hybrid_max_hold_sec),
            ("Posisi TREND maksimum", settings.hybrid_max_trend_positions)):
        if (isinstance(value, bool) or not isinstance(value, int)
                or value < 1):
            raise ValueError(f"{label} harus bilangan bulat >= 1")
    if (not math.isfinite(settings.max_daily_loss)
            or settings.max_daily_loss <= 0
            or not math.isfinite(settings.max_floating_loss)
            or settings.max_floating_loss < 0
            or not math.isfinite(settings.max_drawdown_pct)
            or settings.max_drawdown_pct < 0
            or isinstance(settings.max_trades_per_day, bool)
            or not isinstance(settings.max_trades_per_day, int)
            or settings.max_trades_per_day < 1
            or not math.isfinite(settings.max_margin_usage_pct)
            or not 0 < settings.max_margin_usage_pct <= 100
            or not math.isfinite(settings.min_margin_level_pct)
            or settings.min_margin_level_pct <= 0
            or isinstance(settings.max_portfolio_risk_pct, bool)
            or not isinstance(settings.max_portfolio_risk_pct, (int, float))
            or not math.isfinite(settings.max_portfolio_risk_pct)
            or not 0 <= settings.max_portfolio_risk_pct <= 100):
        raise ValueError("Pengaturan perlindungan risiko tidak valid")
    for label, value in (
            ("Batas floating loss SCALP", settings.scalp_max_floating_loss),
            ("Batas floating loss TREND", settings.trend_max_floating_loss),
            ("Batas global emergency floating loss",
             settings.global_emergency_floating_loss)):
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value < 0):
            raise ValueError(f"{label} harus angka >= 0")
    if not isinstance(settings.exposure_enabled, bool):
        raise ValueError("Pengaturan exposure harus bernilai ya/tidak")
    for label, value in (
            ("Batas exposure arah", settings.max_directional_exposure_lots),
            ("Batas exposure mata uang", settings.max_currency_exposure_lots),
            ("Batas exposure terkorelasi", settings.max_correlated_exposure_lots)):
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value < 0):
            raise ValueError(f"{label} harus angka >= 0")
    if (isinstance(settings.consecutive_loss_limit, bool)
            or not isinstance(settings.consecutive_loss_limit, int)
            or settings.consecutive_loss_limit < 0
            or isinstance(settings.consecutive_loss_cooldown_sec, bool)
            or not isinstance(settings.consecutive_loss_cooldown_sec,
                              (int, float))
            or not math.isfinite(settings.consecutive_loss_cooldown_sec)
            or settings.consecutive_loss_cooldown_sec <= 0):
        raise ValueError("Pengaturan consecutive loss tidak valid")
    if (not isinstance(settings.news_filter_enabled, bool)
            or not isinstance(settings.news_data_required, bool)
            or (settings.news_data_required and not settings.news_filter_enabled)
            or isinstance(settings.news_pre_block_minutes, bool)
            or not isinstance(settings.news_pre_block_minutes, int)
            or not 0 <= settings.news_pre_block_minutes <= 1440
            or isinstance(settings.news_post_block_minutes, bool)
            or not isinstance(settings.news_post_block_minutes, int)
            or not 0 <= settings.news_post_block_minutes <= 1440
            or isinstance(settings.news_refresh_interval_sec, bool)
            or not isinstance(settings.news_refresh_interval_sec, int)
            or not 30 <= settings.news_refresh_interval_sec <= 3600):
        raise ValueError("Pengaturan News Intelligence tidak valid")
    integer_positive = (
        settings.window_ticks, settings.max_positions,
        settings.max_trades_per_hour, settings.max_hold_sec,
    )
    if (any(isinstance(value, bool) or not isinstance(value, int) or value < 1
            for value in integer_positive)
            or settings.window_ticks < 2):
        raise ValueError("Batas tick/posisi/transaksi/durasi tidak valid")
    if (isinstance(settings.deviation_points, bool)
            or not isinstance(settings.deviation_points, int)
            or settings.deviation_points < 0
            or not math.isfinite(settings.fixed_lot)
            or settings.fixed_lot <= 0
            or isinstance(settings.risk_pct, bool)
            or not isinstance(settings.risk_pct, (int, float))
            or not math.isfinite(settings.risk_pct)
            or not 0 < settings.risk_pct <= 100
            or not math.isfinite(settings.cooldown_sec)
            or settings.cooldown_sec < 0):
        raise ValueError("Ukuran posisi atau batas entry tidak valid")
    if (isinstance(settings.session_start_hour, bool)
            or isinstance(settings.session_end_hour, bool)
            or not isinstance(settings.session_start_hour, int)
            or not isinstance(settings.session_end_hour, int)):
        raise ValueError("Jam sesi harus berupa integer")
    if not 0 <= settings.session_start_hour < settings.session_end_hour <= 24:
        raise ValueError("Jam sesi harus 0 <= mulai < selesai <= 24")
    if (isinstance(settings.broker_utc_offset_hours, bool)
            or not isinstance(settings.broker_utc_offset_hours, (int, float))
            or not math.isfinite(settings.broker_utc_offset_hours)
            or not -12 <= settings.broker_utc_offset_hours <= 14):
        raise ValueError("Offset UTC broker harus di antara -12 dan +14 jam")
    if (not math.isfinite(settings.close_all_profit)
            or settings.close_all_profit < 0
            or not math.isfinite(settings.progress_interval_sec)
            or settings.progress_interval_sec <= 0
            or not math.isfinite(settings.reconnect_interval_sec)
            or settings.reconnect_interval_sec <= 0
            or not math.isfinite(settings.loop_sleep)
            or settings.loop_sleep < 0):
        raise ValueError("Interval eksekusi atau ambang basket tidak valid")
    if any(not isinstance(value, bool) for value in (
            settings.use_risk_pct,
            settings.preserve_positions_on_start,
            settings.close_positions_on_daily_loss,
            settings.close_positions_on_floating_loss,
            settings.close_positions_on_drawdown,
            settings.drawdown_from_high_watermark,
            settings.exit_on_opposite_signal,
            settings.exit_on_reversal_warning,
            settings.adaptive_exit_by_regime,
            settings.exit_on_momentum_weakening,
            settings.partial_close_enabled,
            settings.news_filter_enabled,
            settings.news_data_required,
            settings.allow_live_trading)):
        raise ValueError("Pengaturan boolean tidak valid")


def _warn_effective_levels(settings: Config = CFG) -> None:
    """Beri tahu bila TP multiplier tertimpa batas minimum R:R."""
    floor = settings.sl_atr_multiplier * MIN_RISK_REWARD
    if settings.tp_atr_multiplier < floor - 1e-9:
        log.warning(
            "TP ATR multiplier %.2f lebih kecil dari batas minimum R:R 1:%.1f; "
            "TP efektif = %.2f x ATR (SL %.2f x ATR). Naikkan TP multiplier "
            "atau turunkan SL multiplier agar setelan berlaku.",
            settings.tp_atr_multiplier, MIN_RISK_REWARD, floor,
            settings.sl_atr_multiplier,
        )


def _normalize_price(price: float, info, round_up: bool) -> float:
    rounding = ROUND_CEILING if round_up else ROUND_FLOOR
    price_dec = Decimal(str(price))
    tick_dec = Decimal(str(info.trade_tick_size))
    normalized = (price_dec / tick_dec).to_integral_value(rounding=rounding) * tick_dec
    quantum = Decimal(1).scaleb(-info.digits)
    return float(normalized.quantize(quantum))


def _entry_levels(side: str, price: float, info, tick, atr_value: float,
                  tp_multiplier=None, sl_multiplier=None):
    spread = tick.ask - tick.bid
    stop_gap = max(info.trade_stops_level * info.point, info.trade_tick_size)
    min_distance = spread + stop_gap
    effective_sl_multiplier = (
        CFG.sl_atr_multiplier if sl_multiplier is None else sl_multiplier
    )
    sl_distance = max(atr_value * effective_sl_multiplier, min_distance)
    tp_distance = max(
        atr_value * (CFG.tp_atr_multiplier if tp_multiplier is None
                     else tp_multiplier),
        sl_distance * MIN_RISK_REWARD,
        min_distance,
    )
    if side == "BUY":
        sl = _normalize_price(price - sl_distance, info, round_up=False)
        tp = _normalize_price(price + tp_distance, info, round_up=True)
    else:
        sl = _normalize_price(price + sl_distance, info, round_up=True)
        tp = _normalize_price(price - tp_distance, info, round_up=False)

    sl_distance = abs(price - sl)
    tp_distance = abs(tp - price)
    if tp_distance < sl_distance * MIN_RISK_REWARD:
        tp_distance = sl_distance * MIN_RISK_REWARD
        tp = _normalize_price(
            price + tp_distance if side == "BUY" else price - tp_distance,
            info,
            round_up=(side == "BUY"),
        )
        tp_distance = abs(tp - price)
    return sl, tp, sl_distance, tp_distance, spread


KNOWN_MARKET_CONDITIONS = frozenset({
    "SIDEWAYS", "WEAK_TREND", "STRONG_TREND", "FALSE_BREAKOUT",
    "POTENTIAL_REVERSAL", "LOW_VOLATILITY", "HIGH_VOLATILITY",
    "STRONG_TREND_UP", "STRONG_TREND_DOWN", "UNKNOWN", "NO_DATA",
})


def parse_blocked_conditions(text) -> set:
    """'SIDEWAYS, false_breakout' -> {'SIDEWAYS', 'FALSE_BREAKOUT'}."""
    if not isinstance(text, str):
        return set()
    return {
        token.strip().upper()
        for token in text.replace(";", ",").split(",")
        if token.strip()
    }


# --- Pengaman latensi eksekusi -------------------------------------------
LAST_ORDER_SECONDS = 0.0
_ENTRY_PAUSE_UNTIL = 0.0
ENTRY_ORDER_LATENCIES = deque(maxlen=50)
CLOSE_ORDER_LATENCIES = deque(maxlen=50)


def _note_order_latency(elapsed: float, request: dict) -> None:
    """Catat lama order_send; beri peringatan dan jeda entry bila lambat."""
    global LAST_ORDER_SECONDS, _ENTRY_PAUSE_UNTIL
    if (isinstance(elapsed, bool) or not isinstance(elapsed, (int, float))
            or not math.isfinite(elapsed) or elapsed < 0):
        log.error("Latensi order_send tidak valid: %r", elapsed)
        return
    LAST_ORDER_SECONDS = elapsed
    kind = "TUTUP" if "position" in request else "ENTRY"
    latencies = CLOSE_ORDER_LATENCIES if kind == "TUTUP" else ENTRY_ORDER_LATENCIES
    latencies.append(float(elapsed))
    warn = CFG.slow_order_warn_sec
    if warn <= 0 or elapsed < warn:
        return
    average_latency = sum(latencies) / len(latencies)
    maximum_latency = max(latencies)
    log.warning(
        "order_send %s LAMBAT %.1f dtk (batas %.1f dtk; "
        "rata-rata %.2f dtk, maks %.2f dtk) | symbol=%s "
        "-> kemungkinan server/koneksi bermasalah, harga isi bisa jauh dari sinyal",
        kind, elapsed, warn, average_latency, maximum_latency,
        request.get("symbol"),
    )
    if CFG.slow_order_pause_sec > 0:
        _ENTRY_PAUSE_UNTIL = max(
            _ENTRY_PAUSE_UNTIL, time.monotonic() + CFG.slow_order_pause_sec
        )


def entry_pause_remaining() -> float:
    """Sisa detik jeda entry baru akibat order lambat (0 = tidak dijeda)."""
    return max(0.0, _ENTRY_PAUSE_UNTIL - time.monotonic())


def _realized_deal_profit(deal_ticket):
    """Profit realisasi deal (profit + komisi + swap + fee), atau None."""
    try:
        ticket = int(deal_ticket)
    except (TypeError, ValueError):
        return None
    if ticket <= 0:
        return None
    history_get = getattr(mt5, "history_deals_get", None)
    if not callable(history_get):
        return None
    for attempt in range(3):
        try:
            deals = history_get(ticket=ticket)
        except (TypeError, ValueError, RuntimeError, OSError):
            return None
        if isinstance(deals, (tuple, list)) and deals:
            deal = deals[0]
            parts = [
                getattr(deal, name, 0.0)
                for name in ("profit", "commission", "swap", "fee")
            ]
            if all(isinstance(v, (int, float)) and math.isfinite(v)
                   for v in parts):
                return float(sum(parts))
            return None
        if deals is not None and not isinstance(deals, (tuple, list)):
            return None
        if attempt < 2:
            time.sleep(0.1)
    return None


def _slippage_guard(res, side: str, signal_price: float, actual_entry: float,
                    atr_value: float, info) -> None:
    """Tutup segera posisi yang terisi terlalu jauh dari harga sinyal."""
    limit = CFG.max_entry_slippage_atr
    if (limit <= 0 or not math.isfinite(atr_value) or atr_value <= 0
            or not math.isfinite(actual_entry)
            or not math.isfinite(signal_price)):
        return
    slip = abs(actual_entry - signal_price)
    if slip <= limit * atr_value:
        return
    log.warning(
        "SLIPPAGE %s: terisi %.*f vs harga sinyal %.*f (selisih %.2f = %.2f ATR "
        "> batas %.2f ATR); SL/TP tidak lagi sesuai rancangan -> posisi ditutup",
        side, info.digits, actual_entry, info.digits, signal_price,
        slip, slip / atr_value, limit,
    )
    try:
        tick = mt5.symbol_info_tick(CFG.symbol)
        positions = mt5.positions_get(symbol=CFG.symbol)
    except (TypeError, ValueError, RuntimeError, OSError) as exc:
        log.error("SLIPPAGE: gagal membaca tick/posisi: %s", exc)
        return
    if tick is None or positions is None:
        log.error("SLIPPAGE: tick/posisi tidak tersedia; posisi dibiarkan")
        return
    ticket = getattr(res, "order", 0)
    position = next(
        (p for p in positions
         if p.ticket == ticket and p.magic == CFG.magic), None
    )
    if position is None:
        log.warning("SLIPPAGE: posisi #%s tidak ditemukan (mungkin sudah tertutup)",
                    ticket)
        return
    close_position(position, info, tick, "slippage")


PROFILE_SCALP = "SCALP"
PROFILE_TREND = "TREND"
STRATEGY_SELECTOR = StrategySelector()


def select_entry_profile(
    side, market, trend_open: int, multi_timeframe=None,
    require_multi_timeframe: bool = False,
) -> str:
    """Kompatibilitas profil lama melalui Strategy Selector tunggal."""
    selection = STRATEGY_SELECTOR.select(
        side,
        market,
        trend_open,
        hybrid_enabled=CFG.hybrid_enabled,
        minimum_adx=CFG.hybrid_min_adx,
        maximum_trend_positions=CFG.hybrid_max_trend_positions,
        multi_timeframe=multi_timeframe,
        require_multi_timeframe=require_multi_timeframe,
    )
    return selection.profile


def profile_tp_multiplier(profile: str):
    return CFG.hybrid_tp_atr_multiplier if profile == PROFILE_TREND else None


def profile_sl_multiplier(profile: str):
    if profile == PROFILE_TREND and CFG.hybrid_sl_atr_multiplier > 0:
        return CFG.hybrid_sl_atr_multiplier
    return CFG.sl_atr_multiplier


def exit_settings_for(profile: str):
    """Setelan exit per posisi: TREND memakai hold/BE/trailing sendiri."""
    if profile != PROFILE_TREND:
        return CFG
    return replace(
        CFG,
        max_hold_sec=CFG.hybrid_max_hold_sec,
        be_atr_multiplier=CFG.hybrid_be_atr_multiplier,
        trailing_start_atr_multiplier=CFG.hybrid_trailing_start_atr_multiplier,
        trailing_distance_atr_multiplier=CFG.hybrid_trailing_distance_atr_multiplier,
    )


def _log_hybrid_status() -> None:
    if CFG.hybrid_enabled:
        log.info(
            "Mode HYBRID AKTIF | TREND bila STRONG_TREND searah & ADX>=%.0f "
            "(TP %.2fx ATR, hold %ss, BE %.2fx, trailing %.2fx/%.2fx ATR, "
            "maks %s posisi, basket %s) | selain itu SCALP seperti biasa",
            CFG.hybrid_min_adx, CFG.hybrid_tp_atr_multiplier,
            CFG.hybrid_max_hold_sec, CFG.hybrid_be_atr_multiplier,
            CFG.hybrid_trailing_start_atr_multiplier,
            CFG.hybrid_trailing_distance_atr_multiplier,
            CFG.hybrid_max_trend_positions,
            "dikecualikan" if CFG.hybrid_exempt_from_basket else "ikut",
        )
    else:
        log.info("Mode HYBRID nonaktif (semua entry memakai profil SCALP)")


def spread_vs_tp_ratio(side: str, info, tick, atr_value: float,
                       tp_multiplier=None):
    """Spread sebagai fraksi jarak TP yang akan dipakai order (None = tak terhitung).

    Memakai _entry_levels agar TP identik dengan TP order sebenarnya
    (termasuk minimum R:R dan stop level broker).
    """
    try:
        price = tick.ask if side == "BUY" else tick.bid
        _, _, _, tp_distance, spread = _entry_levels(
            side, price, info, tick, atr_value, tp_multiplier
        )
    except (TypeError, ValueError, ArithmeticError):
        return None
    if not math.isfinite(spread) or not math.isfinite(tp_distance):
        return None
    return spread / tp_distance if tp_distance > 0 else math.inf


def same_side_entry_blocks(side: str, positions, protected_tickets: set,
                           price: float, atr_value: float) -> list:
    """Alasan blokir entry bila posisi searah sudah penuh atau terlalu dekat."""
    reasons = []
    position_type = (
        mt5.POSITION_TYPE_BUY if side == "BUY" else mt5.POSITION_TYPE_SELL
    )
    same_side = [
        p for p in positions
        if p.ticket not in protected_tickets and p.type == position_type
    ]
    if len(same_side) >= CFG.max_positions_per_side:
        reasons.append(
            f"posisi {side.lower()} maksimum "
            f"({len(same_side)}/{CFG.max_positions_per_side})"
        )
    if (CFG.min_entry_distance_atr > 0 and same_side
            and math.isfinite(atr_value) and atr_value > 0):
        nearest = min(abs(p.price_open - price) for p in same_side)
        required = CFG.min_entry_distance_atr * atr_value
        if nearest < required:
            reasons.append(
                f"entry {side.lower()} terlalu dekat dengan posisi sebelumnya "
                f"({nearest:.2f} < {required:.2f})"
            )
    return reasons


def _retcode_name(retcode) -> str:
    names = (
        "TRADE_RETCODE_DONE", "TRADE_RETCODE_DONE_PARTIAL",
        "TRADE_RETCODE_PLACED", "TRADE_RETCODE_REQUOTE",
        "TRADE_RETCODE_REJECT", "TRADE_RETCODE_CANCEL",
        "TRADE_RETCODE_ERROR", "TRADE_RETCODE_TIMEOUT",
        "TRADE_RETCODE_INVALID", "TRADE_RETCODE_INVALID_VOLUME",
        "TRADE_RETCODE_INVALID_PRICE", "TRADE_RETCODE_INVALID_STOPS",
        "TRADE_RETCODE_TRADE_DISABLED", "TRADE_RETCODE_MARKET_CLOSED",
        "TRADE_RETCODE_NO_MONEY", "TRADE_RETCODE_PRICE_CHANGED",
        "TRADE_RETCODE_PRICE_OFF", "TRADE_RETCODE_TOO_MANY_REQUESTS",
        "TRADE_RETCODE_NO_CHANGES", "TRADE_RETCODE_FROZEN",
        "TRADE_RETCODE_INVALID_FILL", "TRADE_RETCODE_CONNECTION",
        "TRADE_RETCODE_POSITION_CLOSED",
    )
    for name in names:
        if getattr(mt5, name, None) == retcode:
            return name
    return "UNKNOWN"


def _validate_deal_request(request: dict) -> None:
    if request.get("action") != mt5.TRADE_ACTION_DEAL:
        raise ValueError("Action order market tidak valid")
    if (not isinstance(request.get("symbol"), str)
            or request["symbol"] != CFG.symbol):
        raise ValueError("Symbol order tidak valid")
    if request.get("magic") != CFG.magic:
        raise ValueError("Magic number order tidak valid")
    if (not isinstance(request.get("volume"), (int, float))
            or isinstance(request["volume"], bool)
            or not math.isfinite(request["volume"]) or request["volume"] <= 0):
        raise ValueError("Volume order tidak valid")
    if (not isinstance(request.get("price"), (int, float))
            or isinstance(request["price"], bool)
            or not math.isfinite(request["price"]) or request["price"] <= 0):
        raise ValueError("Harga order tidak valid")
    if request.get("type") not in (
            mt5.ORDER_TYPE_BUY, mt5.ORDER_TYPE_SELL):
        raise ValueError("Tipe order tidak valid")


def send(request: dict, reprice_entry=None):
    try:
        _validate_deal_request(request)
    except (AttributeError, TypeError, ValueError, ArithmeticError) as exc:
        log.error("Order dibatalkan sebelum dikirim: %s", exc)
        return None

    for attempt in (1, 2):
        started = time.monotonic()
        try:
            res = mt5.order_send(request)
        except (TypeError, ValueError, ArithmeticError, RuntimeError, OSError) as exc:
            reason = f"order_send melempar {type(exc).__name__}: {exc}"
            _append_execution_journal(
                request, "AMBIGUOUS", error=reason,
                latency_ms=(time.monotonic() - started) * 1000.0,
            )
            _record_uncertain_order(request, reason)
            log.exception(
                "Status order ambigu; request tidak diulang | symbol=%s "
                "magic=%s position=%s",
                request.get("symbol"), request.get("magic"),
                request.get("position"),
            )
            return None
        elapsed_ms = (time.monotonic() - started) * 1000.0
        _note_order_latency(elapsed_ms / 1000.0, request)
        if res is None:
            error = mt5.last_error()
            reason = f"order_send mengembalikan None; last_error={error}"
            _append_execution_journal(
                request, "AMBIGUOUS", error=reason, latency_ms=elapsed_ms,
            )
            _record_uncertain_order(request, reason)
            log.error(
                "Status order ambigu; request tidak diulang | symbol=%s "
                "magic=%s position=%s volume=%s price=%s error=%s",
                request.get("symbol"), request.get("magic"),
                request.get("position"), request.get("volume"),
                request.get("price"), error,
            )
            return None
        retcode = getattr(res, "retcode", None)
        _append_execution_journal(
            request,
            "AMBIGUOUS" if retcode is None else _retcode_name(retcode),
            response=res, latency_ms=elapsed_ms,
            error="hasil tanpa retcode" if retcode is None else "",
        )
        if retcode is None:
            reason = "order_send memberikan hasil tanpa retcode"
            _record_uncertain_order(request, reason)
            log.error(
                "Status order ambigu; hasil tanpa retcode | symbol=%s magic=%s",
                request.get("symbol"), request.get("magic"),
            )
            return None
        if retcode == mt5.TRADE_RETCODE_DONE:
            return res
        if retcode == getattr(mt5, "TRADE_RETCODE_DONE_PARTIAL", -1):
            log.warning(
                "Order terisi sebagian | order=%s deal=%s volume=%s comment=%s",
                getattr(res, "order", 0), getattr(res, "deal", 0),
                getattr(res, "volume", 0), getattr(res, "comment", ""),
            )
            return res
        if retcode in (mt5.TRADE_RETCODE_REQUOTE,
                       mt5.TRADE_RETCODE_PRICE_CHANGED,
                       mt5.TRADE_RETCODE_PRICE_OFF) and attempt == 1:
            t = mt5.symbol_info_tick(CFG.symbol)
            if (t is None or not math.isfinite(t.bid) or not math.isfinite(t.ask)
                    or t.bid <= 0 or t.ask < t.bid):
                log.error("Order tidak diulang: tick baru tidak tersedia/valid")
                return None
            if "position" in request:
                buy_close = request["type"] == mt5.ORDER_TYPE_SELL
                request["price"] = t.bid if buy_close else t.ask
            else:
                if reprice_entry is None:
                    log.warning("Entry dibatalkan: harga berubah dan SL/TP tidak dapat dihitung ulang")
                    return None
                if not reprice_entry(request, t):
                    return None
            continue
        if (retcode == getattr(mt5, "TRADE_RETCODE_POSITION_CLOSED", 10036)
                and "position" in request):
            log.warning(
                "Order tutup #%s: posisi sudah tidak ada di MT5 (kemungkinan kena "
                "SL/TP atau ditutup manual); diperlakukan sebagai sudah tertutup",
                request.get("position"),
            )
            return res
        name = _retcode_name(retcode)
        if name in (
                "TRADE_RETCODE_PLACED", "TRADE_RETCODE_TIMEOUT",
                "TRADE_RETCODE_CONNECTION", "TRADE_RETCODE_ERROR", "UNKNOWN"):
            reason = (
                f"retcode ambigu {name} ({retcode}): "
                f"{getattr(res, 'comment', '')}"
            )
            _record_uncertain_order(request, reason)
            log.error(
                "Status order ambigu; tidak akan mengirim ulang | order=%s "
                "deal=%s retcode=%s (%s) comment=%s",
                getattr(res, "order", 0), getattr(res, "deal", 0),
                retcode, name, getattr(res, "comment", ""),
            )
            return None
        log.warning(
            "Order ditolak | order=%s deal=%s retcode=%s (%s) comment=%s",
            getattr(res, "order", 0), getattr(res, "deal", 0),
            retcode, name, getattr(res, "comment", ""),
        )
        return None
    return None


def open_trade(side: str, info, tick, atr_value: float, on_open=None,
               risk_validator=None, tp_multiplier=None,
               profile: str = PROFILE_SCALP) -> bool:
    guard = execution_guard_status()
    if guard is not None:
        log.error("Entry %s diblokir oleh guard transaksi: %s",
                  side, guard["reason"])
        return False
    pause_remaining = entry_pause_remaining()
    if pause_remaining > 0:
        log.warning(
            "Entry %s ditahan karena jeda order lambat masih %.1f dtk",
            side, pause_remaining,
        )
        return False
    try:
        _validate_symbol_info(info)
        if side not in ("BUY", "SELL"):
            raise ValueError(f"Arah transaksi tidak valid: {side}")
        if (not math.isfinite(atr_value) or atr_value <= 0
                or not math.isfinite(CFG.sl_atr_multiplier)
                or CFG.sl_atr_multiplier <= 0
                or not math.isfinite(CFG.tp_atr_multiplier)
                or CFG.tp_atr_multiplier <= 0
                or not math.isfinite(profile_sl_multiplier(profile))
                or profile_sl_multiplier(profile) <= 0):
            raise ValueError("ATR atau multiplier SL/TP tidak valid")
        if (not math.isfinite(tick.bid) or not math.isfinite(tick.ask)
                or tick.bid <= 0 or tick.ask < tick.bid):
            raise ValueError("Harga bid/ask symbol tidak valid")
        account = mt5.account_info()
        if not _account_mode_allowed(account):
            raise ValueError("Mode akun tidak diizinkan; entry ditolak")

        point, digits = info.point, info.digits
        price = tick.ask if side == "BUY" else tick.bid
        otype = mt5.ORDER_TYPE_BUY if side == "BUY" else mt5.ORDER_TYPE_SELL
        sl, tp, sl_distance, _, spread = _entry_levels(
            side, price, info, tick, atr_value, tp_multiplier,
            profile_sl_multiplier(profile),
        )

        volume = calc_lot(info, sl_distance, price, sl, otype)
        req = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": CFG.symbol,
            "volume": volume,
            "type": otype,
            "price": price,
            "sl": sl,
            "tp": tp,
            "deviation": CFG.deviation_points,
            "magic": CFG.magic,
            "comment": CFG.comment + ("-T" if profile == PROFILE_TREND else ""),
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": filling_mode(info),
        }
        if risk_validator is not None and not risk_validator(req):
            log.warning("Entry %s ditolak Risk Management Engine", side)
            return False
        execution_spread = [spread]
        execution_time_msc = [tick.time_msc]

        def reprice_entry(request, refreshed_tick):
            try:
                refreshed_price = (
                    refreshed_tick.ask if side == "BUY" else refreshed_tick.bid
                )
                if (not math.isfinite(refreshed_price) or refreshed_price <= 0
                        or refreshed_tick.ask < refreshed_tick.bid):
                    raise ValueError("Harga bid/ask terbaru tidak valid")
                levels = _entry_levels(
                    side, refreshed_price, info, refreshed_tick, atr_value,
                    tp_multiplier, profile_sl_multiplier(profile),
                )
                request["price"] = refreshed_price
                request["sl"], request["tp"] = levels[:2]
                request["volume"] = calc_lot(
                    info, levels[2], refreshed_price, levels[0], otype
                )
                execution_spread[0] = levels[4]
                execution_time_msc[0] = refreshed_tick.time_msc
                if risk_validator is not None and not risk_validator(request):
                    log.warning("Entry %s saat requote ditolak Risk Management Engine",
                                side)
                    return False
            except (TypeError, ValueError, ArithmeticError) as exc:
                log.error("Entry dibatalkan saat memperbarui SL/TP: %s", exc)
                return False
            return True
    except (TypeError, ValueError, ArithmeticError) as exc:
        log.error("Entry %s dibatalkan: %s", side, exc)
        return False

    res = send(req, reprice_entry)
    if res:
        actual_entry = res.price if res.price else price
        actual_volume = getattr(res, "volume", 0.0) or req["volume"]
        if on_open is not None:
            on_open(
                res, side, atr_value, actual_entry, execution_time_msc[0],
                request=dict(req), volume=actual_volume,
            )
        actual_sl_distance = abs(actual_entry - req["sl"])
        actual_tp_distance = abs(req["tp"] - actual_entry)
        rr = actual_tp_distance / actual_sl_distance if actual_sl_distance else 0
        log.info(
            "OPEN %s order=%s deal=%s retcode=%s vol=%.2f @%.*f "
            "sl=%.*f tp=%.*f spread=%.1f pts | "
            "AVENTA PULSE | ATR: %.*f (%s) | SL Distance: %.*f "
            "(x%.2f ATR efektif) | TP Distance: %.*f (x%.2f ATR efektif) "
            "| RISK/REWARD: 1:%.2f | latensi=%.2fs | profil=%s",
            side, getattr(res, "order", 0), getattr(res, "deal", 0),
            res.retcode, actual_volume, digits, actual_entry,
            digits, req["sl"], digits, req["tp"], execution_spread[0] / point,
            digits, atr_value, CFG.atr_timeframe,
            digits, actual_sl_distance, actual_sl_distance / atr_value,
            digits, actual_tp_distance, actual_tp_distance / atr_value, rr,
            LAST_ORDER_SECONDS, profile,
        )
        _slippage_guard(res, side, price, actual_entry, atr_value, info)
        return True
    return False


def partial_close_volume(info, position_volume: float, fraction: float) -> float:
    _validate_symbol_info(info)
    if (not math.isfinite(position_volume) or position_volume <= 0
            or not math.isfinite(fraction) or not 0 < fraction < 1):
        raise ValueError("Volume posisi atau fraksi partial close tidak valid")
    close_volume = norm_lot(info, position_volume * fraction)
    tolerance = max(info.volume_step * 1e-8, 1e-12)
    remaining = position_volume - close_volume
    if close_volume >= position_volume - tolerance:
        raise ValueError("Volume partial close akan menutup seluruh posisi")
    if remaining < info.volume_min - tolerance:
        raise ValueError("Sisa volume partial close di bawah minimum broker")
    normalized_remaining = norm_lot(info, remaining)
    if abs(normalized_remaining - remaining) > tolerance:
        raise ValueError("Sisa volume partial close tidak sesuai volume_step broker")
    return close_volume


def close_position(p, info, tick, reason: str,
                   volume: float | None = None) -> bool:
    if tick is None:
        log.error("CLOSE #%s dibatalkan: tick tidak tersedia", p.ticket)
        return False
    try:
        _validate_symbol_info(info)
        close_volume = p.volume if volume is None else volume
        volume_tolerance = max(info.volume_step * 1e-6, 1e-12)
        if (not math.isfinite(p.volume) or p.volume <= 0
                or not math.isfinite(close_volume) or close_volume <= 0
                or close_volume > p.volume + volume_tolerance):
            raise ValueError("volume posisi atau volume close tidak valid")
        normalized_close_volume = norm_lot(info, close_volume)
        if abs(normalized_close_volume - close_volume) > volume_tolerance:
            raise ValueError("volume close tidak sesuai volume_step broker")
        expected_remaining = p.volume - close_volume
        full_close = expected_remaining <= volume_tolerance
        if not full_close:
            if expected_remaining < info.volume_min - volume_tolerance:
                raise ValueError("sisa volume posisi di bawah minimum broker")
            normalized_remaining = norm_lot(info, expected_remaining)
            if abs(normalized_remaining - expected_remaining) > volume_tolerance:
                raise ValueError("sisa volume posisi tidak sesuai volume_step broker")
        if (not math.isfinite(p.volume) or p.volume <= 0
                or p.type not in (mt5.POSITION_TYPE_BUY,
                                  mt5.POSITION_TYPE_SELL)
                or p.symbol != CFG.symbol
                or p.magic != CFG.magic
                or not math.isfinite(tick.bid) or not math.isfinite(tick.ask)
                or tick.bid <= 0 or tick.ask < tick.bid):
            raise ValueError("volume atau harga tick tidak valid")
    except (AttributeError, TypeError, ValueError, ArithmeticError) as exc:
        log.error("CLOSE #%s dibatalkan: %s", p.ticket, exc)
        return False
    is_buy = p.type == mt5.POSITION_TYPE_BUY
    req = {
        "action": mt5.TRADE_ACTION_DEAL,
        "symbol": p.symbol,
        "volume": close_volume,
        "type": mt5.ORDER_TYPE_SELL if is_buy else mt5.ORDER_TYPE_BUY,
        "position": p.ticket,
        "price": tick.bid if is_buy else tick.ask,
        "deviation": CFG.deviation_points,
        "magic": CFG.magic,
        "comment": f"{CFG.comment}-{reason}",
        "type_time": mt5.ORDER_TIME_GTC,
        "type_filling": filling_mode(info),
    }
    result = send(req)
    if not result:
        log.error("CLOSE #%s (%s) gagal atau belum terverifikasi",
                  p.ticket, reason)
        return False

    refreshed = mt5.positions_get(symbol=p.symbol)
    if refreshed is None:
        _record_uncertain_order(
            req, f"CLOSE #{p.ticket} dikirim tetapi posisi tidak dapat diverifikasi: "
            f"{mt5.last_error()}"
        )
        log.error("CLOSE #%s dikirim tetapi status posisi ambigu", p.ticket)
        return False
    remaining = next(
        (position for position in refreshed if position.ticket == p.ticket), None
    )
    already_closed = (
        getattr(result, "retcode", None)
        == getattr(mt5, "TRADE_RETCODE_POSITION_CLOSED", 10036)
    )
    if already_closed and remaining is not None:
        _record_uncertain_order(
            req, f"CLOSE #{p.ticket}: MT5 menjawab posisi tidak ada, "
            "tetapi posisi masih terdaftar"
        )
        log.error("CLOSE #%s: jawaban MT5 bertentangan dengan daftar posisi",
                  p.ticket)
        return False
    if not full_close and remaining is None:
        _record_uncertain_order(
            req,
            f"PARTIAL CLOSE #{p.ticket} tidak terverifikasi: posisi tidak "
            "ditemukan setelah volume parsial diminta",
        )
        log.error("PARTIAL CLOSE #%s menghilangkan seluruh posisi", p.ticket)
        return False
    if remaining is not None and not full_close:
        remaining_volume = getattr(remaining, "volume", None)
        partial_fill = (
            getattr(result, "retcode", None)
            == getattr(mt5, "TRADE_RETCODE_DONE_PARTIAL", -1)
        )
        reported_volume = getattr(result, "volume", None)
        valid_reported_volume = (
            isinstance(reported_volume, (int, float))
            and not isinstance(reported_volume, bool)
            and math.isfinite(reported_volume)
            and 0 < reported_volume <= close_volume + volume_tolerance
        )
        if partial_fill and not valid_reported_volume:
            _record_uncertain_order(
                req,
                f"PARTIAL CLOSE #{p.ticket} memberi volume fill tidak valid: "
                f"{reported_volume}",
            )
            log.error("PARTIAL CLOSE #%s memberi volume fill tidak valid", p.ticket)
            return False
        if (not partial_fill
                and isinstance(reported_volume, (int, float))
                and not isinstance(reported_volume, bool)
                and math.isfinite(reported_volume)
                and 0 < reported_volume <= close_volume + volume_tolerance
                and abs(reported_volume - close_volume) > volume_tolerance):
            _record_uncertain_order(
                req,
                f"PARTIAL CLOSE #{p.ticket} volume fill tidak sesuai request: "
                f"{reported_volume} != {close_volume}",
            )
            log.error("PARTIAL CLOSE #%s volume fill tidak sesuai", p.ticket)
            return False
        filled_volume = close_volume
        if (isinstance(reported_volume, (int, float))
                and not isinstance(reported_volume, bool)
                and math.isfinite(reported_volume)
                and 0 < reported_volume <= close_volume + volume_tolerance):
            filled_volume = float(reported_volume)
        expected_after_fill = p.volume - filled_volume
        if (not isinstance(remaining_volume, (int, float))
                or isinstance(remaining_volume, bool)):
            _record_uncertain_order(
                req,
                f"PARTIAL CLOSE #{p.ticket} tidak dapat diverifikasi: "
                f"volume awal={p.volume} volume tersisa={remaining_volume}",
            )
            log.error("PARTIAL CLOSE #%s belum terverifikasi", p.ticket)
            return False
        remaining_volume_value = float(remaining_volume)
        if (not math.isfinite(remaining_volume_value)
                or abs(remaining_volume_value - expected_after_fill)
                > volume_tolerance
                or remaining_volume_value
                < info.volume_min - volume_tolerance):
            _record_uncertain_order(
                req,
                f"PARTIAL CLOSE #{p.ticket} tidak dapat diverifikasi: "
                f"volume awal={p.volume} volume tersisa={remaining_volume_value}",
            )
            log.error("PARTIAL CLOSE #%s belum terverifikasi", p.ticket)
            return False
        normalized_remaining = norm_lot(info, remaining_volume_value)
        if abs(normalized_remaining - remaining_volume_value) > volume_tolerance:
            _record_uncertain_order(
                req,
                f"PARTIAL CLOSE #{p.ticket} menghasilkan volume sisa "
                f"di luar volume_step: {remaining_volume}",
            )
            log.error("PARTIAL CLOSE #%s menghasilkan volume tidak valid", p.ticket)
            return False
    verified_close = remaining is None or not full_close
    _append_execution_journal(
        req, "VERIFIED" if verified_close else "POSITION_REMAINS",
        response=result,
        verification=(
            "position absent" if remaining is None
            else f"remaining volume={getattr(remaining, 'volume', None)}"
        ),
    )
    realized = (
        None if already_closed
        else _realized_deal_profit(getattr(result, "deal", 0))
    )
    if realized is not None:
        profit_text = f"{realized:.2f} (realisasi)"
    elif already_closed:
        profit_text = "n/a (ditutup SL/TP/manual; lihat History MT5)"
    else:
        profit_text = f"~{p.profit:.2f} (floating saat keputusan, realisasi belum tersedia)"
    log.info(
        "CLOSE #%s (%s) order=%s deal=%s retcode=%s profit=%s "
        "verified=%s remaining_volume=%s requested_volume=%s",
        p.ticket, reason, getattr(result, "order", 0),
        getattr(result, "deal", 0), getattr(result, "retcode", "unknown"),
        profit_text, remaining is None or not full_close,
        getattr(remaining, "volume", 0.0) if remaining is not None else 0.0,
        close_volume,
    )
    return verified_close


def close_on_basket_profit(
    info, tick, positions, protected_tickets: set,
    exempt_tickets: frozenset = frozenset(),
) -> tuple[bool, bool]:
    if CFG.close_all_profit <= 0:
        return False, False

    managed = [
        p for p in positions
        if p.ticket not in protected_tickets and p.ticket not in exempt_tickets
    ]
    if not managed:
        return False, False

    basket_profit = sum(p.profit + getattr(p, "swap", 0.0) for p in managed)
    if basket_profit < CFG.close_all_profit:
        return False, False

    log.info(
        "Close All Basket | profit=%.2f mencapai ambang %.2f",
        basket_profit,
        CFG.close_all_profit,
    )
    failed = []
    for p in managed:
        if not close_position(p, info, tick, "basket-profit"):
            failed.append(p.ticket)

    refreshed = mt5.positions_get(symbol=CFG.symbol)
    if refreshed is None:
        log.error(
            "Basket close belum terverifikasi | positions_get gagal | error=%s",
            mt5.last_error(),
        )
        return True, False
    remaining = [
        p.ticket for p in refreshed
        if p.magic == CFG.magic and p.ticket not in protected_tickets
        and p.ticket not in exempt_tickets
    ]
    if remaining:
        log.error(
            "Basket close belum berhasil sepenuhnya | gagal=%s masih_terbuka=%s",
            failed, remaining,
        )
        return True, False
    if failed:
        log.warning(
            "Respons close gagal/ambigu untuk ticket=%s, tetapi posisi tidak "
            "lagi ditemukan pada verifikasi MT5",
            failed,
        )
    log.info("Basket close terverifikasi: seluruh posisi basket sudah tertutup")
    return True, True


def modify_sl(p, new_sl: float, info, tick, mode: str = "MANUAL") -> bool:
    try:
        _validate_symbol_info(info)
        if (tick is None or not math.isfinite(tick.bid)
                or not math.isfinite(tick.ask) or tick.bid <= 0
                or tick.ask < tick.bid or not math.isfinite(new_sl)
                or new_sl <= 0):
            raise ValueError("tick atau harga SL tidak valid")
        is_buy = p.type == mt5.POSITION_TYPE_BUY
        if p.type not in (mt5.POSITION_TYPE_BUY, mt5.POSITION_TYPE_SELL):
            raise ValueError("arah posisi tidak valid")
        if p.symbol != CFG.symbol or p.magic != CFG.magic:
            raise ValueError("symbol atau magic posisi tidak sesuai")
        new_sl = _normalize_price(new_sl, info, round_up=not is_buy)
        if p.sl > 0 and abs(new_sl - p.sl) <= info.trade_tick_size / 2:
            log.debug("SL #%s sudah berada di %.*f; tidak ada perubahan",
                      p.ticket, info.digits, new_sl)
            return True
        if ((is_buy and (new_sl < p.price_open
                         or (p.sl > 0 and new_sl <= p.sl)))
                or (not is_buy and (new_sl > p.price_open
                                    or (p.sl > 0 and new_sl >= p.sl)))):
            raise ValueError("SL baru akan memperlebar risiko atau bukan perbaikan")
        freeze_level = getattr(info, "trade_freeze_level", 0)
        min_gap = max(
            info.trade_stops_level * info.point,
            freeze_level * info.point,
            info.trade_tick_size,
        )
        if ((is_buy and new_sl > tick.bid - min_gap)
                or (not is_buy and new_sl < tick.ask + min_gap)):
            raise ValueError("SL baru melanggar minimum stop distance broker")
    except (AttributeError, TypeError, ValueError, ArithmeticError) as exc:
        log.error("SL #%s tidak dikirim: %s", getattr(p, "ticket", "?"), exc)
        return False

    now = time.monotonic()
    previous_attempt = SL_MODIFICATION_ATTEMPTS.get(p.ticket)
    retry_step = max(
        CFG.trail_step_points * info.point, info.trade_tick_size
    )
    if (previous_attempt is not None
            and abs(new_sl - previous_attempt[0]) < retry_step
            and now - previous_attempt[1] < 1.0):
        log.warning(
            "SL #%s retry ditahan agar request modifikasi tidak berulang",
            p.ticket,
        )
        return False
    SL_MODIFICATION_ATTEMPTS[p.ticket] = (new_sl, now)

    req = {
        "action": mt5.TRADE_ACTION_SLTP,
        "symbol": p.symbol,
        "position": p.ticket,
        "sl": new_sl,
        "tp": p.tp,
        "magic": CFG.magic,
    }
    try:
        res = mt5.order_send(req)
    except (TypeError, ValueError, ArithmeticError, RuntimeError, OSError) as exc:
        reason = f"modify SL exception: {type(exc).__name__}: {exc}"
        _append_execution_journal(req, "AMBIGUOUS", error=reason)
        _record_uncertain_order(req, reason)
        log.exception("Status modifikasi SL #%s ambigu", p.ticket)
        return False

    if res is None:
        error = mt5.last_error()
        reason = f"modify SL order_send=None: {error}"
        _append_execution_journal(req, "AMBIGUOUS", error=reason)
        _record_uncertain_order(req, reason)
        log.error("Status modifikasi SL #%s ambigu: %s", p.ticket, error)
        return False

    retcode = getattr(res, "retcode", None)
    name = _retcode_name(retcode)
    _append_execution_journal(
        req, name, response=res,
        error="hasil tanpa retcode" if retcode is None else "",
    )
    if name == "TRADE_RETCODE_POSITION_CLOSED":
        SL_MODIFICATION_ATTEMPTS.pop(p.ticket, None)
        log.info(
            "SL #%s tidak diubah: posisi sudah tertutup di MT5",
            p.ticket,
        )
        return False
    if name == "TRADE_RETCODE_FROZEN":
        refreshed = mt5.positions_get(symbol=p.symbol)
        if refreshed is None:
            log.warning(
                "SL #%s ditolak karena freeze level; posisi tidak dapat "
                "disegarkan: %s",
                p.ticket, mt5.last_error(),
            )
        else:
            log.warning(
                "SL #%s ditolak karena freeze level; posisi disegarkan "
                "untuk memeriksa status terbaru",
                p.ticket,
            )
        return False
    if (retcode != mt5.TRADE_RETCODE_DONE
            and name != "TRADE_RETCODE_NO_CHANGES"):
        if name in ("UNKNOWN", "TRADE_RETCODE_TIMEOUT",
                    "TRADE_RETCODE_CONNECTION", "TRADE_RETCODE_ERROR",
                    "TRADE_RETCODE_PLACED"):
            _record_uncertain_order(
                req, f"modify SL retcode ambigu {name} ({retcode})"
            )
        log.error("SL #%s ditolak order=%s retcode=%s (%s) comment=%s",
                  p.ticket, getattr(res, "order", 0), retcode, name,
                  getattr(res, "comment", ""))
        if name != "TRADE_RETCODE_NO_CHANGES":
            return False

    refreshed = mt5.positions_get(symbol=p.symbol)
    if refreshed is None:
        _record_uncertain_order(
            req, f"modify SL #{p.ticket} berhasil tetapi posisi tidak dapat diverifikasi: "
            f"{mt5.last_error()}"
        )
        log.error("SL #%s dikirim tetapi posisi tidak dapat diverifikasi", p.ticket)
        return False
    current = next(
        (position for position in refreshed if position.ticket == p.ticket), None
    )
    verified = (
        current is not None
        and math.isfinite(current.sl)
        and abs(current.sl - new_sl) <= info.trade_tick_size / 2
    )
    _append_execution_journal(
        req, "VERIFIED" if verified else "POSITION_MISMATCH",
        response=res,
        verification=(
            f"position={p.ticket} actual_sl={getattr(current, 'sl', None)} "
            f"target_sl={new_sl}"
        ),
    )
    if verified:
        log.info("SL #%s (%s) terverifikasi -> %.*f",
                 p.ticket, mode, info.digits, new_sl)
    else:
        log.error("SL #%s belum terverifikasi; nilai MT5=%s target=%s",
                  p.ticket, getattr(current, "sl", None), new_sl)
    return verified


def manage_positions(info, tick, positions, protected_tickets: set,
                     atr_value=None, position_atr=None, momentum_signal=None,
                     market=None, exit_coordinator=None,
                     profile_of=None, momentum_exhausted=False,
                     momentum_acceleration_state="STEADY",
                     partial_close_registry=None) -> dict:
    exit_engine = exit_coordinator or IntelligentExitEngine()
    position_atr = position_atr or {}
    point = info.point
    min_gap = max(
        info.trade_stops_level * point,
        getattr(info, "trade_freeze_level", 0) * point,
        info.trade_tick_size,
    )
    states = {}
    for p in positions:
        if p.ticket in protected_tickets:
            continue
        is_buy = p.type == mt5.POSITION_TYPE_BUY
        cur = tick.bid if is_buy else tick.ask
        position_market_atr = position_atr.get(p.ticket, atr_value)
        profile_name = profile_of(p) if profile_of else PROFILE_SCALP
        position_settings = exit_settings_for(profile_name)
        exit_args = (
            p, is_buy, cur, position_market_atr, info, tick, position_settings,
            momentum_signal,
            bool(market and market.reversal_warning),
            market.direction if market else "NEUTRAL",
            getattr(market, "regime", "UNKNOWN") if market else "UNKNOWN",
            (
                partial_close_registry.partial_close_handled(p)
                if partial_close_registry is not None else False
            ),
            momentum_exhausted,
            momentum_acceleration_state,
        )
        decision = (
            exit_engine.evaluate(*exit_args)
            if exit_coordinator is None else
            exit_coordinator.evaluate_exit(*exit_args)
        )
        states[p.ticket] = {
            "break_even_active": decision.break_even_active,
            "trailing_active": decision.trailing_active,
            "profile": profile_name,
            "partial_close_triggered": decision.partial_close,
            "partial_close_handled": (
                partial_close_registry.partial_close_handled(p)
                if partial_close_registry is not None else False
            ),
        }
        if decision.close_reason:
            close_position(p, info, tick, decision.close_reason)
            continue
        if decision.partial_close:
            if partial_close_registry is None:
                log.error(
                    "PARTIAL CLOSE #%s dibatalkan: status satu-kali tidak dapat disimpan",
                    p.ticket,
                )
                continue
            try:
                close_volume = partial_close_volume(
                    info, p.volume, CFG.partial_close_fraction
                )
            except (AttributeError, TypeError, ValueError, ArithmeticError) as exc:
                partial_close_registry.mark_partial_close_handled(p)
                states[p.ticket]["partial_close_handled"] = True
                log.warning(
                    "PARTIAL CLOSE #%s dilewati sesuai batas broker: %s",
                    p.ticket, exc,
                )
                continue
            partial_close_registry.mark_partial_close_handled(p)
            states[p.ticket]["partial_close_handled"] = True
            if close_position(
                    p, info, tick, "partial-profit", volume=close_volume):
                log.info(
                    "PARTIAL CLOSE #%s terverifikasi | volume=%.4f dari %.4f",
                    p.ticket, close_volume, p.volume,
                )
            continue
        new_sl = decision.new_sl
        if new_sl is not None:
            if is_buy:
                new_sl = _normalize_price(new_sl, info, round_up=False)
                if new_sl < p.price_open:
                    continue
            else:
                new_sl = _normalize_price(new_sl, info, round_up=True)
                if new_sl > p.price_open:
                    continue
            tick_epsilon = max(info.trade_tick_size, info.point) / 2.0
            if p.sl > 0 and (
                    (is_buy and new_sl <= p.sl + tick_epsilon)
                    or (not is_buy and new_sl >= p.sl - tick_epsilon)):
                continue  # SL sudah sama atau lebih baik; tidak perlu dikirim
            valid = (new_sl <= cur - min_gap) if is_buy else (new_sl >= cur + min_gap)
            if valid:
                mode = "TRAILING" if decision.trailing_active else "BREAK-EVEN"
                modify_sl(p, new_sl, info, tick, mode)
    active_tickets = {p.ticket for p in positions}
    for ticket in set(SL_MODIFICATION_ATTEMPTS) - active_tickets:
        del SL_MODIFICATION_ATTEMPTS[ticket]
    return states


# ======================= SINYAL =======================
class TickSignal:
    def __init__(self, n: int):
        self.engine = TickMomentumEngine(n, CFG.min_move_points, CFG.min_tick_ratio)
        self.mid = self.engine.mid

    def push(self, tick) -> None:
        self.engine.push(tick)

    def evaluate(self, point: float):
        return self.engine.evaluate(
            point, CFG.min_move_points, CFG.min_tick_ratio
        ).signal


# ======================= ENGINE (berjalan di thread sendiri) =======================
class PulseEngine(threading.Thread):
    def __init__(self, shared: SharedState):
        super().__init__(name="PulseEngine", daemon=False)
        self.shared = shared
        self.stop_evt = threading.Event()
        self.protected = set()
        self.last_positions = []
        self.market_data_pipeline = MarketDataPipeline()
        self.atr_tracker = ATRTracker(self.market_data_pipeline)
        self.coordinator = MasterEngineCoordinator()
        self.position_atr_registry = PositionATRRegistry(POSITION_STATE_FILE)
        self.position_profile: dict = {}
        self._history_api_warned = False
        self._risk_halt_reset_requested = False
        self._consecutive_loss_streak = 0
        self._latest_loss_msc = None
        self.server_clock = ServerClockOffset()
        self._loss_history_available = False
        self._last_analytics_decision_key = None
        self._last_performance_report_msc = 0
        self._performance_report_refresh_lock = threading.Lock()
        self._latest_performance_learning = None

    def _evaluate_news(self):
        return self.coordinator.news_intelligence_engine.evaluate(
            enabled=CFG.news_filter_enabled,
            data_required=CFG.news_data_required,
            symbol=CFG.symbol,
            now_utc=datetime.now(timezone.utc),
            broker_utc_offset_hours=CFG.broker_utc_offset_hours,
            pre_block_minutes=CFG.news_pre_block_minutes,
            post_block_minutes=CFG.news_post_block_minutes,
        )

    def run(self) -> None:
        failed = False
        self.shared.publish(status="CONNECTING", symbol=CFG.symbol)
        try:
            _validate_engine_settings()
            _warn_effective_levels()
            _log_hybrid_status()
            self.coordinator.news_intelligence_engine.start(
                CFG.news_filter_enabled, CFG.news_refresh_interval_sec
            )
            account = connect()
            self._loop(account.login, account.server)
        except Exception:
            failed = True
            log.exception("Engine berhenti karena error")
        finally:
            self.coordinator.news_intelligence_engine.stop()
            cancelled_commands = []
            while True:
                try:
                    cancelled_commands.append(self.shared.cmds.get_nowait())
                except queue.Empty:
                    break
            if cancelled_commands:
                log.warning("Perintah GUI dibatalkan saat shutdown: %s",
                            cancelled_commands)
            try:
                mt5.shutdown()
            except Exception:
                log.exception("MT5 shutdown gagal")
            self.shared.publish(status="ERROR" if failed else "STOPPED")
            log.info("MT5 shutdown.")

    def _reconnect(self, expected_login, expected_server):
        self.shared.publish(status="CONNECTING")
        for attempt in range(1, 6):
            mt5.shutdown()
            if self.stop_evt.wait(CFG.reconnect_interval_sec):
                return None
            try:
                connect()
            except PermissionError:
                raise
            except (TypeError, ValueError, ArithmeticError, RuntimeError,
                    OSError) as exc:
                log.error("Reconnect MT5 gagal (%d/5): %s", attempt, exc)
                continue
            account = mt5.account_info()
            if account is None:
                log.error("Reconnect gagal (%d/5): account_info kosong: %s",
                          attempt, mt5.last_error())
                mt5.shutdown()
                continue
            if account.login != expected_login or account.server != expected_server:
                mt5.shutdown()
                raise RuntimeError(
                    "Akun/server berubah saat reconnect; engine dihentikan "
                    "untuk mencegah order pada akun yang berbeda."
                )
            info = mt5.symbol_info(CFG.symbol)
            if info is None:
                mt5.shutdown()
                log.error("Reconnect gagal (%d/5): metadata %s tidak tersedia",
                          attempt, CFG.symbol)
                continue
            _validate_symbol_info(info)
            positions = mt5.positions_get(symbol=CFG.symbol)
            if positions is None:
                log.error("Reconnect gagal (%d/5): positions_get gagal: %s",
                          attempt, mt5.last_error())
                mt5.shutdown()
                continue
            self.last_positions = [
                position for position in positions
                if position.magic == CFG.magic
            ]
            log.info("Reconnect MT5 berhasil | akun=%s server=%s",
                     account.login, account.server)
            return info
        if self.stop_evt.is_set():
            return None
        raise RuntimeError(
            "Reconnect MT5 gagal setelah 5 percobaan; engine dihentikan "
            "untuk mencegah trading dengan data yang tidak valid."
        )

    def _positions_or_reconnect(self, expected_login, expected_server):
        try:
            positions = my_positions()
        except MT5DataUnavailable as exc:
            log.error("Snapshot posisi MT5 tidak tersedia: %s", exc)
            self.shared.publish(status="CONNECTING")
            info = self._reconnect(expected_login, expected_server)
            if info is None:
                return None, None
            positions = my_positions()
            self.last_positions = positions
            return info, positions
        self.last_positions = positions
        return None, positions

    def _sync_trade_history(self, account, now_msc: int) -> bool:
        if CFG.consecutive_loss_limit > 0:
            self._loss_history_available = False
        history_get = getattr(mt5, "history_deals_get", None)
        if not callable(history_get):
            if not self._history_api_warned:
                log.error("history_deals_get tidak tersedia; sinkronisasi analytics "
                          "MT5 tidak dapat dilakukan")
                self._history_api_warned = True
            return False

        analytics = self.coordinator.performance_analytics_engine
        start_msc = analytics.history_start_msc(
            account.login, account.server, CFG.magic, CFG.symbol, now_msc
        )
        start = datetime.fromtimestamp(start_msc / 1000.0, timezone.utc)
        # MT5 membaca datetime sebagai waktu server; "sekarang UTC" ketinggalan
        # sebesar offset server sehingga deal 0-2 jam terakhir tidak terambil.
        # End dimajukan ke batas offset maksimum (+15 jam) agar aman DST.
        end = datetime.fromtimestamp(
            (now_msc + 15 * 3_600_000) / 1000.0, timezone.utc
        )
        try:
            deals = history_get(start, end)
        except (TypeError, ValueError, ArithmeticError, RuntimeError) as exc:
            log.error("Gagal mengambil history deal MT5: %s", exc)
            return False
        if deals is None:
            log.error("history_deals_get gagal: %s", mt5.last_error())
            return False
        if not isinstance(deals, (tuple, list)):
            log.error("history_deals_get menghasilkan format yang tidak valid")
            return False

        entry_values = {
            getattr(mt5, "DEAL_ENTRY_IN", 0),
            getattr(mt5, "DEAL_ENTRY_INOUT", 2),
        }
        close_values = {
            getattr(mt5, "DEAL_ENTRY_OUT", 1),
            getattr(mt5, "DEAL_ENTRY_OUT_BY", 3),
            getattr(mt5, "DEAL_ENTRY_INOUT", 2),
        }
        inserted = analytics.record_deals(
            account.login, account.server, CFG.magic, CFG.symbol,
            deals, entry_values, close_values,
        )
        if CFG.consecutive_loss_limit > 0:
            try:
                open_position_ids = set()
                for position in my_positions():
                    position_id = getattr(position, "identifier", None)
                    if (isinstance(position_id, bool)
                            or not isinstance(position_id, int)
                            or position_id <= 0):
                        raise ValueError(
                            "identifier posisi MT5 tidak tersedia atau invalid"
                        )
                    open_position_ids.add(position_id)
                loss_streak, latest_loss_msc = analytics.consecutive_loss_streak(
                    account.login, account.server, CFG.magic, CFG.symbol,
                    open_position_ids,
                )
            except (MT5DataUnavailable, AttributeError, TypeError, ValueError,
                    OverflowError) as exc:
                log.error(
                    "Consecutive loss belum dapat diverifikasi dari histori "
                    "dan posisi aktif: %s", exc,
                )
                return False
            previous_streak = self._consecutive_loss_streak
            self._consecutive_loss_streak = loss_streak
            self._latest_loss_msc = latest_loss_msc
            self._loss_history_available = True
            if loss_streak != previous_streak:
                log.info(
                    "[RISK] Loss berturut-turut diperbarui: %d",
                    loss_streak,
                )
        analytics.save_history_cursor(
            account.login, account.server, CFG.magic, CFG.symbol,
            self.server_clock.to_server_msc(now_msc),
        )
        if inserted:
            log.info("Analytics | %d deal MT5 baru disimpan", inserted)
        performance = analytics.performance_summary(
            account.login, account.server, CFG.magic, CFG.symbol
        )
        if (now_msc - self._last_performance_report_msc >= 30_000
                and self._performance_report_refresh_lock.acquire(blocking=False)):
            self._last_performance_report_msc = now_msc

            def refresh_performance_report():
                try:
                    report = analytics.performance_report(
                        account.login, account.server, CFG.magic, CFG.symbol,
                        self.server_clock.offset_hours(
                            CFG.broker_utc_offset_hours
                        ),
                    )
                    performance_learning = self.coordinator.evaluate_learning(report)
                    self._latest_performance_learning = performance_learning
                    self.shared.publish(
                        learning_status=performance_learning.status,
                        learning_reason=performance_learning.reason,
                        learning_confidence=performance_learning.confidence,
                        learning_version=performance_learning.version,
                    )
                    self.shared.publish(performance_report=report)
                except (OSError, sqlite3.Error, TypeError, ValueError,
                        OverflowError) as exc:
                    log.error(
                        "Laporan Performance Intelligence gagal diperbarui: %s",
                        exc,
                    )
                finally:
                    self._performance_report_refresh_lock.release()

            try:
                report_thread = threading.Thread(
                    target=refresh_performance_report,
                    name="PerformanceReportRefresh",
                    daemon=True,
                )
                report_thread.start()
            except (OSError, RuntimeError) as exc:
                self._performance_report_refresh_lock.release()
                log.error(
                    "Thread laporan Performance Intelligence gagal dimulai: %s",
                    exc,
                )
        self.shared.publish(performance=performance)
        return True

    # ---- perintah dari GUI ----
    def _drain_commands(self, info, expected_login, expected_server):
        while True:
            try:
                cmd = self.shared.cmds.get_nowait()
            except queue.Empty:
                return info
            if cmd == "close_all":
                n = 0
                refreshed_info, positions = self._positions_or_reconnect(
                    expected_login, expected_server
                )
                if positions is None:
                    continue
                if refreshed_info is not None:
                    info = refreshed_info
                tick = mt5.symbol_info_tick(CFG.symbol)
                if (tick is None or not math.isfinite(tick.bid)
                        or not math.isfinite(tick.ask) or tick.bid <= 0
                        or tick.ask < tick.bid):
                    log.warning("Tutup manual gagal: tick tidak tersedia/valid")
                    continue
                for p in positions:
                    if p.ticket in self.protected:
                        continue
                    close_position(p, info, tick, "manual")
                    n += 1
                log.info("Tutup manual: %d posisi diproses", n)
            elif cmd == "reset_risk_halt":
                self._risk_halt_reset_requested = True
            elif cmd == "ack_execution_guard":
                if execution_guard_status() is None:
                    log.info("Tidak ada guard order ambigu yang perlu dikonfirmasi")
                    continue
                clear_execution_guard()
                self.shared.publish(execution_guard_reason="")
                log.warning(
                    "Operator mengonfirmasi posisi/riwayat MT5 telah diperiksa; "
                    "entry guard dibersihkan"
                )

    @staticmethod
    def _rows(positions, tick, protected, exit_states=None) -> list:
        exit_states = exit_states or {}
        rows = []
        for p in positions:
            exit_state = exit_states.get(p.ticket, {})
            rows.append({
                "ticket": p.ticket,
                "side": "BUY" if p.type == mt5.POSITION_TYPE_BUY else "SELL",
                "volume": p.volume,
                "open": p.price_open,
                "sl": p.sl,
                "tp": p.tp,
                "profit": p.profit + getattr(p, "swap", 0.0),
                "age": max(0.0, (tick.time_msc - p.time_msc) / 1000.0),
                "locked": p.ticket in protected,
                "break_even_active": exit_state.get("break_even_active", False),
                "trailing_active": exit_state.get("trailing_active", False),
                "profile": exit_state.get("profile", PROFILE_SCALP),
            })
        return rows

    # ---- profil Hybrid per posisi ----
    def _profile_of(self, position) -> str:
        context = self.position_atr_registry.context_for(position)
        if (context is not None
                and context.get("magic") == CFG.magic
                and context.get("symbol") == CFG.symbol
                and context.get("profile") in (PROFILE_SCALP, PROFILE_TREND)):
            return context["profile"]
        key = int(getattr(position, "identifier", 0) or position.ticket)
        return self.position_profile.get(key, PROFILE_SCALP)

    def _position_initial_risk(self, position):
        context = self.position_atr_registry.context_for(position)
        if (context is None or context.get("magic") != CFG.magic
                or context.get("symbol") != CFG.symbol):
            return None
        initial_risk = context.get("initial_risk")
        original_volume = context.get("volume")
        current_volume = getattr(position, "volume", None)
        if (isinstance(initial_risk, bool)
                or not isinstance(initial_risk, (int, float))
                or not math.isfinite(initial_risk) or initial_risk <= 0
                or isinstance(original_volume, bool)
                or not isinstance(original_volume, (int, float))
                or not math.isfinite(original_volume) or original_volume <= 0
                or isinstance(current_volume, bool)
                or not isinstance(current_volume, (int, float))
                or not math.isfinite(current_volume) or current_volume <= 0):
            return None
        return initial_risk * current_volume / original_volume

    def _record_profile(self, result, profile: str) -> None:
        order_id = int(getattr(result, "order", 0) or 0)
        if order_id > 0:
            self.position_profile[order_id] = profile
        if len(self.position_profile) > 500:
            keep = dict(list(self.position_profile.items())[-200:])
            self.position_profile = keep

    def _trend_tickets(self, positions) -> frozenset:
        return frozenset(
            p.ticket for p in positions
            if p.ticket not in self.protected
            and self._profile_of(p) == PROFILE_TREND
        )

    # ---- loop utama ----
    def _loop(self, expected_login, expected_server) -> None:
        sh = self.shared
        acc = mt5.account_info()
        if acc is None:
            log.warning("account_info hilang saat startup; mencoba reconnect")
            info = self._reconnect(expected_login, expected_server)
            if info is None:
                return
            acc = mt5.account_info()
        if (acc is None or acc.login != expected_login
                or acc.server != expected_server
                or not _account_mode_allowed(acc)):
            raise RuntimeError("Identitas akun atau mode akun tidak valid saat startup engine")
        info = mt5.symbol_info(CFG.symbol)
        if info is None:
            log.warning("symbol_info(%s) kosong saat startup; mencoba reconnect",
                        CFG.symbol)
            info = self._reconnect(expected_login, expected_server)
            if info is None:
                return
            acc = mt5.account_info()
            if (acc is None or acc.login != expected_login
                    or acc.server != expected_server
                    or not _account_mode_allowed(acc)):
                raise RuntimeError(
                    "Identitas akun atau mode akun tidak valid setelah reconnect startup"
                )
        self.position_atr_registry.bind_account(acc.login, acc.server)
        _validate_symbol_info(info)
        _validate_engine_settings()
        self.coordinator.set_momentum_engine(
            TickMomentumEngine(
                CFG.window_ticks, CFG.min_move_points, CFG.min_tick_ratio
            )
        )

        refreshed_info, startup_positions = self._positions_or_reconnect(
            expected_login, expected_server
        )
        if startup_positions is None:
            return
        if refreshed_info is not None:
            info = refreshed_info
        acc = mt5.account_info()
        if (acc is None or acc.login != expected_login
                or acc.server != expected_server
                or not _account_mode_allowed(acc)):
            raise RuntimeError("Akun atau mode akun tidak valid setelah sinkronisasi posisi")
        self.protected = (
            {p.ticket for p in startup_positions}
            if CFG.preserve_positions_on_start else set()
        )
        guard = execution_guard_status()
        if guard is not None:
            log.error(
                "Guard transaksi tersimpan aktif; entry diblokir sampai operator "
                "memeriksa MT5 dan mengonfirmasi: %s", guard["reason"]
            )
        if self.protected:
            log.info("Proteksi aktif | posisi lama tidak akan di-close/ubah SL: %s",
                     ", ".join(f"#{t}" for t in sorted(self.protected)))

        initial_tick = mt5.symbol_info_tick(CFG.symbol)
        if initial_tick is None:
            info = self._reconnect(expected_login, expected_server)
            if info is None:
                return
            initial_tick = mt5.symbol_info_tick(CFG.symbol)
            if initial_tick is None:
                raise RuntimeError(
                    f"symbol_info_tick({CFG.symbol}) tidak tersedia "
                    "untuk menentukan hari trading broker"
                )
        analytics = self.coordinator.performance_analytics_engine
        analytics.initialize()
        day = broker_datetime(initial_tick.time).date()
        risk_state = analytics.load_or_create_risk_state(
            acc.login, acc.server, CFG.magic, day.isoformat(), acc.equity
        )
        day_start_equity = risk_state.day_start_equity
        high_water_equity = risk_state.high_water_equity
        daily_trade_count = risk_state.trades_today
        halted = risk_state.halted
        halt_reason = risk_state.halt_reason
        initial_block_reason = (
            guard["reason"] if guard else halt_reason if halted else ""
        )
        sh.publish(status="HALTED" if guard or halted else "RUNNING",
                   symbol=CFG.symbol,
                   execution_guard_reason=guard["reason"] if guard else "",
                   login=acc.login,
                   server=acc.server, digits=info.digits,
                   start_equity=day_start_equity, equity=acc.equity,
                   balance=acc.balance,
                   risk_reasons=[initial_block_reason] if initial_block_reason else [],
                   entry_status=(
                       f"DIBLOKIR: {initial_block_reason}"
                       if initial_block_reason else "-"
                   ))

        last_msc = 0
        last_tick_error = None
        last_anomaly_signature = None
        tick_missing_since = None
        last_trade_ts = 0.0
        trade_times = deque()
        last_progress = time.time()
        last_pub = 0.0
        last_entry_signal = None
        last_risk_persist = time.monotonic()
        last_history_sync = 0.0
        last_equity_snapshot = 0.0
        analytics_health = "SIAP"
        last_consecutive_loss_reason = ""

        log.info("Bot berjalan | symbol=%s | tombol Berhenti / Ctrl+C untuk menghentikan",
                 CFG.symbol)

        while not self.stop_evt.is_set():
            terminal = mt5.terminal_info()
            acc = mt5.account_info()
            if (acc is not None
                    and (not _account_mode_allowed(acc)
                         or acc.login != expected_login
                         or acc.server != expected_server)):
                raise RuntimeError(
                    "Mode/identitas akun berubah atau tidak diizinkan saat bot berjalan; "
                    "engine dihentikan."
                )
            if (terminal is None or not getattr(terminal, "connected", True)
                    or acc is None):
                log.warning("Koneksi MT5 terputus; mencoba reconnect")
                info = self._reconnect(expected_login, expected_server)
                if info is None:
                    return
                acc = mt5.account_info()
                if acc is None:
                    continue

            wall_now = time.time()
            history_sync_interval = (
                5.0 if CFG.consecutive_loss_limit > 0 else 30.0
            )
            if wall_now - last_history_sync >= history_sync_interval:
                if self._sync_trade_history(acc, int(wall_now * 1000)):
                    analytics_health = "AKTIF"
                    # day = tanggal SERVER; deals.time_msc juga basis server,
                    # jadi awal hari tidak perlu digeser offset.
                    utc_day_start = datetime.combine(
                        day, datetime.min.time(), timezone.utc
                    )
                    history_entry_count = analytics.entry_order_count_since(
                        acc.login, acc.server, CFG.magic, CFG.symbol,
                        int(utc_day_start.timestamp() * 1000),
                    )
                    if history_entry_count > daily_trade_count:
                        daily_trade_count = history_entry_count
                        risk_state = replace(
                            risk_state, trades_today=daily_trade_count
                        )
                        analytics.save_risk_state(
                            acc.login, acc.server, CFG.magic, risk_state
                        )
                        last_risk_persist = time.monotonic()
                else:
                    analytics_health = "GANGGUAN"
                last_history_sync = wall_now

            info = self._drain_commands(info, expected_login, expected_server)
            guard = execution_guard_status()
            sh.publish(
                execution_guard_reason=guard["reason"] if guard else ""
            )

            tick = mt5.symbol_info_tick(CFG.symbol)
            if tick is None:
                if tick_missing_since is None:
                    tick_missing_since = time.monotonic()
                elif (time.monotonic() - tick_missing_since
                      >= max(10.0, CFG.progress_interval_sec * 2)):
                    log.error(
                        "symbol_info_tick(%s) terus kosong; mulai reconnect",
                        CFG.symbol,
                    )
                    info = self._reconnect(expected_login, expected_server)
                    if info is None:
                        return
                    acc = mt5.account_info()
                    if acc is None:
                        continue
                    tick_missing_since = time.monotonic()
            else:
                tick_missing_since = None
            if tick is not None:
                try:
                    self.market_data_pipeline.ticks.record(CFG.symbol, tick)
                except ValueError as exc:
                    tick_error = str(exc)
                    if tick_error != last_tick_error:
                        log.warning(
                            "Tick tidak valid; data tidak diteruskan ke engine: %s",
                            tick_error,
                        )
                    last_tick_error = tick_error
                    tick = None
                else:
                    last_tick_error = None
            if tick is None or tick.time_msc == last_msc:
                now = time.time()
                if now - last_progress >= CFG.progress_interval_sec:
                    log.info("PROGRESS | menunggu tick baru | symbol=%s | posisi=%d",
                             CFG.symbol, len(self.last_positions))
                    last_progress = now
                if now - last_pub >= 1.0:
                    a = mt5.account_info()
                    if a:
                        state = sh.snapshot()
                        engine_status = dict(state.get("engine_status", {}))
                        news_decision = self._evaluate_news()
                        engine_status["news"] = news_decision.status
                        sh.publish(
                            equity=a.equity, balance=a.balance,
                            engine_status=engine_status,
                            news_status=news_decision.status,
                            news_detail=news_decision.detail,
                        )
                    last_pub = now
                time.sleep(CFG.loop_sleep)
                continue
            tick_gap_ms = tick.time_msc - last_msc if last_msc else None
            if (tick_gap_ms is not None
                    and (tick_gap_ms <= 0 or tick_gap_ms
                         > self.coordinator.anomaly_detection_engine.MAX_TICK_GAP_MS)):
                self.coordinator.reset_momentum()
            last_msc = tick.time_msc
            self.coordinator.push_tick(tick)
            momentum = self.coordinator.evaluate_momentum(
                info.point, CFG.min_move_points, CFG.min_tick_ratio
            )

            # Reset harian
            today = broker_datetime(tick.time).date()
            if today != day:
                day = today
                risk_state = analytics.load_or_create_risk_state(
                    acc.login, acc.server, CFG.magic, day.isoformat(), acc.equity
                )
                day_start_equity = risk_state.day_start_equity
                high_water_equity = risk_state.high_water_equity
                daily_trade_count = risk_state.trades_today
                halted = risk_state.halted
                halt_reason = risk_state.halt_reason
                analytics.save_risk_state(
                    acc.login, acc.server, CFG.magic, risk_state
                )
                last_risk_persist = time.monotonic()
                sh.publish(start_equity=day_start_equity)
                log.info("Hari baru | equity awal=%.2f", day_start_equity)

            high_water_equity = max(high_water_equity, acc.equity)
            if high_water_equity != risk_state.high_water_equity:
                risk_state = replace(
                    risk_state, high_water_equity=high_water_equity
                )
            market_rates = self.atr_tracker.get_rates(
                CFG.symbol, CFG.atr_timeframe, CFG.atr_period, tick.time
            )
            atr_value = self.atr_tracker.get(
                CFG.symbol, CFG.atr_timeframe, CFG.atr_period, tick.time
            )
            market = self.coordinator.analyze_market(
                market_rates, CFG.atr_period, momentum.signal or "NEUTRAL"
            )
            multi_timeframe = None
            if CFG.multi_timeframe_enabled:
                mtf_rates = {
                    timeframe: self.atr_tracker.get_rates(
                        CFG.symbol, timeframe, CFG.atr_period, tick.time
                    )
                    for timeframe in ("M1", "M5", "M15")
                }
                multi_timeframe = self.coordinator.analyze_multi_timeframe(
                    mtf_rates,
                    tick.time,
                    CFG.atr_period,
                    momentum.signal or "NEUTRAL",
                )
            _now_utc_msc = int(time.time() * 1000)
            self.server_clock.observe(tick.time_msc, _now_utc_msc)
            anomaly = self.coordinator.evaluate_anomaly(
                CFG.symbol,
                tick,
                market,
                now_msc=self.server_clock.to_server_msc(_now_utc_msc),
                tick_gap_ms=tick_gap_ms,
            )
            refreshed_info, managed_positions = self._positions_or_reconnect(
                expected_login, expected_server
            )
            if managed_positions is None:
                return
            if refreshed_info is not None:
                info = refreshed_info
            position_atr = self.position_atr_registry.synchronize(
                managed_positions,
                self.protected,
                atr_value,
                max(info.trade_tick_size * 2,
                    CFG.deviation_points * info.point),
                tick.time_msc,
                lambda position: (
                    "BUY" if position.type == mt5.POSITION_TYPE_BUY else "SELL"
                ),
            )
            exit_states = manage_positions(
                info, tick, managed_positions, self.protected, atr_value,
                position_atr, momentum.signal, market, self.coordinator,
                profile_of=self._profile_of,
                momentum_exhausted=momentum.exhausted,
                momentum_acceleration_state=momentum.acceleration_state,
                partial_close_registry=self.position_atr_registry,
            )
            refreshed_info, managed_positions = self._positions_or_reconnect(
                expected_login, expected_server
            )
            if managed_positions is None:
                return
            if refreshed_info is not None:
                info = refreshed_info

            current_equity = acc.equity
            floating_profit = sum(
                position.profit + getattr(position, "swap", 0.0)
                for position in managed_positions
            )
            risk_snapshot = self.coordinator.evaluate_risk(
                acc, day_start_equity, high_water_equity, floating_profit,
                daily_trade_count, CFG,
                [
                    PositionRisk(
                        position.ticket, self._profile_of(position),
                        position.profit + getattr(position, "swap", 0.0),
                        self._position_initial_risk(position),
                    )
                    for position in managed_positions
                ],
            )
            consecutive_loss_decision = (
                self.coordinator.evaluate_consecutive_losses(
                    self._consecutive_loss_streak,
                    self._latest_loss_msc,
                    self.server_clock.to_server_msc(int(time.time() * 1000)),
                    self._loss_history_available,
                    CFG,
                )
            )
            risk_blocking_reasons = list(risk_snapshot.blocking_reasons)
            if not consecutive_loss_decision.allowed:
                risk_blocking_reasons.append(
                    consecutive_loss_decision.reason
                )
            if consecutive_loss_decision.reason != last_consecutive_loss_reason:
                if consecutive_loss_decision.reason:
                    log.warning(
                        "[RISK] VETO | %s",
                        consecutive_loss_decision.reason,
                    )
                elif last_consecutive_loss_reason:
                    log.info("[RISK] Consecutive-loss cooldown selesai")
                last_consecutive_loss_reason = (
                    consecutive_loss_decision.reason
                )
            dd = risk_snapshot.daily_loss
            if self._risk_halt_reset_requested:
                self._risk_halt_reset_requested = False
                if _can_reset_temporary_risk_halt(
                    halt_reason, risk_snapshot.blocking_reasons
                ) and halted:
                    halted = False
                    halt_reason = ""
                    risk_state = replace(
                        risk_state, halted=False, halt_reason=""
                    )
                    analytics.save_risk_state(
                        acc.login, acc.server, CFG.magic, risk_state
                    )
                    last_risk_persist = time.monotonic()
                    log.info(
                        "Reset Entry berhasil; blokir floating loss sementara "
                        "dihapus setelah batas risiko pulih"
                    )
                else:
                    log.warning(
                        "Reset Entry ditolak; hanya halt floating loss sementara "
                        "yang dapat direset setelah seluruh batas risiko pulih "
                        "(alasan=%s, aktif=%s)",
                        halt_reason or "-", risk_snapshot.blocking_reasons,
                    )
            if risk_snapshot.blocking_reasons and not halted:
                halted = True
                halt_reason = ", ".join(risk_snapshot.blocking_reasons)
                log.error("Risk Management menghentikan entry baru: %s",
                          halt_reason)
                risk_state = replace(
                    risk_state, halted=True, halt_reason=halt_reason
                )
                analytics.save_risk_state(
                    acc.login, acc.server, CFG.magic, risk_state
                )
                last_risk_persist = time.monotonic()
            close_on_risk_limit = (
                risk_snapshot.daily_loss_hit and CFG.close_positions_on_daily_loss
            ) or (
                risk_snapshot.floating_loss_hit
                and CFG.close_positions_on_floating_loss
            ) or (
                risk_snapshot.drawdown_hit and CFG.close_positions_on_drawdown
            ) or bool(risk_snapshot.invalid_position_risk_tickets)
            if close_on_risk_limit:
                for position in managed_positions:
                    if position.ticket in self.protected:
                        continue
                    should_close = (
                        risk_snapshot.daily_loss_hit
                        and CFG.close_positions_on_daily_loss
                    ) or (
                        risk_snapshot.drawdown_hit
                        and CFG.close_positions_on_drawdown
                    ) or (
                        position.ticket
                        in risk_snapshot.invalid_position_risk_tickets
                    ) or (
                        CFG.close_positions_on_floating_loss
                        and position.ticket in (
                            set(risk_snapshot.global_emergency_close_tickets)
                            | {
                                ticket
                                for tickets
                                in risk_snapshot.profile_close_tickets.values()
                                for ticket in tickets
                            }
                        )
                    )
                    if not should_close:
                        continue
                    close_position(position, info, tick, "risk-limit")
                refreshed_info, managed_positions = self._positions_or_reconnect(
                    expected_login, expected_server
                )
                if managed_positions is None:
                    return
                if refreshed_info is not None:
                    info = refreshed_info

            sh.publish(
                daily_loss=risk_snapshot.daily_loss,
                floating_loss=risk_snapshot.floating_loss,
                drawdown_pct=risk_snapshot.drawdown_pct,
                margin_usage_pct=risk_snapshot.margin_usage_pct,
                margin_level_pct=risk_snapshot.margin_level_pct,
                trades_day=daily_trade_count,
                risk_reasons=(
                    list(risk_blocking_reasons)
                    + ([halt_reason] if halted and halt_reason
                       and not risk_snapshot.blocking_reasons else [])
                    + ([guard["reason"]] if guard else [])
                ),
                execution_guard_reason=guard["reason"] if guard else "",
            )

            now = time.time()
            if now - last_equity_snapshot >= 60.0:
                analytics.record_equity_snapshot(
                    acc.login, acc.server, CFG.magic, CFG.symbol,
                    int(now * 1000), acc.balance, acc.equity, floating_profit,
                    risk_snapshot.daily_loss, risk_snapshot.drawdown_pct,
                    risk_snapshot.margin_usage_pct, daily_trade_count,
                )
                sh.publish(performance=analytics.performance_summary(
                    acc.login, acc.server, CFG.magic, CFG.symbol
                ))
                last_equity_snapshot = now
            if time.monotonic() - last_risk_persist >= 5.0:
                analytics.save_risk_state(
                    acc.login, acc.server, CFG.magic, risk_state
                )
                last_risk_persist = time.monotonic()
            while trade_times and now - trade_times[0] > 3600:
                trade_times.popleft()

            spread_pts = (tick.ask - tick.bid) / info.point
            side = momentum.signal
            refreshed_info, positions = self._positions_or_reconnect(
                expected_login, expected_server
            )
            if positions is None:
                return
            if refreshed_info is not None:
                info = refreshed_info
            basket_triggered, basket_closed = close_on_basket_profit(
                info, tick, positions, self.protected,
                self._trend_tickets(positions)
                if CFG.hybrid_exempt_from_basket else frozenset(),
            )
            if basket_triggered:
                refreshed_info, positions = self._positions_or_reconnect(
                    expected_login, expected_server
                )
                if positions is None:
                    return
                if refreshed_info is not None:
                    info = refreshed_info
            positions_count = len(positions)
            session_active = in_session(tick)
            cooldown_left = max(0.0, CFG.cooldown_sec - (now - last_trade_ts))

            blocked = []
            news_decision = self._evaluate_news()
            if news_decision.blocking_reason:
                blocked.append(news_decision.blocking_reason)
            if guard is not None:
                blocked.append("status transaksi belum diverifikasi operator")
            if not session_active:
                blocked.append("di luar sesi")
            entry_profile = select_entry_profile(
                side,
                market,
                len(self._trend_tickets(positions)),
                multi_timeframe,
                CFG.multi_timeframe_enabled,
            )
            entry_tp_multiplier = profile_tp_multiplier(entry_profile)
            candidate_volume = 0.0
            if side in ("BUY", "SELL") and atr_value is not None:
                try:
                    price = tick.ask if side == "BUY" else tick.bid
                    _, _, sl_distance, _, _ = _entry_levels(
                        side, price, info, tick, atr_value,
                        entry_tp_multiplier,
                        profile_sl_multiplier(entry_profile),
                    )
                    candidate_volume = calc_lot(
                        info, sl_distance, price,
                        price - sl_distance if side == "BUY"
                        else price + sl_distance,
                        mt5.ORDER_TYPE_BUY if side == "BUY"
                        else mt5.ORDER_TYPE_SELL,
                    )
                except (TypeError, ValueError, ArithmeticError):
                    candidate_volume = 0.0
            exposure = self.coordinator.evaluate_exposure(
                CFG.symbol,
                side,
                candidate_volume,
                positions,
                enabled=CFG.exposure_enabled,
                max_directional_lots=CFG.max_directional_exposure_lots,
                max_currency_lots=CFG.max_currency_exposure_lots,
                max_correlated_lots=CFG.max_correlated_exposure_lots,
            )
            if exposure.status == "BLOCKED":
                blocked.append(exposure.reason)
            spread_tp_ratio = None
            tp_distance = 0.0
            if atr_value is not None and side in ("BUY", "SELL"):
                try:
                    price = tick.ask if side == "BUY" else tick.bid
                    _, _, _, tp_distance, _ = _entry_levels(
                        side, price, info, tick, atr_value,
                        entry_tp_multiplier,
                    )
                except (TypeError, ValueError, ArithmeticError):
                    tp_distance = 0.0
            spread_intelligence = self.coordinator.analyze_spread(
                tick.ask - tick.bid,
                atr_value if atr_value is not None else 0.0,
                tp_distance,
                info.point,
                CFG.max_spread_points,
                CFG.max_spread_tp_ratio,
                CFG.spread_average_multiplier,
                CFG.spread_anomaly_ratio,
            )
            anomaly = self.coordinator.include_spread_anomaly(
                anomaly, spread_intelligence
            )
            if anomaly.blocks_entry:
                anomaly_signature = (anomaly.status, anomaly.reason)
                if anomaly_signature != last_anomaly_signature:
                    log.warning(
                        "[ANOMALY] entry diblokir | %s", anomaly.reason
                    )
                last_anomaly_signature = anomaly_signature
            else:
                if last_anomaly_signature is not None:
                    log.info("[ANOMALY] kondisi kembali normal")
                last_anomaly_signature = None
            if anomaly.blocks_entry:
                blocked.append(anomaly.reason)
            spread_tp_ratio = (
                spread_intelligence.tp_ratio
                if math.isfinite(spread_intelligence.tp_ratio)
                else None
            )
            if (not spread_intelligence.allowed
                    and not (spread_intelligence.anomaly
                             or spread_intelligence.spike)):
                blocked.append(spread_intelligence.reason)
            if side in ("BUY", "SELL") and atr_value is not None:
                blocked.extend(same_side_entry_blocks(
                    side, positions, self.protected,
                    tick.ask if side == "BUY" else tick.bid, atr_value,
                ))
            if side in ("BUY", "SELL") and market.available:
                if market.condition in parse_blocked_conditions(
                        CFG.blocked_market_conditions):
                    blocked.append(f"kondisi pasar {market.condition} diblokir")
                if (CFG.entry_min_adx > 0
                        and market.adx_value < CFG.entry_min_adx):
                    blocked.append(
                        f"ADX {market.adx_value:.1f} < minimum "
                        f"{CFG.entry_min_adx:.1f}"
                    )
            pause_left = entry_pause_remaining()
            if pause_left > 0:
                blocked.append(f"order lambat, entry dijeda {pause_left:.0f} dtk")
            if positions_count >= CFG.max_positions:
                blocked.append("posisi maksimum")
            if cooldown_left > 0:
                blocked.append("cooldown")
            if len(trade_times) >= CFG.max_trades_per_hour:
                blocked.append("batas trades/jam")
            if atr_value is None:
                blocked.append("ATR tidak tersedia")
            weights = {
                "momentum": CFG.entry_weight_momentum,
                "trend": CFG.entry_weight_trend,
                "structure": CFG.entry_weight_structure,
                "volatility": CFG.entry_weight_volatility,
                "confirmation": CFG.entry_weight_confirmation,
            }
            entry_score = 0.0
            entry_components = {}
            entry_stages = {}
            entry_action = "WAIT"
            if basket_triggered:
                entry_status = (
                    "DIBLOKIR: basket profit tertutup"
                    if basket_closed else
                    "DIBLOKIR: penutupan basket belum terverifikasi"
                )
                coordinator_status = "BLOCKED"
                coordinator_reason = entry_status.removeprefix("DIBLOKIR: ")
                entry_decision = "BLOCKED"
                entry_action = "REJECT"
                entry_reason = coordinator_reason
                entry_stages = {
                    "execution_validation": {
                        "status": "BLOCKED", "reason": coordinator_reason
                    },
                    "final": {"status": "REJECT", "reason": coordinator_reason},
                }
            elif guard is not None:
                entry_status = "DIBLOKIR: status transaksi belum diverifikasi"
                coordinator_status = "BLOCKED"
                coordinator_reason = guard["reason"]
                entry_decision = "BLOCKED"
                entry_action = "REJECT"
                entry_reason = guard["reason"]
                entry_stages = {
                    "execution_validation": {
                        "status": "BLOCKED", "reason": guard["reason"]
                    },
                    "final": {"status": "REJECT", "reason": guard["reason"]},
                }
            elif halted:
                entry_status = "DIBLOKIR: " + halt_reason
                coordinator_status = "BLOCKED"
                coordinator_reason = halt_reason
                entry_decision = "BLOCKED"
                entry_action = "REJECT"
                entry_reason = coordinator_reason
                entry_stages = {
                    "risk_validation": {
                        "status": "VETO", "reason": halt_reason
                    },
                    "final": {"status": "REJECT", "reason": halt_reason},
                }
            else:
                decision = self.coordinator.plan_entry(
                    momentum, market, blocked, CFG.entry_min_score, weights,
                    CFG.neutral_market_min_adx,
                    current_price=(
                        tick.ask if side == "BUY" else
                        tick.bid if side == "SELL" else None
                    ),
                    max_extension_atr=CFG.max_entry_extension_atr,
                    minimum_momentum_confidence=(
                        CFG.entry_min_momentum_confidence
                    ),
                    risk_blocking_reasons=risk_blocking_reasons,
                    multi_timeframe=multi_timeframe,
                    require_multi_timeframe=CFG.multi_timeframe_enabled,
                )
                coordinator_status = decision.status
                coordinator_reason = decision.reason
                entry_decision = decision.status
                entry_action = decision.action
                entry_reason = decision.reason
                entry_score = decision.score
                entry_components = decision.components
                entry_stages = decision.stages
                central_decision = self.coordinator.central_decide(
                    direction=decision.direction or "NEUTRAL",
                    entry_allowed=decision.allowed,
                    entry_reason=decision.reason,
                    engine_results={
                        "market": market,
                        "spread": spread_intelligence,
                        "entry": decision,
                        "risk": {"status": "BLOCKED" if halted else "ACTIVE",
                                 "reason": halt_reason if halted else "risk gate lulus"},
                        "anomaly": anomaly,
                        "news": news_decision,
                        "exposure": exposure,
                        "multi_timeframe": multi_timeframe,
                        "execution": self.coordinator.execution_summary(),
                        "performance": (
                            self._latest_performance_learning
                            if self._latest_performance_learning is not None
                            else {"status": "WAITING", "reason": "menunggu performa"}
                        ),
                    },
                )
                if central_decision.status == "BLOCKED":
                    decision = type(decision)(
                        "BLOCKED",
                        decision.direction,
                        decision.score,
                        central_decision.reason,
                        decision.components,
                        dict(decision.stages),
                    )
                    entry_decision = decision.status
                    entry_action = decision.action
                    entry_reason = decision.reason
                    entry_stages = decision.stages
                if decision.status == "BLOCKED":
                    last_entry_signal = None
                    entry_status = f"DIBLOKIR: {decision.reason}"
                elif decision.allowed and atr_value is not None:
                    signal_key = (
                        decision.direction, round(decision.score, 2),
                        market.direction, market.condition,
                    )
                    if signal_key != last_entry_signal:
                        log.info(
                            "ENTRY SIGNAL %s | score=%.1f momentum=%s "
                            "market=%s/%s ATR=%.*f spread=%.1f pts "
                            "(%s dari TP) profil=%s",
                            decision.direction, decision.score,
                            momentum.direction, market.direction,
                            market.condition, info.digits, atr_value, spread_pts,
                            f"{spread_tp_ratio * 100:.0f}%"
                            if spread_tp_ratio is not None else "n/a",
                            entry_profile,
                        )
                    last_entry_signal = signal_key
                    entry_atr = atr_value
                    order_risk_state = {"status": "WAITING", "reason": ""}

                    def validate_order_risk(request):
                        margin_calculator = getattr(mt5, "order_calc_margin", None)
                        profit_calculator = getattr(mt5, "order_calc_profit", None)
                        if not callable(margin_calculator):
                            order_risk_state.update(
                                status="VETO",
                                reason="estimasi margin MT5 tidak tersedia",
                            )
                            log.error(
                                "order_calc_margin tidak tersedia; order diblokir"
                            )
                            return False
                        try:
                            account = mt5.account_info()
                            if (not _account_mode_allowed(account)
                                    or account.login != expected_login
                                    or account.server != expected_server):
                                order_risk_state.update(
                                    status="VETO",
                                    reason="identitas/mode akun berubah",
                                )
                                log.error(
                                    "Akun berubah/tidak diizinkan saat validasi; "
                                    "order diblokir"
                                )
                                return False
                            open_position_risks = ()
                            if CFG.max_portfolio_risk_pct > 0:
                                current_positions = my_positions()
                                open_position_risks = tuple(
                                    StopRisk(
                                        position.symbol, position.type,
                                        position.volume, position.price_open,
                                        position.sl,
                                    )
                                    for position in current_positions
                                )
                            risk_decision = self.coordinator.validate_order_risk(
                                account, request["symbol"], request["type"],
                                request["volume"], request["price"], CFG,
                                lambda order_type, symbol, volume, price:
                                    margin_calculator(order_type, symbol,
                                                      volume, price),
                                open_position_risks=open_position_risks,
                                stop_loss=request.get("sl"),
                                profit_calculator=profit_calculator,
                            )
                        except (TypeError, ValueError, ArithmeticError,
                                RuntimeError) as exc:
                            order_risk_state.update(
                                status="VETO",
                                reason=f"validasi risiko/margin gagal: {exc}",
                            )
                            log.error(
                                "Validasi risiko/margin MT5 gagal; order "
                                "diblokir: %s", exc,
                            )
                            return False
                        if not risk_decision.allowed:
                            order_risk_state.update(
                                status="VETO", reason=risk_decision.reason
                            )
                            log.warning("Order diblokir Risk Management: %s "
                                        "(margin usage proyeksi %.2f%%, "
                                        "margin level %.2f%%, risiko portofolio "
                                        "proyeksi %.2f%%)",
                                        risk_decision.reason,
                                        risk_decision.projected_margin_usage_pct,
                                        risk_decision.projected_margin_level_pct,
                                        risk_decision.projected_portfolio_risk_pct)
                            return False
                        order_risk_state.update(
                            status="PASS", reason=risk_decision.reason
                        )
                        return True

                    def register_opened(result, opened_side, opened_atr,
                                        price, time_msc, request=None,
                                        volume=None):
                        retcode = getattr(result, "retcode", None)
                        partial = (
                            retcode == getattr(
                                mt5, "TRADE_RETCODE_DONE_PARTIAL", -1
                            )
                        )
                        try:
                            self.coordinator.record_execution(
                                kind="ENTRY",
                                status="PARTIAL" if partial else "DONE",
                                symbol=CFG.symbol,
                                side=opened_side,
                                requested_price=float(
                                    request.get("price", price)
                                    if request else price
                                ),
                                actual_price=float(price),
                                volume=float(volume or 0.0),
                                retcode=(
                                    retcode if isinstance(retcode, int)
                                    else None
                                ),
                                latency_ms=float(
                                    getattr(result, "_aventa_latency_ms", 0.0)
                                ),
                                point=float(info.point),
                                reason="order entry terisi",
                            )
                        except (TypeError, ValueError, ArithmeticError):
                            log.exception("Record Execution Intelligence gagal")
                        initial_risk = None
                        if request is not None and volume is not None:
                            try:
                                initial_risk = _estimate_monetary_risk(
                                    opened_side, CFG.symbol, volume, price,
                                    request.get("sl"),
                                )
                            except (TypeError, ValueError, ArithmeticError,
                                    RuntimeError) as exc:
                                log.error(
                                    "Risiko awal posisi tidak dapat dihitung: %s",
                                    exc,
                                )
                        try:
                            self.position_atr_registry.register_open(
                                result, opened_side, opened_atr, price,
                                time_msc, profile=entry_profile,
                                initial_sl=request.get("sl") if request else None,
                                initial_tp=request.get("tp") if request else None,
                                volume=volume, initial_risk=initial_risk,
                                magic=CFG.magic, symbol=CFG.symbol,
                            )
                        except (TypeError, ValueError, ArithmeticError) as exc:
                            log.exception(
                                "Konteks risiko awal posisi gagal disimpan: %s",
                                exc,
                            )
                        self._record_profile(result, entry_profile)
                        try:
                            order_id = int(getattr(result, "order", 0) or 0)
                        except (TypeError, ValueError, OverflowError):
                            order_id = 0
                        if order_id <= 0:
                            log.warning(
                                "Konteks analytics dilewati: order ID tidak valid"
                            )
                            return
                        try:
                            analytics.record_entry_context(
                                acc.login, acc.server, CFG.magic, CFG.symbol,
                                order_id, time_msc, opened_side, market.regime,
                                decision.score, entry_profile, spread_pts,
                            )
                        except (TypeError, ValueError) as exc:
                            log.exception(
                                "Konteks analytics tidak valid untuk order %s: %s",
                                order_id, exc,
                            )

                    opened = self.coordinator.execute_entry(
                        decision,
                        lambda direction: open_trade(
                            direction, info, tick, entry_atr,
                            on_open=register_opened,
                            risk_validator=validate_order_risk,
                            tp_multiplier=entry_tp_multiplier,
                            profile=entry_profile,
                        ),
                    )
                    if opened:
                        last_trade_ts = now
                        trade_times.append(now)
                        daily_trade_count += 1
                        risk_state = replace(
                            risk_state, trades_today=daily_trade_count,
                            high_water_equity=high_water_equity,
                        )
                        analytics.save_risk_state(
                            acc.login, acc.server, CFG.magic, risk_state
                        )
                        last_risk_persist = time.monotonic()
                        entry_status = f"ORDER {decision.direction} berhasil"
                        entry_stages["risk_validation"] = {
                            "status": "PASS",
                            "reason": "risiko portfolio dan margin order disetujui",
                        }
                        entry_stages["final"] = {
                            "status": "READY", "reason": entry_status
                        }
                    else:
                        if order_risk_state["status"] == "VETO":
                            entry_decision = "BLOCKED"
                            entry_action = "REJECT"
                            coordinator_status = "BLOCKED"
                            coordinator_reason = order_risk_state["reason"]
                            entry_reason = order_risk_state["reason"]
                            entry_status = f"DIBLOKIR RISK: {entry_reason}"
                            entry_stages["risk_validation"] = {
                                "status": "VETO", "reason": entry_reason
                            }
                            entry_stages["final"] = {
                                "status": "REJECT", "reason": entry_reason
                            }
                        else:
                            entry_action = "REJECT"
                            entry_status = f"ORDER {decision.direction} gagal"
                            entry_reason = "order gagal; periksa log eksekusi"
                            entry_stages["execution_validation"] = {
                                "status": "ERROR",
                                "reason": entry_reason,
                            }
                            entry_stages["final"] = {
                                "status": "REJECT", "reason": entry_status
                            }
                else:
                    last_entry_signal = None
                    entry_status = "menunggu sinyal"

            # Publish ke GUI (dibatasi ~7x/detik)
            if now - last_pub >= 0.15:
                guard = execution_guard_status()
                if guard is not None and not basket_triggered:
                    entry_status = "DIBLOKIR: status transaksi belum diverifikasi"
                    coordinator_status = "BLOCKED"
                    coordinator_reason = guard["reason"]
                    entry_decision = "BLOCKED"
                    entry_action = "REJECT"
                    entry_reason = guard["reason"]
                    entry_stages = {
                        "execution_validation": {
                            "status": "BLOCKED", "reason": guard["reason"]
                        },
                        "final": {
                            "status": "REJECT", "reason": guard["reason"]
                        },
                    }
                analytics_direction = (
                    side if side in ("BUY", "SELL") else "NEUTRAL"
                )
                decision_reason = str(entry_reason or "Tidak diketahui")
                decision_key = (
                    entry_action, analytics_direction,
                    re.sub(r"\d+(?:\.\d+)?", "#", decision_reason).casefold(),
                    str(market.regime),
                )
                if decision_key != self._last_analytics_decision_key:
                    self._last_analytics_decision_key = decision_key
                    if entry_action == "REJECT":
                        log.warning(
                            "[ENTRY] %s ditolak | profile=%s regime=%s "
                            "score=%.1f | alasan=%s",
                            analytics_direction, entry_profile, market.regime,
                            entry_score, decision_reason,
                        )
                        try:
                            analytics.record_entry_decision(
                                acc.login, acc.server, CFG.magic, CFG.symbol,
                                int(time.time() * 1000), analytics_direction,
                                entry_action, decision_reason,
                                str(market.regime), entry_score, spread_pts,
                            )
                        except (TypeError, ValueError) as exc:
                            log.exception(
                                "Keputusan entry analytics tidak valid: %s", exc
                            )
                    elif (entry_action in ("BUY", "SELL")
                          and entry_status.startswith("ORDER")
                          and "berhasil" in entry_status):
                        log.info(
                            "[ENTRY] %s dipilih | profile=%s regime=%s "
                            "score=%.1f | alasan=%s",
                            entry_action, entry_profile, market.regime,
                            entry_score, decision_reason,
                        )
                execution_summary = self.coordinator.execution_summary()
                engine_status = {
                    "market": "ACTIVE" if market.available else "WAITING",
                    "spread": spread_intelligence.status,
                    "entry": (
                        "ACTIVE" if entry_decision == "READY" else
                        "BLOCKED" if entry_decision == "BLOCKED" else "WAITING"
                    ),
                    "exit": "ACTIVE" if positions else "WAITING",
                    "risk": "BLOCKED" if halted or guard else "ACTIVE",
                    "false_breakout": (
                        "WARNING" if market.false_breakout else
                        "ACTIVE" if market.available else "WAITING"
                    ),
                    "analytics": (
                        "ACTIVE" if analytics_health == "AKTIF" else
                        "ERROR" if analytics_health in ("GANGGUAN", "ERROR")
                        else "WAITING"
                    ),
                    "news": (
                        "ERROR" if news_decision.status == "NEWS DATA UNAVAILABLE"
                        else "BLOCKED" if news_decision.status == "TERHALANG"
                        else "ACTIVE" if news_decision.status == "AKTIF"
                        else "WAITING"
                    ),
                    "mtf": (
                        multi_timeframe.status if multi_timeframe is not None
                        else "WAITING"
                    ),
                    "exposure": exposure.status,
                    "execution": execution_summary["status"],
                    "learning": (
                        getattr(self._latest_performance_learning, "status", "WAITING")
                        if self._latest_performance_learning is not None
                        else "WAITING"
                    ),
                    "central": (
                        central_decision.status
                        if "central_decision" in locals()
                        else "WAITING"
                    ),
                }
                sh.publish(
                    status="HALTED" if halted or guard else "RUNNING",
                    bid=tick.bid, ask=tick.ask, spread=spread_pts,
                    equity=current_equity, balance=acc.balance,
                    floating=sum(p.profit + getattr(p, "swap", 0.0) for p in positions),
                    dd=dd, signal=side or "-", session=session_active,
                    broker_time=broker_datetime(tick.time).strftime("%H:%M:%S"),
                    momentum_direction=momentum.direction,
                    momentum_strength=momentum.strength,
                    momentum_confidence=momentum.confidence,
                    momentum_acceleration=momentum.acceleration_points,
                    momentum_acceleration_state=momentum.acceleration_state,
                    momentum_exhausted=momentum.exhausted,
                    coordinator_status=coordinator_status,
                    coordinator_reason=coordinator_reason,
                    engine_status=engine_status,
                    news_status=news_decision.status,
                    news_detail=news_decision.detail,
                    market_direction=market.direction,
                    market_condition=market.condition,
                    market_regime=market.regime,
                    market_confidence=market.confidence,
                    market_reason=market.reason,
                    structure_status=market.structure_status,
                    structure_label=market.structure_label,
                    structure_bos=market.structure_bos,
                    structure_choch=market.structure_choch,
                    structure_choch_direction=market.structure_choch_direction,
                    structure_support=market.structure_support,
                    structure_resistance=market.structure_resistance,
                    structure_confidence=market.structure_confidence,
                    structure_reason=market.structure_reason,
                    multi_timeframe_status=(
                        multi_timeframe.status if multi_timeframe is not None
                        else "DISABLED"
                    ),
                    multi_timeframe_reason=(
                        multi_timeframe.reason if multi_timeframe is not None
                        else "konfirmasi multi-timeframe nonaktif"
                    ),
                    liquidity_status=market.liquidity_status,
                    liquidity_sweep=market.liquidity_sweep,
                    liquidity_direction=market.liquidity_direction,
                    liquidity_sweep_type=market.liquidity_sweep_type,
                    liquidity_confidence=market.liquidity_confidence,
                    liquidity_reason=market.liquidity_reason,
                    buy_side_liquidity=market.buy_side_liquidity,
                    sell_side_liquidity=market.sell_side_liquidity,
                    exposure_status=exposure.status,
                    exposure_reason=exposure.reason,
                    exposure_confidence=exposure.confidence,
                    exposure_gross_lots=exposure.gross_lots,
                    exposure_directional=exposure.directional_lots,
                    exposure_currency=exposure.currency_lots,
                    execution_status=(
                        execution_summary["status"]
                        if "execution_summary" in locals()
                        else self.coordinator.execution_summary()["status"]
                    ),
                    execution_reason=(
                        execution_summary["reason"]
                        if "execution_summary" in locals()
                        else self.coordinator.execution_summary()["reason"]
                    ),
                    execution_confidence=(
                        execution_summary["confidence"]
                        if "execution_summary" in locals()
                        else self.coordinator.execution_summary()["confidence"]
                    ),
                    execution_records=(
                        execution_summary["record_count"]
                        if "execution_summary" in locals()
                        else self.coordinator.execution_summary()["record_count"]
                    ),
                    central_status=(
                        central_decision.status
                        if "central_decision" in locals()
                        else "WAITING"
                    ),
                    central_reason=(
                        central_decision.reason
                        if "central_decision" in locals()
                        else "menunggu central decision"
                    ),
                    central_action=(
                        central_decision.action
                        if "central_decision" in locals()
                        else "WAIT"
                    ),
                    central_confidence=(
                        central_decision.confidence
                        if "central_decision" in locals()
                        else 0.0
                    ),
                    anomaly_status=anomaly.status,
                    anomaly_reason=anomaly.reason,
                    trend_strength=market.trend_strength,
                    volatility_level=market.volatility_level,
                    reversal_warning=market.reversal_warning,
                    false_breakout=market.false_breakout,
                    false_breakout_confidence=market.false_breakout_confidence,
                    false_breakout_reason=market.false_breakout_reason,
                    spread_status=spread_intelligence.status,
                    spread_reason=spread_intelligence.reason,
                    spread_average=spread_intelligence.average_spread,
                    spread_maximum=spread_intelligence.maximum_spread,
                    spread_atr_ratio=(
                        spread_intelligence.atr_ratio
                        if math.isfinite(spread_intelligence.atr_ratio) else 0.0
                    ),
                    spread_tp_ratio=(
                        spread_intelligence.tp_ratio
                        if math.isfinite(spread_intelligence.tp_ratio) else 0.0
                    ),
                    market_quality_score=market.market_quality_score,
                    active_strategy_profile=entry_profile,
                    entry_score=entry_score, entry_decision=entry_decision,
                    entry_action=entry_action,
                    entry_reason=entry_reason,
                    entry_components=entry_components,
                    entry_stages=entry_stages,
                    entry_status=entry_status, ticks=self.coordinator.tick_activity,
                    trades_hour=len(trade_times),
                    positions=self._rows(
                        positions, tick, self.protected, exit_states
                    ),
                )
                last_pub = now

            if now - last_progress >= CFG.progress_interval_sec:
                log.info(
                    "PROGRESS | bid=%.*f ask=%.*f spread=%.1f/%.1f pts | "
                    "tick=%d/%d | sinyal=%s | momentum=%s/%s conf=%.1f "
                    "accel=%s exhausted=%s | market=%s/%s adx=%.1f "
                    "vol=%s quality=%.1f | entry=%s score=%.1f | "
                    "sesi=%s %s server | posisi=%d/%d | "
                    "trades/jam=%d/%d | equity=%.2f floating=%.2f "
                    "daily_loss=%.2f/%.2f | %s",
                    info.digits, tick.bid, info.digits, tick.ask,
                    spread_pts, CFG.max_spread_points,
                    self.coordinator.tick_activity, CFG.window_ticks, side or "-",
                    momentum.direction, momentum.strength, momentum.confidence,
                    momentum.acceleration_state, momentum.exhausted,
                    market.direction, market.condition, market.adx_value,
                    market.volatility_level, market.market_quality_score,
                    entry_decision, entry_score,
                    "aktif" if session_active else "tutup",
                    broker_datetime(tick.time).strftime("%H:%M:%S"),
                    positions_count, CFG.max_positions,
                    len(trade_times), CFG.max_trades_per_hour,
                    current_equity, floating_profit, dd, CFG.max_daily_loss,
                    entry_status,
                )
                last_progress = now

        log.info("Dihentikan pengguna.")


# ======================= MODE CLI =======================
def main() -> None:
    global LIVE_TRADING_STARTUP_AUTHORIZED
    options = parse_startup_options()
    setup_logging()
    load_config()
    build_info = get_build_info()
    log.info("Build version=%s commit=%s dirty=%s built_at_utc=%s",
             build_info.get("version"), build_info.get("commit"),
             build_info.get("dirty", False), build_info.get("built_at_utc"))
    LIVE_TRADING_STARTUP_AUTHORIZED = options.allow_live_trading
    CFG.allow_live_trading = options.allow_live_trading
    engine = PulseEngine(SharedState())
    engine.start()
    try:
        while engine.is_alive():
            time.sleep(0.5)
    except KeyboardInterrupt:
        engine.stop_evt.set()
        engine.join()


if __name__ == "__main__":
    main()

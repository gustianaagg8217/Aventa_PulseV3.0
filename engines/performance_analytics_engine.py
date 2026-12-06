import csv
import json
import logging
import math
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Generator, Iterable, Optional, Set

from engines.app_paths import get_app_data_dir

log = logging.getLogger("hft")

DEFAULT_DATABASE = get_app_data_dir() / "aventa_pulse_analytics.sqlite3"

_DEAL_REASON_LABELS = {
    0: "CLIENT",
    1: "MOBILE",
    2: "WEB",
    3: "EXPERT",
    4: "STOP_LOSS",
    5: "TAKE_PROFIT",
    6: "STOP_OUT",
    7: "ROLLOVER",
    8: "VARIATION_MARGIN",
    9: "SPLIT",
    10: "CORPORATE_ACTION",
}


def _deal_reason_name(reason_code: int) -> str:
    return _DEAL_REASON_LABELS.get(reason_code, f"UNKNOWN({reason_code})")


def _entry_score_bucket(trade: dict) -> str:
    score = trade["entry_score"]
    if score is None:
        return "UNKNOWN"
    if score < 50:
        return "0-49"
    if score < 70:
        return "50-69"
    if score < 85:
        return "70-84"
    return "85-100"


def _spread_analysis(trades: list[dict]) -> dict:
    samples = sorted(
        (trade["spread_points"], trade["net_profit"])
        for trade in trades if trade["spread_points"] is not None
    )
    if not samples:
        return {
            "sample_count": 0,
            "average_spread_points": None,
            "correlation_with_net_profit": None,
            "lower_spread": None,
            "higher_spread": None,
        }

    spreads = [sample[0] for sample in samples]
    profits = [sample[1] for sample in samples]
    mean_spread = sum(spreads) / len(spreads)
    mean_profit = sum(profits) / len(profits)
    spread_variation = sum((value - mean_spread) ** 2 for value in spreads)
    profit_variation = sum((value - mean_profit) ** 2 for value in profits)
    correlation = None
    if len(samples) >= 2 and spread_variation > 0 and profit_variation > 0:
        covariance = sum(
            (spread - mean_spread) * (profit - mean_profit)
            for spread, profit in samples
        )
        correlation = covariance / math.sqrt(
            spread_variation * profit_variation
        )
    median_spread = spreads[(len(spreads) - 1) // 2]
    lower = [profit for spread, profit in samples if spread <= median_spread]
    higher = [profit for spread, profit in samples if spread > median_spread]
    return {
        "sample_count": len(samples),
        "average_spread_points": mean_spread,
        "correlation_with_net_profit": correlation,
        "lower_spread": PerformanceAnalyticsEngine._trade_metrics(lower),
        "higher_spread": PerformanceAnalyticsEngine._trade_metrics(higher),
    }


def _performance_recommendations(
    summary: dict, groups: dict, spread_analysis: dict
) -> list[str]:
    count = summary["trade_count"]
    if count < 5:
        return [
            f"Sampel baru {count} trade tertutup; tunggu setidaknya 5 trade "
            "sebelum menarik kesimpulan per kelompok.",
            "Rekomendasi bersifat manual; parameter trading tidak diubah otomatis.",
        ]

    recommendations = []
    profiles = [
        row for row in groups["strategy_profile"]
        if row["group"] != "UNKNOWN" and row["trade_count"] >= 3
    ]
    if profiles:
        best = max(profiles, key=lambda row: row["expected_payoff"])
        recommendations.append(
            f"Profil {best['group']} memiliki expected payoff tertinggi "
            f"({best['expected_payoff']:.2f} per trade; n={best['trade_count']}); "
            "tinjau hasil sebelum mengubah profil."
        )

    for group_name in ("market_regime", "session", "broker_hour"):
        poor_groups = [
            row for row in groups[group_name]
            if row["trade_count"] >= 5 and row["expected_payoff"] < 0
        ]
        if poor_groups:
            worst = min(poor_groups, key=lambda row: row["expected_payoff"])
            recommendations.append(
                f"Tinjau hasil {group_name} {worst['group']}: "
                f"expected payoff {worst['expected_payoff']:.2f} dari "
                f"{worst['trade_count']} trade."
            )

    correlation = spread_analysis["correlation_with_net_profit"]
    if (spread_analysis["sample_count"] >= 5 and correlation is not None
            and correlation < -0.3):
        recommendations.append(
            "Spread entry yang lebih tinggi berkorelasi dengan hasil net yang "
            "lebih rendah; tinjau batas spread secara manual."
        )
    if not recommendations:
        recommendations.append(
            "Belum ada kelompok dengan sampel memadai yang menunjukkan "
            "kelemahan konsisten."
        )
    recommendations.append(
        "Rekomendasi bersifat manual; parameter trading tidak diubah otomatis."
    )
    return recommendations


@dataclass(frozen=True)
class DailyRiskState:
    trading_day: str
    day_start_equity: float
    high_water_equity: float
    trades_today: int
    halted: bool = False
    halt_reason: str = ""


class PerformanceAnalyticsEngine:
    """Persists daily risk state, MT5 deals, and equity snapshots in SQLite."""

    def __init__(self, database_path: Optional[Path] = None):
        self.database_path = Path(database_path or DEFAULT_DATABASE)

    @contextmanager
    def _connect(self) -> Generator[sqlite3.Connection, None, None]:
        connection = sqlite3.connect(self.database_path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 5000")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS risk_state (
                    account_login INTEGER NOT NULL,
                    server TEXT NOT NULL,
                    magic INTEGER NOT NULL,
                    trading_day TEXT NOT NULL,
                    day_start_equity REAL NOT NULL,
                    high_water_equity REAL NOT NULL,
                    trades_today INTEGER NOT NULL,
                    halted INTEGER NOT NULL DEFAULT 0,
                    halt_reason TEXT NOT NULL DEFAULT '',
                    updated_at_msc INTEGER NOT NULL,
                    PRIMARY KEY (account_login, server, magic)
                );
                CREATE TABLE IF NOT EXISTS deal_sync (
                    account_login INTEGER NOT NULL,
                    server TEXT NOT NULL,
                    magic INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    last_synced_msc INTEGER NOT NULL,
                    PRIMARY KEY (account_login, server, magic, symbol)
                );
                CREATE TABLE IF NOT EXISTS deals (
                    account_login INTEGER NOT NULL,
                    server TEXT NOT NULL,
                    magic INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    deal_ticket INTEGER NOT NULL,
                    position_id INTEGER NOT NULL,
                    order_id INTEGER NOT NULL,
                    time_msc INTEGER NOT NULL,
                    entry INTEGER NOT NULL,
                    deal_type INTEGER NOT NULL DEFAULT -1,
                    deal_reason INTEGER NOT NULL DEFAULT -1,
                    is_entry INTEGER NOT NULL,
                    is_close INTEGER NOT NULL,
                    volume REAL NOT NULL,
                    price REAL NOT NULL,
                    profit REAL NOT NULL,
                    commission REAL NOT NULL,
                    swap REAL NOT NULL,
                    fee REAL NOT NULL,
                    PRIMARY KEY (account_login, server, deal_ticket)
                );
                CREATE INDEX IF NOT EXISTS deals_strategy_time
                    ON deals (account_login, server, magic, symbol, time_msc);
                CREATE TABLE IF NOT EXISTS equity_snapshots (
                    account_login INTEGER NOT NULL,
                    server TEXT NOT NULL,
                    magic INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    recorded_at_msc INTEGER NOT NULL,
                    balance REAL NOT NULL,
                    equity REAL NOT NULL,
                    floating REAL NOT NULL,
                    daily_loss REAL NOT NULL,
                    drawdown_pct REAL NOT NULL,
                    margin_usage_pct REAL NOT NULL,
                    trades_today INTEGER NOT NULL,
                    PRIMARY KEY (account_login, server, magic, recorded_at_msc)
                );
                CREATE TABLE IF NOT EXISTS entry_context (
                    account_login INTEGER NOT NULL,
                    server TEXT NOT NULL,
                    magic INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    order_id INTEGER NOT NULL,
                    entry_time_msc INTEGER NOT NULL,
                    side TEXT NOT NULL,
                    market_regime TEXT NOT NULL,
                    entry_score REAL NOT NULL,
                    strategy_profile TEXT NOT NULL,
                    spread_points REAL NOT NULL,
                    PRIMARY KEY (account_login, server, magic, symbol, order_id)
                );
                CREATE TABLE IF NOT EXISTS entry_decisions (
                    account_login INTEGER NOT NULL,
                    server TEXT NOT NULL,
                    magic INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    event_time_msc INTEGER NOT NULL,
                    direction TEXT NOT NULL,
                    action TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    market_regime TEXT NOT NULL,
                    entry_score REAL NOT NULL,
                    spread_points REAL NOT NULL,
                    PRIMARY KEY (
                        account_login, server, magic, symbol,
                        event_time_msc, action, reason
                    )
                );
                """
            )
            deal_columns = {
                row["name"] for row in connection.execute(
                    "PRAGMA table_info(deals)"
                )
            }
            if "deal_type" not in deal_columns:
                connection.execute(
                    "ALTER TABLE deals ADD COLUMN deal_type "
                    "INTEGER NOT NULL DEFAULT -1"
                )
            if "deal_reason" not in deal_columns:
                connection.execute(
                    "ALTER TABLE deals ADD COLUMN deal_reason "
                    "INTEGER NOT NULL DEFAULT -1"
                )

    def load_or_create_risk_state(
        self, account_login: int, server: str, magic: int,
        trading_day: str, equity: float,
    ) -> DailyRiskState:
        self._validate_equity(equity)
        now_msc = int(time.time() * 1000)
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT trading_day, day_start_equity, high_water_equity,
                       trades_today, halted, halt_reason
                FROM risk_state
                WHERE account_login = ? AND server = ? AND magic = ?
                """,
                (account_login, server, magic),
            ).fetchone()
            if row is None:
                state = DailyRiskState(trading_day, equity, equity, 0)
            elif row["trading_day"] == trading_day:
                state = DailyRiskState(
                    trading_day, row["day_start_equity"],
                    max(row["high_water_equity"], equity), row["trades_today"],
                    bool(row["halted"]), row["halt_reason"],
                )
            else:
                state = DailyRiskState(
                    trading_day, equity, max(row["high_water_equity"], equity), 0
                )
            self._write_risk_state(connection, account_login, server, magic,
                                   state, now_msc)
        return state

    def save_risk_state(
        self, account_login: int, server: str, magic: int,
        state: DailyRiskState,
    ) -> None:
        self._validate_equity(state.day_start_equity)
        self._validate_equity(state.high_water_equity)
        if state.trades_today < 0:
            raise ValueError("Jumlah transaksi harian tidak valid")
        with self._connect() as connection:
            self._write_risk_state(
                connection, account_login, server, magic, state,
                int(time.time() * 1000),
            )

    @staticmethod
    def _write_risk_state(connection, account_login, server, magic, state,
                          updated_at_msc: int) -> None:
        connection.execute(
            """
            INSERT INTO risk_state (
                account_login, server, magic, trading_day, day_start_equity,
                high_water_equity, trades_today, halted, halt_reason,
                updated_at_msc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (account_login, server, magic) DO UPDATE SET
                trading_day = excluded.trading_day,
                day_start_equity = excluded.day_start_equity,
                high_water_equity = excluded.high_water_equity,
                trades_today = excluded.trades_today,
                halted = excluded.halted,
                halt_reason = excluded.halt_reason,
                updated_at_msc = excluded.updated_at_msc
            """,
            (
                account_login, server, magic, state.trading_day,
                state.day_start_equity, state.high_water_equity,
                state.trades_today, int(state.halted), state.halt_reason,
                updated_at_msc,
            ),
        )

    def history_start_msc(
        self, account_login: int, server: str, magic: int, symbol: str,
        now_msc: int,
    ) -> int:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT last_synced_msc FROM deal_sync
                WHERE account_login = ? AND server = ? AND magic = ? AND symbol = ?
                """,
                (account_login, server, magic, symbol),
            ).fetchone()
        if row is None:
            return max(0, now_msc - 30 * 24 * 60 * 60 * 1000)
        return max(0, row["last_synced_msc"] - 5 * 60 * 1000)

    def save_history_cursor(
        self, account_login: int, server: str, magic: int, symbol: str,
        last_synced_msc: int,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO deal_sync (
                    account_login, server, magic, symbol, last_synced_msc
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (account_login, server, magic, symbol)
                DO UPDATE SET last_synced_msc = excluded.last_synced_msc
                """,
                (account_login, server, magic, symbol, last_synced_msc),
            )

    def entry_order_count_since(
        self, account_login: int, server: str, magic: int, symbol: str,
        start_msc: int,
    ) -> int:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT COUNT(DISTINCT order_id) AS order_count
                FROM deals
                WHERE account_login = ? AND server = ? AND magic = ?
                  AND symbol = ? AND is_entry = 1 AND time_msc >= ?
                  AND order_id > 0
                """,
                (account_login, server, magic, symbol, start_msc),
            ).fetchone()
        return int(row["order_count"])

    def realized_daily_loss_since(
        self, account_login: int, server: str, magic: int, symbol: str,
        start_msc: int,
    ) -> float:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT COALESCE(
                    SUM(profit + commission + swap + fee), 0.0
                ) AS net_result
                FROM deals
                WHERE account_login = ? AND server = ? AND magic = ?
                  AND symbol = ? AND time_msc >= ? AND is_close = 1
                """,
                (account_login, server, magic, symbol, start_msc),
            ).fetchone()
        return max(0.0, -float(row["net_result"] if row else 0.0))

    def consecutive_loss_streak(
        self, account_login: int, server: str, magic: int, symbol: str,
        open_position_ids: Iterable[int] = (),
    ) -> tuple[int, Optional[int]]:
        active_ids = set()
        for position_id in open_position_ids:
            if (isinstance(position_id, bool)
                    or not isinstance(position_id, int) or position_id <= 0):
                raise ValueError("ID posisi aktif untuk loss streak tidak valid")
            active_ids.add(position_id)

        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT position_id,
                       SUM(profit + commission + swap + fee) AS net_result,
                       MAX(CASE WHEN is_close = 1 THEN time_msc ELSE 0 END)
                           AS closed_at_msc
                FROM deals
                WHERE account_login = ? AND server = ? AND magic = ?
                  AND symbol = ?
                GROUP BY position_id
                HAVING MAX(is_close) = 1
                ORDER BY closed_at_msc DESC, position_id DESC
                """,
                (account_login, server, magic, symbol),
            ).fetchall()

        streak = 0
        latest_loss_msc = None
        for row in rows:
            position_id = row["position_id"]
            if (isinstance(position_id, bool)
                    or not isinstance(position_id, int) or position_id <= 0):
                raise ValueError(
                    "ID posisi deal penutup tidak tersedia untuk loss streak"
                )
            if position_id in active_ids:
                continue
            net_result = row["net_result"]
            if not isinstance(net_result, (int, float)) or not math.isfinite(net_result):
                raise ValueError("Hasil deal untuk loss streak tidak valid")
            if net_result >= 0:
                break
            streak += 1
            if latest_loss_msc is None:
                latest_loss_msc = int(row["closed_at_msc"])
        return streak, latest_loss_msc

    def record_deals(
        self, account_login: int, server: str, magic: int, symbol: str,
        deals: Iterable, entry_values: Set[int], close_values: Set[int],
    ) -> int:
        rows = []
        for deal in deals:
            if (getattr(deal, "symbol", None) != symbol
                    or getattr(deal, "magic", None) != magic):
                continue
            try:
                ticket = int(deal.ticket)
                entry = int(deal.entry)
                time_msc = int(
                    getattr(deal, "time_msc", 0)
                    or int(getattr(deal, "time", 0)) * 1000
                )
                if ticket <= 0 or time_msc <= 0:
                    raise ValueError("ID/waktu deal tidak valid")
                rows.append((
                    account_login, server, magic, symbol, ticket,
                    int(getattr(deal, "position_id", 0) or 0),
                    int(getattr(deal, "order", 0) or 0), time_msc, entry,
                    int(getattr(deal, "type", -1)),
                    int(getattr(deal, "reason", -1)),
                    int(entry in entry_values), int(entry in close_values),
                    self._finite(getattr(deal, "volume", 0.0), "volume"),
                    self._finite(getattr(deal, "price", 0.0), "price"),
                    self._finite(getattr(deal, "profit", 0.0), "profit"),
                    self._finite(getattr(deal, "commission", 0.0), "commission"),
                    self._finite(getattr(deal, "swap", 0.0), "swap"),
                    self._finite(getattr(deal, "fee", 0.0), "fee"),
                ))
            except (AttributeError, TypeError, ValueError, OverflowError) as exc:
                log.warning("Deal MT5 tidak valid; diabaikan: %s", exc)
        if not rows:
            return 0
        with self._connect() as connection:
            cursor = connection.executemany(
                """
                INSERT OR IGNORE INTO deals (
                    account_login, server, magic, symbol, deal_ticket,
                    position_id, order_id, time_msc, entry, deal_type,
                    deal_reason, is_entry, is_close, volume, price, profit,
                    commission, swap, fee
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            return cursor.rowcount

    def record_equity_snapshot(
        self, account_login: int, server: str, magic: int, symbol: str,
        recorded_at_msc: int, balance: float, equity: float, floating: float,
        daily_loss: float, drawdown_pct: float, margin_usage_pct: float,
        trades_today: int,
    ) -> None:
        values = (
            balance, equity, floating, daily_loss, drawdown_pct, margin_usage_pct
        )
        if any(not math.isfinite(value) for value in values):
            raise ValueError("Snapshot equity berisi nilai tidak valid")
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO equity_snapshots (
                    account_login, server, magic, symbol, recorded_at_msc,
                    balance, equity, floating, daily_loss, drawdown_pct,
                    margin_usage_pct, trades_today
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (account_login, server, magic, recorded_at_msc)
                DO UPDATE SET
                    balance = excluded.balance,
                    equity = excluded.equity,
                    floating = excluded.floating,
                    daily_loss = excluded.daily_loss,
                    drawdown_pct = excluded.drawdown_pct,
                    margin_usage_pct = excluded.margin_usage_pct,
                    trades_today = excluded.trades_today
                """,
                (
                    account_login, server, magic, symbol, recorded_at_msc,
                    balance, equity, floating, daily_loss, drawdown_pct,
                    margin_usage_pct, trades_today,
                ),
            )

    def performance_summary(
        self, account_login: int, server: str, magic: int, symbol: str,
    ) -> dict:
        with self._connect() as connection:
            totals = connection.execute(
                """
                SELECT
                    COUNT(*) AS deal_count,
                    COALESCE(SUM(is_close), 0) AS closed_deals,
                    COALESCE(SUM(profit + commission + swap + fee), 0.0)
                        AS net_profit,
                    COALESCE(SUM(CASE WHEN is_close = 1
                                      AND profit + commission + swap + fee > 0
                                 THEN profit + commission + swap + fee
                                 ELSE 0.0 END), 0.0) AS gross_profit,
                    COALESCE(SUM(CASE WHEN is_close = 1
                                      AND profit + commission + swap + fee < 0
                                 THEN profit + commission + swap + fee
                                 ELSE 0.0 END), 0.0) AS gross_loss,
                    COALESCE(SUM(CASE WHEN is_close = 1
                                      AND profit + commission + swap + fee > 0
                                 THEN 1 ELSE 0 END), 0) AS winning_deals,
                    COALESCE(SUM(CASE WHEN is_close = 1
                                      AND profit + commission + swap + fee < 0
                                 THEN 1 ELSE 0 END), 0) AS losing_deals
                FROM deals
                WHERE account_login = ? AND server = ? AND magic = ? AND symbol = ?
                """,
                (account_login, server, magic, symbol),
            ).fetchone()
            snapshots = connection.execute(
                """
                SELECT equity FROM equity_snapshots
                WHERE account_login = ? AND server = ? AND magic = ?
                ORDER BY recorded_at_msc
                """,
                (account_login, server, magic),
            )
            peak = 0.0
            max_drawdown_pct = 0.0
            for row in snapshots:
                equity = row["equity"]
                peak = max(peak, equity)
                if peak > 0:
                    max_drawdown_pct = max(
                        max_drawdown_pct, (peak - equity) / peak * 100.0
                    )

        closed = totals["closed_deals"]
        gross_loss = abs(totals["gross_loss"])
        return {
            "deal_count": totals["deal_count"],
            "closed_deals": closed,
            "winning_deals": totals["winning_deals"],
            "losing_deals": totals["losing_deals"],
            "win_rate_pct": (
                totals["winning_deals"] / closed * 100.0 if closed else 0.0
            ),
            "net_profit": totals["net_profit"],
            "gross_profit": totals["gross_profit"],
            "gross_loss": gross_loss,
            "profit_factor": (
                totals["gross_profit"] / gross_loss if gross_loss else None
            ),
            "max_equity_drawdown_pct": max_drawdown_pct,
        }

    def record_entry_context(
        self, account_login: int, server: str, magic: int, symbol: str,
        order_id: int, entry_time_msc: int, side: str, market_regime: str,
        entry_score: float, strategy_profile: str, spread_points: float,
    ) -> bool:
        if (isinstance(order_id, bool) or not isinstance(order_id, int)
                or order_id <= 0):
            raise ValueError("ID order untuk konteks analytics tidak valid")
        if (isinstance(entry_time_msc, bool)
                or not isinstance(entry_time_msc, int) or entry_time_msc <= 0):
            raise ValueError("Waktu entry untuk konteks analytics tidak valid")
        if side not in ("BUY", "SELL"):
            raise ValueError("Arah entry untuk konteks analytics tidak valid")
        if not isinstance(market_regime, str) or not market_regime:
            raise ValueError("Market regime untuk konteks analytics tidak valid")
        if (not math.isfinite(entry_score) or not 0 <= entry_score <= 100
                or strategy_profile not in ("SCALP", "TREND")
                or not math.isfinite(spread_points) or spread_points < 0):
            raise ValueError("Metadata entry untuk analytics tidak valid")
        try:
            with self._connect() as connection:
                cursor = connection.execute(
                    """
                    INSERT OR IGNORE INTO entry_context (
                        account_login, server, magic, symbol, order_id,
                        entry_time_msc, side, market_regime, entry_score,
                        strategy_profile, spread_points
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        account_login, server, magic, symbol, order_id,
                        entry_time_msc, side, market_regime, entry_score,
                        strategy_profile, spread_points,
                    ),
                )
                return cursor.rowcount == 1
        except sqlite3.Error:
            log.exception(
                "Konteks entry analytics tidak tersimpan | order=%s symbol=%s",
                order_id, symbol,
            )
            return False

    def record_entry_decision(
        self, account_login: int, server: str, magic: int, symbol: str,
        event_time_msc: int, direction: str, action: str, reason: str,
        market_regime: str, entry_score: float, spread_points: float,
    ) -> bool:
        if (isinstance(event_time_msc, bool)
                or not isinstance(event_time_msc, int) or event_time_msc <= 0):
            raise ValueError("Waktu keputusan entry analytics tidak valid")
        if direction not in ("BUY", "SELL", "NEUTRAL", "-"):
            raise ValueError("Arah keputusan entry analytics tidak valid")
        if action not in ("BUY", "SELL", "WAIT", "REJECT"):
            raise ValueError("Aksi keputusan entry analytics tidak valid")
        if (not isinstance(reason, str) or not reason.strip()
                or not isinstance(market_regime, str)
                or not math.isfinite(entry_score)
                or not 0 <= entry_score <= 100
                or not math.isfinite(spread_points) or spread_points < 0):
            raise ValueError("Detail keputusan entry analytics tidak valid")
        try:
            with self._connect() as connection:
                cursor = connection.execute(
                    """
                    INSERT OR IGNORE INTO entry_decisions (
                        account_login, server, magic, symbol, event_time_msc,
                        direction, action, reason, market_regime, entry_score,
                        spread_points
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        account_login, server, magic, symbol, event_time_msc,
                        direction, action, reason.strip()[:250], market_regime,
                        entry_score, spread_points,
                    ),
                )
                return cursor.rowcount == 1
        except sqlite3.Error:
            log.exception(
                "Keputusan entry analytics tidak tersimpan | symbol=%s",
                symbol,
            )
            return False

    def performance_report(
        self, account_login: int, server: str, magic: int, symbol: str,
        broker_utc_offset_hours: float = 0.0,
    ) -> dict:
        if (isinstance(broker_utc_offset_hours, bool)
                or not isinstance(broker_utc_offset_hours, (int, float))
                or not math.isfinite(broker_utc_offset_hours)
                or not -12 <= broker_utc_offset_hours <= 14):
            raise ValueError("Offset UTC broker untuk laporan tidak valid")
        with self._connect() as connection:
            deal_rows = connection.execute(
                """
                SELECT position_id, order_id, time_msc, is_entry, is_close,
                       volume, profit, commission, swap, fee, deal_type,
                       deal_reason
                FROM deals
                WHERE account_login = ? AND server = ? AND magic = ?
                  AND symbol = ?
                ORDER BY time_msc, deal_ticket
                """,
                (account_login, server, magic, symbol),
            ).fetchall()
            context_rows = connection.execute(
                """
                SELECT order_id, entry_time_msc, side, market_regime,
                       entry_score, strategy_profile, spread_points
                FROM entry_context
                WHERE account_login = ? AND server = ? AND magic = ?
                  AND symbol = ?
                """,
                (account_login, server, magic, symbol),
            ).fetchall()
            decision_rows = connection.execute(
                """
                SELECT reason, COUNT(*) AS decision_count
                FROM entry_decisions
                WHERE account_login = ? AND server = ? AND magic = ?
                  AND symbol = ? AND action = 'REJECT'
                GROUP BY reason
                ORDER BY decision_count DESC, reason
                """,
                (account_login, server, magic, symbol),
            ).fetchall()
            snapshot_rows = connection.execute(
                """
                SELECT equity FROM equity_snapshots
                WHERE account_login = ? AND server = ? AND magic = ?
                  AND symbol = ?
                ORDER BY recorded_at_msc
                """,
                (account_login, server, magic, symbol),
            ).fetchall()

        contexts = {row["order_id"]: row for row in context_rows}
        grouped = {}
        for row in deal_rows:
            position_id = row["position_id"]
            if position_id <= 0:
                continue
            trade = grouped.setdefault(position_id, {
                "entry_volume": 0.0,
                "close_volume": 0.0,
                "net_profit": 0.0,
                "entry_time_msc": None,
                "entry_order_id": 0,
                "deal_type": -1,
                "close_time_msc": 0,
                "close_reason": -1,
            })
            deal_net = row["profit"] + row["commission"] + row["swap"] + row["fee"]
            trade["net_profit"] += deal_net
            if row["is_entry"]:
                trade["entry_volume"] += row["volume"]
                if (trade["entry_time_msc"] is None
                        or row["time_msc"] < trade["entry_time_msc"]):
                    trade["entry_time_msc"] = row["time_msc"]
                    trade["entry_order_id"] = row["order_id"]
                    trade["deal_type"] = row["deal_type"]
            if row["is_close"]:
                trade["close_volume"] += row["volume"]
                if row["time_msc"] >= trade["close_time_msc"]:
                    trade["close_time_msc"] = row["time_msc"]
                    trade["close_reason"] = row["deal_reason"]

        closed_trades = []
        broker_offset = timedelta(hours=broker_utc_offset_hours)
        for position_id, trade in grouped.items():
            tolerance = max(1e-8, trade["entry_volume"] * 1e-6)
            if (trade["entry_time_msc"] is None or trade["entry_volume"] <= 0
                    or trade["close_volume"] < trade["entry_volume"] - tolerance):
                continue
            context = contexts.get(trade["entry_order_id"])
            entry_msc = (
                context["entry_time_msc"] if context is not None
                else trade["entry_time_msc"]
            )
            # entry_msc basis waktu SERVER (dari tick.time_msc), bukan UTC.
            broker_time = datetime.fromtimestamp(
                entry_msc / 1000.0, timezone.utc
            )
            entry_utc = broker_time - broker_offset
            utc_hour = entry_utc.hour
            session = (
                "Asia (00-08 UTC)" if utc_hour < 8 else
                "Europe (08-13 UTC)" if utc_hour < 13 else
                "US (13-22 UTC)" if utc_hour < 22 else
                "Off-hours (22-24 UTC)"
            )
            deal_type = trade["deal_type"]
            side = (
                context["side"] if context is not None else
                "BUY" if deal_type == 0 else
                "SELL" if deal_type == 1 else "UNKNOWN"
            )
            closed_trades.append({
                "position_id": position_id,
                "side": side,
                "entry_time_msc": entry_msc,
                "close_time_msc": trade["close_time_msc"],
                "broker_hour": broker_time.hour,
                "session": session,
                "market_regime": (
                    context["market_regime"] if context is not None
                    else "UNKNOWN"
                ),
                "entry_score": (
                    context["entry_score"] if context is not None else None
                ),
                "strategy_profile": (
                    context["strategy_profile"] if context is not None
                    else "UNKNOWN"
                ),
                "spread_points": (
                    context["spread_points"] if context is not None else None
                ),
                "net_profit": trade["net_profit"],
                "close_reason": _deal_reason_name(trade["close_reason"]),
            })
        closed_trades.sort(key=lambda trade: trade["close_time_msc"])

        results = [trade["net_profit"] for trade in closed_trades]
        summary = self._trade_metrics(results)
        current_wins = 0
        current_losses = 0
        for result in reversed(results):
            if result > 0 and not current_losses:
                current_wins += 1
            elif result < 0 and not current_wins:
                current_losses += 1
            else:
                break
        summary["consecutive_wins"] = current_wins
        summary["consecutive_losses"] = current_losses
        peak = 0.0
        max_drawdown_pct = 0.0
        for row in snapshot_rows:
            equity = row["equity"]
            peak = max(peak, equity)
            if peak > 0:
                max_drawdown_pct = max(
                    max_drawdown_pct, (peak - equity) / peak * 100.0
                )
        summary["maximum_drawdown_pct"] = max_drawdown_pct

        groups = {
            "side": self._group_trades(closed_trades, lambda t: t["side"]),
            "session": self._group_trades(
                closed_trades, lambda t: t["session"]
            ),
            "market_regime": self._group_trades(
                closed_trades, lambda t: t["market_regime"]
            ),
            "entry_score": self._group_trades(
                closed_trades, _entry_score_bucket
            ),
            "strategy_profile": self._group_trades(
                closed_trades, lambda t: t["strategy_profile"]
            ),
            "broker_hour": self._group_trades(
                closed_trades, lambda t: f"{t['broker_hour']:02d}:00"
            ),
        }
        spread_analysis = _spread_analysis(closed_trades)
        failure_reasons = [
            {"reason": row["reason"], "count": row["decision_count"]}
            for row in decision_rows
        ]
        close_reasons = self._group_counts(
            closed_trades, lambda trade: trade["close_reason"]
        )
        recommendations = _performance_recommendations(
            summary, groups, spread_analysis
        )
        return {
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "symbol": symbol,
            "summary": summary,
            "groups": groups,
            "spread_analysis": spread_analysis,
            "close_reasons": close_reasons,
            "entry_failure_reasons": failure_reasons,
            "recommendations": recommendations,
            "method_notes": [
                "Trade adalah agregat posisi yang volume entry dan close-nya seimbang; "
                "posisi aktif/partial close dikecualikan.",
                "Session adalah bucket kasar UTC (Asia 00-08, Europe 08-13, "
                "US 13-22, off-hours 22-24), bukan jam bursa presisi dan tidak "
                "mengikuti daylight-saving.",
                "Analisis spread memakai spread entry dalam points dan hasil net; "
                "ini proxy hubungan, bukan estimasi biaya spread dalam mata uang akun.",
                "Konteks regime, score, profile, dan spread hanya tersedia untuk "
                "entry yang dicatat setelah PHASE 6; data lama ditandai UNKNOWN.",
            ],
        }

    @staticmethod
    def _trade_metrics(results: list[float]) -> dict:
        wins = [value for value in results if value > 0]
        losses = [value for value in results if value < 0]
        gross_profit = sum(wins)
        gross_loss = abs(sum(losses))
        count = len(results)
        return {
            "trade_count": count,
            "winning_trades": len(wins),
            "losing_trades": len(losses),
            "win_rate_pct": len(wins) / count * 100.0 if count else 0.0,
            "net_profit": sum(results),
            "gross_profit": gross_profit,
            "gross_loss": gross_loss,
            "profit_factor": (
                gross_profit / gross_loss if gross_loss > 0 else None
            ),
            "average_profit": (
                gross_profit / len(wins) if wins else None
            ),
            "average_loss": (
                sum(losses) / len(losses) if losses else None
            ),
            "expected_payoff": sum(results) / count if count else 0.0,
        }

    @classmethod
    def _group_trades(cls, trades, key_fn) -> list[dict]:
        grouped = {}
        for trade in trades:
            grouped.setdefault(key_fn(trade), []).append(trade["net_profit"])
        return [
            {"group": group, **cls._trade_metrics(results)}
            for group, results in sorted(grouped.items())
        ]

    @staticmethod
    def _group_counts(trades, key_fn) -> list[dict]:
        counts = {}
        for trade in trades:
            key = key_fn(trade)
            counts[key] = counts.get(key, 0) + 1
        return [
            {"reason": reason, "count": count}
            for reason, count in sorted(
                counts.items(), key=lambda item: (-item[1], item[0])
            )
        ]

    @staticmethod
    def _validate_equity(equity: float) -> None:
        if not math.isfinite(equity) or equity <= 0:
            raise ValueError("Equity untuk risk state harus positif dan valid")

    @staticmethod
    def _finite(value, label: str) -> float:
        result = float(value)
        if not math.isfinite(result):
            raise ValueError(f"{label} deal tidak valid")
        return result


def export_performance_report(
    report: dict, output_path: Path, file_format: str
) -> None:
    if not isinstance(report, dict) or not report.get("summary"):
        raise ValueError("Laporan performa belum tersedia atau tidak valid")
    path = Path(output_path)
    if file_format == "json":
        with path.open("w", encoding="utf-8") as output:
            json.dump(report, output, ensure_ascii=False, indent=2, allow_nan=False)
            output.write("\n")
        return
    if file_format != "csv":
        raise ValueError("Format laporan harus CSV atau JSON")

    fields = (
        "generated_at_utc", "symbol", "section", "group", "trade_count", "winning_trades",
        "losing_trades", "win_rate_pct", "net_profit", "gross_profit",
        "gross_loss", "profit_factor", "average_profit", "average_loss",
        "expected_payoff", "maximum_drawdown_pct", "sample_count",
        "average_spread_points", "correlation_with_net_profit",
        "reason", "count", "recommendation", "method_note",
    )
    with path.open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerow({
            "generated_at_utc": report.get("generated_at_utc"),
            "symbol": report.get("symbol"),
            "section": "summary",
            **report["summary"],
        })
        for section, rows in report.get("groups", {}).items():
            for row in rows:
                writer.writerow({"section": section, **row})
        spread = report.get("spread_analysis", {})
        writer.writerow({
            "section": "spread_summary",
            **{
                key: value for key, value in spread.items()
                if key not in ("lower_spread", "higher_spread")
            },
        })
        for key in ("lower_spread", "higher_spread"):
            metrics = spread.get(key)
            if metrics is not None:
                writer.writerow({
                    "section": "spread",
                    "group": key,
                    **metrics,
                })
        for section in ("close_reasons", "entry_failure_reasons"):
            for row in report.get(section, []):
                writer.writerow({"section": section, **row})
        for recommendation in report.get("recommendations", []):
            writer.writerow({
                "section": "recommendation",
                "recommendation": recommendation,
            })
        for note in report.get("method_notes", []):
            writer.writerow({"section": "methodology", "method_note": note})

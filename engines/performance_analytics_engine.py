import logging
import math
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Generator, Iterable, Optional, Set


log = logging.getLogger("hft")

DEFAULT_DATABASE = (
    Path(__file__).resolve().parent.parent / "aventa_pulse_analytics.sqlite3"
)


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
                """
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
                    position_id, order_id, time_msc, entry, is_entry, is_close,
                    volume, price, profit, commission, swap, fee
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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

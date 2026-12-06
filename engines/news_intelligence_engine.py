import json
import logging
import math
import os
import threading
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Optional
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


log = logging.getLogger("aventa_pulse")

API_KEY_ENV = "TRADING_ECONOMICS_API_KEY"
API_BASE_URL = "https://api.tradingeconomics.com"
REQUEST_TIMEOUT_SEC = 8.0
NEWS_DATA_UNAVAILABLE = "NEWS DATA UNAVAILABLE"

_COUNTRY_CURRENCY = {
    "australia": "AUD",
    "austria": "EUR",
    "belgium": "EUR",
    "brazil": "BRL",
    "canada": "CAD",
    "china": "CNY",
    "denmark": "DKK",
    "euro area": "EUR",
    "european union": "EUR",
    "finland": "EUR",
    "france": "EUR",
    "germany": "EUR",
    "greece": "EUR",
    "hong kong": "HKD",
    "india": "INR",
    "indonesia": "IDR",
    "ireland": "EUR",
    "israel": "ILS",
    "italy": "EUR",
    "japan": "JPY",
    "malaysia": "MYR",
    "mexico": "MXN",
    "netherlands": "EUR",
    "new zealand": "NZD",
    "norway": "NOK",
    "poland": "PLN",
    "portugal": "EUR",
    "russia": "RUB",
    "saudi arabia": "SAR",
    "singapore": "SGD",
    "south africa": "ZAR",
    "south korea": "KRW",
    "spain": "EUR",
    "sweden": "SEK",
    "switzerland": "CHF",
    "taiwan": "TWD",
    "thailand": "THB",
    "turkey": "TRY",
    "united kingdom": "GBP",
    "united states": "USD",
    "united states of america": "USD",
}
_CURRENCY_CODES = (
    "AUD", "BRL", "CAD", "CHF", "CNY", "CZK", "DKK", "EUR", "GBP",
    "HKD", "HUF", "IDR", "ILS", "INR", "JPY", "KRW", "MXN", "MYR",
    "NOK", "NZD", "PHP", "PLN", "RUB", "SAR", "SEK", "SGD", "THB",
    "TRY", "TWD", "USD", "ZAR",
)


class NewsDataError(ValueError):
    """Raised when a calendar response cannot be trusted as event data."""


@dataclass(frozen=True)
class CalendarEvent:
    event_name: str
    country: str
    currency: str
    event_time_utc: datetime


@dataclass(frozen=True)
class NewsDecision:
    status: str
    detail: str
    blocking_reason: str = ""


def parse_calendar_events(payload: object) -> tuple[CalendarEvent, ...]:
    if not isinstance(payload, list):
        raise NewsDataError("respons kalender bukan daftar JSON")

    events = []
    for row in payload:
        if not isinstance(row, dict):
            raise NewsDataError("format event kalender tidak valid")
        try:
            importance = int(row["Importance"])
            date_span = int(row["DateSpan"])
            date_value = row["Date"]
            event_name = row["Event"]
            country = row["Country"]
        except (KeyError, TypeError, ValueError) as exc:
            raise NewsDataError("field event kalender tidak lengkap") from exc
        if importance != 3 or date_span != 0:
            continue
        if (not isinstance(date_value, str) or not date_value.strip()
                or not isinstance(event_name, str) or not event_name.strip()
                or not isinstance(country, str) or not country.strip()):
            raise NewsDataError("jadwal event kalender tidak lengkap")
        try:
            event_time = datetime.fromisoformat(
                date_value.strip().replace("Z", "+00:00")
            )
        except ValueError as exc:
            raise NewsDataError("waktu event kalender tidak valid") from exc
        if event_time.tzinfo is None:
            event_time = event_time.replace(tzinfo=timezone.utc)
        else:
            event_time = event_time.astimezone(timezone.utc)
        currency = row.get("Currency", "")
        if not isinstance(currency, str):
            currency = ""
        events.append(CalendarEvent(
            event_name=event_name.strip(),
            country=country.strip(),
            currency=currency.strip(),
            event_time_utc=event_time,
        ))
    return tuple(sorted(events, key=lambda event: event.event_time_utc))


def _event_currency(event: CalendarEvent) -> str:
    currency = event.currency.upper().strip()
    if len(currency) == 3 and currency.isalpha():
        return currency
    return _COUNTRY_CURRENCY.get(event.country.casefold(), "")


def _symbol_currencies(symbol: str) -> frozenset[str]:
    normalized = "".join(char for char in symbol.upper() if char.isalpha())
    return frozenset(code for code in _CURRENCY_CODES if code in normalized)


def _fetch_calendar(
    api_key: str, start_date: date, end_date: date
) -> object:
    path = (
        f"/calendar/country/All/{start_date.isoformat()}/"
        f"{end_date.isoformat()}"
    )
    query = urlencode({"importance": 3, "f": "json"})
    request = Request(
        f"{API_BASE_URL}{path}?{query}",
        headers={
            "Authorization": api_key,
            "Accept": "application/json",
            "User-Agent": "AventaPulse/3.0",
        },
    )
    with urlopen(request, timeout=REQUEST_TIMEOUT_SEC) as response:
        return json.loads(response.read().decode("utf-8"))


class NewsIntelligenceEngine:
    """Refreshes the high-impact calendar off-thread and evaluates entry windows."""

    def __init__(
        self,
        fetcher: Optional[Callable[[str, date, date], object]] = None,
    ):
        self._fetcher = fetcher or _fetch_calendar
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._events: tuple[CalendarEvent, ...] = ()
        self._status = NEWS_DATA_UNAVAILABLE
        self._detail = "Kalender belum berhasil diperbarui"
        self._refresh_interval_sec = 300.0
        self._last_success_utc: Optional[datetime] = None

    def start(self, enabled: bool, refresh_interval_sec: float) -> None:
        if not enabled:
            self.stop()
            with self._lock:
                self._status = "NONAKTIF"
                self._detail = "Filter berita nonaktif"
            return
        if (not math.isfinite(refresh_interval_sec)
                or refresh_interval_sec < 30):
            raise ValueError("Interval refresh kalender minimal 30 detik")
        if self._thread is not None and self._thread.is_alive():
            return
        self._refresh_interval_sec = refresh_interval_sec
        self._stop.clear()
        with self._lock:
            self._status = NEWS_DATA_UNAVAILABLE
            self._detail = "Menunggu pembaruan kalender"
            self._last_success_utc = None
        self._thread = threading.Thread(
            target=self._refresh_loop,
            name="NewsCalendarRefresh",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=REQUEST_TIMEOUT_SEC + 1.0)
            self._thread = None

    def _refresh_once(self) -> bool:
        api_key = os.environ.get(API_KEY_ENV, "").strip()
        if not api_key:
            self._set_unavailable(
                f"API key tidak tersedia di environment variable {API_KEY_ENV}"
            )
            return False
        now = datetime.now(timezone.utc)
        try:
            payload = self._fetcher(
                api_key, now.date() - timedelta(days=1),
                now.date() + timedelta(days=7),
            )
            events = parse_calendar_events(payload)
        except (OSError, URLError, ValueError, TypeError) as exc:
            self._set_unavailable(
                str(exc) or "permintaan kalender gagal", secret=api_key
            )
            return False
        with self._lock:
            self._events = events
            self._status = "AKTIF"
            self._last_success_utc = now
            self._detail = (
                f"Data kalender tersedia · {len(events)} event berdampak tinggi"
            )
        log.info("[NEWS] Kalender Trading Economics diperbarui | event=%d",
                 len(events))
        return True

    def _set_unavailable(self, reason: str, secret: str = "") -> None:
        if secret:
            reason = reason.replace(secret, "[redacted]")
        safe_reason = reason.replace("\n", " ").strip()[:180]
        with self._lock:
            self._status = NEWS_DATA_UNAVAILABLE
            self._detail = safe_reason or "permintaan kalender gagal"
        log.warning("[NEWS] %s: %s", NEWS_DATA_UNAVAILABLE, self._detail)

    def _refresh_loop(self) -> None:
        retry_delay = 5.0
        while not self._stop.is_set():
            if self._refresh_once():
                retry_delay = self._refresh_interval_sec
            else:
                retry_delay = min(
                    max(5.0, retry_delay * 2.0),
                    max(5.0, self._refresh_interval_sec),
                )
            if self._stop.wait(retry_delay):
                break

    def evaluate(
        self,
        *,
        enabled: bool,
        data_required: bool,
        symbol: str,
        now_utc: datetime,
        broker_utc_offset_hours: float,
        pre_block_minutes: int,
        post_block_minutes: int,
    ) -> NewsDecision:
        if not enabled:
            return NewsDecision("NONAKTIF", "Filter berita nonaktif")
        if now_utc.tzinfo is None:
            raise ValueError("now_utc harus memiliki zona waktu")
        if not math.isfinite(broker_utc_offset_hours):
            raise ValueError("Offset UTC broker tidak valid")
        with self._lock:
            status, detail, events = self._status, self._detail, self._events
            last_success_utc = self._last_success_utc
            refresh_interval_sec = self._refresh_interval_sec
        if (status == "AKTIF" and (
                last_success_utc is None
                or (now_utc.astimezone(timezone.utc) - last_success_utc).total_seconds()
                > max(60.0, refresh_interval_sec * 2.0))):
            status = NEWS_DATA_UNAVAILABLE
            detail = "Data kalender melewati batas kesegaran"
        if status != "AKTIF":
            reason = (
                f"{NEWS_DATA_UNAVAILABLE}: {detail}"
                if data_required else ""
            )
            return NewsDecision(NEWS_DATA_UNAVAILABLE, detail, reason)

        now = now_utc.astimezone(timezone.utc)
        target_currencies = _symbol_currencies(symbol)
        pre_window = timedelta(minutes=pre_block_minutes)
        post_window = timedelta(minutes=post_block_minutes)
        offset = timezone(timedelta(hours=broker_utc_offset_hours))
        for event in events:
            event_currency = _event_currency(event)
            if (target_currencies and event_currency
                    and event_currency not in target_currencies):
                continue
            if target_currencies and not event_currency:
                continue
            if event.event_time_utc - pre_window <= now <= (
                    event.event_time_utc + post_window):
                broker_time = event.event_time_utc.astimezone(offset)
                reason = (
                    f"Berita berdampak tinggi {event.country}: "
                    f"{event.event_name} pukul {broker_time:%H:%M} waktu broker"
                )
                return NewsDecision("TERHALANG", reason, reason)
        return NewsDecision(
            "AKTIF",
            "Data tersedia; tidak ada berita berdampak tinggi "
            "dalam jendela blokir",
        )

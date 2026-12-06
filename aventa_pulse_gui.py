"""
AVENTA PULSE - GUI (dark, gold accent)
======================================
Install  : pip install MetaTrader5 customtkinter
Jalankan : python aventa_pulse_gui.py
Catatan  : file ini harus satu folder dengan aventa_pulse.py (engine).
"""

import json
import math
import os
import queue
import subprocess
import sys
import tkinter as tk
from collections import deque
from dataclasses import asdict
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Literal

import customtkinter as ctk

import aventa_pulse as core
from aventa_pulse import CFG
from engines.app_paths import get_app_data_dir
from engines.performance_analytics_engine import export_performance_report

APP_NAME = "AVENTA"
APP_NAME2 = "PULSE"

# ---------- Palet warna ----------
BG = "#0A0D13"
PANEL = "#111620"
CARD = "#171D2B"
BORDER = "#242C40"
GRID = "#1B2234"
TEXT = "#E7EAF2"
MUTED = "#8691A8"
GOLD = "#D9B44A"
GOLD_DIM = "#241E10"
GREEN = "#2ECC8F"
RED = "#F0506E"
AMBER = "#F2B84B"
BLUE = "#5B93FF"
BLUE_DIM = "#121C33"

FONT = "Segoe UI"


def F(size=12, weight: Literal["normal", "bold"] = "normal"):
    return ctk.CTkFont(family=FONT, size=size, weight=weight)


# ---------- Definisi form pengaturan ----------
SETTINGS = [
    ("Umum", [
        ("symbol", "Simbol", "str"),
        ("magic", "Magic number", "int"),
        ("comment", "Komentar order", "str"),
        ("terminal_path", "Path terminal MT5", "str"),
        ("preserve_positions_on_start", "Lindungi posisi lama saat start", "bool"),
        ("allow_live_trading", "Izinkan akun REAL (dana nyata)", "bool"),
    ]),
    ("Ukuran posisi", [
        ("use_risk_pct", "Lot dari % equity", "bool"),
        ("fixed_lot", "Lot tetap", "float"),
        ("risk_pct", "Risiko % per trade", "float"),
    ]),
    ("Sinyal", [
        ("window_ticks", "Jumlah tick (window)", "int"),
        ("min_move_points", "Gerak minimum (pts)", "float"),
        ("min_tick_ratio", "Rasio tick minimum", "float"),
        ("max_spread_points", "Spread maksimum (pts)", "float"),
        ("max_spread_tp_ratio", "Spread maks. vs TP (0–0.99, 0=off)", "float"),
        ("spread_average_multiplier", "Batas dinamis vs spread rata-rata (>1)", "float"),
        ("spread_anomaly_ratio", "Rasio deteksi spread anomaly (>1)", "float"),
    ]),
    ("Adaptive Entry", [
        ("entry_min_score", "Skor entry minimum (0–100)", "float"),
        ("entry_min_momentum_confidence", "Confidence momentum minimum (0–100)", "float"),
        ("max_entry_extension_atr", "Jarak maksimum dari EMA cepat (x ATR, 0=off)", "float"),
        ("neutral_market_min_adx", "ADX min. saat EMA netral (0=off)", "float"),
        ("entry_min_adx", "ADX minimum entry (0=off)", "float"),
        ("blocked_market_conditions", "Kondisi pasar diblokir (pisah koma)", "str"),
        ("entry_weight_momentum", "Bobot Tick Momentum", "float"),
        ("entry_weight_trend", "Bobot Market Trend", "float"),
        ("entry_weight_structure", "Bobot Market Structure", "float"),
        ("entry_weight_volatility", "Bobot Volatility", "float"),
        ("entry_weight_confirmation", "Bobot Entry Confirmation", "float"),
    ]),
    ("Multi-Timeframe", [
        ("multi_timeframe_enabled",
         "Wajibkan konfirmasi M1/M5/M15 (data tidak valid = blokir entry)",
         "bool"),
    ]),
    ("Exit · ATR Dinamis", [
        ("atr_period", "ATR period", "int"),
        ("atr_timeframe", "Timeframe ATR", "timeframe"),
        ("sl_atr_multiplier", "SL ATR multiplier", "float"),
        ("tp_atr_multiplier", "TP ATR multiplier (min. RR 1:1.5)", "float"),
        ("be_atr_multiplier", "Break-even ATR multiplier", "float"),
        ("trailing_start_atr_multiplier", "Trailing start ATR multiplier", "float"),
        ("trailing_distance_atr_multiplier", "Trailing distance ATR multiplier", "float"),
        ("adaptive_exit_by_regime", "Aktifkan adaptive exit berdasarkan regime", "bool"),
        ("trend_exit_atr_factor", "Faktor ATR saat trend searah (x)", "float"),
        ("risk_exit_atr_factor", "Faktor ATR saat regime berisiko (x)", "float"),
        ("exit_on_opposite_signal", "Keluar saat sinyal berlawanan", "bool"),
        ("exit_on_reversal_warning", "Keluar saat reversal warning", "bool"),
        ("exit_on_momentum_weakening", "Keluar saat momentum melemah", "bool"),
        ("momentum_weakening_min_profit_atr", "Profit minimum exit momentum (x ATR)", "float"),
        ("partial_close_enabled", "Aktifkan partial close", "bool"),
        ("partial_close_trigger_atr", "Partial close mulai pada profit (x ATR)", "float"),
        ("partial_close_fraction", "Porsi volume partial close (0–1)", "float"),
        ("be_offset_points", "Break-even offset (pts)", "int"),
        ("trail_step_points", "Trailing step (pts)", "int"),
        ("max_hold_sec", "Tahan maksimum (detik)", "int"),
    ]),
    ("Risiko & eksekusi", [
        ("deviation_points", "Deviasi harga (pts)", "int"),
        ("slow_order_warn_sec", "Peringatan order lambat (dtk, 0=off)", "float"),
        ("slow_order_pause_sec", "Jeda entry setelah order lambat (dtk)", "float"),
        ("max_entry_slippage_atr", "Slippage entry maks. (x ATR, 0=off)", "float"),
        ("max_positions", "Posisi maksimum", "int"),
        ("max_positions_per_side", "Posisi maksimum per arah", "int"),
        ("min_entry_distance_atr", "Jarak min. entry searah (x ATR, 0=off)", "float"),
        ("cooldown_sec", "Cooldown entry (detik)", "float"),
        ("max_trades_per_hour", "Maks trade / jam", "int"),
        ("max_daily_loss", "Batas rugi harian (equity seluruh akun)", "float"),
        ("close_positions_on_daily_loss", "Tutup posisi saat batas harian", "bool"),
        ("max_floating_loss", "Batas floating legacy (fallback emergency)", "float"),
        ("scalp_max_floating_loss", "Batas floating loss SCALP (0=risiko SL)", "float"),
        ("trend_max_floating_loss", "Batas floating loss TREND (0=risiko SL)", "float"),
        ("global_emergency_floating_loss", "Batas emergency floating global (0=legacy)", "float"),
        ("close_positions_on_floating_loss", "Tutup posisi saat floating loss", "bool"),
        ("max_drawdown_pct", "Maximum drawdown % (0=off)", "float"),
        ("close_positions_on_drawdown", "Tutup posisi saat drawdown limit", "bool"),
        ("drawdown_from_high_watermark", "Drawdown dari high-water mark", "bool"),
        ("max_trades_per_day", "Maks trade / hari", "int"),
        ("max_margin_usage_pct", "Maks penggunaan margin %", "float"),
        ("min_margin_level_pct", "Margin level minimum %", "float"),
        ("max_portfolio_risk_pct", "Maks risiko total sampai SL % (0=off)", "float"),
        ("consecutive_loss_limit", "Loss berturut-turut sebelum cooldown (0=off)", "int"),
        ("consecutive_loss_cooldown_sec", "Cooldown setelah loss beruntun (dtk)", "float"),
        ("exposure_enabled", "Aktifkan exposure directional/currency/correlation", "bool"),
        ("max_directional_exposure_lots", "Maks exposure arah per side (lot, 0=off)", "float"),
        ("max_currency_exposure_lots", "Maks exposure mata uang (lot, 0=off)", "float"),
        ("max_correlated_exposure_lots", "Maks exposure terkorelasi (lot, 0=off)", "float"),
        ("close_all_profit", "Close All Profit/Basket (mata uang akun, 0=off)", "float"),
        ("session_start_hour", "Sesi mulai (jam server)", "int"),
        ("session_end_hour", "Sesi selesai (jam server)", "int"),
        ("broker_utc_offset_hours", "Offset UTC server broker (jam)", "float"),
    ]),
    ("News Intelligence", [
        ("news_filter_enabled", "Aktifkan filter berita berdampak tinggi", "bool"),
        ("news_data_required", "Blokir entry jika data berita unavailable", "bool"),
        ("news_pre_block_minutes", "Blokir sebelum berita (menit)", "int"),
        ("news_post_block_minutes", "Blokir sesudah berita (menit)", "int"),
        ("news_refresh_interval_sec", "Refresh kalender (detik, min 30)", "int"),
    ]),
    ("Hybrid", [
        ("hybrid_enabled", "Aktifkan mode Hybrid (profil TREND)", "bool"),
        ("hybrid_min_adx", "ADX minimum profil TREND", "float"),
        ("hybrid_sl_atr_multiplier", "SL profil TREND (x ATR, 0=SCALP)", "float"),
        ("hybrid_tp_atr_multiplier", "TP profil TREND (x ATR)", "float"),
        ("hybrid_max_hold_sec", "Hold maksimum profil TREND (detik)", "int"),
        ("hybrid_be_atr_multiplier", "Break-even TREND (x ATR)", "float"),
        ("hybrid_trailing_start_atr_multiplier", "Trailing mulai TREND (x ATR)", "float"),
        ("hybrid_trailing_distance_atr_multiplier", "Jarak trailing TREND (x ATR)", "float"),
        ("hybrid_max_trend_positions", "Posisi TREND maksimum", "int"),
        ("hybrid_exempt_from_basket", "Posisi TREND tidak ikut basket", "bool"),
    ]),
    ("Lanjutan", [
        ("progress_interval_sec", "Interval log PROGRESS (detik)", "float"),
        ("reconnect_interval_sec", "Interval reconnect MT5 (detik)", "float"),
        ("loop_sleep", "Jeda polling tick (detik)", "float"),
    ]),
]

STATUS_STYLE = {
    "STOPPED": ("●  BERHENTI", "#222A3C", MUTED),
    "CONNECTING": ("●  MENGHUBUNGKAN", "#3A3220", AMBER),
    "RUNNING": ("●  BERJALAN", "#10342A", GREEN),
    "STOPPING": ("●  MENGHENTIKAN", "#3A3220", AMBER),
    "HALTED": ("●  ENTRY DIHENTIKAN", "#3A1B24", RED),
    "ERROR": ("●  ERROR", "#3A1B24", RED),
}

ENGINE_STATUS_COLORS = {
    "ACTIVE": GREEN,
    "WAITING": MUTED,
    "BLOCKED": AMBER,
    "WARNING": AMBER,
    "ERROR": RED,
    "AKTIF": GREEN,
    "SIAP": BLUE,
    "MENUNGGU": MUTED,
    "DATA KURANG": AMBER,
    "TERHALANG": AMBER,
    "PERINGATAN": AMBER,
    "GANGGUAN": RED,
    "HALTED": RED,
    "NEWS DATA UNAVAILABLE": RED,
    "NONAKTIF": MUTED,
}

ENGINE_STATUS_LABELS = {
    "ACTIVE": "AKTIF",
    "WAITING": "MENUNGGU",
    "BLOCKED": "TERHALANG",
    "WARNING": "PERINGATAN",
    "ERROR": "ERROR",
    "SIAP": "AKTIF",
    "DATA KURANG": "MENUNGGU",
    "HALTED": "TERHALANG",
    "NEWS DATA UNAVAILABLE": "ERROR",
    "GANGGUAN": "ERROR",
    "DISABLED": "NONAKTIF",
}

ENGINE_CARDS = (
    ("market", "ENGINE 1 · MARKET REGIME"),
    ("spread", "ENGINE 2 · SPREAD INTELLIGENCE"),
    ("entry", "ENGINE 3 · ENTRY CONFIRMATION"),
    ("exit", "ENGINE 4 · EXIT INTELLIGENCE"),
    ("risk", "ENGINE 5 · RISK ALLOCATION"),
    ("false_breakout", "ENGINE 6 · FALSE BREAKOUT"),
    ("news", "ENGINE 7 · NEWS INTELLIGENCE"),
    ("analytics", "ENGINE 8 · PERFORMANCE INTELLIGENCE"),
    ("mtf", "ENGINE 9 · MULTI-TIMEFRAME"),
    ("exposure", "ENGINE 10 · EXPOSURE INTELLIGENCE"),
    ("execution", "ENGINE 11 · EXECUTION INTELLIGENCE"),
    ("central", "ENGINE 12 · CENTRAL DECISION"),
)


# =====================================================================
#  Widget kustom
# =====================================================================
class Kpi(ctk.CTkFrame):
    """Kartu angka besar di baris atas."""

    def __init__(self, master, title, with_bar=False):
        super().__init__(master, fg_color=PANEL, corner_radius=14,
                         border_width=1, border_color=BORDER)
        self.grid_columnconfigure(0, weight=1)
        self.title = ctk.CTkLabel(self, text=title, font=F(10, "bold"),
                                  text_color=MUTED, anchor="w")
        self.title.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 0))
        self.value = ctk.CTkLabel(self, text="—", font=F(25, "bold"),
                                  text_color=TEXT, anchor="w")
        self.value.grid(row=1, column=0, sticky="ew", padx=16, pady=(2, 0))
        self.sub = ctk.CTkLabel(self, text=" ", font=F(11),
                                text_color=MUTED, anchor="w")
        self.sub.grid(row=2, column=0, sticky="ew", padx=16,
                      pady=(0, 4 if with_bar else 14))
        self.bar = None
        if with_bar:
            self.bar = ctk.CTkProgressBar(self, height=6, corner_radius=3,
                                          fg_color=BORDER, progress_color=GREEN)
            self.bar.set(0)
            self.bar.grid(row=3, column=0, sticky="ew", padx=16, pady=(0, 14))

    def set(self, value=None, sub=None, color=None, title=None):
        if title is not None:
            self.title.configure(text=title)
        if value is not None:
            self.value.configure(text=value)
        if color is not None:
            self.value.configure(text_color=color)
        if sub is not None:
            self.sub.configure(text=sub)


class Sparkline(tk.Canvas):
    """Grafik garis ringan (tanpa matplotlib) dengan area gradasi flat."""

    def __init__(self, master, color, fill, fmt="{:.2f}", min_span=0.5,
                 maxlen=300):
        super().__init__(master, bg=PANEL, highlightthickness=0, bd=0)
        self.data = deque(maxlen=maxlen)
        self.color, self.fill, self.fmt, self.min_span = color, fill, fmt, min_span
        self.bind("<Configure>", lambda _: self.redraw())

    def clear(self):
        self.data.clear()
        self.redraw()

    def add(self, v: float):
        self.data.append(v)
        self.redraw()

    def redraw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 120 or h < 70:
            return
        L, R, T, B = 6, 78, 14, 14
        cw, ch = w - L - R, h - T - B
        for i in range(5):
            y = T + ch * i / 4
            self.create_line(L, y, L + cw, y, fill=GRID)
        n = len(self.data)
        if n < 2:
            self.create_text(L + cw / 2, T + ch / 2, text="menunggu data…",
                             fill=MUTED, font=(FONT, 11))
            return
        lo, hi = min(self.data), max(self.data)
        span = hi - lo
        if span < self.min_span:
            mid = (hi + lo) / 2
            lo, hi = mid - self.min_span / 2, mid + self.min_span / 2
            span = self.min_span
        else:
            lo -= span * 0.08
            hi += span * 0.08
            span = hi - lo
        pts = []
        for i, v in enumerate(self.data):
            pts += [L + cw * i / (n - 1), T + ch * (1 - (v - lo) / span)]
        self.create_polygon(pts + [L + cw, T + ch, L, T + ch],
                            fill=self.fill, outline="")
        self.create_line(pts, fill=self.color, width=2)
        ex, ey = pts[-2], pts[-1]
        self.create_oval(ex - 4, ey - 4, ex + 4, ey + 4, fill=self.color,
                         outline=PANEL, width=2)
        self.create_text(L + cw + 10, T, text=self.fmt.format(hi), anchor="w",
                         fill=MUTED, font=(FONT, 9))
        self.create_text(L + cw + 10, T + ch, text=self.fmt.format(lo),
                         anchor="w", fill=MUTED, font=(FONT, 9))
        self.create_text(L + cw + 10, min(max(ey, T + 14), T + ch - 14),
                         text=self.fmt.format(self.data[-1]), anchor="w",
                         fill=TEXT, font=(FONT, 10, "bold"))


# =====================================================================
#  Aplikasi utama
# =====================================================================
class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("dark")
        self.title("Aventa Pulse 3.0 · Tick Momentum Scalper")
        self.geometry("1340x840")
        self.minsize(1140, 740)
        self.configure(fg_color=BG)

        self.shared = core.SharedState()
        self.engine = None
        self._cycle = 0
        self._last_status = "STOPPED"
        self._locked = None
        self._closing = False

        self._style_tree()
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        self._build_header()
        self._build_kpis()
        self._build_tabs()
        self._build_footer()
        self._load_form()

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(250, self._refresh)

    # ------------------------------------------------------------ style
    def _style_tree(self):
        st = ttk.Style(self)
        st.theme_use("clam")
        st.configure("Pulse.Treeview", background=PANEL, fieldbackground=PANEL,
                     foreground=TEXT, rowheight=32, borderwidth=0,
                     font=(FONT, 10))
        st.configure("Pulse.Treeview.Heading", background=CARD,
                     foreground=MUTED, font=(FONT, 9, "bold"), relief="flat",
                     borderwidth=0, padding=(6, 8))
        st.map("Pulse.Treeview", background=[("selected", "#22304D")],
               foreground=[("selected", TEXT)])
        st.map("Pulse.Treeview.Heading", background=[("active", CARD)])
        st.layout("Pulse.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])

    # ----------------------------------------------------------- header
    def _build_header(self):
        hdr = ctk.CTkFrame(self, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", padx=24, pady=(18, 8))
        hdr.grid_columnconfigure(0, weight=1)

        brand = ctk.CTkFrame(hdr, fg_color="transparent")
        brand.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(brand, text=APP_NAME, font=F(26, "bold"),
                     text_color=GOLD).pack(side="left")
        ctk.CTkLabel(brand, text=" " + APP_NAME2, font=F(26, "bold"),
                     text_color=TEXT).pack(side="left")
        self.subtitle = ctk.CTkLabel(hdr, text="", font=F(12),
                                     text_color=MUTED, anchor="w")
        self.subtitle.grid(row=1, column=0, sticky="w")

        self.pill = ctk.CTkLabel(hdr, text="", font=F(12, "bold"),
                                 corner_radius=16, height=34, padx=18)
        self.pill.grid(row=0, column=1, rowspan=2, padx=(0, 14))

        self.btn_start = ctk.CTkButton(
            hdr, text="▶   Mulai", width=124, height=40, corner_radius=10,
            font=F(13, "bold"), fg_color=GREEN, hover_color="#27B07C",
            text_color="#06130E", command=self.on_start)
        self.btn_start.grid(row=0, column=2, rowspan=2, padx=(0, 10))
        self.btn_stop = ctk.CTkButton(
            hdr, text="■   Berhenti", width=124, height=40, corner_radius=10,
            font=F(13, "bold"), fg_color="transparent", border_width=1,
            border_color=RED, text_color=RED, hover_color="#2A1520",
            command=self.on_stop)
        self.btn_stop.grid(row=0, column=3, rowspan=2)
        self._hybrid_shown = None
        self.btn_hybrid = ctk.CTkButton(
            hdr, text="", width=150, height=40, corner_radius=10,
            font=F(13, "bold"), command=self.on_toggle_hybrid)
        self.btn_hybrid.grid(row=0, column=4, rowspan=2, padx=(10, 0))
        self.btn_reset_entry = ctk.CTkButton(
            hdr, text="Reset Entry", width=112, height=40, corner_radius=10,
            font=F(12, "bold"), fg_color="transparent", border_width=1,
            border_color=AMBER, text_color=AMBER, hover_color="#2A2618",
            command=self.on_reset_entry_halt)
        self.btn_reset_entry.grid(row=0, column=5, rowspan=2, padx=(10, 0))
        self._update_hybrid_button()

    # -------------------------------------------------------------- KPI
    def _build_kpis(self):
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.grid(row=1, column=0, sticky="ew", padx=16, pady=(4, 6))
        for i in range(5):
            row.grid_columnconfigure(i, weight=1, uniform="k")
        self.k_equity = Kpi(row, "EQUITY")
        self.k_float = Kpi(row, "FLOATING P/L")
        self.k_dd = Kpi(row, "RUGI HARIAN", with_bar=True)
        self.k_spread = Kpi(row, "SPREAD")
        self.k_price = Kpi(row, "BID")
        for i, k in enumerate((self.k_equity, self.k_float, self.k_dd,
                               self.k_spread, self.k_price)):
            k.grid(row=0, column=i, sticky="nsew", padx=8, pady=4)

    # ------------------------------------------------------------- tabs
    def _build_tabs(self):
        self.tabs = ctk.CTkTabview(
            self, fg_color="transparent", corner_radius=14,
            height=38,
            segmented_button_fg_color=PANEL,
            segmented_button_selected_color="#2B3552",
            segmented_button_selected_hover_color="#2B3552",
            segmented_button_unselected_color=PANEL,
            segmented_button_unselected_hover_color=CARD,
            segmented_button_font=F(11),
            text_color=TEXT, border_width=0)
        self.tabs.grid(row=2, column=0, sticky="nsew", padx=16, pady=(0, 4))
        for name in ("Dashboard", "Mesin & Analitik", "Pengaturan", "Log"):
            self.tabs.add(name)
            self.tabs.tab(name).grid_columnconfigure(0, weight=1)
            self.tabs.tab(name).grid_rowconfigure(0, weight=1)
        self._build_dashboard(self.tabs.tab("Dashboard"))
        self._build_engine_analytics(self.tabs.tab("Mesin & Analitik"))
        self._build_settings(self.tabs.tab("Pengaturan"))
        self._build_log(self.tabs.tab("Log"))

    def _panel(self, parent, title, row, col):
        p = ctk.CTkFrame(parent, fg_color=PANEL, corner_radius=14,
                         border_width=1, border_color=BORDER)
        p.grid(row=row, column=col, sticky="nsew", padx=8, pady=8)
        p.grid_columnconfigure(0, weight=1)
        p.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(p, text=title, font=F(10, "bold"), text_color=MUTED,
                     anchor="w").grid(row=0, column=0, sticky="w",
                                      padx=18, pady=(14, 6))
        return p

    # -------------------------------------------------------- dashboard
    def _build_dashboard(self, tab):
        # frame dalam tab Dashboard memakai grid sendiri
        inner = ctk.CTkFrame(tab, fg_color="transparent")
        inner.grid(row=0, column=0, sticky="nsew")
        inner.grid_columnconfigure(0, weight=3, uniform="d")
        inner.grid_columnconfigure(1, weight=2, uniform="d")
        inner.grid_rowconfigure(0, weight=3)
        inner.grid_rowconfigure(1, weight=2)

        # Grafik harga
        pc = self._panel(inner, "HARGA · MID TICK (± 1 MENIT)", 0, 0)
        self.price_chart = Sparkline(pc, GOLD, GOLD_DIM, min_span=0.5)
        self.price_chart.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))

        # Status mesin
        sp = self._panel(inner, "STATUS MESIN", 0, 1)
        box = ctk.CTkFrame(sp, fg_color="transparent")
        box.grid(row=1, column=0, sticky="nsew", padx=18, pady=(0, 14))
        box.grid_columnconfigure(1, weight=1)
        self.stat = {}
        rows = [("Akun", "acct"), ("Server", "server"), ("Sinyal", "signal"),
                ("Sesi", "session"), ("Entry", "entry"),
                ("Buffer tick", "ticks"), ("Trades / jam", "tph"),
                ("Posisi", "pos")]
        for r, (label, key) in enumerate(rows):
            ctk.CTkLabel(box, text=label, font=F(12), text_color=MUTED,
                         anchor="w").grid(row=r, column=0, sticky="w", pady=4)
            lbl = ctk.CTkLabel(box, text="—", font=F(12, "bold"),
                               text_color=TEXT, anchor="e", justify="right",
                               wraplength=230)
            lbl.grid(row=r, column=1, sticky="e", pady=4, padx=(10, 0))
            self.stat[key] = lbl

        # Posisi terbuka
        pp = self._panel(inner, "POSISI TERBUKA", 1, 0)
        ctk.CTkButton(pp, text="Tutup semua posisi bot", width=170, height=28,
                      corner_radius=8, font=F(11, "bold"), fg_color="transparent",
                      border_width=1, border_color=RED, text_color=RED,
                      hover_color="#2A1520", command=self.on_close_all
                      ).grid(row=0, column=1, padx=16, pady=(10, 4))
        cols = ("ticket", "side", "vol", "open", "sl", "tp", "pnl", "age", "lock",
                "prof")
        heads = ("Tiket", "Arah", "Lot", "Harga buka", "SL", "TP", "P/L",
                 "Durasi", "Proteksi", "Profil")
        widths = (90, 60, 55, 100, 90, 90, 80, 70, 90, 70)
        self.tree = ttk.Treeview(pp, columns=cols, show="headings",
                                 style="Pulse.Treeview", selectmode="browse")
        for c, h, w in zip(cols, heads, widths):
            self.tree.heading(c, text=h)
            self.tree.column(c, width=w, anchor="center", stretch=True)
        self.tree.tag_configure("win", foreground=GREEN)
        self.tree.tag_configure("loss", foreground=RED)
        self.tree.tag_configure("lock", foreground=MUTED)
        self.tree.grid(row=1, column=0, columnspan=2, sticky="nsew",
                       padx=12, pady=(0, 12))
        pp.grid_columnconfigure(1, weight=0)

        # Grafik equity
        ep = self._panel(inner, "EQUITY · ± 5 MENIT", 1, 1)
        self.equity_chart = Sparkline(ep, BLUE, BLUE_DIM, min_span=1.0, maxlen=300)
        self.equity_chart.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))

    def _build_engine_analytics(self, tab):
        scroll = ctk.CTkScrollableFrame(
            tab,
            fg_color="transparent",
        )
        scroll.grid(row=0, column=0, sticky="nsew")
        scroll.grid_rowconfigure(0, weight=3)
        scroll.grid_rowconfigure(1, weight=2)
        scroll.grid_columnconfigure(0, weight=1)
        inner = ctk.CTkFrame(scroll, fg_color="transparent")
        inner.grid(row=0, column=0, sticky="nsew")
        for col in range(3):
            inner.grid_columnconfigure(col, weight=1, uniform="engine")
        inner.grid_rowconfigure((0, 1, 2, 3), weight=1)

        self.engine_cards = {}
        for index, (key, title) in enumerate(ENGINE_CARDS):
            row, col = divmod(index, 3)
            card = ctk.CTkFrame(
                inner, fg_color=PANEL, corner_radius=14,
                border_width=1, border_color=BORDER,
            )
            card.grid(row=row, column=col, sticky="nsew", padx=8, pady=8)
            card.grid_columnconfigure(0, weight=1)
            card.grid_columnconfigure(1, weight=0)
            ctk.CTkLabel(
                card, text=title, font=F(10, "bold"), text_color=MUTED,
                anchor="w",
            ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 4))
            status = ctk.CTkLabel(
                card, text="MENUNGGU", font=F(10, "bold"),
                text_color=MUTED, fg_color=CARD, corner_radius=8,
                padx=8, pady=4,
            )
            status.grid(row=0, column=1, sticky="e", padx=12, pady=(10, 4))
            detail = ctk.CTkLabel(
                card, text="Menunggu data", font=F(11), text_color=TEXT,
                anchor="w", justify="left", wraplength=360,
            )
            detail.grid(
                row=1, column=0, columnspan=2, sticky="ew",
                padx=14, pady=(2, 12),
            )
            self.engine_cards[key] = {"status": status, "detail": detail}

        analytics = ctk.CTkFrame(
            scroll, fg_color=PANEL, corner_radius=14,
            border_width=1, border_color=BORDER,
        )
        analytics.grid(row=1, column=0, sticky="nsew", padx=8, pady=8)
        analytics.grid_columnconfigure(0, weight=1)
        analytics.grid_columnconfigure(1, weight=0)
        ctk.CTkLabel(
            analytics, text="RINGKASAN PERFORMA · SQLITE / DEAL MT5",
            font=F(10, "bold"), text_color=MUTED, anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=16, pady=(12, 4))
        export_buttons = ctk.CTkFrame(analytics, fg_color="transparent")
        export_buttons.grid(row=0, column=1, sticky="e", padx=12, pady=(8, 2))
        ctk.CTkButton(
            export_buttons, text="CSV", width=64, height=26,
            command=lambda: self._export_performance("csv"),
        ).pack(side="left", padx=3)
        ctk.CTkButton(
            export_buttons, text="JSON", width=64, height=26,
            command=lambda: self._export_performance("json"),
        ).pack(side="left", padx=3)
        metrics = ctk.CTkFrame(analytics, fg_color="transparent")
        metrics.grid(
            row=1, column=0, columnspan=2, sticky="nsew",
            padx=8, pady=(0, 4),
        )
        metric_titles = (
            ("closed_deals", "DEAL TUTUP"),
            ("net_profit", "NET P/L"),
            ("win_rate_pct", "WIN RATE"),
            ("profit_factor", "PROFIT FACTOR"),
            ("max_equity_drawdown_pct", "MAX EQUITY DD"),
        )
        for col in range(len(metric_titles)):
            metrics.grid_columnconfigure(col, weight=1, uniform="analytics")
        self.analytics_values = {}
        for col, (key, title) in enumerate(metric_titles):
            tile = ctk.CTkFrame(metrics, fg_color=CARD, corner_radius=10)
            tile.grid(row=0, column=col, sticky="nsew", padx=5, pady=4)
            ctk.CTkLabel(
                tile, text=title, font=F(9, "bold"), text_color=MUTED,
            ).pack(anchor="w", padx=10, pady=(8, 2))
            value = ctk.CTkLabel(
                tile, text="—", font=F(16, "bold"), text_color=TEXT,
            )
            value.pack(anchor="w", padx=10, pady=(0, 2))
            self.analytics_values[key] = value
        self.analytics_report_detail = ctk.CTkLabel(
            analytics, text="Menunggu ringkasan trade tertutup",
            font=F(10), text_color=MUTED, anchor="w",
        )
        self.analytics_report_detail.grid(
            row=2, column=0, columnspan=2, sticky="ew",
            padx=16, pady=(0, 10),
        )

    # --------------------------------------------------------- settings
    def _build_settings(self, tab):
        scroll = ctk.CTkScrollableFrame(tab, fg_color="transparent")
        scroll.grid(row=0, column=0, sticky="nsew")
        scroll.grid_columnconfigure((0, 1), weight=1, uniform="s")
        self.vars, self.widgets, self.kinds, self.labels = {}, {}, {}, {}

        for i, (title, items) in enumerate(SETTINGS):
            card = ctk.CTkFrame(scroll, fg_color=PANEL, corner_radius=14,
                                border_width=1, border_color=BORDER)
            card.grid(row=i // 2, column=i % 2, sticky="nsew", padx=8, pady=8)
            card.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(card, text=title.upper(), font=F(11, "bold"),
                         text_color=GOLD).grid(row=0, column=0, columnspan=2,
                                               sticky="w", padx=18, pady=(14, 6))
            for r, (key, label, kind) in enumerate(items, start=1):
                ctk.CTkLabel(card, text=label, font=F(12), text_color=TEXT,
                             anchor="w").grid(row=r, column=0, sticky="w",
                                              padx=(18, 8), pady=5)
                if kind == "bool":
                    var = tk.IntVar()
                    w = ctk.CTkSwitch(card, text="", variable=var, onvalue=1,
                                      offvalue=0, progress_color=GOLD, width=46)
                elif kind == "timeframe":
                    var = tk.StringVar(value="M1")
                    w = ctk.CTkOptionMenu(
                        card, variable=var, values=["M1", "M5", "M15"],
                        height=30, width=150, fg_color=CARD,
                        button_color=GOLD, button_hover_color="#C4A13F",
                        text_color=TEXT, dropdown_fg_color=PANEL,
                        dropdown_text_color=TEXT,
                    )
                else:
                    var = tk.StringVar()
                    w = ctk.CTkEntry(card, textvariable=var, height=30,
                                     width=280 if key == "terminal_path" else 150,
                                     fg_color=CARD, border_color=BORDER,
                                     text_color=TEXT,
                                     justify="left" if kind == "str" else "right")
                w.grid(row=r, column=1, sticky="e", padx=(8, 18), pady=5)
                self.vars[key], self.widgets[key] = var, w
                self.kinds[key], self.labels[key] = kind, label
            ctk.CTkFrame(card, fg_color="transparent", height=8).grid(
                row=len(items) + 1, column=0)

        bar = ctk.CTkFrame(tab, fg_color="transparent")
        bar.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        ctk.CTkButton(bar, text="Terapkan", width=120, height=36,
                      corner_radius=10, font=F(12, "bold"), fg_color=GOLD,
                      hover_color="#C4A13F", text_color="#1A1405",
                      command=self.on_apply).pack(side="left", padx=(8, 8))
        ctk.CTkButton(bar, text="Save As", width=110, height=36,
                      corner_radius=10, font=F(12, "bold"), fg_color=CARD,
                      hover_color=BORDER, text_color=TEXT,
                      command=self.on_save_as).pack(side="left", padx=(0, 8))
        ctk.CTkButton(bar, text="Buka file Konfigurasi", width=170, height=36,
                      corner_radius=10, font=F(12, "bold"), fg_color=CARD,
                      hover_color=BORDER, text_color=TEXT,
                      command=self.on_open_config).pack(side="left", padx=(0, 8))
        ctk.CTkButton(bar, text="Reset form ke default", width=170, height=36,
                      corner_radius=10, font=F(12), fg_color="transparent",
                      border_width=1, border_color=BORDER, text_color=MUTED,
                      hover_color=CARD, command=self.on_reset_form
                      ).pack(side="left")
        self.settings_msg = ctk.CTkLabel(bar, text="", font=F(12),
                                         text_color=GREEN)
        self.settings_msg.pack(side="left", padx=16)
        self.settings_hint = ctk.CTkLabel(
            bar, text="Simbol, magic, path terminal, jumlah tick & proteksi "
                      "terkunci saat bot berjalan.",
            font=F(11), text_color=MUTED)
        self.settings_hint.pack(side="right", padx=8)

    # ------------------------------------------------------- backtest tuner
    def _build_backtest_tuner(self, tab):
        tab.grid_rowconfigure(1, weight=1)

        title = ctk.CTkFrame(tab, height=60, fg_color=PANEL, corner_radius=14,
                             border_width=1, border_color=BORDER)
        title.grid_propagate(False)
        title.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 6))
        ctk.CTkLabel(
            title,
            text="Backtest & pencarian parameter",
            height=36,
            font=F(16, "bold"),
            text_color=TEXT,
        ).pack(side="left", padx=16, pady=8)
        ctk.CTkLabel(
            title,
            text="Mengambil tick historis MT5 lalu menjalankan",
            height=24,
            font=F(11),
            text_color=MUTED,
        ).pack(side="right", padx=16, pady=10)

        form = ctk.CTkFrame(tab, fg_color=PANEL, corner_radius=14,
                            border_width=1, border_color=BORDER)
        form.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))
        form.grid_columnconfigure(1, weight=1)

        self.backtest_symbol = ctk.StringVar(value=str(CFG.symbol))
        self.backtest_days = ctk.StringVar(value="30")
        self.backtest_terminal = ctk.StringVar(value=str(CFG.terminal_path))
        self._backtest_data_dir = get_app_data_dir()
        self._backtest_default_config = (
            self._backtest_data_dir / core.CONFIG_FILE.name
        )
        self.backtest_config = ctk.StringVar(
            value=str(self._backtest_default_config)
        )
        self.backtest_report = ctk.StringVar(
            value=str(self._backtest_data_dir / "backtest_results.csv")
        )

        fields = (
            ("Simbol", self.backtest_symbol),
            ("Hari histori", self.backtest_days),
            ("Path terminal MT5", self.backtest_terminal),
            ("File konfigurasi", self.backtest_config),
            ("File laporan CSV", self.backtest_report),
        )
        entries = {}
        for row, (label, variable) in enumerate(fields):
            ctk.CTkLabel(form, text=label, font=F(12),
                         text_color=MUTED, anchor="w").grid(
                             row=row, column=0, sticky="w",
                             padx=(16, 10), pady=8)
            entry = ctk.CTkEntry(form, textvariable=variable, height=34,
                                 fg_color=CARD, border_color=BORDER,
                                 text_color=TEXT, font=F(12))
            entry.grid(row=row, column=1, sticky="ew", padx=(0, 16), pady=8)
            entries[label] = entry

        browse = ctk.CTkButton(
            form, text="Cari...", width=90, height=34, corner_radius=8,
            fg_color=CARD, hover_color=BORDER, text_color=TEXT,
            command=lambda: self._browse_backtest_path(
                self.backtest_terminal,
                "Pilih terminal MT5",
                (("Terminal MT5", "*.exe"), ("Semua file", "*.*")),
            ),
        )
        browse.grid(row=2, column=2, padx=(0, 16), pady=8)

        config_browse = ctk.CTkButton(
            form, text="Cari...", width=90, height=34, corner_radius=8,
            fg_color=CARD, hover_color=BORDER, text_color=TEXT,
            command=lambda: self._browse_backtest_path(
                self.backtest_config,
                "Pilih file konfigurasi",
                (("File JSON", "*.json"), ("Semua file", "*.*")),
            ),
        )
        config_browse.grid(row=3, column=2, padx=(0, 16), pady=8)

        bar = ctk.CTkFrame(form, fg_color="transparent")
        bar.grid(row=5, column=0, columnspan=3, sticky="ew", padx=16, pady=(10, 16))
        ctk.CTkButton(
            bar, text="▶  Jalankan Backtest Tuner", width=210, height=40,
            corner_radius=10, font=F(13, "bold"), fg_color=GOLD,
            hover_color="#C4A13F", text_color="#1A1405",
            command=self._run_backtest_tuner,
        ).pack(side="left")
        ctk.CTkButton(
            bar, text="Buka laporan", width=130, height=40,
            corner_radius=10, font=F(12), fg_color=CARD,
            hover_color=BORDER, text_color=TEXT,
            command=self._open_backtest_report,
        ).pack(side="left", padx=8)

        self.backtest_status = ctk.CTkLabel(
            bar,
            text="Siap dijalankan. Proses akan dibuka pada jendela console terpisah.",
            font=F(11),
            text_color=MUTED,
        )
        self.backtest_status.pack(side="right")

    def _browse_backtest_path(self, variable, title, filetypes):
        filename = filedialog.askopenfilename(
            parent=self,
            title=title,
            filetypes=filetypes,
        )
        if filename:
            variable.set(filename)

    def _run_backtest_tuner(self):
        try:
            symbol = self.backtest_symbol.get().strip()
            days = int(self.backtest_days.get().strip())
            terminal = Path(self.backtest_terminal.get().strip())
            config = Path(self.backtest_config.get().strip())
            report = Path(self.backtest_report.get().strip())
        except (TypeError, ValueError):
            messagebox.showerror(
                "Backtest Tuner",
                "Hari histori harus berupa angka bulat.",
                parent=self,
            )
            return

        if not symbol:
            messagebox.showerror("Backtest Tuner", "Simbol tidak boleh kosong.",
                                 parent=self)
            return
        if days < 1:
            messagebox.showerror("Backtest Tuner", "Hari histori minimal 1.",
                                 parent=self)
            return
        if not terminal.is_file():
            messagebox.showerror(
                "Backtest Tuner",
                f"Terminal MT5 tidak ditemukan:\n{terminal}",
                parent=self,
            )
            return
        if not config.is_file() and (
                getattr(sys, "frozen", False)
                and config.resolve() == self._backtest_default_config.resolve()):
            try:
                config.parent.mkdir(parents=True, exist_ok=True)
                config.write_text(
                    json.dumps(asdict(CFG), indent=2, ensure_ascii=False),
                    encoding="utf-8",
                )
            except OSError as exc:
                messagebox.showerror(
                    "Backtest Tuner",
                    f"Konfigurasi backtest tidak dapat dibuat:\n{exc}",
                    parent=self,
                )
                return
        if not config.is_file():
            messagebox.showerror(
                "Backtest Tuner",
                f"File konfigurasi tidak ditemukan:\n{config}",
                parent=self,
            )
            return

        if getattr(sys, "frozen", False):
            executable = Path(sys.executable).resolve().parent / "BacktestTuner.exe"
            if not executable.is_file():
                messagebox.showerror(
                    "Backtest Tuner tidak ditemukan",
                    f"File BacktestTuner.exe tidak ditemukan:\n{executable}\n\n"
                    "Pastikan file tersebut berada di folder yang sama "
                    "dengan Aventa Pulse.",
                    parent=self,
                )
                return
            args = [str(executable)]
            working_directory = self._backtest_data_dir
        else:
            script = core.APP_DIR / "backtest_tuner.py"
            args = [sys.executable, "-u", str(script)]
            working_directory = core.APP_DIR

        args.extend([
            "--symbol", symbol,
            "--days", str(days),
            "--path", str(terminal.resolve()),
            "--config", str(config.resolve()),
            "--report", str(report.resolve()),
        ])
        if getattr(sys, "frozen", False):
            args.append("--pause-on-exit")
        kwargs = {
            "cwd": str(working_directory),
        }
        if os.name == "nt" and hasattr(subprocess, "CREATE_NEW_CONSOLE"):
            kwargs["creationflags"] = subprocess.CREATE_NEW_CONSOLE

        try:
            subprocess.Popen(args, **kwargs)
        except OSError as exc:
            messagebox.showerror(
                "Gagal menjalankan Backtest Tuner",
                str(exc),
                parent=self,
            )
            self.backtest_status.configure(
                text="Gagal dijalankan.",
                text_color=RED,
            )
            return

        self.backtest_status.configure(
            text=f"Backtest {symbol} dijalankan untuk {days} hari.",
            text_color=GREEN,
        )

    def _open_backtest_report(self):
        report = Path(self.backtest_report.get().strip())
        try:
            if report.exists():
                os.startfile(str(report))
            else:
                report.parent.mkdir(parents=True, exist_ok=True)
                os.startfile(str(report.parent))
        except OSError as exc:
            messagebox.showerror(
                "Gagal membuka laporan",
                str(exc),
                parent=self,
            )

    # --------------------------------------------------------------- log
    def _build_log(self, tab):
        tab.grid_rowconfigure(0, weight=0)
        tab.grid_rowconfigure(1, weight=0)
        tab.grid_rowconfigure(2, weight=1)
        bar = ctk.CTkFrame(tab, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", pady=(2, 8))
        self.show_progress = tk.IntVar(value=0)
        ctk.CTkSwitch(bar, text="Tampilkan baris PROGRESS", font=F(12),
                      variable=self.show_progress, onvalue=1, offvalue=0,
                      progress_color=GOLD).pack(side="left", padx=8)
        ctk.CTkButton(bar, text="Bersihkan", width=96, height=30,
                      corner_radius=8, font=F(12), fg_color=CARD,
                      hover_color=BORDER, text_color=TEXT,
                      command=self._clear_log).pack(side="right", padx=8)

        data_bar = ctk.CTkFrame(tab, fg_color="transparent")
        data_bar.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        ctk.CTkButton(
            data_bar, text="Buka Data Folder", width=140, height=30,
            corner_radius=8, font=F(11), fg_color=CARD,
            hover_color=BORDER, text_color=TEXT,
            command=self._open_data_folder,
        ).pack(side="left", padx=8)

        self.btn_ack_guard = ctk.CTkButton(
            bar, text="Konfirmasi verifikasi order", width=210, height=30,
            corner_radius=8, font=F(11, "bold"), fg_color="transparent",
            border_width=1, border_color=AMBER, text_color=AMBER,
            hover_color=GOLD_DIM, command=self.on_ack_execution_guard,
        )
        self.btn_ack_guard.pack(side="right", padx=(0, 8))
        self.btn_ack_guard.configure(state="disabled")
        self.log_box = ctk.CTkTextbox(
            tab, fg_color=PANEL, border_width=1, border_color=BORDER,
            corner_radius=12, text_color=TEXT, wrap="none",
            font=ctk.CTkFont(family="Consolas", size=12))
        self.log_box.grid(row=2, column=0, sticky="nsew", padx=8, pady=(0, 8))
        for tag, color in (("WARNING", AMBER), ("ERROR", RED), ("CRITICAL", RED),
                           ("OPEN", GREEN), ("CLOSE", BLUE), ("INFO", TEXT)):
            self.log_box.tag_config(tag, foreground=color)
        self.log_box.configure(state="disabled")

    def _clear_log(self):
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    def _open_data_folder(self):
        try:
            core.DATA_DIR.mkdir(parents=True, exist_ok=True)
            os.startfile(str(core.DATA_DIR))
        except OSError as exc:
            core.log.exception("Gagal membuka folder data aplikasi")
            messagebox.showerror(
                "Gagal membuka folder data",
                f"Folder data tidak dapat dibuka:\n{core.DATA_DIR}\n\n{exc}",
                parent=self,
            )

    def _drain_logs(self):
        items = []
        for _ in range(300):
            try:
                items.append(core.LOG_QUEUE.get_nowait())
            except queue.Empty:
                break
        if not items:
            return
        self.log_box.configure(state="normal")
        for level, text in items:
            if "PROGRESS" in text and not self.show_progress.get():
                continue
            tag = level
            if " | OPEN " in text:
                tag = "OPEN"
            elif " | CLOSE " in text:
                tag = "CLOSE"
            self.log_box.insert("end", text + "\n", tag)
        if int(self.log_box.index("end-1c").split(".")[0]) > 2500:
            self.log_box.delete("1.0", "600.0")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    # ------------------------------------------------------------ footer
    def _build_footer(self):
        ctk.CTkLabel(
            self, text="Akun REAL memerlukan izin eksplisit · Uji di akun DEMO "
                       "terlebih dulu · Trading mengandung "
                       "risiko kerugian · Menutup aplikasi tidak menutup posisi "
                       "yang sudah terbuka di broker.",
            font=F(10), text_color=MUTED).grid(row=3, column=0, pady=(2, 10))

    # ----------------------------------------------------- form handling
    def _load_form(self):
        for key, kind in self.kinds.items():
            val = getattr(CFG, key)
            if kind == "bool":
                self.vars[key].set(1 if val else 0)
            else:
                self.vars[key].set(str(val))

    def _read_form(self) -> dict:
        vals = {}
        for key, kind in self.kinds.items():
            label = self.labels[key]
            raw = self.vars[key].get()
            try:
                if kind == "bool":
                    vals[key] = bool(raw)
                elif kind == "timeframe":
                    vals[key] = str(raw).strip()
                elif kind == "str":
                    vals[key] = str(raw).strip()
                else:
                    num = float(str(raw).strip().replace(",", "."))
                    if kind == "int":
                        if num != int(num):
                            raise ValueError
                        vals[key] = int(num)
                    else:
                        vals[key] = num
            except (OverflowError, ValueError):
                raise ValueError(f"Nilai '{label}' tidak valid: {raw!r}")
        # validasi logika
        if not vals["symbol"]:
            raise ValueError("Simbol tidak boleh kosong")
        if vals["fixed_lot"] <= 0:
            raise ValueError("Lot tetap harus > 0")
        if vals["window_ticks"] < 2:
            raise ValueError("Jumlah tick (window) minimal 2")
        if (not math.isfinite(vals["min_move_points"])
                or vals["min_move_points"] < 0):
            raise ValueError("Gerak minimum harus berupa angka nol atau positif")
        if vals["max_positions"] < 1:
            raise ValueError("Posisi maksimum minimal 1")
        if not math.isfinite(vals["risk_pct"]) or not 0 < vals["risk_pct"] <= 100:
            raise ValueError("Persentase risiko harus di antara 0 dan 100")
        if vals["atr_period"] <= 0:
            raise ValueError("ATR period harus > 0")
        if vals["atr_timeframe"] not in ("M1", "M5", "M15"):
            raise ValueError("Timeframe ATR harus M1, M5, atau M15")
        atr_multipliers = (
            "sl_atr_multiplier", "tp_atr_multiplier", "be_atr_multiplier",
            "trailing_start_atr_multiplier",
            "trailing_distance_atr_multiplier",
        )
        if any(not math.isfinite(vals[key]) or vals[key] <= 0
               for key in atr_multipliers):
            raise ValueError("Semua ATR multiplier harus berupa angka positif")
        if (any(not math.isfinite(vals[key]) or not 0 < vals[key] <= 5
                for key in ("trend_exit_atr_factor", "risk_exit_atr_factor"))
                or not math.isfinite(vals["momentum_weakening_min_profit_atr"])
                or vals["momentum_weakening_min_profit_atr"] < 0
                or not math.isfinite(vals["partial_close_trigger_atr"])
                or vals["partial_close_trigger_atr"] <= 0
                or not math.isfinite(vals["partial_close_fraction"])
                or not 0 < vals["partial_close_fraction"] < 1):
            raise ValueError("Pengaturan adaptive exit atau partial close tidak valid")
        if (not math.isfinite(vals["entry_min_score"])
                or not 0 < vals["entry_min_score"] <= 100):
            raise ValueError("Skor entry minimum harus di antara 0 dan 100")
        if (not math.isfinite(vals["entry_min_momentum_confidence"])
                or not 0 <= vals["entry_min_momentum_confidence"] <= 100):
            raise ValueError("Confidence momentum minimum harus di antara 0 dan 100")
        if (not math.isfinite(vals["max_entry_extension_atr"])
                or vals["max_entry_extension_atr"] < 0):
            raise ValueError("Jarak entry maksimum harus >= 0 ATR")
        entry_weights = (
            "entry_weight_momentum", "entry_weight_trend",
            "entry_weight_structure", "entry_weight_volatility",
            "entry_weight_confirmation",
        )
        if any(not math.isfinite(vals[key]) or vals[key] <= 0
               for key in entry_weights):
            raise ValueError("Semua bobot Adaptive Entry harus lebih besar dari nol")
        if not (0.5 < vals["min_tick_ratio"] <= 1.0):
            raise ValueError("Rasio tick minimum harus di antara 0.5 dan 1.0")
        if not (0 <= vals["session_start_hour"] < vals["session_end_hour"] <= 24):
            raise ValueError("Jam sesi harus 0 ≤ mulai < selesai ≤ 24")
        if (not math.isfinite(vals["broker_utc_offset_hours"])
                or not -12 <= vals["broker_utc_offset_hours"] <= 14):
            raise ValueError("Offset UTC broker harus di antara -12 dan +14 jam")
        if vals["loop_sleep"] < 0 or vals["progress_interval_sec"] <= 0:
            raise ValueError("Interval/jeda tidak boleh negatif")
        if vals["close_all_profit"] < 0:
            raise ValueError("Close All Profit Basket tidak boleh negatif")
        if (not math.isfinite(vals["max_daily_loss"])
                or vals["max_daily_loss"] <= 0
                or not math.isfinite(vals["max_floating_loss"])
                or vals["max_floating_loss"] < 0
                or not math.isfinite(vals["max_drawdown_pct"])
                or vals["max_drawdown_pct"] < 0):
            raise ValueError("Batas rugi/drawdown harus positif atau nol untuk nonaktif")
        if vals["max_trades_per_day"] < 1:
            raise ValueError("Maksimum transaksi harian minimal 1")
        if (not math.isfinite(vals["max_margin_usage_pct"])
                or not 0 < vals["max_margin_usage_pct"] <= 100
                or not math.isfinite(vals["min_margin_level_pct"])
                or vals["min_margin_level_pct"] <= 0):
            raise ValueError("Pengaturan margin harus positif dan valid")
        if (not math.isfinite(vals["max_portfolio_risk_pct"])
                or not 0 <= vals["max_portfolio_risk_pct"] <= 100
                or vals["consecutive_loss_limit"] < 0
                or not math.isfinite(vals["consecutive_loss_cooldown_sec"])
                or vals["consecutive_loss_cooldown_sec"] <= 0):
            raise ValueError("Batas exposure atau consecutive loss tidak valid")
        if (not isinstance(vals["exposure_enabled"], bool)
                or any(not math.isfinite(vals[key]) or vals[key] < 0
                       for key in (
                           "max_directional_exposure_lots",
                           "max_currency_exposure_lots",
                           "max_correlated_exposure_lots",
                       ))):
            raise ValueError("Pengaturan exposure intelligence tidak valid")
        if (vals["news_data_required"] and not vals["news_filter_enabled"]
                or not 0 <= vals["news_pre_block_minutes"] <= 1440
                or not 0 <= vals["news_post_block_minutes"] <= 1440
                or not 30 <= vals["news_refresh_interval_sec"] <= 3600):
            raise ValueError("Pengaturan News Intelligence tidak valid")
        if vals["be_offset_points"] < 0 or vals["trail_step_points"] < 0:
            raise ValueError("Offset break-even dan trailing step tidak boleh negatif")
        if (not math.isfinite(vals["loop_sleep"])
                or vals["loop_sleep"] < 0
                or not math.isfinite(vals["progress_interval_sec"])
                or vals["progress_interval_sec"] <= 0
                or not math.isfinite(vals["reconnect_interval_sec"])
                or vals["reconnect_interval_sec"] <= 0):
            raise ValueError("Interval/jeda harus valid dan reconnect > 0")
        candidate = core.Config()
        for key, value in vals.items():
            setattr(candidate, key, value)
        core._validate_engine_settings(candidate)
        return vals

    def apply_settings(self) -> bool:
        try:
            vals = self._read_form()
        except ValueError as exc:
            messagebox.showerror("Pengaturan tidak valid", str(exc))
            return False
        running = self._alive()
        for k, v in vals.items():
            if running and k in core.LOCKED_WHEN_RUNNING:
                continue
            setattr(CFG, k, v)
        return True

    def _flash(self, text, color=GREEN):
        self.settings_msg.configure(text=text, text_color=color)
        self.after(3000, lambda: self.settings_msg.configure(text=""))

    def _update_hybrid_button(self):
        on = bool(CFG.hybrid_enabled)
        if on == self._hybrid_shown:
            return
        self._hybrid_shown = on
        if on:
            self.btn_hybrid.configure(
                text="⚡  Hybrid: ON", fg_color=GOLD, hover_color=GOLD_DIM,
                text_color="#1A1405", border_width=0)
        else:
            self.btn_hybrid.configure(
                text="Hybrid: OFF", fg_color="transparent", border_width=1,
                border_color=MUTED, text_color=MUTED, hover_color=BORDER)

    def on_toggle_hybrid(self):
        new_value = not CFG.hybrid_enabled
        CFG.hybrid_enabled = new_value
        var = self.vars.get("hybrid_enabled")
        if var is not None:
            var.set(1 if new_value else 0)
        core.log.info(
            "Mode HYBRID %s (berlaku untuk entry baru; posisi terbuka "
            "mempertahankan profilnya)", "AKTIF" if new_value else "NONAKTIF")
        try:
            core.save_config(CFG)
        except (OSError, TypeError, ValueError) as exc:
            core.log.exception("Gagal menyimpan konfigurasi GUI")
            messagebox.showwarning(
                "Hybrid berubah, tetapi tidak tersimpan",
                f"Status berlaku sekarang tetapi tidak tersimpan ke file: {exc}")
        self._update_hybrid_button()

    def on_apply(self):
        if self.apply_settings():
            self._flash("✓ Pengaturan diterapkan")

    def on_save_as(self):
        filename = filedialog.asksaveasfilename(
            parent=self,
            title="Save As",
            defaultextension=".json",
            initialfile="aventa_pulse_config.json",
            filetypes=(("File konfigurasi JSON", "*.json"), ("Semua file", "*.*")),
        )
        if not filename:
            return
        try:
            vals = self._read_form()
            Path(filename).write_text(
                json.dumps(vals, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except (OSError, TypeError, ValueError) as exc:
            core.log.exception("Gagal menyimpan konfigurasi GUI")
            messagebox.showerror(
                "Gagal menyimpan pengaturan",
                f"Konfigurasi tidak tersimpan: {exc}",
                parent=self,
            )
            return
        self._flash(f"✓ Konfigurasi disimpan: {Path(filename).name}")

    def on_open_config(self):
        filename = filedialog.askopenfilename(
            parent=self,
            title="Buka file Konfigurasi",
            filetypes=(("File konfigurasi JSON", "*.json"), ("Semua file", "*.*")),
        )
        if not filename:
            return
        try:
            data = json.loads(Path(filename).read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("File konfigurasi harus berisi object JSON")

            candidate = core.Config()
            for key, raw in data.items():
                kind = self.kinds.get(key)
                if kind is None:
                    continue
                if kind == "bool":
                    if isinstance(raw, bool):
                        value = raw
                    elif isinstance(raw, int) and raw in (0, 1):
                        value = bool(raw)
                    elif isinstance(raw, str) and raw.strip().lower() in (
                            "true", "1", "yes", "on"):
                        value = True
                    elif isinstance(raw, str) and raw.strip().lower() in (
                            "false", "0", "no", "off"):
                        value = False
                    else:
                        raise ValueError(f"Nilai '{self.labels[key]}' tidak valid")
                elif kind == "int":
                    if isinstance(raw, bool):
                        raise ValueError(f"Nilai '{self.labels[key]}' tidak valid")
                    value = int(raw)
                    if isinstance(raw, float) and not raw.is_integer():
                        raise ValueError(
                            f"Nilai '{self.labels[key]}' tidak boleh pecahan"
                        )
                elif kind == "float":
                    if isinstance(raw, bool):
                        raise ValueError(f"Nilai '{self.labels[key]}' tidak valid")
                    value = float(raw)
                    if not math.isfinite(value):
                        raise ValueError(
                            f"Nilai '{self.labels[key]}' harus berupa angka finite"
                        )
                elif isinstance(raw, str):
                    value = raw
                else:
                    raise ValueError(f"Nilai '{self.labels[key]}' harus berupa teks")
                setattr(candidate, key, value)

            core._validate_engine_settings(candidate)
        except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
            core.log.exception("Gagal memuat konfigurasi GUI")
            messagebox.showerror(
                "Gagal membuka konfigurasi",
                f"Konfigurasi tidak dapat dimuat:\n{exc}",
                parent=self,
            )
            return

        for key, kind in self.kinds.items():
            value = getattr(candidate, key)
            self.vars[key].set(1 if kind == "bool" and value else
                               0 if kind == "bool" else str(value))
        self._flash("✓ Konfigurasi dimuat ke form; tekan Terapkan untuk mengaktifkan")

    def on_reset_form(self):
        d = core.Config()
        for key, kind in self.kinds.items():
            val = getattr(d, key)
            if kind == "bool":
                self.vars[key].set(1 if val else 0)
            else:
                self.vars[key].set(str(val))
        self._flash("Form dikembalikan ke default (tekan Terapkan)", AMBER)

    # --------------------------------------------------------- aksi bot
    def _alive(self) -> bool:
        return self.engine is not None and self.engine.is_alive()

    def on_start(self):
        if self._closing or self._alive():
            return
        if not self.apply_settings():
            return
        core.LIVE_ACCOUNT_AUTHORIZATION = None
        if CFG.allow_live_trading and not core.LIVE_TRADING_STARTUP_AUTHORIZED:
            try:
                identity = core.inspect_account_identity()
            except (OSError, RuntimeError) as exc:
                core.log.exception("Gagal memeriksa identitas akun REAL")
                messagebox.showerror(
                    "Tidak dapat memverifikasi akun",
                    f"Akun dan server tidak dapat diperiksa:\n{exc}",
                    parent=self,
                )
                return
            if identity["mode"] == "REAL":
                prompt = (
                    "Akun REAL dapat menimbulkan kerugian uang nyata.\n\n"
                    f"Login: {identity['login']}\n"
                    f"Server: {identity['server']}\n"
                    f"Symbol: {identity['symbol']}\n\n"
                    "Bot akan mengirim order ke akun tersebut. Lanjutkan?"
                )
                if not messagebox.askyesno(
                        "Konfirmasi akun REAL", prompt, parent=self):
                    return
                try:
                    core.authorize_live_account(identity)
                except ValueError as exc:
                    messagebox.showerror(
                        "Otorisasi akun ditolak", str(exc), parent=self
                    )
                    return
            elif identity["mode"] != "DEMO":
                messagebox.showerror(
                    "Mode akun tidak dikenal",
                    "Mode akun MT5 tidak dapat diverifikasi. Bot tidak dijalankan.",
                    parent=self,
                )
                return
        self.shared.reset()
        self.price_chart.clear()
        self.equity_chart.clear()
        self.engine = core.PulseEngine(self.shared)
        self.engine.start()

    def on_stop(self):
        engine = self.engine
        if engine is not None and engine.is_alive():
            engine.stop_evt.set()
            self.shared.publish(status="STOPPING")
            core.log.info("Permintaan stop diterima; menunggu engine berhenti")
            self.btn_stop.configure(state="disabled")

    def on_reset_entry_halt(self):
        engine = self.engine
        if (engine is None or not engine.is_alive()
                or self.shared.snapshot().get("status") != "HALTED"):
            return
        if not messagebox.askyesno(
                "Reset penghentian entry",
                "Reset hanya menghapus penghentian sementara karena floating "
                "loss setelah semua batas risiko pulih. Jika batas masih "
                "terlampaui, entry tetap dihentikan.\n\nLanjutkan? ",
                parent=self):
            return
        self.shared.cmds.put("reset_risk_halt")
        core.log.info("Permintaan Reset Entry diterima")

    def on_close_all(self):
        engine = self.engine
        if (engine is None or not engine.is_alive() or engine.stop_evt.is_set()):
            messagebox.showinfo("Bot belum berjalan",
                                "Engine tidak tersedia atau sedang berhenti.")
            return
        if messagebox.askyesno(
                "Tutup semua posisi",
                "Tutup semua posisi yang dibuka bot ini?\n"
                "(Posisi lama yang dilindungi tidak disentuh.)"):
            self.shared.cmds.put("close_all")

    def on_ack_execution_guard(self):
        guard = core.execution_guard_status()
        if guard is None:
            messagebox.showinfo("Tidak ada guard", "Tidak ada order ambigu yang perlu dikonfirmasi.")
            return
        if not messagebox.askyesno(
                "Verifikasi order ambigu",
                "Pastikan Anda sudah memeriksa posisi terbuka dan riwayat transaksi "
                "di terminal MT5 pada akun yang sedang digunakan.\n\n"
                "Hapus guard agar entry baru dapat diizinkan?"):
            return
        if self._alive():
            self.shared.cmds.put("ack_execution_guard")
        else:
            core.clear_execution_guard()
            self.shared.publish(execution_guard_reason="")
        self._flash("Konfirmasi guard dikirim", AMBER)

    def on_close(self):
        if self._closing:
            return
        engine = self.engine
        if engine is not None and engine.is_alive():
            if not messagebox.askyesno(
                    "Keluar",
                    "Bot masih berjalan. Hentikan bot dan keluar?\n\n"
                    "Posisi yang sudah terbuka tetap ada di broker "
                    "(SL/TP tetap berlaku)."):
                return
            engine.stop_evt.set()
            self.shared.publish(status="STOPPING")
            core.log.info("Aplikasi menunggu engine dan MT5 shutdown selesai")
            self._closing = True
            self.after(100, self._finish_close)
            return
        self.destroy()

    def _finish_close(self):
        engine = self.engine
        if engine is not None and engine.is_alive():
            self.after(100, self._finish_close)
            return
        if engine is not None:
            engine.join()
        self.destroy()

    # ---------------------------------------------------------- refresh
    def _sync_controls(self, alive: bool):
        self._update_hybrid_button()
        self.btn_start.configure(state="disabled" if alive else "normal")
        engine = self.engine
        if alive and engine is not None:
            if engine.stop_evt.is_set():
                self.btn_stop.configure(state="disabled")
            else:
                self.btn_stop.configure(state="normal")
        else:
            self.btn_stop.configure(state="disabled")
        if self._locked != alive:
            self._locked = alive
            for key in core.LOCKED_WHEN_RUNNING:
                if key in self.widgets:
                    self.widgets[key].configure(
                        state="disabled" if alive else "normal")

    def _refresh(self):
        try:
            self._cycle += 1
            self._drain_logs()
            s = self.shared.snapshot()
            alive = self._alive()
            engine = self.engine
            status = s["status"]
            if alive and engine is not None and engine.stop_evt.is_set():
                status = "STOPPING"
            elif (not alive and status == "HALTED"
                    and s.get("execution_guard_reason")):
                status = "HALTED"
            elif not alive and status in ("RUNNING", "CONNECTING", "HALTED"):
                status = "STOPPED"
            self._sync_controls(alive)
            self.btn_ack_guard.configure(
                state=("normal" if core.execution_guard_status() else "disabled")
            )
            self.btn_reset_entry.configure(
                state=("normal" if alive and status == "HALTED" else "disabled")
            )

            text, bg, fg = STATUS_STYLE[status]
            self.pill.configure(text=text, fg_color=bg, text_color=fg)
            if status == "ERROR" and self._last_status != "ERROR":
                self.tabs.set("Log")
            self._last_status = status

            sym = s["symbol"] if alive or s["bid"] else CFG.symbol
            self.subtitle.configure(text=f"Tick Momentum Scalper  ·  {sym}")

            d = s["digits"]
            has = s["bid"] > 0
            # --- KPI
            if s["equity"]:
                self.k_equity.set(f"{s['equity']:,.2f}",
                                  f"balance {s['balance']:,.2f}")
            fl = s["floating"]
            self.k_float.set(f"{fl:+,.2f}", "posisi terbuka bot",
                             GREEN if fl > 0 else RED if fl < 0 else TEXT)
            mx = CFG.max_daily_loss
            dd = max(s["dd"], 0.0)
            frac = min(1.0, dd / mx) if mx > 0 else 0.0
            col = GREEN if frac < 0.5 else AMBER if frac < 0.8 else RED
            self.k_dd.set(f"{dd:,.2f}",
                          f"batas {mx:,.2f}  ·  awal {s['start_equity']:,.2f}",
                          col)
            if self.k_dd.bar is not None:
                self.k_dd.bar.set(frac)
                self.k_dd.bar.configure(progress_color=col)
            if has:
                over = s["spread"] > CFG.max_spread_points
                self.k_spread.set(f"{s['spread']:.0f} pts",
                                  f"maks {CFG.max_spread_points:.0f} pts",
                                  RED if over else TEXT)
                self.k_price.set(f"{s['bid']:.{d}f}", f"ask {s['ask']:.{d}f}",
                                 GOLD, title=f"{sym} · BID")

            # --- grafik
            if alive and has:
                self.price_chart.fmt = "{:." + str(d) + "f}"
                self.price_chart.add((s["bid"] + s["ask"]) / 2.0)
                if self._cycle % 4 == 0 and s["equity"]:
                    self.equity_chart.add(s["equity"])

            # --- status mesin
            self.stat["acct"].configure(
                text=str(s["login"]) if s["login"] else "—")
            self.stat["server"].configure(text=s["server"])
            sg = s["signal"]
            self.stat["signal"].configure(
                text=sg, text_color=GREEN if sg == "BUY" else RED if sg == "SELL" else MUTED)
            self.stat["session"].configure(
                text=f"{'aktif' if s['session'] else 'tutup'} · "
                     f"{s.get('broker_time', '-')} server",
                text_color=GREEN if s["session"] else MUTED)
            es = s["entry_status"]
            self.stat["entry"].configure(
                text=es, text_color=AMBER if es.startswith("DIBLOKIR")
                else GREEN if es.startswith("ORDER") and "berhasil" in es
                else RED if es.startswith("ORDER") else MUTED)
            self.stat["ticks"].configure(text=f"{s['ticks']} / {CFG.window_ticks}")
            self.stat["tph"].configure(
                text=f"{s['trades_hour']} / {CFG.max_trades_per_hour}")
            self.stat["pos"].configure(
                text=f"{len(s['positions'])} / {CFG.max_positions}")

            self._update_engine_analytics(s)
            self._update_positions(s["positions"], d)
        except Exception:
            core.log.exception("Kesalahan di GUI refresh")
        finally:
            if not self._closing:
                self.after(200, self._refresh)

    def _update_engine_analytics(self, state):
        positions = state.get("positions", [])
        be_active = sum(bool(row.get("break_even_active")) for row in positions)
        trailing_active = sum(bool(row.get("trailing_active")) for row in positions)
        daily_loss = float(state.get("daily_loss", 0.0) or 0.0)
        floating_loss = float(state.get("floating_loss", 0.0) or 0.0)
        drawdown_pct = float(state.get("drawdown_pct", 0.0) or 0.0)
        margin_usage = float(state.get("margin_usage_pct", 0.0) or 0.0)
        margin_level = float(state.get("margin_level_pct", 0.0) or 0.0)
        performance = state.get("performance") or {}
        closed_deals = int(performance.get("closed_deals", 0) or 0)
        net_profit = float(performance.get("net_profit", 0.0) or 0.0)
        win_rate = float(performance.get("win_rate_pct", 0.0) or 0.0)
        max_drawdown = float(
            performance.get("max_equity_drawdown_pct", 0.0) or 0.0
        )
        profit_factor = performance.get("profit_factor")
        if profit_factor is not None:
            profit_factor = float(profit_factor)
        risk_reasons = ", ".join(state.get("risk_reasons", []))
        risk_reason_detail = f" · {risk_reasons}" if risk_reasons else ""
        entry_stages = state.get("entry_stages") or {}
        passed_stages = sum(
            stage.get("status") in ("PASS", "READY")
            for stage in entry_stages.values()
        )
        entry_pipeline = (
            f" · alur {passed_stages}/{len(entry_stages)}"
            if entry_stages else ""
        )
        entry_decision = state.get("entry_decision", "WAITING")
        entry_decision_label = {
            "READY": "SIAP",
            "BLOCKED": "TERHALANG",
            "WAITING": "MENUNGGU",
        }.get(entry_decision, entry_decision)

        details = {
            "market": (
                f"{state.get('market_regime', state.get('market_condition', 'NO_DATA'))} · "
                f"confidence {float(state.get('market_confidence', 0.0)):.0f}% · "
                f"ADX {float(state.get('trend_strength', 0.0)):.1f} · "
                f"{state.get('market_reason', '-')}"
            ),
            "spread": (
                f"{float(state.get('spread', 0.0)):.1f} pts · "
                f"rata-rata {float(state.get('spread_average', 0.0)):.1f} / "
                f"maks {float(state.get('spread_maximum', 0.0)):.1f} pts · "
                f"rasio TP {float(state.get('spread_tp_ratio', 0.0)) * 100:.1f}% · "
                f"{state.get('spread_reason', '-')}"
            ),
            "entry": (
                f"{state.get('entry_action', 'WAIT')} · {entry_decision_label} · "
                f"{state.get('momentum_direction', 'NEUTRAL')}/"
                f"{state.get('momentum_strength', 'WEAK')} · "
                f"score {float(state.get('entry_score', 0.0)):.1f} · "
                f"profil {state.get('active_strategy_profile', 'SCALP')} · "
                f"{state.get('entry_reason', '-')}{entry_pipeline}"
            ),
            "exit": (
                f"{len(positions)} posisi · BE aktif {be_active} · "
                f"trailing aktif {trailing_active} · "
                f"TREND {sum(r.get('profile') == 'TREND' for r in positions)}"
            ),
            "risk": (
                f"daily {daily_loss:,.2f}/{CFG.max_daily_loss:,.2f} · "
                f"floating {floating_loss:,.2f} · DD {drawdown_pct:.2f}% · "
                f"margin {margin_usage:.1f}% / level {margin_level:.1f}% · "
                f"trade {state.get('trades_day', 0)}/{CFG.max_trades_per_day}"
                f"{risk_reason_detail}"
            ),
            "false_breakout": (
                f"{'Terdeteksi' if state.get('false_breakout') else 'Tidak terdeteksi'} · "
                f"confidence {float(state.get('false_breakout_confidence', 0.0)):.0f}% · "
                f"{state.get('false_breakout_reason', '-')}"
            ),
            "analytics": (
                f"{closed_deals} deal tutup · net {net_profit:+,.2f} · "
                f"win {win_rate:.1f}% · PF "
                f"{profit_factor:.2f}" if profit_factor is not None
                else f"{closed_deals} deal tutup · net {net_profit:+,.2f} · "
                     f"win {win_rate:.1f}% · PF —"
            ) + (
                f" · Learning {state.get('learning_status', 'WAITING')} "
                f"{float(state.get('learning_confidence', 0.0)):,.0f}% "
                f"v{state.get('learning_version', 'baseline')} · "
                f"{state.get('learning_reason', '-')}"
            ),
            "news": (
                f"{state.get('news_detail', 'Menunggu data kalender')} · "
                f"filter {'aktif' if CFG.news_filter_enabled else 'nonaktif'}"
            ),
            "mtf": (
                f"{state.get('multi_timeframe_status', 'WAITING')} · "
                f"{state.get('multi_timeframe_reason', '-')}"
            ),
            "exposure": (
                f"{state.get('exposure_status', 'DISABLED')} · "
                f"gross {float(state.get('exposure_gross_lots', 0.0)):,.2f} lot · "
                f"{state.get('exposure_reason', '-')}"
            ),
            "execution": (
                f"{state.get('execution_status', 'WAITING')} · "
                f"{int(state.get('execution_records', 0))} rekaman · "
                f"{state.get('execution_reason', '-')}"
            ),
            "central": (
                f"{state.get('central_action', 'WAIT')} · "
                f"confidence {float(state.get('central_confidence', 0.0)):,.0f}% · "
                f"{state.get('central_reason', '-')}"
            ),
        }
        statuses = state.get("engine_status", {})
        for key, widgets in self.engine_cards.items():
            status = statuses.get(key, "MENUNGGU")
            status_label = ENGINE_STATUS_LABELS.get(status, status)
            widgets["status"].configure(
                text=status_label,
                text_color=ENGINE_STATUS_COLORS.get(status, MUTED),
            )
            widgets["detail"].configure(text=details[key])

        self.analytics_values["closed_deals"].configure(text=str(closed_deals))
        self.analytics_values["net_profit"].configure(
            text=f"{net_profit:+,.2f}",
            text_color=GREEN if net_profit > 0 else RED if net_profit < 0 else TEXT,
        )
        self.analytics_values["win_rate_pct"].configure(text=f"{win_rate:.1f}%")
        self.analytics_values["profit_factor"].configure(
            text=f"{profit_factor:.2f}" if profit_factor is not None else "—"
        )
        self.analytics_values["max_equity_drawdown_pct"].configure(
            text=f"{max_drawdown:.2f}%"
        )
        report_summary = (
            (state.get("performance_report") or {}).get("summary") or {}
        )
        if report_summary:
            average_profit = report_summary.get("average_profit")
            average_loss = report_summary.get("average_loss")
            average_profit_text = (
                f"{average_profit:+,.2f}" if average_profit is not None else "—"
            )
            average_loss_text = (
                f"{average_loss:+,.2f}" if average_loss is not None else "—"
            )
            self.analytics_report_detail.configure(
                text=(
                    f"{report_summary.get('trade_count', 0)} trade selesai · "
                    f"expectancy {report_summary.get('expected_payoff', 0.0):+,.2f} · "
                    f"avg win/loss {average_profit_text}/{average_loss_text} · "
                    f"streak {report_summary.get('consecutive_wins', 0)}W/"
                    f"{report_summary.get('consecutive_losses', 0)}L"
                )
            )

    def _export_performance(self, file_format):
        report = self.shared.snapshot().get("performance_report") or {}
        if not report.get("summary"):
            messagebox.showwarning(
                "Laporan belum tersedia",
                "Belum ada laporan performa untuk diekspor.",
                parent=self,
            )
            return
        filename = filedialog.asksaveasfilename(
            parent=self,
            title="Ekspor laporan performa",
            defaultextension=f".{file_format}",
            initialfile=f"aventa_pulse_performance.{file_format}",
            filetypes=[
                (f"{file_format.upper()} files", f"*.{file_format}"),
                ("All files", "*.*"),
            ],
        )
        if not filename:
            return
        try:
            export_performance_report(report, Path(filename), file_format)
        except (OSError, TypeError, ValueError) as exc:
            core.log.exception("Ekspor laporan performa gagal")
            messagebox.showerror(
                "Ekspor gagal", f"Laporan tidak dapat disimpan:\n{exc}",
                parent=self,
            )
            return
        messagebox.showinfo(
            "Ekspor selesai", f"Laporan disimpan:\n{filename}", parent=self,
        )

    def _update_positions(self, rows, digits):
        seen = set()
        for r in rows:
            iid = str(r["ticket"])
            seen.add(iid)
            m, sec = divmod(int(r["age"]), 60)
            values = (
                f"#{r['ticket']}", r["side"], f"{r['volume']:.2f}",
                f"{r['open']:.{digits}f}",
                f"{r['sl']:.{digits}f}" if r["sl"] else "—",
                f"{r['tp']:.{digits}f}" if r["tp"] else "—",
                f"{r['profit']:+,.2f}", f"{m:02d}:{sec:02d}",
                "dilindungi" if r["locked"] else "—",
                r.get("profile", "SCALP"),
            )
            tag = "lock" if r["locked"] else ("win" if r["profit"] >= 0 else "loss")
            if self.tree.exists(iid):
                self.tree.item(iid, values=values, tags=(tag,))
            else:
                self.tree.insert("", "end", iid=iid, values=values, tags=(tag,))
        for iid in self.tree.get_children():
            if iid not in seen:
                self.tree.delete(iid)


def main():
    options = core.parse_startup_options()
    core.setup_logging()
    core.load_config()
    build_info = core.get_build_info()
    core.log.info("Build version=%s commit=%s dirty=%s built_at_utc=%s",
                  build_info.get("version"), build_info.get("commit"),
                  build_info.get("dirty", False), build_info.get("built_at_utc"))
    core.LIVE_TRADING_STARTUP_AUTHORIZED = options.allow_live_trading
    CFG.allow_live_trading = options.allow_live_trading
    App().mainloop()


if __name__ == "__main__":
    main()

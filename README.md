# Aventa Pulse V3

> **Versi 3:** Folder ini adalah salinan mandiri dari basis proyek V2 yang dikembangkan menjadi V3. V3 tidak mengimpor kode dari folder V2; perubahan berikutnya di sini terpisah dari V2. Dengan kata lain, jalur pengembangan V2 dialihkan menjadi V3 di folder ini.

AVENTA PULSE adalah aplikasi trading berbasis Python untuk MetaTrader 5. Aplikasi ini menyediakan antarmuka GUI dan mode CLI, dengan strategi momentum tick serta pengelolaan entry, exit, dan risiko.

> **Peringatan:** Uji aplikasi di akun demo terlebih dahulu. Trading dapat menyebabkan kerugian finansial. Pastikan pengaturan akun dan risiko sudah diperiksa sebelum menjalankan aplikasi. Jangan aktifkan trading akun real kecuali Anda memahami dan menerima risikonya.

## Persyaratan

- Windows
- Python 3.11 (versi target untuk dependency dan build yang dipin)
- MetaTrader 5 desktop terpasang dan akun sudah login
- MetaTrader 5 Algo Trading aktif

## Instalasi

Buka PowerShell di folder proyek, lalu jalankan:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

`requirements.txt` mengunci versi runtime yang diuji pada Windows/Python 3.11.
Dependensi build terpisah di `requirements-build.txt`; alat lint ada di
`requirements-dev.txt`. Versi dikunci, tetapi file saat ini belum memakai hash
pip; gunakan lingkungan release terisolasi dan tinjau perubahan dependensi.

Jika PowerShell menolak aktivasi virtual environment, Anda dapat menjalankan Python dari `.venv\Scripts\python.exe` secara langsung.

## Menjalankan aplikasi

Untuk membuka antarmuka GUI:

```powershell
python aventa_pulse_gui.py
```

Atau gunakan file batch:

```text
Start_aventa_pulse_gui_v3.bat
```

Untuk menjalankan mode CLI:

```powershell
python aventa_pulse.py
```

Hentikan mode CLI dengan `Ctrl+C`.

## Rebuild EXE Windows

Setelah perubahan pada aplikasi V3, rebuild EXE dengan menjalankan perintah
berikut dari folder proyek:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Build_EXE.ps1
```

Persiapan di komputer pembuat (Windows/Python 3.11):

```powershell
python -m pip install -r requirements-build.txt
```

Build menyimpan versi, commit SHA, waktu build, SBOM CycloneDX, dan checksum SHA-256 di `dist`. Jika sertifikat code-signing telah terpasang di certificate store Windows, atur `AVENTA_SIGNING_CERT_SHA1` (thumbprint) sebelum build; tanpa sertifikat, binary tetap unsigned dan script menyatakannya. Jangan simpan private key atau password sertifikat di repository.

Script membangun ulang GUI utama dan Backtest Tuner. EXE utama baru diberi nomor
build dan timestamp, sementara `dist\BacktestTuner.exe` diperbarui setiap kali
build dijalankan. Hasilnya tersedia di folder `dist`; Inno Setup tidak
diperlukan untuk langkah rebuild EXE ini.

## Membuat installer Windows

Pembuatan installer adalah langkah opsional setelah EXE berhasil dibangun.
Siapkan Inno Setup 6 (termasuk `ISCC.exe`), lalu jalankan `Build_EXE.bat`.
Installer yang dibagikan adalah
`dist\AventaPulse_Setup_BuildNNNN_yyyyMMdd_HHmmss.exe`, dengan EXE aplikasi dan
`BacktestTuner.exe` disertakan.

Pembeli cukup menjalankan installer; Python, PyInstaller, dan paket Python
tidak perlu dipasang di komputer mereka. Aventa Pulse 3.0 dipasang untuk
pengguna Windows saat ini tanpa hak administrator di
`%LOCALAPPDATA%\Programs\AventaPulse3.0`, dengan identitas installer dan
shortcut tersendiri sehingga dapat berdampingan dengan Aventa Pulse 2.0.
Konfigurasi dan seluruh data runtime 3.0 tersimpan terpisah di
`%LOCALAPPDATA%\AventaPulse3.0`, baik untuk source maupun EXE. Saat pertama
kali berjalan, file data dari folder source lama disalin jika target belum
ada; sumber tidak dihapus atau ditimpa. Inno Setup hanya diperlukan di
komputer pembuat installer, bukan komputer pembeli.

MetaTrader 5 desktop tetap harus tersedia dan sudah login di komputer pembeli;
installer ini tidak menyertakan terminal MetaTrader 5.

## Konfigurasi dan data lokal

Pengaturan Aventa Pulse 3.0 disimpan di `%LOCALAPPDATA%\AventaPulse3.0\aventa_pulse_config.json`. Sesuaikan simbol, lokasi terminal MT5, batas posisi, dan parameter risiko sebelum memulai. Log, analytics, posisi, guard eksekusi, execution journal JSONL, dan learning disimpan di folder data yang sama. Gunakan tombol **Buka Data** untuk membukanya.

Pastikan terminal MT5 yang digunakan sesuai dengan konfigurasi dan memiliki koneksi ke akun yang benar.

### Prioritas batas posisi dan risiko profil

- `max_positions` adalah batas global tertinggi untuk semua posisi Aventa Pulse.
  `max_positions_per_side` membatasi posisi BUY atau SELL, sedangkan
  `hybrid_max_trend_positions` membatasi posisi TREND. Semua batas berlaku
  bersama-sama; kapasitas efektif tidak pernah melebihi `max_positions`.
- `hybrid_sl_atr_multiplier: 0` mewarisi `sl_atr_multiplier` SCALP.
- `scalp_max_floating_loss` dan `trend_max_floating_loss` menggunakan mata
  uang akun. Nilai `0` pada keduanya memakai total risiko SL awal profil
  masing-masing; `max_floating_loss` tidak menjadi batas SCALP dan tetap
  mendukung konfigurasi lama sebagai fallback emergency global.
- `global_emergency_floating_loss` adalah batas gross floating loss seluruh
  posisi Aventa Pulse yang dikelola. Nilai `0` menggunakan `max_floating_loss`
  lama; jika keduanya `0`, emergency floating limit nonaktif. Batas profil dan
  batas emergency global dievaluasi terpisah. Ambang ini selalu memblokir
  entry; posisi ditutup saat ambang tercapai hanya jika
  `close_positions_on_floating_loss` aktif. Semua kalkulasi hanya memakai
  posisi dengan symbol dan magic Aventa Pulse.
- Floating P/L memakai nilai posisi yang dilaporkan MT5; risiko SL awal dihitung
  melalui `order_calc_profit` MT5 agar mengikuti kontrak simbol dan mata uang
  akun broker. Posisi tanpa SL atau dengan risiko yang tidak dapat divalidasi
  memblokir entry dan memicu upaya penutupan fail-safe.
- `preserve_positions_on_start` mencegah pengelolaan exit normal pada posisi lama,
  tetapi tidak menonaktifkan penutupan keselamatan akibat batas risiko.
- Halt rugi harian dan drawdown bersifat global dan persisten hingga hari
  trading berikutnya. Batas floating loss dan batas jumlah transaksi harian
  memblokir entry sementara dan dievaluasi ulang dari data terbaru.
- Jika status entry masih dihentikan setelah batas floating loss diperbaiki,
  klik **Reset Entry** saat bot berjalan. Reset hanya diterima ketika seluruh
  batas risiko aktif sudah pulih; halt rugi harian dan drawdown tidak dapat
  dihapus dengan tombol ini.
- `max_daily_loss` menghitung penurunan equity bersih dari equity awal hari
  broker yang disimpan persisten. Ini bukan akumulasi gross kerugian trade:
  perubahan equity mencakup realized dan floating P/L serta aktivitas akun
  lainnya, dan profit dapat mengimbangi kerugian sebelumnya. `realized_daily_loss`
  dilaporkan terpisah sebagai rugi bersih deal tertutup strategi (profit,
  commission, swap, fee) yang difilter menurut akun, magic, symbol, dan hari;
  data deal disimpan di SQLite agar dapat dipulihkan setelah restart.
- Izin akun REAL tidak disimpan dalam JSON. Secara default GUI meminta
  konfirmasi per sesi dan menampilkan login, server, serta symbol setelah
  memeriksa identitas akun aktif. Untuk otomasi, flag proses
  `--allow-live-trading` (misalnya `python aventa_pulse_gui.py
  --allow-live-trading`) memberi izin hanya selama proses berjalan; batasi
  penggunaannya. Build tetap ditujukan untuk akun demo sampai forward-test
  operasional selesai.

## Menjalankan tes

Jalankan seluruh tes dari folder proyek:

```powershell
python -m unittest discover -s tests
```

GitHub Actions menjalankan tes Windows/Python 3.11, kompilasi, pemeriksaan Ruff, pemindaian dependensi, dan CodeQL pada perubahan. Aktifkan **Secret scanning** dan **Private vulnerability reporting** pada pengaturan keamanan repository GitHub; pengaturan itu tidak dapat diaktifkan dari file lokal.

## Backtest dan pencarian parameter

Tanpa CSV, script terhubung ke terminal MT5 dan mengambil 30 hari tick historis
untuk `XAUUSD` secara otomatis. Pastikan terminal MT5 sudah terpasang, akun
sudah login, dan histori simbol tersedia. Jalankan dari folder proyek untuk
membuka GUI Backtest Tuner:

```powershell
python backtest_tuner.py
```

Pilih sumber MT5 atau CSV, atur parameter pencarian, lalu jalankan backtest.
GUI menampilkan progres, kandidat terbaik, aktivitas, dan lokasi laporan CSV.
Mode MT5 hanya membaca data dan metadata; tidak mengirim order.

Mode CLI tetap tersedia untuk otomasi atau pemanggilan dengan argumen, misalnya
`--symbol EURUSD`, `--days 60`, atau `--path <terminal.exe>`. Mode CSV melalui
`--ticks` memerlukan `--point`, `--cash-per-price-unit-per-lot`, dan
`--initial-equity`. Saat tidak ada kandidat yang memenuhi filter training,
aktivitas merangkum alasan entry paling sering tertahan.

Spread diperhitungkan dari bid/ask. Komisi dan slippage default 0; isi
`--commission-per-lot` dan `--slippage-points` sesuai broker agar biaya
simulasi lebih realistis. OHLC timeframe ATR dibentuk dari midpoint tick dan
hanya candle yang sudah selesai dipakai untuk indikator. Eksekusi, latensi,
swap, perubahan konversi mata uang, dan gap di luar tick yang tersedia tidak
dapat direproduksi sepenuhnya.

Pencarian menggunakan 70% awal data untuk memilih kandidat dan 30% akhir untuk
uji out-of-sample; kandidat dengan trade training kurang dari 10 atau drawdown
di atas 10% diabaikan. Rentang bisa disesuaikan melalui `--min-move-points`,
`--min-tick-ratio`, `--entry-min-score`, `--sl-atr-multipliers`,
`--tp-atr-multipliers`, `--min-trades`, `--max-drawdown-pct`, dan
`--train-fraction`. Hasil disimpan di `backtest_results.csv`. Script hanya
memberi peringkat parameter berdasarkan periode training; selalu tinjau hasil
out-of-sample, uji pada akun demo, dan ubah konfigurasi utama secara manual.
Backtest ini mensimulasikan maksimal satu posisi aktif sehingga cocok dengan
konfigurasi saat ini, bukan pengganti simulasi broker atau jaminan aman/profit.

## Struktur proyek

- `aventa_pulse.py` — engine utama dan mode CLI
- `aventa_pulse_gui.py` — antarmuka pengguna
- `backtest_tuner.py` — backtest offline dan pencarian parameter dari tick MT5/CSV
- `engines/` — modul analisis pasar, momentum, entry, exit, dan manajemen risiko
- `tests/` — tes otomatis

## Revisi 1 — Audit PHASE 0

> Status: audit PHASE 0 selesai. PHASE 1 sampai PHASE 7 sudah diterapkan secara bertahap.

### Struktur aktual

- `aventa_pulse.py` mengelola loop trading, MT5, eksekusi, posisi, risiko harian, retry/reconnect, dan komunikasi thread-safe ke GUI.
- `aventa_pulse_gui.py` menyediakan dashboard, pengaturan, log, kontrol start/stop/reset, dan pembaruan status berkala.
- `backtest_tuner.py` menyediakan backtest tick MT5/CSV, pencarian parameter, GUI tuner, dan laporan CSV.
- `engines/master_coordinator.py` menjadi pusat modular yang menghubungkan momentum, pasar, entry, exit, risiko, dan analytics.
- Engine pendukung: `tick_momentum_engine.py`, `market_intelligence_engine.py`, `adaptive_entry_engine.py`, `intelligent_exit_engine.py`, `risk_management_engine.py`, `performance_analytics_engine.py`, `indicators.py`, dan `app_paths.py`.
- Penyimpanan runtime mencakup konfigurasi JSON, SQLite analytics, konteks ATR/posisi, guard order ambigu, dan log.

### Fitur yang sudah berjalan

- Momentum tick, ADX/EMA/ATR/RSI, struktur pasar dasar, reversal warning, dan deteksi false breakout.
- Entry scoring adaptif, Hybrid SCALP/TREND, profil exit, spread absolut dan spread terhadap TP.
- Break-even, trailing, exit waktu/opposite/reversal, close basket profit, dan perlindungan TREND dari basket.
- Lot tetap/berbasis risiko, limit margin, rugi harian, floating loss, drawdown, jumlah trade, dan persistensi risiko harian.
- Validasi akun real/demo, guard order ambigu, execution journal JSONL untuk request/response order, partial-fill guard, verifikasi close/SL, reconnect MT5, dan histori deal SQLite.
- Dashboard engine, status entry/risk, posisi, performa, ekspor laporan CSV/JSON,
  delapan status intelligence, alasan keputusan, dan log streaming ke GUI.
- Backtest training/out-of-sample, filter spread, ATR, dan pencarian parameter.

### Delapan engine revisi

1. **Market Regime**: dapat dikembangkan di `MarketIntelligenceEngine`; saat ini baru memiliki kondisi pasar seperti `STRONG_TREND`, `WEAK_TREND`, `SIDEWAYS`, dan volatilitas.
2. **Dynamic Spread Intelligence**: harus meningkatkan pembatas spread statis saat ini dengan rata-rata, anomali, rasio ATR/TP, dan spike protection.
3. **Smart Entry Confirmation**: sebagian ada di `AdaptiveEntryEngine`; belum memiliki lapisan breakout, candle confirmation, dan multi-timeframe lengkap.
4. **Adaptive Exit Intelligence**: dapat dikembangkan di `IntelligentExitEngine`; partial close dan per-regime behavior belum tersedia.
5. **Smart Risk Allocation**: dapat dikembangkan di `RiskManagementEngine`; dynamic lot berbasis SL sudah ada, tetapi belum ada consecutive-loss cooldown dan control tambahan secara lengkap.
6. **False Breakout Detection**: deteksi dasar sudah ada di market engine, tetapi perlu status confidence dan konfirmasi momentum/reaksi lanjutan.
7. **Economic News Intelligence**: belum tersedia engine berita ekonomi/cache/kalender.
8. **Trade Performance Intelligence**: analytics SQLite sudah tersedia, tetapi belum lengkap untuk sesi, regime, entry score, profil strategi, BUY/SELL, expected payoff, dan rekomendasi CSV/JSON.

### Modul yang dapat dikembangkan tanpa engine baru

- `MarketIntelligenceEngine`: regime, volatilitas stabil, hysteresis, confidence, dan false-breakout.
- `AdaptiveEntryEngine`: lapis scoring, WAIT/REJECT terstruktur, candle/breakout/multi-timeframe scoring.
- `IntelligentExitEngine`: exit adaptif per regime dan proteksi posisi.
- `RiskManagementEngine`: margin/risk allocation, consecutive loss, cooldown, exposure, dan rejection reason.
- `PerformanceAnalyticsEngine`: ringkasan performa, analisis kelompok, CSV/JSON, dan rekomendasi tanpa auto-tuning.
- `MasterEngineCoordinator`: tetap menjadi central decision engine dan satu jalur dispatch entry.

### Potensi konflik antar-engine

- Exit engine saat ini dapat menutup atau memodifikasi posisi sebelum Central Decision Engine mengevaluasi entry berikutnya; urutan close-time dan entry-time harus tetap eksplisit.
- Market engine memiliki aturan false-breakout/sisi yang dapat ditumpangi dengan entry engine; hasil harus menjadi satu sumber keputusan.
- Spread statis dan rasio spread/TP dievaluasi di `aventa_pulse.py`; bila dipindahkan ke spread engine, hindari validasi ganda atau ambang yang bertentangan.
- Risk engine mengevaluasi portfolio dan margin pada titik berbeda; Risk Engine harus tetap menjadi veto final order.
- Hybrid profile digunakan oleh exit, basket, slot TREND, dan ATR registry; perubahan profile/persistence harus backward-compatible.
- Guard, halt persisten, floating halt sementara, dan reset GUI perlu tetap terpisah agar status tidak berubah diam-diam.
- Beberapa posisi lama/protected dapat memiliki ATR fallback; perubahan exit tidak boleh meningkatkan risiko atau menutup posisi lain/milik magic lain.

### Risiko perubahan terhadap fitur lama

- Konfigurasi JSON lama harus tetap terbaca: semua parameter baru membutuhkan default aman dan validasi.
- Perubahan lot/risk sizing dapat memengaruhi volume, margin, SL/TP, dan hasil backtest; harus diuji dengan mock MT5.
- Perubahan exit atau partial close dapat memengaruhi posisi aktif dan SL; wajib respect stop/freeze level serta tidak memperbesar risiko.
- Market condition baru dapat mengubah entry secara diam-diam; klasifikasi stabil dan mapping konfigurasi lama perlu backward-compatible.
- News engine yang gagal diperbarui hanya boleh memasang status `UNAVAILABLE` dan blokir entry bila konfigurasi menyatakan data diperlukan.
- Performance engine tidak boleh mengubah parameter trading secara otomatis pada tahap pertama.
- GUI tidak boleh menjalankan operasi berat atau MT5 synchronously pada main thread.

### Rencana implementasi bertahap

1. **PHASE 1 — Market Intelligence**: perlambat perubahan regime, confidence/reason, spread intelligence, dan false-breakout; tambahkan tes unit.
2. **PHASE 2 — Entry Intelligence**: lapis konfirmasi entry, evaluasi central, dan final veto risiko.
3. **PHASE 3 — Exit Intelligence**: perluasan adaptive exit dan partial close tanpa mengubah SCALP/TREND lama.
4. **PHASE 4 — Risk Intelligence**: dynamic lot lanjutan, consecutive loss, exposure, dan margin protection.
5. **PHASE 5 — News Intelligence**: kalender/cached news, timezone broker, pre/post-news blocking.
6. **PHASE 6 — Performance Intelligence**: analisis penuh, grouping, laporan CSV/JSON, dan rekomendasi manual.
7. **PHASE 7 — GUI**: selesai; delapan status engine, KPI, pengaturan, dan decision log terintegrasi.
8. **PHASE 8 — Final Validation**: regresi 87+ tes, mock MT5, integrasi, dan pengujian demo.

## Revisi 1 — PHASE 1 selesai

> Status: Market Intelligence diterapkan. News Intelligence masih belum tersedia.

### Perubahan yang diterapkan

- `engines/market_intelligence_engine.py`
  - Menambah regime `STRONG_TREND_UP`, `STRONG_TREND_DOWN`, `WEAK_TREND`, `SIDEWAYS`, `HIGH_VOLATILITY`, `LOW_VOLATILITY`, `POTENTIAL_REVERSAL`, dan `UNKNOWN`.
  - Menambah market confidence, alasan klasifikasi, hysteresis beberapa periode, dan indikator status data.
  - Menambah deteksi confidence false breakout serta alasan bullish/bearish false breakout.
  - Menambah spread intelligence: spread rata-rata, batas dinamis, absolute maximum, anomaly, spike, rasio spread/ATR, dan rasio spread/TP.
- `engines/master_coordinator.py`
  - Menjadikan regime dan spread hasil market engine tersedia melalui satu central coordinator.
- `aventa_pulse.py`
  - Mengirim sinyal momentum ke false-breakout confidence.
  - Menggunakan spread engine sebagai pintu entry baru dan menerbitkan detail spread/regime ke shared GUI state.
  - Menambah parameter konfigurasi spread dinamis.
- `aventa_pulse_gui.py`
  - Menampilkan regime, confidence, spread status, dan confidence false breakout pada kartu Market Intelligence.
- `tests/test_market_entry_engines.py`
  - Menambah pengujian regime hysteresis, spread block/spike, dan confidence false breakout.

### Parameter baru

- `spread_average_multiplier`: batas dinamis dibanding spread rata-rata; default aman `1.50`.
- `spread_anomaly_ratio`: ambang deteksi spread anomaly dibanding rata-rata; default `2.00`.
- Kedua parameter harus bernilai lebih dari `1`.
- `max_spread_points` tetap menjadi batas absolut dan tidak dilonggarkan otomatis.
- `max_spread_tp_ratio` tetap aktif sebagai pembatas rasio spread terhadap jarak TP.

### Hasil pengujian PHASE 1

- Syntax/import compile berhasil.
- Tes market dan tick momentum: **13 tes lulus**.
- Tes MT5/eksekusi yang dijalankan bersamaan terblokir oleh konstanta baseline proyek yang belum tersedia di source saat ini (`ENTRY_ORDER_LATENCIES`, `CLOSE_ORDER_LATENCIES`, dan `hybrid_sl_atr_multiplier`). Kegagalan ini terdeteksi pada setup tes, bukan pada perubahan market intelligence.
- Tidak ada perubahan otomatis terhadap parameter trading atau konfigurasi pengguna.

### Risiko tersisa

- Economic News Intelligence belum tersedia.
- Spread history baru dimulai saat engine berjalan; fase awal memakai perilaku aman sampai rata-rata terbentuk.
- False breakout belum memakai candle lanjutan dan multi-timeframe secara penuh.

## Revisi 1 — PHASE 2 selesai

> Status: Smart Entry Confirmation diterapkan pada jalur keputusan entry yang sama.
> PHASE 3 telah selesai.

### Perubahan yang diterapkan

- `engines/adaptive_entry_engine.py`
  - Menyusun hasil evaluasi menjadi tahapan sinyal awal, validasi pasar, trend, momentum, struktur, eksekusi, risiko, dan keputusan final.
  - Menambahkan aksi publik `BUY`, `SELL`, `WAIT`, atau `REJECT` tanpa mengubah status lama `READY`, `WAITING`, dan `BLOCKED`.
  - Memvalidasi confidence momentum dan menolak momentum di bawah ambang konfigurasi.
  - Menolak entry yang sudah terlalu jauh dari EMA cepat berdasarkan ATR; data harga/EMA/ATR yang diperlukan harus valid.
  - Menyertakan status dan alasan untuk tiap tahapan yang dievaluasi.
- `engines/master_coordinator.py`
  - Meneruskan konteks harga, batas extension, confidence minimum, dan veto risiko ke Adaptive Entry.
  - Tetap menjadi satu-satunya jalur dispatch entry; hanya keputusan `READY` dengan arah BUY/SELL yang dapat diteruskan.
- `engines/market_intelligence_engine.py`
  - Menyediakan EMA cepat dan harga candle terakhir untuk validasi kelayakan harga entry.
- `aventa_pulse.py`
  - Meneruskan harga tick dan veto risiko portfolio ke Central Decision Engine.
  - Mempertahankan validasi margin spesifik-order di Risk Management sebelum order dikirim ke MT5; veto aktual ditampilkan sebagai REJECT.
  - Menerbitkan tahapan dan aksi entry ke GUI state.
- `aventa_pulse_gui.py`
  - Menampilkan aksi BUY/SELL/WAIT/REJECT dan ringkasan progres tahapan.
  - Menambahkan pengaturan confidence momentum minimum dan jarak maksimum dari EMA.
- `tests/test_market_entry_engines.py` dan `tests/test_tick_momentum_engine.py`
  - Menguji alur tahapan, veto risiko, momentum lemah, entry terlambat, dan dispatch yang diblokir.

### Parameter baru

- `entry_min_momentum_confidence`: confidence minimum momentum; default `55.0`, rentang `0–100`.
- `max_entry_extension_atr`: jarak maksimum harga entry dari EMA cepat dalam ATR; default `1.0`, nilai `0` menonaktifkan filter.
- Keduanya memiliki default agar konfigurasi JSON lama tetap dapat dimuat dan validasi tersedia di engine serta GUI.
- Bobot entry yang lama dipertahankan. Pemeriksaan margin spesifik order tetap wajib dilakukan sebelum order MT5 dikirim.

### Hasil pengujian PHASE 2

- Syntax compile berhasil.
- Tes entry, momentum, dan backtest: **26 tes lulus**.
- Pylance memverifikasi seluruh 12 pemanggil Adaptive Entry dan 4 pemanggil coordinator yang terdeteksi kompatibel dengan signature baru.
- Tes gabungan tambahan mencakup 44 tes, tetapi 8 gagal karena API yang dirujuk tes baseline tidak tersedia pada source saat ini (`PositionRisk`, `realized_daily_loss_since`, dan `PositionATRRegistry.bind_account`). Tes tersebut berada di area risiko/analytics/exit yang tidak diubah pada PHASE 2.
- Tidak ada tes yang mengirim order ke broker; validasi entry/risiko dijalankan melalui simulasi/unit test.

### Risiko tersisa

- Confidence dan extension merupakan heuristik, belum dibuktikan meningkatkan profit atau mengurangi drawdown.
- Validasi harga extension memakai EMA cepat dari candle terbaru dan harga tick; belum mencakup candle confirmation atau multi-timeframe.
- Validasi margin order tetap merupakan veto terpisah pada tahap pengiriman, karena ukuran volume dan harga order final baru tersedia saat itu.
- Integrasi berita ekonomi dan analisis multi-timeframe masih belum dikerjakan.

## Revisi 1 — PHASE 3 selesai

> Status: Adaptive Exit Intelligence dan partial close sudah diterapkan dengan
> fitur baru nonaktif secara default untuk menjaga kompatibilitas konfigurasi lama.

### Perubahan yang diterapkan

- `engines/intelligent_exit_engine.py`
  - Menyesuaikan ruang trailing dan break-even berdasarkan regime, dengan
    faktor terpisah untuk trend searah dan kondisi berisiko.
  - Menambahkan exit saat momentum melemah setelah ambang profit minimum
    tercapai, serta status partial close satu-kali per posisi yang dipersistenkan.
- `aventa_pulse.py`
  - Memvalidasi volume partial close terhadap minimum, maksimum, step, dan
    minimum volume yang harus tersisa; hasil eksekusi diverifikasi terhadap
    fill dan volume posisi setelah close.
  - Menyimpan status partial-close attempt sebelum mengirim order untuk
    mencegah duplikasi. Pada tick partial close, perubahan SL ditunda.
  - Menolak modifikasi SL yang melanggar broker stop distance atau freeze
    distance; modifikasi tidak boleh memperlebar risiko.
- `aventa_pulse_gui.py`
  - Menambahkan pengaturan adaptive exit per-regime, exit momentum melemah,
    dan partial close.
- `tests/test_adaptive_exit_phase3.py`
  - Menguji exit regime-aware, momentum weakening, persistensi status,
    validasi volume broker, posisi yang hilang setelah partial close,
    jalur manager, dan freeze distance.

### Parameter baru

- `adaptive_exit_by_regime`: default `false`; faktor trend `1.25` dan faktor
  kondisi berisiko `0.75`.
- `exit_on_momentum_weakening`: default `false`; ambang profit minimum `0.25 ATR`.
- `partial_close_enabled`: default `false`; pemicu `1.5 ATR`, fraksi close `0.5`.
- Nilai default tersedia saat konfigurasi lama dimuat; konfigurasi exit baru
  juga divalidasi sebelum digunakan.

### Hasil pengujian PHASE 3

- Compile Python berhasil.
- Tes adaptive exit, market intelligence, dan tick momentum: **25 tes lulus**.
- Seluruh 14 pemanggil `IntelligentExitEngine.evaluate` dinyatakan kompatibel
  oleh Pylance.
- Tes `test_mt5_execution_validation.py` terhenti pada setup baseline: **36
  gagal** karena `aventa_pulse.ENTRY_ORDER_LATENCIES` tidak tersedia; modul
  tersebut bukan bagian dari tes targeted PHASE 3 yang lulus.
- Tidak ada transaksi broker live yang diuji.

### Risiko tersisa

- Attempt partial close dicatat sebelum pengiriman; order gagal, ambigu, atau
  volume yang tidak valid tidak dicoba ulang otomatis untuk posisi yang sama.
- Pengujian menggunakan mock MT5; perilaku fill parsial, stop/freeze distance,
  dan respons broker tetap perlu diverifikasi di akun demo.
- Perubahan faktor exit dan ambang momentum adalah heuristik, belum membuktikan
  peningkatan profit atau penurunan drawdown.
- Economic News Intelligence masih belum tersedia.

## Revisi 1 — PHASE 4 selesai

> Status: Smart Risk Allocation menggunakan perhitungan lot berbasis risiko
> yang sudah tersedia, ditambah cooldown consecutive loss dan batas agregat
> risiko sampai SL. Pengaturan baru nonaktif secara default.

### Perubahan yang diterapkan

- `engines/performance_analytics_engine.py`
  - Menghitung streak berdasarkan hasil bersih per posisi tertutup dari
    SQLite, termasuk profit, komisi, swap, dan fee.
  - Mengabaikan posisi yang masih terbuka agar partial close tidak dihitung
    sebagai satu transaksi selesai; histori tetap dapat digunakan setelah restart.
  - Menolak hasil ketika ID posisi deal yang ditutup tidak tersedia.
- `engines/risk_management_engine.py`
  - Menambahkan keputusan cooldown berbasis jumlah loss dan waktu loss terakhir.
  - Menambahkan pemeriksaan total estimasi risiko posisi terbuka dan order baru
    sampai SL, memakai `order_calc_profit` MT5.
  - Mempertahankan veto margin existing: estimasi margin, free margin,
    penggunaan margin, dan margin level.
- `engines/master_coordinator.py` dan `aventa_pulse.py`
  - Meneruskan cooldown sebagai veto Risk Engine ke Central Decision Engine;
    cooldown bersifat sementara dan tidak menjadi halt harian permanen.
  - Memperbarui histori deal setiap 5 detik saat consecutive-loss protection
    diaktifkan (30 detik saat nonaktif). Jika histori atau snapshot posisi
    tidak tersedia, entry diblokir sampai data dapat divalidasi.
  - Menghitung ulang exposure memakai snapshot posisi terbaru tepat sebelum
    order dikirim, dan menolak order jika data SL/risk tidak valid.
  - Mempertahankan sizing lot berbasis `order_calc_profit`, `risk_pct`, dan
    aturan volume broker; tidak ada martingale atau lot recovery.
- `aventa_pulse_gui.py`
  - Menambahkan pengaturan batas risiko portofolio, jumlah loss beruntun, dan
    durasi cooldown.
- `tests/test_risk_intelligence_phase4.py`
  - Menguji batas exposure, veto margin, cooldown aktif/berakhir, histori yang
    belum tersedia, agregasi partial close, posisi aktif, dan konfigurasi lama.

### Parameter baru

- `max_portfolio_risk_pct`: batas persentase equity untuk estimasi risiko
  agregat sampai SL; default `0` (nonaktif).
- `consecutive_loss_limit`: jumlah posisi rugi beruntun sebelum cooldown;
  default `0` (nonaktif).
- `consecutive_loss_cooldown_sec`: durasi cooldown; default `300` detik.
- `risk_pct` pada sizing risiko dibatasi ke rentang `0–100` persen.
- Default baru menjaga kompatibilitas konfigurasi lama. Setelah cooldown
  berakhir, entry tetap harus melewati syarat pasar, entry, spread, dan margin
  yang berlaku.

### Hasil pengujian PHASE 4

- Tes PHASE 4 bersama regresi exit, market, dan momentum: **34 tes lulus**.
- Tes persistensi analytics yang kompatibel: **5 tes lulus**.
- Compile Python berhasil; Pylance menyatakan delapan call site `validate_order`
  kompatibel dan tidak menemukan diagnostik pada modul risk, analytics, atau
  coordinator.
- Diagnostik lain yang tersisa di `aventa_pulse.py` adalah atribut MetaTrader5
  yang tidak tercantum pada stub editor; peringatan `subprocess` di GUI berada
  pada kode lama, bukan pengaturan PHASE 4.
- Tidak ada transaksi broker live yang diuji.

### Risiko tersisa

- Riwayat deals MT5 disinkronkan per 5 detik saat protection aktif, sehingga
  pengenalan loss baru dapat terlambat sampai interval sinkronisasi berikutnya.
- Batas exposure hanya mencakup posisi Aventa pada simbol yang dikonfigurasi.
  Estimasi sampai SL tidak mencakup gap, slippage, atau seluruh biaya transaksi.
- Bila posisi terbuka tidak memiliki SL yang dapat dihitung, exposure cap
  menolak entry baru; posisi tidak ditutup otomatis oleh pemeriksaan ini.
- Tidak ada forward test MT5/demo untuk mengevaluasi perilaku broker atau
  kualitas hasil strategi.

## Revisi 1 — PHASE 5 selesai

> Status: News Intelligence mengambil kalender berdampak tinggi dari API resmi
> Trading Economics. Filter entry baru nonaktif secara default.

### Perubahan yang diterapkan

- `engines/news_intelligence_engine.py`
  - Mengambil kalender JSON melalui endpoint resmi Trading Economics dengan
    header `Authorization`; API key tidak dimasukkan ke file konfigurasi atau URL.
  - Menyegarkan kalender pada thread latar belakang dan mempertahankan cache
    in-memory di antara pembaruan, bukan mengakses jaringan pada loop tick.
  - Menggunakan event `Importance=3` dengan waktu pasti (`DateSpan=0`) saja.
    Waktu API yang didokumentasikan sebagai UTC dinormalisasi ke UTC sebelum
    dibandingkan dengan jendela berita.
  - Memetakan berita ke mata uang symbol yang dikenali; mata uang event diambil
    dari field API atau dipetakan dari negara untuk data yang tidak menyediakan
    kode mata uang.
  - Mengubah waktu event ke waktu broker berdasarkan `broker_utc_offset_hours`
    untuk status GUI.
- `engines/master_coordinator.py` dan `aventa_pulse.py`
  - Meneruskan status News Engine ke jalur keputusan entry yang sama.
  - Memblokir entry baru dalam jendela pre/post yang dipilih; posisi terbuka
    tidak ditutup karena rilis berita.
  - Menampilkan `NEWS DATA UNAVAILABLE` jika API key tidak tersedia, request
    gagal, atau payload kalender tidak dapat divalidasi. Jika opsi data wajib
    aktif, status tersebut menjadi veto entry.
- `aventa_pulse_gui.py`
  - Menambahkan kartu ENGINE 7 · NEWS INTELLIGENCE serta pengaturan filter,
    kewajiban data, jendela pre/post, dan interval refresh.
- `tests/test_news_intelligence_phase5.py`
  - Menguji validasi event berdampak tinggi, cache, API key environment,
    status unavailable, pemetaan mata uang, jendela pre/post dan konfigurasi.

### Pengaturan dan prasyarat

- `news_filter_enabled`: default `false`.
- `news_data_required`: default `false`; bila diaktifkan bersama filter berita,
  entry baru diblokir ketika kalender unavailable.
- `news_pre_block_minutes` dan `news_post_block_minutes`: default masing-masing
  `15`, rentang `0–1440`.
- `news_refresh_interval_sec`: default `300`, rentang `30–3600`.
- Trading Economics mensyaratkan subscription/API key sesuai paketnya.
  Simpan key sebagai environment variable `TRADING_ECONOMICS_API_KEY`, bukan di
  `aventa_pulse_config.json` atau source code. Atur environment variable pada
  lingkungan proses yang menjalankan aplikasi; hindari mengetik nilai key
  langsung sebagai argumen command line agar tidak tertinggal di shell history.

- Negara yang tidak memiliki pemetaan mata uang di engine tidak digunakan untuk
  memblokir pair yang mata uangnya dikenali; simbol yang tidak mengandung kode
  mata uang dikenali akan mempertimbangkan semua event berdampak tinggi.
- Offset broker menggunakan nilai tetap `broker_utc_offset_hours`; perubahan
  daylight-saving perlu disesuaikan oleh pengguna. Event dengan waktu estimasi
  (`DateSpan` selain 0) tidak dipakai karena jam rilisnya tidak pasti.

### Hasil pengujian PHASE 5

- Compile Python dan pemeriksaan syntax Pylance untuk file yang diubah berhasil.
- Tes News Intelligence dan regresi risk, exit, market, serta momentum:
  **42 tes lulus**.
- Tidak ada request API live atau order broker yang dijalankan selama tes;
  koneksi kalender operasional memerlukan API key dan paket Trading Economics
  yang sesuai.

## Revisi 1 — PHASE 6 selesai

> Status: Performance Intelligence menghasilkan laporan berkala dan ekspor
> manual. Analisis tidak mengubah parameter trading.

### Perubahan yang diterapkan

- `engines/performance_analytics_engine.py`
  - Menyimpan tipe/alasan deal serta konteks entry (arah, regime, skor, profil,
    spread points) dan keputusan REJECT untuk alasan kegagalan entry.
  - Memigrasikan database SQLite lama dengan kolom `deal_type` dan
    `deal_reason`.
  - Menyusun metrik hanya dari posisi yang volume entry dan close-nya seimbang;
    posisi aktif atau partial close tidak dihitung sebagai trade selesai.
  - Menghasilkan win rate, profit factor, net P/L, rata-rata profit/loss,
    expected payoff, streak, drawdown equity, serta grup BUY/SELL, session,
    regime, entry score, profil strategi, dan jam broker.
  - Menyertakan analisis spread, alasan close/reject, rekomendasi manual, serta
    ekspor JSON dan CSV yang memuat ringkasan, kelompok, metodologi, dan batasan.
- `aventa_pulse.py`
  - Mencatat konteks setelah order berhasil dibuka; kegagalan penyimpanan
    analytics dicatat tanpa membatalkan atau mengubah order yang telah berhasil.
  - Menyimpan keputusan REJECT yang berubah secara deduplicated dan menerbitkan
    laporan terbaru ke GUI setiap 30 detik melalui worker latar agar agregasi
    SQLite tidak menahan loop trading.
- `aventa_pulse_gui.py`
  - Menampilkan trade selesai, expectancy, rata-rata win/loss, dan streak serta
    menyediakan tombol ekspor CSV/JSON.
- `tests/test_performance_analytics_engine.py`
  - Menambahkan tes posisi selesai vs partial, metrik/grouping, deduplikasi
    alasan reject, migrasi skema, dan ekspor.

### Metodologi dan batasan

- Net P/L trade menjumlahkan profit, commission, swap, dan fee dari seluruh deal
  posisi. Riwayat sebelum pencatatan konteks PHASE 6 tetap dianalisis, tetapi
  metadata entry yang tidak tersimpan ditandai `UNKNOWN`.
- Bucket session adalah perkiraan UTC (Asia 00–08, Europe 08–13, US 13–22,
  off-hours 22–24); tidak mengikuti daylight-saving. Jam broker memakai offset
  tetap `broker_utc_offset_hours`.
- Korelasi spread menggunakan spread saat keputusan entry dalam points sebagai
  proxy, bukan biaya spread dalam mata uang akun.
- Drawdown diambil dari snapshot equity tersimpan. Rekomendasi hanya membantu
  evaluasi manual; tidak ada auto-tuning atau perubahan konfigurasi trading.

### Hasil pengujian PHASE 6

- Tes laporan/ekspor, posisi partial, migrasi database, dan agregasi analytics
  terarah: **4 tes lulus**.
- Compile Python dan pemeriksaan syntax Pylance untuk file yang berubah berhasil;
  modul analytics tidak memiliki diagnostik Pylance.
- Validasi pada PHASE 6 menjalankan 109 tes dan menemukan 44 error akibat API
  baseline yang belum tersedia, termasuk `PositionATRRegistry.bind_account`,
  `PerformanceAnalyticsEngine.realized_daily_loss_since`,
  `aventa_pulse.ENTRY_ORDER_LATENCIES`, dan `PositionRisk`. Gap tersebut
  ditangani pada PHASE 8 di bawah.
- Tidak ada order broker live yang dijalankan selama implementasi atau tes.

## Revisi 1 — PHASE 7 selesai

> Status: GUI menampilkan delapan engine intelligence sesuai spesifikasi tanpa
> mengubah identitas visual utama.

### Perubahan yang diterapkan

- Tab **Mesin & Analitik** menampilkan kartu Market Regime, Spread Intelligence,
  Entry Confirmation, Exit Intelligence, Risk Allocation, False Breakout,
  News Intelligence, dan Performance Intelligence. Informasi momentum tetap
  terlihat pada kartu entry.
- Kartu menampilkan status berwarna dan rincian yang relevan: regime/confidence,
  spread/range, keputusan dan skor entry, profil strategi aktif, status
  false-breakout, alasan risiko/berita, serta ringkasan performa.
- Alasan keputusan terakhir terlihat pada kartu entry. Log aplikasi mencatat
  alasan penolakan dan entry yang berhasil; alasan numerik dinormalisasi saat
  deduplikasi agar perubahan skor kecil tidak membanjiri log.
- Seluruh field konfigurasi `Config` telah dicocokkan dengan daftar pengaturan
  GUI; tidak ada field yang tertinggal atau key pengaturan yang tidak dikenal.
- Status dari engine dipetakan ke label Indonesia yang mudah dibaca
  (AKTIF, MENUNGGU, TERHALANG, PERINGATAN, ERROR). Status berita nonaktif
  tetap ditampilkan sebagai NONAKTIF.

### Hasil pengujian PHASE 7

- Import GUI berhasil tanpa membuka window atau menghubungkan MT5; delapan
  kartu dashboard cocok dengan delapan key status state bersama.
- Pemeriksaan konfigurasi menemukan semua field `Config` tersedia di GUI.
- Compile Python dan pemeriksaan syntax Pylance berhasil. Diagnostik Pylance
  lama pada penggunaan `subprocess` di GUI dan atribut MetaTrader5 di core
  masih ada; tidak ada perubahan terkait diagnostik tersebut.
- Tidak ada pengujian visual interaktif atau order broker live dalam tahap ini.

## Revisi 1 — PHASE 8 selesai

> Status: API yang hilang dari baseline dilengkapi dan validasi lokal final
> lulus. Tidak ada koneksi atau order broker live yang dijalankan.

### Perbaikan final

- `engines/intelligent_exit_engine.py`
  - Registry posisi kini mengikat data ke identitas login/server akun dan
    menyimpan konteks profil, SL/TP awal, volume, magic, symbol, dan risiko
    moneter awal. Pemulihan memakai identifier posisi yang stabil; format JSON
    lama yang memuat ATR tetap didukung.
- `engines/risk_management_engine.py` dan `aventa_pulse.py`
  - Menambahkan `PositionRisk`, agregasi floating loss gross per profil,
    fallback batas profil ke total risiko SL awal, batas emergency global,
    daftar posisi yang terkena limit, serta alasan halt global yang terpisah.
  - Risiko awal posisi disimpan dari konversi `order_calc_profit` MT5 dan
    disesuaikan terhadap volume posisi saat ini. Risiko posisi yang tidak
    tersedia memblokir entry serta memicu upaya penutupan fail-safe. Penutupan
    karena batas floating mengikuti daftar posisi terkena limit dan opsi tutup
    yang dikonfigurasi.
- `aventa_pulse.py` dan `aventa_pulse_gui.py`
  - Menambahkan batas floating SCALP/TREND, batas emergency global, dan
    `hybrid_sl_atr_multiplier` (nilai `0` mewarisi multiplier SL SCALP).
  - Latensi order tersimpan dalam rolling window terpisah untuk entry/close;
    peringatan menampilkan rata-rata dan maksimum. Entry baru ditahan selama
    jeda setelah order lambat.
  - Logging mode akun tetap menunjukkan mode broker dan status izin REAL,
    termasuk saat akun live ditolak. Penanganan SL frozen/posisi sudah tertutup
    dan tidak tersedianya API histori deal dibuat terverifikasi tanpa exception
    yang tidak tertangani.
- `engines/performance_analytics_engine.py`
  - Menambahkan kalkulasi realized daily loss bersih berdasarkan profit,
    komisi, swap, dan fee, terfilter akun/server/magic/symbol serta waktu.

### Hasil validasi PHASE 8

- `python -m compileall -q aventa_pulse.py aventa_pulse_gui.py engines`
  berhasil.
- Suite penuh: **122 tes lulus**.
- Seluruh 94 field `Config` memiliki kontrol konfigurasi GUI.
- Pemeriksaan signature Pylance menyatakan call site `evaluate_portfolio` dan
  `PositionATRRegistry.register_open` kompatibel.
- Diagnostik Pylance pada modul risk, exit, dan analytics bersih. `aventa_pulse.py`
  masih menampilkan peringatan lama bahwa stub MetaTrader5 tidak mengenali
  beberapa atribut runtime; tidak ada transaksi broker live untuk memverifikasi
  atribut tersebut di tahap ini.
- Pengujian hanya memakai mock/simulasi lokal; MT5 demo/live, kalender API live,
  order, dan perilaku broker tidak diuji.

## AVENTA PULSE 3.0 - Audit Arsitektur 12 Engine

> PHASE 0 untuk spesifikasi arsitektur lanjutan selesai. Audit ini hanya
> memperbarui dokumentasi; source code belum diubah. Delapan sistem intelligence
> dari revisi sebelumnya tetap dipertahankan. Rencana PHASE 1-10 telah disetujui;
> PHASE 1 dan PHASE 2 kini selesai diterapkan.

### 1. Arsitektur proyek saat ini

- `aventa_pulse.py` memuat konfigurasi, loop trading MT5, koordinasi posisi,
  pemeriksaan risiko, jalur order, proteksi transaksi, serta publikasi state.
- `engines/master_coordinator.py` menghubungkan momentum, market, entry, exit,
  risk, news, dan analytics; orchestration siklus trading masih banyak berada
  di `aventa_pulse.py`.
- `engines/` berisi engine momentum, market intelligence, adaptive entry,
  intelligent exit, risk management, news intelligence, performance analytics,
  serta helper indikator dan path.
- `aventa_pulse_gui.py` menyediakan dashboard dan kontrol konfigurasi.
  `backtest_tuner.py` menyediakan backtest tick dan pencarian parameter.
- SQLite menyimpan analytics dan konteks risiko/performa. `tests/` berisi unit
  test dan tes mock MT5.

### 2. Status 12 engine target

| Engine target | Status hasil audit |
|---|---|
| 01 Tick Momentum | Tersedia sebagai `TickMomentumEngine` dengan arah, kekuatan, confidence, akselerasi, dan exhaustion. |
| 02 Market Intelligence | Tersedia untuk ADX, EMA, ATR, volatilitas, tren, dan reversal warning. |
| 03 Market Regime | Tersedia sebagai fungsi di `MarketIntelligenceEngine`, belum menjadi engine terpisah. |
| 04 Adaptive Entry | Tersedia dengan scoring dan veto; belum mencakup MTF dan selector strategi penuh. |
| 05 Multi-Timeframe | Belum tersedia. Konfigurasi memilih satu timeframe ATR, bukan analisis M1/M5/M15 yang tersinkron. |
| 06 False Breakout | Tersedia dalam bentuk dasar berbasis swing/range dan confidence; belum merupakan engine independen dengan validasi breakout lanjutan. |
| 07 Liquidity Intelligence | Belum tersedia sebagai deteksi equal-high/low, liquidity pool, atau sweep terkonfirmasi. |
| 08 Intelligent Exit | Tersedia untuk SL/TP awal, break-even, trailing, exit kondisi/waktu, partial close, dan proteksi posisi. |
| 09 Dynamic Risk | Tersedia untuk sizing, limit loss/drawdown/margin, cooldown, dan risiko sampai SL; exposure masih terbatas pada konfigurasi/simbol yang dikelola. |
| 10 Execution Intelligence | Parsial dan tertanam di core: validasi order, slippage/latency, filling/stops, requote terbatas, dan guard status ambigu. Belum berupa engine dengan catatan eksekusi terstruktur yang lengkap. |
| 11 News Intelligence | Tersedia sebagai engine kalender dengan cache, status unavailable, dan filter opsional. |
| 12 Performance Learning | Parsial: analytics dan rekomendasi manual tersedia; tuner memisahkan training/out-of-sample, tetapi tidak ada rolling learning, versioning/rollback optimasi, atau perubahan parameter otomatis. |

### 3. Subsystem yang dapat digunakan kembali

- Market Intelligence sudah menggabungkan regime, spread intelligence, false
  breakout, indikator, dan struktur swing dasar.
- Adaptive Entry menyediakan skor, status WAIT/REJECT, alasan tahapan,
  validasi momentum, serta pemeriksaan extension harga.
- Risk, Exit, News, dan Performance Analytics telah memiliki kontrak domain
  masing-masing, konfigurasi, serta tes.
- `send()` menangani validasi deal, hasil ambigu, retry terbatas untuk requote
  dengan harga baru, dan guard transaksi; pengelolaan stop tetap memiliki
  validasi broker tersendiri.
- Backtest tuner sudah memiliki pemisahan training dan out-of-sample. Analytics
  SQLite menyimpan konteks trade, hasil, drawdown, dan metrik per kelompok.

### 4. Fungsi yang perlu ditambahkan atau diperluas

- Pipeline market data bersama: cache tick/candle/indikator, validator
  kesegaran, sinkronisasi timeframe, dan pengelolaan histori.
- Kontrak hasil engine konsisten dengan status, result, confidence, reason,
  timestamp, dan penanganan UNKNOWN.
- Analisis struktur HH/HL/LH/LL, BOS/CHoCH, support/resistance berbasis ATR,
  serta liquidity pool/sweep dengan konfirmasi.
- Multi-timeframe M1/M5/M15 dan Strategy Selector dengan satu strategi terpilih.
- Anomaly Detection lintas data, pasar, koneksi, dan eksekusi.
- Correlation/directional/currency exposure untuk kesiapan multi-simbol di
  bawah veto Risk Engine.
- Execution Intelligence terpusat dengan rekam sinyal, request, respons,
  harga, slippage, retcode, dan verifikasi status.
- Learning yang mengukur performa sebelum/sesudah optimasi, memakai validasi
  dan walk-forward, menyimpan versi/rollback, serta tetap meminta persetujuan
  sebelum perubahan parameter live.

### 5. Komunikasi antar-engine saat ini

`MasterEngineCoordinator` menerima tick momentum, menganalisis market/spread,
meneruskan keputusan ke Adaptive Entry, dan mengekspos evaluasi Exit, Risk,
News, serta Analytics. Loop core mengelola urutan aktual: posisi dikelola
sebelum entry, risiko diperiksa kembali sebelum order, keputusan dikirim melalui
`execute_entry`, lalu hasil dicatat ke analytics dan dibagikan ke GUI melalui
shared state thread-safe. Hasil engine berupa dataclass/decision khusus, tetapi
belum ada satu envelope umum yang menjamin timestamp dan status bagi semua
engine; koordinasi final dan sebagian gate masih berada di core.

### 6. Potensi duplikasi

- Regime, spread, false breakout, dan struktur swing sudah berada dalam
  `MarketIntelligenceEngine`; perluas atau bagi tanggung jawab dengan kontrak
  yang jelas, jangan membuat kalkulasi kedua.
- Spread dan validasi entry juga menjadi gate di loop core. Pemindahan tanggung
  jawab harus mempertahankan satu hasil final, bukan mengulang ambang berbeda.
- Hybrid SCALP/TREND sudah memilih profil terbatas; jangan menduplikasi menjadi
  selector kedua sebelum menetapkan satu pemilik keputusan.
- Risk checks sebelum entry dan validasi margin/order memakai snapshot berbeda
  untuk tujuan berbeda; pertahankan pemeriksaan final sebelum pengiriman tanpa
  menggandakan limit yang sama.
- Analytics historis dan hasil tuner adalah dua sumber evaluasi yang berbeda;
  jangan mencampur trade aktual dengan simulasi.

### 7. Potensi konflik

- Sinyal M1 dapat bertentangan dengan trend/struktur M5 atau M15; kebijakan
  WAIT/REJECT harus tunggal dan eksplisit.
- Strategy Selector, Hybrid SCALP/TREND, regime, dan entry scoring dapat
  menghasilkan strategi/arah berbeda.
- Risk dan anomaly harus memiliki veto yang jelas; anomali tidak boleh menutup
  posisi otomatis hanya karena entry baru dihentikan.
- Retry dan order ambigu berisiko membuat order duplikat; verifikasi posisi
  aktual serta execution guard yang ada wajib dipertahankan.
- Engine baru tidak boleh menghambat loop tick atau memakai data kosong/stale
  seolah normal.

### 8. Risiko terhadap trading engine lama

- Perubahan format konfigurasi harus mempertahankan default aman dan pembacaan
  JSON lama; perubahan database harus bermigrasi tanpa menghilangkan histori.
- Jangan mengubah izin live, parameter trading, atau perilaku posisi terbuka
  secara otomatis. Jangan memperlebar SL, memakai martingale/recovery lot, atau
  mengelola posisi manual/EA lain.
- Pertahankan urutan pengelolaan posisi, veto risiko final, proteksi magic/
  symbol, guard order ambigu, dan fail-closed saat data wajib tidak tersedia.
- Backtest tidak mereproduksi seluruh kondisi broker, gap, latency, slippage,
  swap, dan konversi mata uang. Profitabilitas belum terbukti dari tes lokal.

### 9. Rencana implementasi yang diusulkan

| Phase | Cakupan |
|---|---|
| 0 | Audit arsitektur - selesai; rencana implementasi disetujui. |
| 1 | Pipeline data, validasi freshness, cache, kontrak hasil, dan sinkronisasi timeframe - selesai. |
| 2 | Perluas market intelligence: regime, struktur, liquidity, dan anomaly - selesai. |
| 3 | Multi-timeframe, selector strategi, false-breakout, dan adaptive entry - selesai. |
| 4 | Exit/risk, termasuk correlation exposure dengan fail-closed pada data tidak cukup - selesai. |
| 5 | Satukan jalur eksekusi tanpa menghilangkan guard atau perilaku order lama - selesai. |
| 6 | Pertahankan News Engine; integrasikan status dan kebijakan data unavailable - selesai. |
| 7 | Performance learning terkendali: validasi/walk-forward, bukti statistik, versi dan rollback; tanpa auto-update parameter live - selesai. |
| 8 | Integrasi seluruh keputusan/veto melalui Central Decision Engine dan satu hasil final - selesai. |
| 9 | Perluas dashboard dari 8 kartu status menjadi 12 engine beserta result, confidence, waktu update, dan reason - selesai. |
| 10 | Unit, integration, architecture, mock MT5, backtest, walk-forward, out-of-sample, fault/performance, dan forward test demo - selesai dalam lingkungan lokal tanpa broker live. |

### 10. Rekomendasi struktur folder

Pertahankan modul lama dan lakukan ekstraksi bertahap agar import/config lama
tetap kompatibel. Kandidat penambahan:

```text
engines/
  contracts.py
  market_structure.py
  liquidity_intelligence_engine.py
  multi_timeframe_engine.py
  strategy_selector.py
  anomaly_detection_engine.py
  execution_intelligence_engine.py
  data_pipeline/
    tick_data_manager.py
    candle_data_manager.py
    indicator_cache.py
    timeframe_synchronizer.py
    market_data_validator.py
    historical_data_manager.py
  master_coordinator.py
tests/
  unit/
  integration/
  architecture/
```

`market_structure.py` dan `strategy_selector.py` sebaiknya menjadi subsystem
yang dipanggil engine pemilik, bukan duplikasi engine keputusan. Pertahankan
`master_coordinator.py` sebagai façade kompatibel selama migrasi; modul core
MT5 hanya dipisah bila satu jalur eksekusi dan pengelolaan posisi tetap terjaga.

## AVENTA PULSE 3.0 - PHASE 1 selesai

> Data pipeline reusable telah ditambahkan dan diintegrasikan pada validasi tick
> serta pengambilan candle/ATR. Perilaku strategi dan parameter live tidak diubah.

### Perubahan yang diterapkan

- `engines/data_pipeline/market_data.py`
  - Menambahkan `MarketDataValidator` untuk timestamp/quote tick dan candle OHLC,
    jumlah data minimum, urutan waktu, serta penolakan candle duplikat/malformed.
  - Menambahkan `TickDataManager` thread-safe untuk menyimpan tick valid terbaru.
  - Menambahkan `HistoricalDataManager` dan `CandleDataManager`; candle tertutup
    divalidasi dan dicache berdasarkan symbol, timeframe, periode, dan bucket bar.
    Data yang tidak tersedia dicoba kembali setelah jeda 5 detik, bukan dianggap
    normal atau disajikan sebagai data valid.
  - Menambahkan `IndicatorCache` terbatas; hasil UNKNOWN (`None`) tidak disimpan,
    sehingga data valid berikutnya dapat dihitung ulang.
  - Menambahkan `MultiTimeframeDataSynchronizer` yang memeriksa candle tertutup,
    alignment, data masa depan, kesegaran, dan jarak waktu antar-timeframe.
- `aventa_pulse.py`
  - `PulseEngine` memakai satu `MarketDataPipeline`; tick malformed tidak
    diteruskan ke momentum/keputusan.
  - `ATRTracker` menggunakan cache candle dan cache indikator bersama untuk
    mencegah pemanggilan rates dan kalkulasi ATR berulang dalam bucket bar yang
    sama. API `calculate_atr` dan aturan trading lama tetap dipertahankan.
- `tests/test_market_data_pipeline.py`
  - Menguji validasi tick/candle, cache per bar dan retry data hilang, cache
    indikator, integrasi ATRTracker, serta penolakan timeframe stale/belum tutup.

### Batasan dan validasi

- Suite penuh: **128 tes lulus**; kompilasi `aventa_pulse.py`, `engines/`, dan
  `tests/` berhasil.
- Sinkronisasi dan konfirmasi M1/M5/M15 tersedia melalui
  `MultiTimeframeEngine`; pengaktifan entry gate bersifat opt-in agar perilaku
  strategi lama tetap dipertahankan sebagai default.
- Tidak ada koneksi MT5 live, pengiriman order, atau perubahan parameter
  trading selama PHASE 1.

## AVENTA PULSE 3.0 - PHASE 2 selesai

> Market Intelligence kini menggabungkan struktur pasar, liquidity sweep, dan
> anomaly detection. Anomaly menjadi veto untuk entry baru; pengelolaan posisi
> terbuka tetap mengikuti alur sebelumnya.

### Perubahan yang diterapkan

- `engines/market_structure.py`
  - Menganalisis HH/HL/LH/LL, BOS/CHoCH, arah struktur, serta level support dan
    resistance menggunakan candle tertutup dan toleransi berbasis ATR.
  - Mengembalikan status UNKNOWN jika candle/ATR tidak cukup atau tidak valid.
- `engines/liquidity_intelligence_engine.py`
  - Mengidentifikasi equal-high/equal-low pools serta sweep yang menembus level,
    ditutup kembali melewati level, dan mendapat konfirmasi harga atau momentum.
- `engines/market_intelligence_engine.py`
  - Menyediakan hasil struktur dan liquidity bersama hasil market yang sudah
    ada, dengan nilai default agar pemanggil lama tetap kompatibel.
- `engines/adaptive_entry_engine.py`
  - Memveto entry jika CHoCH atau liquidity sweep ber-confidence minimal 75%
    berlawanan dengan sinyal momentum.
- `engines/anomaly_detection_engine.py` dan `engines/master_coordinator.py`
  - Menggabungkan anomaly data/pasar dengan hasil Spread Intelligence.
  - Ambang internal: tick stale atau gap lebih dari 30 detik, volatilitas lebih
    dari 2.5x baseline ATR, dan price spike lebih dari 3 ATR.
- `aventa_pulse.py`
  - Mereset buffer momentum setelah gap tick panjang dan menerapkan anomaly gate
    setelah hasil spread tersedia, sehingga tidak membaca hasil spread yang
    belum dihitung atau tertinggal dari tick sebelumnya.
  - Tetap menjalankan pengelolaan posisi sebelum gate entry; anomaly tidak
    memicu penutupan posisi.
- `tests/test_advanced_market_intelligence.py`
  - Menguji struktur/CHoCH, liquidity sweep, integrasi veto entry, price spike,
    tick stale/gap, volatilitas ekstrem, dan penggabungan spread anomaly.

### Batasan dan validasi

- Ambang struktur: toleransi 0.1 ATR dan jarak minimum level 0.2 ATR. Ambang
  liquidity: equal-level 0.15 ATR dan penetrasi sweep minimum 0.05 ATR.
- Umur tick dibandingkan dengan jam lokal host; perbedaan jam host dan timestamp
  broker dapat memengaruhi klasifikasi stale dan perlu dipantau pada pengujian
  demo.
- Suite penuh: **137 tes lulus**; kompilasi `aventa_pulse.py`, `engines/`, dan
  `tests/` berhasil.
- Validasi tidak menghubungkan MT5 live/demo dan tidak mengirim order broker.

## AVENTA PULSE 3.0 - PHASE 3 selesai

> Multi-timeframe, Strategy Selector, false-breakout berbasis ATR, dan gate
> Adaptive Entry ditambahkan sebagai subsystem terpisah. Konfirmasi M1/M5/M15
> bersifat opt-in agar konfigurasi lama tetap mempertahankan perilaku default.

### Perubahan yang diterapkan

- `engines/multi_timeframe_engine.py`
  - Menilai arah M1, M5, dan M15 dari candle tertutup.
  - Sinkronisasi memakai `MultiTimeframeDataSynchronizer` dan hanya
    mengonfirmasi arah bila minimal dua timeframe tersedia dan searah.
  - Data tidak lengkap, stale, belum selesai, atau bertentangan menghasilkan
    status BLOCKED saat mode konfirmasi MTF diaktifkan.
- `engines/strategy_selector.py`
  - Menyatukan pemilihan SCALP/TREND pada satu contract.
  - Profil TREND hanya dipilih saat Hybrid aktif, arah market searah, ADX
    memenuhi batas, slot tersedia, serta konfirmasi MTF lulus bila diwajibkan.
- `engines/adaptive_entry_engine.py`
  - Menambahkan tahap validasi `multi_timeframe_validation`.
  - Menambahkan evaluasi false-breakout dengan confidence minimum 75%.
  - Saat MTF aktif, data MTF yang hilang atau tidak terkonfirmasi memblokir entry
    secara fail-closed.
- `engines/master_coordinator.py`
  - Mengekspos `analyze_multi_timeframe()` dan meneruskan MTF ke Adaptive Entry.
- `aventa_pulse.py` dan `aventa_pulse_gui.py`
  - Menambahkan setting `multi_timeframe_enabled` yang default `false`.
  - Mengambil candle tertutup M1/M5/M15 dan memperbarui state dashboard
    `multi_timeframe_status` serta alasan keputusan.
- `tests/test_multi_timeframe_engine.py`
  - Menguji konflik MTF, data MTF hilang, dan kompatibilitas mode legacy.

### Batasan dan validasi

- Konfirmasi MTF memerlukan minimal 2 dari 3 timeframe mengarah sama dengan
  sinyal entry.
- MTF tidak mengubah pengelolaan posisi terbuka, SL/TP, risk engine, atau
  parameter SCALP/TREND lama secara otomatis.
- Saat MTF dinonaktifkan, jalur Adaptive Entry mempertahankan perilaku lama.
- False-breakout hanya membatalkan entry searah jika confidence valid dan
  minimal 75%; tidak menutup posisi terbuka secara otomatis.
- Suite penuh: **141 tes lulus**; kompilasi `aventa_pulse.py`,
  `aventa_pulse_gui.py`, `engines/`, dan `tests/` berhasil.
- Tidak ada pengujian broker live; pengujian eksekusi tetap memakai mock/simulasi.

## AVENTA PULSE 3.0 - PHASE 4–9

### PHASE 4 — Exposure Intelligence

- `engines/exposure_intelligence_engine.py` menilai exposure arah BUY/SELL,
  mata uang, dan pasangan instrument yang memiliki korelasi konfigurasi.
- Hasil bersifat opt-in melalui `exposure_enabled`; default tetap `false`.
- Setting tersedia untuk batas lot arah, mata uang, dan exposure terkorelasi.
- Posisi terbuka atau kandidat dengan volume/symbol/tipe tidak valid memicu
  BLOCKED bila exposure aktif; tidak ada penutupan posisi otomatis.

### PHASE 5 — Execution Intelligence

- `engines/execution_intelligence_engine.py` menyimpan rekaman ENTRY/CLOSE/MODIFY
  berisi status, retcode, latency, volume, dan slippage point.
- Rekaman bersifat observasional dan tidak menggantikan guard MT5, requote,
  verifikasi posisi, atau proteksi transaksi ambigu yang sudah ada.

### PHASE 6 — News Integration

- News Engine mempertahankan cache kalender, timezone broker, dan kebijakan
  pre/post-news.
- Status unavailable tetap dipisahkan dari data berita normal dan dapat
  dipilih sebagai fail-closed melalui `news_data_required`.

### PHASE 7 — Controlled Performance Learning

- `engines/performance_learning_engine.py` menghasilkan rekomendasi manual dari
  sampel performa rolling.
- Minimum sampel adalah 5 trade; parameter live tidak diubah otomatis.
- Registry versi dan rollback disediakan sebagai metadata terkontrol;
  snapshot disimpan ke `aventa_pulse_learning.json`.

### PHASE 8 — Central Decision

- `engines/central_decision_engine.py` menggabungkan hasil market, spread,
  entry, risk, anomaly, news, MTF, exposure, execution, dan learning.
- Satu hasil central berisi status, action, direction, confidence, reason,
  serta daftar veto. Prioritas core tetap dimulai dari risk/anomaly/execution.

### PHASE 9 — 12 Engine Dashboard

- GUI diperluas menjadi 12 kartu engine:
  Market, Spread, Entry, Exit, Risk, False Breakout, News, Analytics,
  Multi-Timeframe, Exposure, Execution, dan Central Decision.
- Setiap kartu menampilkan status dan detail ringkas; source of truth tetap
  state thread-safe `SharedState` pada `aventa_pulse.py`.
- Tab **Mesin & Analitik** memakai `CTkScrollableFrame` vertikal agar seluruh
  kartu engine dan ringkasan performa tetap dapat diakses pada jendela yang
  lebih pendek.

### Hasil validasi PHASE 4–9

- Suite penuh: **146 tes lulus**.
- `compileall` berhasil untuk `aventa_pulse.py`, `aventa_pulse_gui.py`,
  `engines/`, dan `tests/`.
- Tidak ditemukan byte null pada file Python.
- Pengujian broker, parameter live, dan perubahan posisi otomatis tidak
  dijalankan; seluruh edge case berjalan melalui mock dan simulasi lokal.

## AVENTA PULSE 3.0 - PHASE 10 selesai

### Cakupan validasi final

- Unit test untuk seluruh engine market, entry, exit, risk, news, analytics,
  MTF, exposure, execution, learning, dan central decision.
- Integration test untuk jalur core, shared state/dashboard, konfigurasi
  legacy, rekonsiliasi posisi, dan guard eksekusi.
- Architecture test untuk verifikasi 12 engine dan Central Decision veto.
- Mock MT5 untuk requote, partial fill, order ambigu, offline, slippage,
  stop/modify, dan snapshot posisi.
- Backtest/simulasi untuk entry/exit, spread blocking, data kosong, serta
  input tick/candle offline.
- Walk-forward/out-of-sample melalui pemisahan periode training/test pada
  backtest tuner dan rekomendasi parameter manual.
- Fault/performance check untuk data hilang/stale, konfigurasi invalid,
  ID posisi tidak valid, dan operasi broker offline.

### Hasil validasi akhir

- Suite lengkap: **146 tes lulus**.
- Uji integrasi/mock terpilih: **73 tes lulus**.
- `compileall` lulus untuk aplikasi, GUI, engine, backtest tuner, dan tests.
- Pemeriksaan encoding: tidak ada byte null pada file Python.

### Batasan penerimaan

- Tidak ada order, deal, atau modifikasi posisi real yang dikirim.
- Tidak ada akun REAL atau parameter live yang diubah otomatis.
- Forward test demo belum dinyatakan lulus tanpa terminal MT5 demo, koneksi
  broker, kalender live, dan data tick/candle yang benar-benar tersedia.
- Profitabilitas serta kesesuaian broker hanya dapat dinilai setelah forward
  test demo dan review operasional terpisah dari suite lokal.

# PENELSSMSTORE — Bot Telegram SMM Panel

Bot Telegram profesional untuk berjualan layanan **SMM Panel** (followers, likes, views, komentar, dll) dengan **pembayaran manual yang diverifikasi admin**, terhubung ke API provider SMM, dan dapat berjalan 24 jam di **Termux Android** maupun **VPS Linux**.

> Prinsip utama: **pesanan tidak pernah dikirim ke provider sebelum admin memverifikasi pembayaran.** Setiap invoice hanya bisa diproses satu kali.

---

## Daftar Isi

1. [Ringkasan Fitur](#1-ringkasan-fitur)
2. [Struktur Folder](#2-struktur-folder)
3. [Persyaratan](#3-persyaratan)
4. [Instalasi di VPS (Ubuntu/Debian)](#4-instalasi-di-vps-ubuntudebian)
5. [Instalasi di Termux Android](#5-instalasi-di-termux-android)
6. [Menjalankan Bot 24 Jam](#6-menjalankan-bot-24-jam)
7. [Konfigurasi `.env`](#7-konfigurasi-env)
8. [Konfigurasi Admin](#8-konfigurasi-admin)
9. [Konfigurasi API Provider](#9-konfigurasi-api-provider)
10. [Konfigurasi Metode Pembayaran](#10-konfigurasi-metode-pembayaran)
11. [Alur Pembelian & Verifikasi](#11-alur-pembelian--verifikasi)
12. [Sistem Harga & Markup](#12-sistem-harga--markup)
13. [Status Pesanan](#13-status-pesanan)
14. [Panel Admin](#14-panel-admin)
15. [Notifikasi Otomatis](#15-notifikasi-otomatis)
16. [Database, Transaksi & Backup](#16-database-transaksi--backup)
17. [Keamanan](#17-keamanan)
18. [Pengujian](#18-pengujian)
19. [Troubleshooting](#19-troubleshooting)
20. [Layanan Nokos (Nomor Virtual)](#20-layanan-nokos-nomor-virtual)
21. [Pembayaran Online DOKU (VA BRI & QRIS)](#21-pembayaran-online-doku-va-bri--qris-opsional)
22. [Struk Pembelian, Channel Telegram & Kelola Riwayat Chat](#22-struk-pembelian-channel-telegram--kelola-riwayat-chat)

---

## 1. Ringkasan Fitur

| Kebutuhan | Implementasi |
|---|---|
| Bahasa & library | Python 3, `python-telegram-bot` v21 (async), `httpx`, `aiosqlite`, `python-dotenv` |
| Struktur | Modular: `handlers/` (pelanggan), `admin/` (panel admin), `services/` (logika bisnis), `keyboards/`, `utils/` |
| Katalog | Ambil kategori & layanan dari API provider, tampilkan nama, ID, harga jual, deskripsi, min/max order, estimasi pengerjaan |
| Pencarian | Tombol 🔍 Cari Layanan + command `/search` |
| Harga | Markup global %, markup nominal, markup per kategori, markup per layanan, harga manual per layanan, semua memakai `Decimal` |
| Pembelian | Kategori → layanan → detail → link target → jumlah → validasi → ringkasan → konfirmasi → invoice |
| Nokos | Nomor virtual via API penyedia nomor: negara → layanan → operator → invoice → verifikasi admin → nomor dibeli otomatis → kode SMS dipantau (lihat [bagian 20](#20-layanan-nokos-nomor-virtual)) |
| Bendera negara | Setiap negara provider nokos diberi emoji bendera menurut ISO 3166-1 alpha-2 (`utils/flags.py`); kode tak dikenal memakai 🌐 |
| Platform | Empat tombol hijau di paling atas daftar layanan, urut **Instagram → TikTok → Telegram → WhatsApp**. Tiap tombol membuka sub-kategori platform itu + daftar gabungannya dengan pagination |
| Tampilan | Semua tombol layanan pelanggan (kategori, layanan, pencarian, riwayat, nokos, pembayaran) memakai warna hijau `success`; merah hanya untuk tombol batal |
| Anti-duplikasi | `update_id` Telegram, pembayaran, OTP, bukti foto, dan struk diproses tepat sekali; status pengiriman struk disimpan di SQLite sehingga aman setelah restart |
| Pembayaran | Manual: transfer bank, QRIS (dengan gambar), e-wallet, lainnya. Tanpa deposit/saldo |
| Verifikasi | Bukti foto diteruskan ke admin, admin pilih **Verifikasi** / **Tolak**. Foto bukti bisa dibuka lagi dari detail pesanan pelanggan maupun panel admin |
| Struk | Struk pembelian **PNG** otomatis (desain Canva-inspired, logo & 16 informasi transaksi) setelah pesanan selesai; bisa dibuka lagi dari riwayat |
| Channel Telegram | Struk & notifikasi toko dikirim otomatis ke channel yang diatur admin dari panel (lihat [bagian 22](#22-struk-pembelian-channel-telegram--kelola-riwayat-chat)) |
| Kelola chat | Menu admin untuk menghapus riwayat percakapan tersimpan per pengguna / per rentang waktu / semua, tanpa menyentuh data transaksi |
| Pengiriman | Otomatis ke API provider **hanya setelah** verifikasi; idempoten (tidak mungkin dobel) |
| Status | Menunggu Pembayaran, Menunggu Verifikasi, Ditolak, Sedang Diproses, Pending, Processing, Completed, Partial, Canceled, Failed |
| Panel admin | Dashboard, statistik, pesanan, verifikasi, layanan, kategori, markup, provider, pembayaran, pengguna, broadcast, pengaturan, laporan, backup |
| Notifikasi | Ke pelanggan dan admin pada setiap perubahan penting (lihat [bagian 15](#15-notifikasi-otomatis)) |
| Data | SQLite dengan WAL + transaksi, backup otomatis & manual |
| Keamanan | Token/API key hanya di `.env`, panel admin berbasis Telegram ID, validasi input, harga dihitung dari database, kunci status atomik |

## 2. Struktur Folder

```
PENELSSMSTORE/
├── main.py                  # Entry point, registrasi handler, polling
├── config.py                # Konfigurasi dari .env
├── database.py              # Skema SQLite, transaksi, settings, backup
├── requirements.txt         # server Linux/VPS/Pterodactyl (memuat pillow)
├── requirements-termux.txt  # Termux/Android (tanpa pillow, pakai pkg)
├── .env.example
├── .gitignore
├── README.md
├── handlers/
│   ├── __init__.py
│   ├── user.py              # Menu, katalog, pembelian, bukti bayar, riwayat
│   └── common.py            # Router teks/foto, /cancel, /id, error handler
├── admin/
│   ├── __init__.py
│   └── panel.py             # Dashboard, pesanan, verifikasi, layanan, provider,
│                            # pembayaran, pengguna, broadcast, pengaturan
├── services/
│   ├── __init__.py
│   ├── smm_api.py           # Adapter API SMM (standard/perfectpanel/custom)
│   ├── catalog.py           # Sinkronisasi & query layanan
│   ├── pricing.py           # Markup, harga jual, modal, keuntungan
│   ├── orders.py            # State machine pesanan & pembayaran
│   ├── notify.py            # Notifikasi & broadcast
│   └── jobs.py              # Expiry invoice, sinkron status, backup
├── keyboards/
│   ├── __init__.py
│   ├── menus.py             # Keyboard pelanggan
│   └── admin_kb.py          # Keyboard admin
├── utils/
│   ├── __init__.py
│   ├── helpers.py           # Format uang/waktu, pagination, render aman
│   ├── validators.py        # Validasi link, jumlah, markup, nominal
│   └── logger.py            # Logging console + file rotasi
├── deploy/
│   └── penelssmstore.service
├── tools/
│   └── selfcheck.py         # Uji alur pembayaran tanpa Telegram/internet
├── logs/                    # bot.log (dibuat otomatis)
├── backups/                 # backup .db (dibuat otomatis)
└── data/                    # penelssmstore.db (dibuat otomatis)
```

## 3. Persyaratan

- Python **3.10+** (sudah diuji di Python 3.12 dan 3.14; Termux saat ini memakai 3.14).
- Token bot dari [@BotFather](https://t.me/BotFather).
- Telegram ID admin (bisa dilihat dengan command `/id` di bot).
- API key & URL SMM Panel yang kompatibel dengan API standar SMM.
- Koneksi internet stabil.

Instal dependensi:

```bash
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install --upgrade pip
pip install -r requirements.txt
```

## 4. Instalasi di VPS (Ubuntu/Debian)

### 4.1 Siapkan sistem

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y python3 python3-venv python3-pip sqlite3 rsync
```

### 4.2 Buat user & folder

```bash
sudo adduser --disabled-password --gecos "" penelssm
sudo mkdir -p /opt/PENELSSMSTORE
sudo chown -R penelssm:penelssm /opt/PENELSSMSTORE
```

### 4.3 Upload proyek

Dari komputer lokal (ganti IP & path):

```bash
rsync -avz --exclude venv --exclude .env ./PENELSSMSTORE/ user@IP_VPS:/opt/PENELSSMSTORE/
```

Atau clone dari Git:

```bash
sudo -u penelssm git clone URL_REPO /opt/PENELSSMSTORE
```

### 4.4 Instal dependensi

```bash
cd /opt/PENELSSMSTORE
sudo -u penelssm python3 -m venv venv
sudo -u penelssm venv/bin/pip install --upgrade pip
sudo -u penelssm venv/bin/pip install -r requirements.txt
```

### 4.5 Konfigurasi

```bash
sudo -u penelssm cp .env.example .env
sudo -u penelssm nano .env       # isi BOT_TOKEN & ADMIN_IDS
sudo chmod 600 .env
```

### 4.6 Uji jalankan

```bash
sudo -u penelssm venv/bin/python main.py
```

Buka Telegram, kirim `/start` ke bot. Jika muncul menu, tekan `Ctrl+C` lalu lanjut ke [bagian 6](#6-menjalankan-bot-24-jam) untuk menjalankan sebagai service.

## 5. Instalasi di Termux Android

### 5.1 Update & install paket

```bash
pkg update -y && pkg upgrade -y
pkg install -y python git nano sqlite tmux libjpeg-turbo zlib
```

Di Termux **jangan** memasang Pillow lewat `pip`. PyPI tidak menyediakan wheel
Android sehingga `pip install pillow` berakhir gagal saat kompilasi
(`The headers or library files could not be found for jpeg`) dan struk akhirnya
terkirim sebagai teks. Pakai paket bawaan Termux yang sudah siap pakai berikut
font DejaVu untuk struk:

```bash
pkg install -y python-pillow ttf-dejavu
```

Bot juga mencoba memasangnya otomatis lewat `pkg` saat start, dan Pillow dari
Termux tetap terbaca walau bot dijalankan di dalam venv. Di Termux **jangan**
memakai `requirements.txt` (isinya memuat `pillow==11.3.0` untuk server) —
pakai `requirements-termux.txt` pada langkah 5.3.

### 5.2 Ambil proyek

Salin folder proyek ke Termux (via Git, file manager, atau `termux-setup-storage` + `cp`):

```bash
termux-setup-storage          # izinkan akses penyimpanan (opsional)
cd ~
git clone URL_REPO PENELSSMSTORE   # atau: cp -r /sdcard/PENELSSMSTORE ~/
cd ~/PENELSSMSTORE
```

### 5.3 Install dependensi

```bash
pip install --upgrade pip
pip install -r requirements-termux.txt
```

`requirements-termux.txt` isinya sama dengan `requirements.txt` **tanpa**
`pillow`, karena Pillow sudah dipasang lewat `pkg install python-pillow` di
langkah 5.1. Jangan menjalankan `pip install -r requirements.txt` di Termux:
pip akan mencoba mengompilasi Pillow dari source dan berhenti dengan
`The headers or library files could not be found for jpeg` /
`Failed building wheel for pillow`.

> Jika `pip` mengeluh soal `externally-managed-environment`, jalankan `pip install --break-system-packages -r requirements-termux.txt` atau gunakan virtualenv (`python -m venv venv && source venv/bin/activate`).

### 5.4 Konfigurasi `.env`

```bash
cp .env.example .env
nano .env
```

Isi `BOT_TOKEN` dan `ADMIN_IDS`, simpan (`Ctrl+O`, Enter, `Ctrl+X`).

### 5.5 Jalankan

```bash
sh deploy/termux-supervisor.sh
```

Supervisor menjalankan `python main.py`, mencatat setiap kematian ke
`logs/supervisor.log`, dan menyalakan bot lagi otomatis (jeda 5 detik, naik
sampai 60 detik bila bot langsung mati berulang). Hentikan dengan `Ctrl+C`.

Untuk menjalankan tanpa supervisor (misalnya saat mengetes), pakai
`python main.py`; hentikan dengan `Ctrl+C` agar database ditutup dengan aman.

### 5.6 Menjalankan ulang & menjaga tetap hidup

```bash
termux-wake-lock                # cegah Android mematikan proses
tmux new -s penelssm            # buat sesi tmux
sh deploy/termux-supervisor.sh
# tekan Ctrl+B lalu D untuk keluar dari sesi tanpa mematikan bot
```

Baris `Killed` di terminal **bukan** crash Python, melainkan SIGKILL dari
Android (phantom process killer / penghemat baterai). Supervisor akan
menyalakannya lagi selama sesi Termux masih hidup. Supaya tidak dibunuh sama
sekali:

- jalankan `termux-wake-lock` (sudah otomatis oleh supervisor);
- nonaktifkan optimasi baterai untuk Termux di pengaturan Android;
- di Android 12+, matikan phantom process killer lewat ADB:
  `adb shell settings put global settings_enable_monitor_phantom_procs false`
  (kembalikan dengan nilai `true` bila tidak diperlukan lagi).

Log: `logs/supervisor.log` (riwayat start/stop dan kode keluar),
`logs/console.log` (output terminal bot), `logs/bot.log` (log aplikasi).

- Melihat bot: `tmux attach -t penelssm`
- Menghentikan bot: masuk sesi lalu `Ctrl+C`, atau `tmux kill-session -t penelssm`
- Menjalankan lagi: `tmux new -s penelssm 'python main.py'`

**Autostart setelah HP restart (butuh aplikasi Termux:Boot):**

```bash
mkdir -p ~/.termux/boot
cat > ~/.termux/boot/start-penelssm.sh <<'EOF'
#!/data/data/com.termux/files/usr/bin/sh
termux-wake-lock
cd ~/PENELSSMSTORE
tmux new-session -d -s penelssm 'sh deploy/termux-supervisor.sh'
EOF
chmod +x ~/.termux/boot/start-penelssm.sh
```

Nonaktifkan optimasi baterai untuk Termux agar proses tidak dimatikan Android.

## 6. Menjalankan Bot 24 Jam

### 6.1 VPS dengan systemd (disarankan)

Unit contoh tersedia di `deploy/penelssmstore.service` (sudah memakai `/opt/PENELSSMSTORE` dan user `penelssm` — sesuaikan bila berbeda):

```bash
sudo cp deploy/penelssmstore.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now penelssmstore
```

Perintah operasional:

```bash
sudo systemctl status penelssmstore      # status
sudo systemctl restart penelssmstore     # restart
sudo systemctl stop penelssmstore        # berhenti
journalctl -u penelssmstore -f           # log realtime
tail -f logs/bot.log                     # log aplikasi
```

Service memakai `Restart=always`, sehingga bot otomatis hidup lagi setelah crash dan otomatis aktif setelah VPS reboot (`enable`).

### 6.2 Alternatif process manager

- **pm2**: `pm2 start "venv/bin/python main.py" --name penelssmstore && pm2 save && pm2 startup`
- **supervisor**: program `command=/opt/PENELSSMSTORE/venv/bin/python /opt/PENELSSMSTORE/main.py`, `directory=/opt/PENELSSMSTORE`, `autostart=true`, `autorestart=true`
- **screen/tmux** untuk penggunaan sederhana.

> Jangan menjalankan dua instance dengan token yang sama — Telegram akan menolak dengan error `Conflict: terminated by other getUpdates`.

## 7. Konfigurasi `.env`

| Variabel | Wajib | Default | Keterangan |
|---|---|---|---|
| `BOT_TOKEN` | ✅ | — | Token dari @BotFather |
| `ADMIN_IDS` | ✅ | — | Telegram ID admin, pisahkan koma: `123,456` |
| `BOT_NAME` | — | `PENELSSMSTORE` | Nama toko (dipakai saat pertama inisialisasi DB) |
| `TIMEZONE` | — | `Asia/Jakarta` | Zona waktu tampilan tanggal |
| `CURRENCY` | — | `IDR` | Label mata uang |
| `DB_PATH` | — | `data/penelssmstore.db` | Path database (relatif ke folder proyek) |
| `LOG_LEVEL` | — | `INFO` | `DEBUG` untuk diagnosis |
| `DEFAULT_MARKUP_PERCENT` | — | `20` | Markup awal saat database pertama dibuat |
| `DEFAULT_MARKUP_FIXED` | — | `0` | Markup nominal awal |
| `PAYMENT_TIMEOUT_MINUTES` | — | `120` | Batas bayar awal (menit) |
| `STATUS_SYNC_INTERVAL` | — | `300` | Interval cek status ke provider (detik) |
| `HTTP_TIMEOUT` | — | `30` | Timeout request API provider |
| `BACKUP_INTERVAL_HOURS` | — | `24` | Interval backup otomatis |
| `BACKUP_KEEP` | — | `14` | Jumlah file backup yang disimpan |
| `MENU_BANNER` | — | `assets/banner.jpg` | Banner menu utama: URL `https://`, `file_id` Telegram, atau path file lokal. Bisa juga diganti dari **Panel Admin → ⚙️ Pengaturan Bot → 🖼️ Banner Menu** (kirim foto) |

**Penting:** nilai `DEFAULT_MARKUP_*`, `PAYMENT_TIMEOUT_MINUTES`, dan `STATUS_SYNC_INTERVAL` hanya dipakai saat database **pertama kali** dibuat. Setelah itu ubah melalui panel admin.

Jangan pernah membagikan isi `.env` atau meng-commit-nya (sudah masuk `.gitignore`).

## 8. Konfigurasi Admin

1. Jalankan bot, kirim `/start`, lalu `/id` → catat **Telegram ID** kamu.
2. Isi `ADMIN_IDS` di `.env`, contoh `ADMIN_IDS=123456789` (boleh lebih dari satu, pisahkan koma).
3. Restart bot.
4. Kirim `/admin` atau tekan tombol **🛠️ Panel Admin** di menu utama.

Akses panel dicek pada setiap callback dan setiap input admin — pengguna lain tidak bisa membuka panel meski menekan tombol lama. API key provider selalu ditampilkan tersamarkan.

## 9. Konfigurasi API Provider

### 9.1 Menambah provider

Panel Admin → **🔌 API Provider** → **➕ Tambah Provider**, lalu kirim:

Untuk **PusatPanelSMM** cukup API Key dan Secret Key saja:

```
API_KEY|SECRET_KEY
```

Nama (`PusatPanel`), URL (`https://pusatpanelsmm.com/api/json.php`), dan adapter (`pusatpanel`) diisi otomatis.

Untuk provider lain, kirim format lengkap:

```
Nama|URL|API_KEY|SECRET_KEY|adapter|config_json
```

- `SECRET_KEY`: hanya untuk provider yang memerlukannya, contohnya **PusatPanelSMM**. Boleh dikosongkan untuk provider lain.
- `adapter`: `standard` (default), `perfectpanel`, `pusatpanel`, atau `custom`. Jika dikosongkan, URL `pusatpanelsmm.com` otomatis memakai `pusatpanel`.
- `config_json`: opsional, lihat contoh di bawah.

Format lama `Nama|URL|API_KEY|adapter|config_json` tetap didukung.

Setelah tersimpan:

1. Buka provider → **🧪 Tes Koneksi** (membaca saldo dan/atau daftar layanan).
2. Buka provider → **🔄 Sinkron Layanan** (mengisi kategori & layanan ke database).
3. Cek **💰 Cek Saldo** bila endpoint saldo didukung.

### 9.2 Format API standar yang didukung

Adapter `standard` mengirim `POST` form-urlencoded:

| Aksi | Parameter |
|---|---|
| Daftar layanan | `key`, `action=services` |
| Tambah pesanan | `key`, `action=add`, `service`, `link`, `quantity` |
| Cek status | `key`, `action=status`, `order` |
| Saldo | `key`, `action=balance` |

Respons wajib JSON. Format yang dikenali: array layanan, `{"services": [...]}`, `{"data": [...]}`, atau objek berisi layanan. Error `{"error": "..."}` akan ditampilkan ke admin/pelanggan dengan rapi.

### 9.3 Menyesuaikan provider yang berbeda

**Jangan mengasumsikan semua provider identik.** Sesuaikan lewat `config_json` (di menu provider → **🧩 Ubah Adapter/Config**):

```json
{
  "method": "POST",
  "auth": {"mode": "header", "header": "X-API-KEY"},
  "actions": {
    "services": "listServices",
    "add": "newOrder",
    "status": "orderStatus",
    "balance": "getBalance"
  },
  "extra_params": {"format": "json"},
  "service_fields": {"id": "service_id", "name": "title", "rate": "price"}
}
```

Pilihan `auth.mode`:

- `body` (default): key dikirim sebagai field body (`{"param": "key"}` untuk nama field lain).
- `header`: key dikirim di header (`{"header": "X-API-KEY"}`).
- `query`: key dikirim sebagai query string (`{"param": "api_key"}`).

Pilihan lain:

- `"method": "GET"` bila provider memakai GET.
- `"service_fields"` untuk memetakan nama field respons (`id`, `name`, `rate`, `category`, `min`, `max`, `description`, `avg_time`).
- `"extra_params"` untuk parameter tambahan yang diwajibkan provider.

Jika provider memakai bentuk payload yang sama sekali berbeda (bukan form/query standar), tambahkan adapter baru di `services/smm_api.py` lalu daftarkan di `ADAPTERS`. Struktur `SMMAdapter` sudah memisahkan transport (`_request`) dari normalisasi data, sehingga mudah diperluas tanpa menyentuh handler.

### 9.4 PusatPanelSMM (api_key + secret_key)

Bot sudah menyertakan adapter bawaan **`pusatpanel`** untuk API:

```
POST https://pusatpanelsmm.com/api/json.php
Field: api_key, secret_key, action
Respons: {"status": true|false, "data": ...}
```

Cara menambahkan:

1. Ambil **API KEY** dan **SECRET KEY** di halaman *Profil Saya* PusatPanelSMM.
2. Panel Admin → **🔌 API Provider** → **➕ Tambah Provider**, lalu kirim cukup:

```
API_KEY|SECRET_KEY
```

Format lengkap berikut juga tetap diterima:

```
PusatPanel|https://pusatpanelsmm.com/api/json.php|API_KEY|SECRET_KEY|pusatpanel
```

3. Buka provider → **🧪 Tes Koneksi** (adapter memanggil `action=profile` untuk saldo dan `action=services` untuk daftar layanan).
4. Buka provider → **🔄 Sinkron Layanan**.
5. Kunci bisa diisi lewat tombol, tanpa mengetik format: di daftar provider tekan
   **🔑 Tambah API Key** atau **🗝️ Tambah Secret Key**, pilih provider, lalu kirim
   nilainya. Bisa juga dari detail provider (**🔑 Tambah/Perbarui API Key**,
   **🗝️ Tambah/Perbarui Secret Key**). Pesan yang berisi kunci langsung dihapus
   bot setelah disimpan, jadi kunci tidak tertinggal di riwayat chat.

Pemetaan aksi yang dipakai bot:

| Kebutuhan bot | Aksi PusatPanelSMM | Parameter |
|---|---|---|
| Daftar layanan | `services` | `api_key`, `secret_key` |
| Buat pesanan | `order` | `service`, `data` (link/username target), `quantity` |
| Cek status | `status` | `id` |
| Saldo / profil | `profile` | - |
| Batalkan pesanan | `cancel` | `order` |

Catatan:

- Field layanan `price` dibaca sebagai harga provider per 1.000 unit, `note` sebagai deskripsi, dan `category` sebagai kategori.
- Jika provider membalas `{"status": false, "data": {"msg": ...}}`, pesan `msg` ditampilkan apa adanya ke admin/pelanggan dan pesanan ditandai gagal dikirim (tidak pernah dianggap sukses).
- Secret key disimpan di database dan hanya ditampilkan tersamarkan di panel admin.

### 9.5 Perilaku sinkronisasi

- Kategori baru dibuat otomatis dari field kategori layanan (API SMM standar tidak menyediakan endpoint kategori terpisah).
- Nama, harga provider, min/max, deskripsi, estimasi diperbarui.
- **Markup & status aktif yang diatur admin tidak diubah** saat sinkronisasi.
- Layanan yang tidak lagi dikembalikan provider otomatis dinonaktifkan (tidak dijual) tetapi riwayat pesanan lama tetap utuh.

## 10. Konfigurasi Metode Pembayaran

Panel Admin → **💳 Metode Pembayaran** → **➕ Tambah Metode**:

```
jenis|label|detail
```

Contoh:

```
bank|BCA|No. Rek 1234567890 a.n. Nama Pemilik
qris|QRIS All Payment|Scan QRIS di bawah ini
ewallet|DANA|08123456789 a.n. Nama Pemilik
```

- **Ubah nomor rekening/informasi**: buka metode → **✏️ Ubah Label & Detail**.
- **Ganti gambar QRIS**: buka metode → **🖼️ Ganti Gambar QRIS**, lalu kirim foto. Gambar akan dikirim otomatis saat pelanggan memilih QRIS.
- **Aktif/nonaktif**: tombol 🟢/🔴 pada detail metode.
- **Batas waktu pembayaran**: Panel Admin → **⚙️ Pengaturan Bot** → **⏰ Batas Bayar** (5–10080 menit).

Bot **tidak** memakai deposit/saldo dan **tidak** memakai Telegram Payments/Stars: pelanggan membayar langsung per invoice, lalu admin memverifikasi bukti transfer. Ini sesuai ketentuan pembayaran manual.

## 11. Alur Pembelian & Verifikasi

1. Pelanggan memilih kategori.
2. Memilih layanan.
3. Bot menampilkan detail (harga/1K, min/max, estimasi, deskripsi).
4. Pelanggan memasukkan link/username target.
5. Pelanggan memasukkan jumlah pesanan.
6. Bot memvalidasi link dan jumlah (min/max layanan).
7. Bot menampilkan ringkasan pembelian.
8. Pelanggan menekan **Konfirmasi Pesanan**.
9. Bot membuat invoice (`INV-YYYYMMDD-XXXX`) dengan batas waktu.
10. Pelanggan memilih metode dan melakukan pembayaran.
11. Pelanggan mengirim **foto bukti transfer** ke bot.
12. Bot meneruskan bukti + ringkasan ke semua admin, dengan tombol Verifikasi/Tolak.
13. Admin memeriksa mutasi pembayaran.
14. Admin menekan **Verifikasi** atau **Tolak** (dengan alasan).
15. Jika **Verifikasi**: status pembayaran menjadi `paid`, pesanan berstatus `queued`.
16. Bot mengirim pesanan ke API provider secara otomatis.
17. Bot menyimpan ID pesanan provider.
18. Bot memberi notifikasi ke pelanggan dan admin.

Pengamanan:

- Tombol konfirmasi tidak membawa harga — harga selalu dihitung ulang dari database.
- Bukti kedua untuk invoice yang sama ditolak.
- Invoice kedaluwarsa tidak bisa dibayar dan tidak diproses.
- Pembayaran ditolak → tidak ada pengiriman ke provider.
- Verifikasi memakai klaim atomik (`UPDATE ... WHERE payment_status = 'awaiting_verification'`), jadi klik ganda atau dua admin bersamaan hanya menghasilkan satu pengiriman.
- Pengiriman provider memakai klaim atomik kedua (`order_status IN ('queued','submission_failed')`).
- Jika API provider gagal, status menjadi `submission_failed`; admin bisa **🚀 Kirim ke Provider** untuk mencoba lagi (tetap satu kali per percobaan sukses).

## 12. Sistem Harga & Markup

Rumus:

```
harga jual / 1.000 = harga provider × (1 + markup_persen/100) + markup_nominal
total bayar        = ceil(harga jual / 1.000 × jumlah)
modal provider     = ceil(harga provider / 1.000 × jumlah)
keuntungan         = total bayar − modal provider
```

Urutan prioritas markup:

1. **Harga manual** layanan (menimpa semua).
2. **Markup layanan** (persen & nominal).
3. **Markup kategori**.
4. **Markup global**.

Semua perhitungan memakai `Decimal`; harga per 1.000 disimpan 2 desimal, total dibulatkan **ke atas** ke rupiah sehingga tidak ada kerugian akibat pembulatan.

Contoh: harga provider Rp 10.000/1K, markup layanan 5%, markup nominal global Rp 750:

- harga jual = 10.000 × 1,05 + 750 = **Rp 11.250 / 1K**
- pesanan 2.500 unit = 11.250 × 2,5 = **Rp 28.125**
- modal = 10.000 × 2,5 = Rp 25.000 → keuntungan **Rp 3.125**

Pengaturan tersedia di Panel Admin → **🏷️ Harga & Markup** (global), **📂 Kelola Kategori** (per kategori), **🛍️ Kelola Layanan** (per layanan, termasuk aktif/nonaktif dan reset markup).

## 13. Status Pesanan

**Status pembayaran** (`payment_status`):

| Nilai | Tampilan |
|---|---|
| `pending_payment` | Menunggu Pembayaran |
| `awaiting_verification` | Menunggu Verifikasi Admin |
| `paid` | Pembayaran Diterima |
| `rejected` | Pembayaran Ditolak |
| `expired` | Kedaluwarsa |

**Status pesanan** (`order_status`):

| Nilai | Tampilan |
|---|---|
| `waiting_payment` | Menunggu Pembayaran |
| `waiting_verification` | Menunggu Verifikasi Admin |
| `payment_rejected` | Pembayaran Ditolak |
| `payment_expired` | Kedaluwarsa |
| `queued` / `submitting` | Sedang Diproses |
| `submission_failed` | Gagal Dikirim ke Provider |
| `pending` | Pending |
| `processing` | Processing |
| `completed` | Completed |
| `partial` | Partial |
| `canceled` | Canceled |
| `failed` | Failed |

Status provider dinormalisasi otomatis (`In progress` → processing, `Cancelled` → canceled, dll). Pelanggan dapat memperbarui status lewat menu **🔎 Cek Pesanan** → **🔄 Cek Status**; bot juga menyinkronkan otomatis setiap `STATUS_SYNC_INTERVAL` detik.

## 14. Panel Admin

Buka dengan `/admin`. Menu:

- **📊 Dashboard** — pengguna, total pesanan, antrean verifikasi, pesanan berjalan, pendapatan & keuntungan bulan ini, jumlah layanan/kategori/provider/metode, plus peringatan konfigurasi.
- **📈 Statistik & 📑 Laporan Transaksi** — hari ini / 7 hari / 30 hari / semua: pendapatan, modal, keuntungan, rata-rata transaksi, layanan terlaris, rincian status.
- **🧾 Daftar Pesanan** — filter semua/verifikasi/diproses/selesai; detail lengkap, bukti transfer, keuntungan per pesanan.
- **💳 Verifikasi Pembayaran** — antrean bukti; **Verifikasi** / **Tolak** (alasan).
- **🛍️ Kelola Layanan** — cari, lihat detail, aktif/nonaktif, markup persen/nominal, harga manual, reset markup.
- **📂 Kelola Kategori** — aktif/nonaktif, markup per kategori.
- **🏷️ Harga & Markup** — markup global dan penjelasan prioritas.
- **🔌 API Provider** — tambah/ubah URL/API key/secret key/config, tes koneksi, sinkron layanan, cek saldo, jadikan default, aktif/nonaktif.
- **💳 Metode Pembayaran** — tambah/ubah/hapus, gambar QRIS, aktif/nonaktif.
- **👥 Kelola Pengguna** — daftar, jumlah pesanan, total pembayaran, blokir/buka blokir.
- **📢 Broadcast** — kirim pesan ke semua pengguna aktif dengan jeda anti flood. Proses berjalan di latar belakang (bot tetap melayani pengguna lain), progres & ringkasan dikirim ke chat admin, dan pesan yang HTML-nya ditolak Telegram otomatis dikirim ulang sebagai teks biasa.
- **⚙️ Pengaturan Bot** — nama toko, tagline menu, info toko, banner menu (kirim foto atau URL), kontak admin, panduan, batas bayar, interval sinkron status (langsung diterapkan).
- **💾 Backup** — backup manual database.
- Pada detail pesanan: verifikasi/tolak, **🖼️ Lihat Bukti Pembayaran** (buka foto ukuran penuh), kirim ulang ke provider, sinkron status, ubah status manual (pending/processing/completed/partial/canceled/failed), dan batalkan pesanan dengan alasan.
- **📢 Pengaturan Channel Telegram** — tambah/ubah/hapus channel, aktif/nonaktif struk, notifikasi pesanan, notifikasi pembayaran, format caption, tes koneksi, dan cek izin bot.
- **🧹 Kelola Chat Bot** — hapus riwayat chat satu pengguna, bersihkan riwayat lebih dari 7/30/90 hari, atau hapus semua (dengan backup otomatis lebih dulu).

## 15. Notifikasi Otomatis

**Ke pelanggan:** pesanan dibuat (invoice), bukti sedang diverifikasi, pembayaran disetujui, pembayaran ditolak, pesanan sedang diproses (ID provider), perubahan status, selesai/partial/canceled/failed, invoice kedaluwarsa, pembatalan oleh admin.

**Ke admin:** pesanan baru, bukti pembayaran masuk (foto diteruskan + ringkasan), antrean verifikasi, pembayaran terverifikasi tetapi pengiriman gagal, pesanan berhasil dikirim ke provider, perubahan status akhir, dan error API yang membuat pengiriman gagal.

Semua pengiriman melewati pembatas laju per chat (`utils/throttle.py`): minimal ±1,05 detik antar-pesan ke chat yang sama, sehingga ketukan tombol beruntun tidak memicu HTTP 429. Pesan panjang dipotong dengan `clip_html_text` agar tag/entity HTML tetap valid dan notifikasi tidak hilang karena `BadRequest`.

**Ke channel Telegram (opsional):** pesanan baru, bukti pembayaran masuk, pembayaran berhasil/gagal, pesanan diproses, selesai, gagal, pembelian nomor virtual, dan OTP diterima. Foto bukti transfer dan kode OTP **tidak** dipublikasikan ke channel; struk yang dikirim hanya memuat informasi aman untuk dibagikan. Setiap grup notifikasi bisa dinyalakan/dimatikan dari panel admin.

## 16. Database, Transaksi & Backup

SQLite dalam mode **WAL** dengan `foreign_keys` dan `busy_timeout`. Semua penulisan penting dibungkus `BEGIN IMMEDIATE` + commit/rollback.

Tabel: `users`, `providers`, `categories`, `services`, `payment_methods`, `orders`, `payments`, `nokos_orders`, `settings`, `audit_log`, `processed_updates`, `processed_events`, `receipts`, `chat_logs`.

- Data bertahan setelah restart (file `data/penelssmstore.db`).
- Bukti transfer disimpan sebagai `file_id` Telegram + referensi pesan, pengirim (`sender_id`), nominal, dan waktu; gambar tetap tersedia di chat dan bisa dibuka kembali dari detail pesanan.
- Struk disimpan di `receipts` (satu baris per transaksi) beserta `file_id` hasil kiriman agar bisa dikirim ulang dari riwayat.
- **Backup otomatis** setiap `BACKUP_INTERVAL_HOURS` ke `backups/`, menyimpan `BACKUP_KEEP` file terakhir.
- **Backup manual**: Panel Admin → 💾.
- **Restore**:

```bash
sudo systemctl stop penelssmstore
cp data/penelssmstore.db data/penelssmstore.db.sebelum-restore
cp backups/penelssmstore-YYYYMMDD-HHMMSS.db data/penelssmstore.db
rm -f data/penelssmstore.db-wal data/penelssmstore.db-shm
sudo systemctl start penelssmstore
```

Selalu hentikan bot sebelum menyalin file database secara manual; gunakan tombol backup untuk salinan yang konsisten saat bot berjalan.

### Anti-duplikasi & satu instance

- **Update Telegram**: setiap `update_id` diklaim lebih dulu di tabel `processed_updates` (grup handler `-1`). Update yang dikirim ulang Telegram, atau diterima setelah restart, langsung dihentikan sebelum handler mana pun berjalan.
- **Pembayaran**: verifikasi memakai `UPDATE ... WHERE payment_status IN (...)` di dalam `BEGIN IMMEDIATE`, jadi satu invoice hanya diproses sekali (manual maupun DOKU).
- **OTP nokos**: kode hanya dinotifikasi bila berbeda dari `sms_code` terakhir yang tersimpan di pesanan.
- **Kunci idempoten tambahan**: tabel `processed_events` menyediakan `claim_event()` untuk kunci seperti `doku:<invoice>:paid`.
- **Satu instance**: `main.py` mengambil lock `data/bot.lock`; bila masih dipegang proses lain, bot berhenti dengan pesan jelas alih-alih polling ganda.
- Catatan update lebih tua dari 7 hari dibersihkan otomatis oleh job harian `cleanup_updates`.

## 17. Keamanan

- Token bot & API key hanya di `.env` (tidak pernah dikirim ke pengguna; API key ditampilkan tersamarkan di panel admin).
- Panel admin & semua aksi admin diverifikasi terhadap `ADMIN_IDS` di setiap callback/input.
- Semua query memakai parameter terikat (anti SQL injection).
- Input divalidasi: link/username, jumlah (min/max), markup, nominal, harga, URL, JSON config.
- Harga tidak pernah diambil dari callback/data pelanggan — selalu dihitung dari layanan di database.
- Satu invoice hanya bisa punya satu bukti aktif dan satu verifikasi; pengiriman provider idempoten.
- Status pesanan tidak bisa dikirim ke provider kecuali `payment_status = 'paid'`.
- Aktivitas penting dicatat di `audit_log` dan `logs/bot.log` (rotasi 5 × 5 MB).
- Batasi permission file:

```bash
chmod 600 .env
chmod 700 data backups
```

- Jangan jalankan bot sebagai root; gunakan user khusus (`penelssm`).

## 18. Pengujian

Tersedia pemeriksaan mandiri tanpa Telegram/internet:

```bash
python tools/selfcheck.py
```

Hasil pada build ini: **187 pemeriksaan lulus**, mencakup:

- perhitungan markup, prioritas markup, harga manual, pembulatan ke atas;
- validasi link & jumlah;
- pesanan **tidak** dikirim ke provider sebelum verifikasi;
- bukti pembayaran, penolakan bukti ganda;
- verifikasi mengirim tepat satu kali, verifikasi/pengiriman ulang ditolak;
- pembayaran ditolak & invoice kedaluwarsa tidak diproses;
- invoice unik, backup & restore baca ulang;
- sinkronisasi katalog & penonaktifan layanan yang hilang dari API;
- race condition dua admin → hanya satu pengiriman;
- struk PNG dibuat sekali per transaksi selesai, terkirim ke pembeli + channel, tidak dobel saat dipanggil ulang, dan tidak dibuat untuk pesanan belum dibayar;
- konfigurasi channel (username/URL/ID, caption) dan pemeriksaan izin bot;
- struk, cek status, cek SMS, dan tombol Selesai hanya diproses untuk **pemilik pesanan** (callback ID palsu ditolak);
- klaim notifikasi channel dilepas saat pengiriman gagal sehingga bisa dicoba ulang, dan tidak dikirim ganda saat berhasil;
- draft pesanan diklaim sebelum invoice dibuat sehingga dua ketukan beruntun tidak membuat dua invoice;
- notifikasi rekonsiliasi DOKU memakai baris baru asli (bukan `\n` literal);
- mode polling menghapus webhook lama lebih dulu agar tidak gagal `409 Conflict`;
- pesanan berbayar yang macet di `submitting` (SMM) atau `buying` (nokos) karena proses berhenti saat memanggil provider ditandai gagal-kirim setelah 15 menit, admin diberi tahu untuk memeriksa panel provider lebih dulu, tidak ada pengiriman/pembelian ulang otomatis, dan hasil provider yang datang terlambat tetap disimpan agar pesanan tidak dikirim/beli dobel (mekanismenya dipusatkan di `services/recovery.py`);
- pesanan hasil pemulihan yang ternyata **sudah ada** di provider bisa diisi ID pesanan/nomor-nya dari Panel Admin (tombol **Isi ID Provider** di detail pesanan SMM, **Isi ID Provider** di detail nokos); ID yang tersimpan membuat tombol kirim/beli ulang hilang sehingga pesanan tidak dobel, dengan validasi format, audit log, dan notifikasi pelanggan;
- penghapusan riwayat chat per pengguna/semua **tidak** menghapus pesanan, pembayaran, bukti, atau struk.

Selain itu sudah diverifikasi: seluruh file berhasil dikompilasi, semua modul dapat di-import, `build_application()` berhasil mendaftarkan seluruh handler, dan setiap keyboard dapat dirender.

## 19. Troubleshooting

| Gejala | Penyebab & solusi |
|---|---|
| Bot tidak merespons | Token salah/kosong, atau bot tidak jalan. Cek `logs/bot.log`. |
| `Conflict: terminated by other getUpdates` | Ada instance lain dengan token sama. Hentikan salah satu (`systemctl stop`, `tmux kill-session`). |
| `ModuleNotFoundError` | Virtualenv belum aktif / dependensi belum di-install. Jalankan `source venv/bin/activate` lalu `pip install -r requirements.txt`. |
| Peringatan timezone | `pip install tzdata`, lalu set `TIMEZONE=Asia/Jakarta`, restart. |
| Panel admin tidak bisa dibuka | `ADMIN_IDS` belum diisi / belum restart. Gunakan `/id` untuk melihat ID. |
| "Belum ada layanan" | Tambahkan provider, tes koneksi, lalu sinkron layanan. |
| "Format daftar layanan provider tidak dikenali" | Sesuaikan `actions`/`service_fields` di config provider (bagian 9.3). |
| API error 401/403 | API key salah atau IP VPS belum di-whitelist provider. |
| Harga tidak berubah | Lakukan sinkron layanan; markup admin tidak ditimpa sync. |
| Pelanggan tidak bisa bayar | Pastikan minimal satu metode pembayaran aktif. |
| Alert `Error bot: NetworkError: httpx.ReadError` | Gangguan koneksi Telegram sesaat, bukan bug bot. Sejak versi terbaru error ini hanya dicatat di log (tidak lagi dikirim sebagai alert admin). Bila berulang, cek koneksi/DNS server dan `HTTP_TIMEOUT`. |
| `Tidak dapat menghubungi DOKU` | Koneksi ke `api.doku.com` terputus/timeout. Coba lagi; bila terus terjadi, cek DNS/firewall server. |
| `database is locked` | Jangan buka database dengan tool lain saat bot berjalan; gunakan fitur backup. |
| Gambar QRIS tidak muncul | `file_id` hanya valid untuk bot yang sama; upload ulang gambar setelah mengganti token. |
| Bot mati setelah keluar Termux | Gunakan `termux-wake-lock`, tmux, dan nonaktifkan optimasi baterai; lihat bagian 5.6. |
| Service gagal start | Cek path di unit (`/opt/PENELSSMSTORE`), user `penelssm`, dan permission `logs/`. Lihat `journalctl -u penelssmstore -n 50`. |
| `RuntimeError: There is no current event loop in thread 'MainThread'` | Terjadi di Python 3.14 karena `asyncio` tidak lagi membuat event loop otomatis. Versi terbaru `main.py` sudah membuat loop sebelum `run_polling()`; pastikan file `main.py` paling baru, lalu jalankan ulang. |
| `TypeError: '>' not supported between instances of 'str' and 'int'` saat start | Nilai angka di `.env` (`BACKUP_INTERVAL_HOURS`, `STATUS_SYNC_INTERVAL`, `PAYMENT_TIMEOUT_MINUTES`, `HTTP_TIMEOUT`, `BACKUP_KEEP`) dulu dibaca sebagai teks. Versi terbaru `config.py` membacanya sebagai angka dan memakai nilai default bila isian tidak valid; `git pull` lalu jalankan ulang. |

---

### Catatan Pengembangan

- Kode sepenuhnya async; error pada satu transaksi tidak menghentikan bot (`add_error_handler` global + penanganan per job).
- Semua handler, keyboard, dan service dipisah per fungsi agar mudah dikembangkan.
- Untuk menambah metode pembayaran baru, cukup tambah `kind` di `admin/panel.py` (`KIND_LABELS`) — data pelanggan tidak terpengaruh.
- Untuk menambah format provider baru, tambahkan kelas adapter di `services/smm_api.py` dan daftarkan di `ADAPTERS`.

**PENELSSMSTORE** — siap dijalankan di Termux maupun VPS, dengan alur pembayaran manual yang aman dan pengiriman pesanan yang tidak mungkin dobel.

## 20. Layanan Nokos (Nomor Virtual)

Bot juga menjual **nomor virtual (nokos)** untuk menerima kode SMS verifikasi
melalui API penyedia nomor virtual. Alurnya mengikuti aturan yang sama
dengan layanan SMM: pembayaran manual dan nomor hanya dibeli **setelah** admin
memverifikasi pembayaran.

1. Pelanggan membuka **📱 Nokos / Nomor Virtual** di menu utama (atau `/nokos`).
2. Pilih **negara → layanan → operator**; tersedia tombol 🔍 Cari Produk.
3. Harga dihitung otomatis: `harga provider (USD) × kurs × (1 + markup)`.
4. Pelanggan membuat invoice, membayar manual, lalu mengirim foto bukti transfer.
5. Admin memverifikasi melalui **Panel Admin → 📱 Pesanan Nokos**.
6. Setelah verifikasi, bot membeli nomor dari provider dan mengirim nomornya ke pelanggan.
7. Pelanggan menekan **🔄 Cek SMS** (bot juga memantau SMS otomatis tiap 60 detik),
   lalu **✅ Selesai** setelah kode diterima.

### Pengaturan

| Pengaturan | Default | Keterangan |
|---|---|---|
| `nokos_enabled` | `1` | Aktif/nonaktif layanan (tombol di panel admin) |
| `nokos_api_key` | kosong | Token API penyedia nomor virtual, bisa juga lewat `.env` `FIVESIM_API_KEY` |
| `nokos_kurs` | `16000` | Kurs rupiah per 1 USD |
| `nokos_markup_percent` | `35` | Markup jual di atas modal |

Semua pengaturan di atas dapat diubah dari **Panel Admin → Pengaturan Bot →
📱 Nokos**. Tombol **🧪 Tes Koneksi Provider** menampilkan saldo akun provider.

> Pastikan saldo akun provider mencukupi. Jika saldo habis atau nomor sedang kosong,
> pembelian gagal dan admin dapat mencoba ulang dari detail pesanan nokos.

## 21. Pembayaran Online DOKU (VA BRI & QRIS) (Opsional)

Selain transfer manual, bot bisa menerima pembayaran otomatis lewat DOKU.
Secara default bot membuat **nomor Virtual Account BRI langsung** melalui
[DOKU Direct BRIVA](https://jokul.doku.com/docs/docs/jokul-direct/virtual-account/bri-va-guide)
(`POST /bri-virtual-account/v2/payment-code`) dan mengirim nomornya di chat,
jadi pelanggan **tidak perlu membuka link**. Bila layanan BRIVA Direct API belum
aktif/ditolak DOKU, bot otomatis membuat
[DOKU Checkout](https://docs.doku.com/accept-payments/integration-tools/doku-checkout)
(`POST /checkout/v1/payment`, kanal **QRIS** dan **Virtual Account BRI**) dan
menampilkan tombol **🔗 Bayar Sekarang** sebagai cadangan. Bot **hanya
memanggil endpoint produksi** `https://api.doku.com` — tidak ada mode sandbox dan
tidak ada pilihan environment. Alur manual tetap tersedia sebagai cadangan.

### Cara mengaktifkan

1. Pastikan akun merchant DOKU **produksi** sudah aktif dan DOKU Checkout sudah
   diaktifkan di <https://dashboard.doku.com>.
2. Buka **Settings → Account → API Keys**, klik **Reveal Key**, masukkan OTP email,
   lalu salin **Client ID** dan **Secret Key** (Secret hanya tampil 30 detik).
3. Di bot: **Panel Admin → ⚙️ Pengaturan Bot**:
   - **🆔 Client ID DOKU** — tempel Client ID (`BRN-…`).
   - **🗝️ Secret Key DOKU** — tempel Secret Key (`SK-…`).
   - **⚡ DOKU Aktif/Nonaktif** — `1` untuk mengaktifkan.

Client ID dan Secret Key punya tombol dan kolom sendiri-sendiri
(`doku_client_id`, `doku_secret_key`): tekan tombolnya, tempel nilainya, bot
menyimpan lalu menghapus pesan itu. Tidak perlu mengetik gabungan seperti
`Client ID|Secret` dalam satu pesan.

Halaman **API Keys** di dashboard DOKU menampilkan lebih dari dua nilai. Hanya
dua yang dipakai bot:

| Yang tampil di halaman API Keys | Dipakai bot? | Diisi ke |
| --- | --- | --- |
| **Client ID** (`BRN-…`) | Ya | 🆔 **Client ID DOKU** |
| **Secret Key** (`SK-…`) | Ya, untuk membuat signature | 🗝️ **Secret Key DOKU** |
| **API Key** (`doku_key_…`) | Tidak | — dipakai DOKU untuk Basic Auth di API lain, bukan Checkout |
| **DOKU Public Key** / **Merchant Public Key** | Tidak | — hanya untuk memverifikasi notifikasi/webhook, sedangkan bot memakai polling |

Karena itu panel bot hanya punya dua kolom kredensial DOKU; nilai API Key dan
public key tidak perlu disalin ke mana pun.

Panel menolak nilai yang jelas milik kolom lain sebelum disimpan — misalnya
`SK-…` atau `doku_key_…` di kolom Client ID, `BRN-…` di kolom Secret Key, public
key, atau Secret Key yang masih tersamarkan. Pesan penolakannya menyebut tombol
yang benar, dan pesan berisi nilai itu langsung dihapus dari chat.

> Pesan yang berisi **Client ID** atau **Secret Key** langsung dihapus bot dari
> riwayat chat setelah disimpan, dan nilainya tidak pernah ditampilkan lagi di
> layar pengaturan — hanya status **Tersimpan ✅**. Kalau perlu mengganti, tekan
> tombolnya lagi dan tempel nilai baru.
>
> Tombol **🗑️ Hapus Kredensial DOKU** mengosongkan Client ID dan Secret Key
> sekaligus setelah konfirmasi, lalu menampilkan tombol untuk mengisi pasangan
> kredensial baru. Selama salah satu nilai kosong, ⚡ Bayar Online otomatis
> nonaktif sampai keduanya terisi lagi.
>
> Aturan yang sama berlaku untuk **API Key/Secret Key provider** (tombol
> **🔑 Tambah API Key** / **🗝️ Tambah Secret Key**) dan **API Key Provider**:
> pesan berisi kunci dihapus otomatis setelah disimpan, dan konfirmasinya
> dikirim sebagai pesan baru tanpa menampilkan nilainya.

4. Buka invoice mana pun; tombol **⚡ Bayar Online (QRIS/VA BRI)** muncul di halaman
   pembayaran SMM maupun nokos.

### Kalau muncul `Invalid Client-Id`

Artinya DOKU tidak mengenali nilai Client ID tersebut. Karena bot hanya memanggil
endpoint produksi, kuncinya harus berasal dari akun produksi.

1. **Ambil kunci dari dashboard produksi** (`dashboard.doku.com`). Client ID
   sandbox tidak berlaku di endpoint produksi.
2. **Salin ulang lewat tombol** **🆔 Client ID DOKU** — jangan menempel Client ID
   dan Secret Key dalam satu pesan, dan jangan menaruh Secret Key di kolom Client ID.
3. **Tekan ✅ Tes Kredensial DOKU**. Layar hasil menampilkan Client ID tersamarkan
   dan jumlah karakternya, jadi Anda bisa memastikan nilai yang tersimpan benar
   (mis. `BRN-0239-1736742088036` = 21 karakter). Client ID tersamarkan juga
   tampil di layar **⚙️ Pengaturan Bot**.
4. Jika tes tetap menolak, pastikan akun merchant sudah mengaktifkan DOKU
   Checkout dan Client ID/Secret Key berasal dari akun yang sama.

### Kalau tes menampilkan `Request-Timestamp is not in +- 60 second of now`

Ini **bukan** masalah Client ID/Secret Key: jam perangkat/server bot melenceng
lebih dari 60 detik dari jam DOKU, sehingga DOKU menolak request sebelum
memeriksa signature. Layar tes menampilkannya sebagai peringatan jam, bukan
sebagai “kredensial valid”.

Bot sudah menangani kasus ini otomatis: setiap balasan DOKU membawa header
`Date` (jam server DOKU). Bot menghitung selisihnya, mengoreksi
`Request-Timestamp` untuk request berikutnya, lalu **mengulang request sekali**.
Jadi link pembayaran dan cek status tetap bisa dibuat walau jam perangkat
melenceng, dan layar tes menampilkan catatan berapa detik jam dikoreksi.

Kalau peringatan ini **masih** muncul, artinya DOKU tidak mengirim header
`Date` atau koreksi belum cukup — sinkronkan jam perangkat secara permanen:

1. Sinkronkan jam: Android → Pengaturan → Tanggal & waktu → **Set time
automatically**; VPS → `sudo timedatectl set-ntp true`.
2. Pastikan dengan `date -u` (harus sama dengan jam UTC sekarang).
3. Tekan **✅ Tes Kredensial DOKU** lagi — baru setelah itu status kredensial
   bisa dipastikan.

### Kalau muncul `PAYMENT CHANNEL IS INACTIVE`

Artinya kanal yang diminta belum aktif di akun DOKU merchant. Sebelum pesan ini
tampil, bot sudah mencoba dua jalur: **BRIVA Direct API** lebih dulu (nomor VA
dikirim di chat) lalu **DOKU Checkout** dengan
`payment_method_types = ["QRIS", "VIRTUAL_ACCOUNT_BRI"]`; bila DOKU menolak
karena salah satu kanal Checkout belum aktif, request Checkout diulang sekali
dengan `["VIRTUAL_ACCOUNT_BRI"]` saja. Pesan error ini baru muncul bila
**Virtual Account BRI dan QRIS** sama-sama belum aktif. Ini masalah aktivasi
layanan di sisi DOKU, bukan Client ID/Secret Key, dan tidak bisa diperbaiki dari
kode bot.

1. Buka [DOKU Dashboard](https://dashboard.doku.com) → **Settings → Service**,
   aktifkan layanan QRIS dan/atau Virtual Account BRI
   ([panduan resmi](https://docs.doku.com/get-started/manage-business/activate-services)).
   Aktivasi QRIS butuh persetujuan akuisisi/acquirer, jadi statusnya bisa
   `UPDATING` beberapa hari kerja; VA BRI biasanya langsung `ACTIVE`.
2. Tunggu status layanan yang dipakai berubah `ACTIVE` di dashboard. Pastikan
   juga **Checkout Page** aktif di *Setting → Checkout Page*.
3. Tekan **✅ Tes Kredensial DOKU** untuk memastikan Client ID/Secret Key, lalu
   buat pesanan dan coba **⚡ Bayar Online** lagi.
4. Selama semua kanal online belum aktif, pelanggan tetap bisa membayar lewat
   transfer manual; bot menampilkan pesan yang menjelaskan hal ini, bukan error
   mentah DOKU.

### Cara kerja

1. Pelanggan menekan **⚡ Bayar Online** → bot memanggil
   `POST https://api.doku.com/bri-virtual-account/v2/payment-code`
   (`billing_type = FIX_BILL`, nominal tepat sebesar total invoice) dan
   menampilkan **nomor Virtual Account BRI** di chat beserta tombol
   **📄 Cara Bayar** (halaman petunjuk DOKU, opsional) dan **🔄 Cek Status**.
2. Bila BRIVA Direct API belum aktif atau ditolak DOKU, bot otomatis memanggil
   `POST https://api.doku.com/checkout/v1/payment` dengan
   `payment.payment_method_types = ["QRIS", "VIRTUAL_ACCOUNT_BRI"]` dan
   menampilkan tombol **🔗 Bayar Sekarang**. Bila DOKU menjawab
   `PAYMENT CHANNEL IS INACTIVE` (mis. QRIS masih `UPDATING`), request Checkout
   diulang sekali dengan `["VIRTUAL_ACCOUNT_BRI"]` saja.
3. Pelanggan membayar lewat VA BRI atau halaman DOKU, lalu kembali ke bot.
4. Bot memeriksa status lewat `GET /orders/v1/status/{invoice}`:
   - otomatis setiap **60 detik** untuk invoice online yang belum lunas, dan
   - saat pelanggan menekan **🔄 Cek Status**.
5. Status `SUCCESS` → pembayaran ditandai `paid`, lalu pesanan langsung dikirim ke
   provider SMM / nomor dibeli dari provider nokos. Nominal transaksi dicocokkan dengan total
   invoice; jika berbeda, pesanan tidak diproses dan admin diberi catatan audit.

Nomor VA disimpan di kolom `orders.payment_va` / `nokos_orders.payment_va` bersama
`payment_channel`, sehingga menekan **⚡ Bayar Online** lagi memakai nomor VA yang
sama selama belum kedaluwarsa. Invoice yang hanya punya nomor VA tetap dipantau
job 60 detik dan rekonsiliasi, bukan hanya invoice yang punya link Checkout.

**Tidak perlu webhook, domain publik, atau port terbuka.** Status diambil dengan
polling, jadi fitur ini tetap jalan di Termux maupun Pterodactyl di balik NAT.
DOKU menyarankan cek status minimal 60 detik setelah pembayaran; job bot memakai
interval yang sama. Setiap putaran memeriksa **semua** invoice pending yang punya
link DOKU, diurutkan dari yang paling lama tidak dicek (`doku_checked_at`), jadi
invoice baru tidak menunggu giliran di belakang invoice lain, baik yang dibayar
lewat link Checkout maupun nomor Virtual Account BRI.

### Checklist uji produksi

Integrasi ini memakai endpoint dan uang sungguhan. Uji dengan **nominal terkecil**
yang diizinkan sebelum memakai nominal besar.

- [ ] **1. Kredensial.** Isi **🆔 Client ID DOKU** dan **🗝️ Secret Key DOKU** dari
      `dashboard.doku.com` → Settings → API Keys (dua tombol terpisah), lalu
      **⚡ DOKU Aktif/Nonaktif** = `1`. Layar pengaturan harus menampilkan
      `⚡ DOKU Checkout: Aktif ✅ (Produksi)`, `🆔 Client ID DOKU: Tersimpan ✅`,
      dan `🗝️ Secret Key DOKU: Tersimpan ✅`.
- [ ] **1b. Tes kredensial.** Tekan **✅ Tes Kredensial DOKU**. Bot memanggil
      Check Status API dengan nomor invoice acak, jadi tidak ada transaksi yang
      dibuat. Hasil **valid** berarti signature diterima: DOKU boleh membalas
      404 (invoice uji tidak ada) atau 400 yang tidak menyangkut kredensial.
      Tes hanya menandai **ditolak** bila HTTP 401/403 atau pesan DOKU menyebut
      Client ID/signature/API key (mis. `Invalid Client-Id`, `Invalid
      Signature`), dan pesan aslinya ditampilkan apa adanya.
- [ ] **2. Data layanan.** Pastikan minimal satu layanan aktif punya harga jual
      dan ID layanan provider. Untuk nokos, cek **🧪 Tes Koneksi Provider** dan saldo
      akun provider.
- [ ] **3. Buat invoice.** Dari akun pelanggan: pilih kategori → layanan →
      target/jumlah → konfirmasi. Invoice baru berstatus belum dibayar dan
      menampilkan tombol **⚡ Bayar Online (QRIS/VA BRI)**.
- [ ] **4. Buat pembayaran.** Tekan tombol itu; bot membalas **nomor Virtual
      Account BRI** (bayar dengan nominal **tepat** sebesar total invoice) atau,
      bila layanan BRIVA Direct API belum aktif, tombol **🔗 Bayar Sekarang**
      dengan URL `doku.com`.
- [ ] **5. Bayar.** Selesaikan pembayaran dengan nominal terkecil. Jangan
      menutup bot; kembali ke chat.
- [ ] **6. Konfirmasi otomatis.** Tunggu ≤ 2 menit: job 60 detik harus mengubah
      invoice menjadi lunas dan mengirim notifikasi ke pelanggan serta admin.
- [ ] **7. Konfirmasi manual.** Di invoice lain, tekan **🔄 Cek Status** sebelum
      60 detik; status harus ikut berubah tanpa membuat pesanan ganda.
- [ ] **8. Cek database.** `payment_status` = `paid`, `payment_ref` terisi,
      `payment_va`/`payment_url` terisi sesuai jalur yang dipakai, ada baris baru
      di tabel `payments`, dan audit `doku_va_created` atau
      `doku_payment_created` tercatat.
- [ ] **9. Teruskan ke provider.** `provider_order_id` terisi dan status pesanan
      berpindah ke `pending`/`processing` (nokos: nomor benar-benar dibeli di
      provider nokos). Kalau langkah ini gagal, cek log `submit_to_provider`/`buy_number`.
- [ ] **10. Uji negatif.** Nominal DOKU yang berbeda dari total invoice harus
      ditolak dan tercatat sebagai `doku_amount_mismatch`; invoice yang
      kedaluwarsa tidak boleh dikirim ke provider; menekan **⚡ Bayar Online**
      dua kali harus memakai link yang sama selama belum kedaluwarsa; Secret
      yang salah harus menghasilkan pesan error dan tidak mengubah pesanan.
- [ ] **11. Fallback manual.** Set **⚡ DOKU Aktif/Nonaktif** = `0`; tombol bayar
      online hilang dan alur bukti transfer + verifikasi admin tetap berjalan.

### Pengaturan

| Pengaturan | Default | Keterangan |
|---|---|---|
| `doku_enabled` | `0` | Aktif/nonaktif pembayaran online |
| `doku_client_id` | kosong | Client ID dari Dashboard DOKU produksi |
| `doku_secret_key` | kosong | Secret Key dari Dashboard DOKU produksi |

Invoice yang dikirim ke DOKU adalah nomor invoice tanpa tanda hubung (mis.
`INV-20261207-0001` → `INV202612070001`), karena DOKU membatasi 64 karakter dan
melarang simbol untuk kanal Kartu Kredit Indonesia.

### Catatan biaya

Biaya DOKU (MDR/biaya per kanal) ditanggung merchant dan **tidak boleh** dibebankan
ke pelanggan sebagai surcharge, khususnya QRIS. Per Desember 2026: QRIS 0,7% untuk
transaksi di atas Rp100.000 (0% + biaya proses Rp1.000 + PPN untuk transaksi
≤ Rp100.000 pada merchant baru), Virtual Account Rp4.000 (BCA Rp4.500), e-wallet
1,5%–4%, semuanya belum termasuk PPN. Pastikan markup layanan menutup biaya ini.

> Tidak ada mode sandbox: setiap link yang dibuat bot adalah transaksi produksi.
> Uji dengan nominal terkecil dan pastikan nominal di halaman DOKU sama dengan
> total invoice sebelum menyelesaikan pembayaran.

## 22. Struk Pembelian, Channel Telegram & Kelola Riwayat Chat

### 22.1 Bukti pembayaran berupa foto

1. Pelanggan membuat pesanan → bot menampilkan instruksi pembayaran.
2. Pelanggan transfer, lalu mengirim **foto** bukti ke chat bot.
3. Bot menyimpan `file_id` foto, `chat_id` pengirim (`payments.sender_id`), ID pesanan, nominal, metode, tanggal, dan waktu.
4. Bot menampilkan kembali foto itu di chat dengan status “Menunggu Verifikasi Admin”, lalu meneruskan foto + ringkasan ke semua admin.
5. Admin membuka **Daftar Pesanan → detail → 🖼️ Lihat Bukti Pembayaran** untuk melihat ukuran penuh, lalu memilih **Verifikasi** atau **Tolak**.

Mengirim foto **tidak** otomatis melunasi invoice. Status baru berubah setelah admin menekan Verifikasi. Untuk pembayaran DOKU, status tetap diverifikasi lewat Check Status API resmi DOKU (server-to-server), bukan dari foto.

Pelanggan dapat membuka lagi bukti yang pernah dikirim lewat **detail pesanan → 🖼️ Lihat Bukti Transfer**.

### 22.2 Struk pembelian PNG

Struk dibuat otomatis begitu pembayaran berstatus **lunas** (`payment_status = paid`) — tepat setelah verifikasi admin maupun konfirmasi pembayaran online (DOKU) — dan tetap dicek ulang saat pesanan selesai. Struk **tidak** dibuat untuk pesanan `pending_payment`, `canceled`, `failed`, atau kedaluwarsa.

- gambar PNG potret (Pillow, lebar 760 px) di atas kertas putih bersih: logo huruf berwarna aksen ungu `#7C5CFC`, nama toko & subjudul “Toko Layanan Digital”, garis pemisah putus-putus abu-abu muda, rincian pesanan (nama layanan, jumlah, harga satuan, nominal di kanan), baris `TOTAL` tebal berwarna ungu, metode pembayaran, badge hijau `#34D399` **LUNAS**, ID pesanan, barcode dekoratif, dan footer terima kasih;
- semua teks diambil dari database: nomor struk unik (`RCPT-YYYYMMDD-S0001` / `N0001` untuk nokos), tanggal & jam konfirmasi, nama/username pembeli, layanan, jumlah, harga, total, metode, dan status;
- harga memakai format `Rp15.000`; total dihitung ulang dari data pesanan di database, bukan dari input pengguna;
- font memakai `RECEIPT_FONT` (bawaan `DejaVuSans.ttf`) dan otomatis mencari font sistem bila file tidak ada;
- **watermark anti-curi** `RECEIPT_WATERMARK` (bawaan `@ownerakszyn`) digambar diagonal tipis dan berulang di belakang seluruh isi struk, jadi struk sulit dipakai ulang orang lain sementara semua teks pesanan tetap tajam;
- tidak memuat token, API key, secret, atau data sensitif lain;
- satu transaksi hanya punya satu baris `receipts` (`UNIQUE(order_kind, order_id)`), jadi nomor struk dan pengiriman tidak pernah ganda;
- bila gambar gagal dibuat, bot mengirim **struk teks monospace** ke pembeli dan channel agar order lunas tetap punya catatan; job `receipt_retry` mencoba lagi setiap 2 menit (maksimal 8 percobaan).

Struk dikirim ke **pembeli** dan, bila diaktifkan, ke **channel**. Caption pembeli memuat layanan, total, status LUNAS, dan nomor struk; caption channel memuat nomor struk, invoice, ID pesanan, pembeli, layanan, jumlah, total, metode, status, dan waktu. Pelanggan bisa membuka ulang struk dari **Riwayat Transaksi → detail → 🧾 Lihat Struk** (SMM) atau **Riwayat Nokos → detail → 🧾 Lihat Struk**.

Jika pembeli **belum pernah menekan `/start`**, foto struk tidak bisa dikirim Telegram. Struk disimpan dengan status `buyer_status = waiting` (log mencatat “pembeli belum memulai bot”), lalu dikirim otomatis begitu pembeli membuka bot. Struk yang gagal karena jaringan tetap dicoba ulang oleh job retry.

### 22.2a Konfigurasi struk di `.env`

```
STORE_NAME=PENELSSMSTORE      # nama pada struk (kosong = nama bot di panel admin)
ACCENT_COLOR=#7C5CFC          # warna aksen struk
RECEIPT_FONT=DejaVuSans.ttf   # font TrueType
RECEIPT_WATERMARK=@ownerakszyn # watermark tipis di seluruh gambar (kosong = mati)
RECEIPT_DIR=receipts/         # folder sementara gambar struk
CHANNEL_ID=-100xxxxxxxxxx     # cadangan channel bila belum diatur dari panel
```

Folder `receipts/` dibuat otomatis saat bot mulai dan isinya diabaikan Git. Gambar struk dikirim sebagai byte di memori sehingga tidak menumpuk di disk.

#### Bila struk terkirim sebagai teks, bukan gambar

Struk teks hanya cadangan ketika gambar PNG gagal dibuat, dan penyebab paling
umum adalah **Pillow belum terpasang** di server. Di Pterodactyl, Startup
Command egg hanya memasang dependensi saat folder `deps/` belum ada, sehingga
paket baru seperti `pillow` tidak ikut terpasang pada server yang sudah lama
berjalan.

1. **Termux (Android):** jangan lewat pip — PyPI tidak punya wheel Android sehingga `pip install pillow` gagal di tengah kompilasi (`Failed building wheel for pillow`, `could not be found for jpeg`). Pasang paket bawaan Termux: `pkg update -y && pkg install -y python-pillow ttf-dejavu`, lalu restart bot. Untuk dependensi lain di Termux pakai `pip install -r requirements-termux.txt`, bukan `requirements.txt`. Bila impor tetap gagal (`cannot import name 'Image' from 'PIL'`), pasang ulang paketnya: `pkg install --reinstall python-pillow`.
2. **Pterodactyl / VPS Linux:** `pip install -r requirements.txt` (atau `pip install pillow==11.3.0`) — di Linux wheel siap pakai, aman. Cara tercepat dari panel: **Reinstall Server**, atau hapus folder `deps/` lalu tekan **Start**.
3. Bot juga mencoba memasang Pillow otomatis saat start: lewat `pkg` di Termux, lewat `pip` di host lain. Bila semuanya gagal, admin menerima satu pesan per hari berisi perintah pemasangan yang tepat dan struk tetap dikirim sebagai teks.
4. Bila Pillow sudah ada tetapi teks struk tampak kotak-kotak, font belum terpasang: `pkg install -y ttf-dejavu` (Termux) atau `apt install fonts-dejavu-core` (Linux).

Setiap kegagalan gambar dicatat di audit log sebagai `receipt_image_failed`
beserta pesan errornya, dan log bot menampilkan baris `Gambar struk … gagal
dibuat (…)`.

#### Membuat struk untuk transaksi lama

Transaksi yang sudah `paid` + `completed` **sebelum** fitur struk aktif tidak punya baris `receipts`. Panel Admin → **🧾 Buat Struk Transaksi Lama** menampilkan jumlah transaksi tersebut, lalu tombol konfirmasi membuat struknya (maksimal 50 per sekali jalan; tekan lagi bila masih ada sisa).

Mekanisme ini aman dijalankan berulang:

- hanya baris yang benar-benar belum ada yang dibuat (`NOT EXISTS` + `UNIQUE(order_kind, order_id)`), jadi struk yang sudah ada tidak pernah diduplikasi dan nomornya tidak berubah;
- syarat `paid` + `completed` diperiksa ulang oleh `receipts.issue()` untuk setiap transaksi;
- struk lama **tidak dikirim otomatis** ke pembeli/channel (status pengiriman `skipped`) agar tidak menjadi spam; pembeli bisa membukanya sendiri dari menu riwayat;
- setiap proses menulis audit `receipt_backfill` berisi jumlah dibuat/dilewati/gagal/sisa.

### 22.3 Mengatur channel Telegram

Panel Admin → **📢 Pengaturan Channel Telegram**:

| Fitur | Tombol |
|---|---|
| Tambah/ubah channel | ➕ Tambah/Ubah Channel (username `@nama`, `t.me/nama`, atau ID `-100…`) |
| Hapus channel | 🗑️ Hapus Channel (dengan konfirmasi) |
| Lihat channel aktif | Tampil di halaman pengaturan |
| Kirim struk | 🟢/🔴 Kirim Struk ke Channel |
| Notifikasi pesanan | 🟢/🔴 Notifikasi Pesanan |
| Notifikasi pembayaran | 🟢/🔴 Notifikasi Pembayaran |
| Format caption | ✏️ Format Caption Channel |
| Tes koneksi | 🧪 Tes Koneksi |
| Cek izin bot | 🔐 Cek Izin Bot |

Langkah menyiapkan channel:

1. Buka channel → **Administrators → Add Admin**, cari bot, lalu aktifkan izin **Post Messages**.
2. Di panel, tekan ➕ lalu kirim `@namachannel` atau ID `-100…` (ID channel bisa dilihat dengan meneruskan pesan channel ke `@username_to_id_bot`).
3. Bot langsung memeriksa hak akses dan menampilkan hasilnya.
4. Tekan 🧪 Tes Koneksi untuk memastikan bot bisa mengirim pesan.
5. Alternatif: isi `CHANNEL_ID` di `.env`; nilai ini dipakai hanya bila channel belum diatur dari panel.

Semua pengaturan disimpan di tabel `settings` (`channel_id`, `channel_receipts_enabled`, `channel_orders_enabled`, `channel_payments_enabled`, `channel_caption`) sehingga mengganti channel **tidak** perlu mengubah source code dan langsung berlaku untuk transaksi berikutnya.

Placeholder caption: `{receipt_no}`, `{invoice}`, `{order_id}`, `{buyer}`, `{service}`, `{qty}`, `{total}`, `{method}`, `{status}`, `{date}`. Contoh format bawaan:

```
🧾 <b>STRUK PEMBELIAN</b>
No. Struk: <code>{receipt_no}</code>
Invoice: <code>{invoice}</code>
ID Pesanan: {order_id}
Pembeli: {buyer}
Layanan: {service}
Jumlah: {qty}
Total: <b>{total}</b>
Metode: {method}
Status: ✅ LUNAS
Waktu: {date}
```

### 22.4 Notifikasi channel

Pesanan baru, bukti pembayaran masuk, pembayaran berhasil/gagal, pesanan diproses, selesai, gagal/dibatalkan, pembelian nomor virtual, dan OTP diterima. Foto bukti dan kode OTP tidak dipublikasikan ke channel — channel hanya menerima ringkasan yang aman dibagikan.

Notifikasi pembayaran memakai kunci idempoten (`processed_events`) sehingga tidak terkirim dua kali meski fungsi verifikasi dipanggil ulang.

### 22.5 Kelola riwayat chat

Panel Admin → **🧹 Kelola Chat Bot** menampilkan jumlah pesan tersimpan, jumlah pengguna, dan rentang waktunya. Tersedia:

- **🗑️ Hapus Chat Pengguna** — masukkan Telegram ID atau `@username`; bot menampilkan jumlah pesan yang akan dihapus, meminta konfirmasi, lalu menghapus pesan bot sendiri di Telegram secara **massal** (`delete_messages`, 100 pesan per panggilan) untuk pengguna itu sebelum mengosongkan riwayatnya di database, dan melaporkan berhasil/gagal beserta alasannya.
- **🧹 Bersihkan Riwayat Chat** — pilih 7/30/90 hari; bot menampilkan jumlah pesan yang akan dihapus dan meminta konfirmasi, lalu menghapus pesan bot yang lebih lama dari batas itu di Telegram secara **massal** (`delete_messages`, 100 pesan per panggilan) untuk pengguna terdampak sebelum mengosongkan baris lama di database, dan melaporkan berhasil/gagal beserta alasannya.
- **🗑️ Hapus Semua Riwayat Chat** — dengan konfirmasi dan **backup database** otomatis lebih dulu; bot lalu mencoba menghapus pesan bot sendiri di Telegram untuk semua pengguna sebelum tabel `chat_logs` dikosongkan, dan melaporkan berhasil/gagal beserta alasannya.
- **↩️ Kembali** dan **❌ Batalkan**.

Ketiga aksi admin berlaku untuk **semua pengguna** sekaligus: **Hapus Semua Riwayat Chat** mengelompokkan `chat_logs` per `telegram_id` dan mencoba menghapus pesan bot di chat setiap pengguna (bukan hanya chat admin), sedangkan **Bersihkan Riwayat Chat** melakukan hal yang sama untuk pengguna yang punya pesan lebih lama dari batas 7/30/90 hari.

Di sisi pelanggan, menu utama punya **🧹 Hapus Riwayat Chat Saya**. Setelah konfirmasi, bot menghapus pesan bot di chat pengguna itu lewat `delete_messages` massal (fungsi yang sama dengan **Hapus Chat Pengguna**) lalu menghapus baris `chat_logs` miliknya sendiri, disertai laporan berhasil/gagal beralasan; riwayat pengguna lain tidak tersentuh.

Yang dicatat adalah pesan masuk pengguna, layar/menu bot (dengan `message_id` bila tersedia), dan notifikasi bot. Yang dihapus hanya tabel `chat_logs`. Tabel `orders`, `payments`, `nokos_orders`, dan `receipts` **tidak pernah** disentuh.

**Batasan Telegram (penting):** Bot API tidak mengizinkan bot menghapus seluruh riwayat chat pribadi pengguna. Untuk pesan bot yang tercatat (`chat_logs.message_id`), bot memakai `delete_messages` (massal, per pengguna, 100 pesan per panggilan) pada **Hapus Chat Pengguna**, **Bersihkan Riwayat Chat**, **Hapus Semua Riwayat Chat**, dan **🧹 Hapus Riwayat Chat Saya** milik pengguna; pesan yang lebih dari 48 jam, chat yang sudah tidak bisa diakses, atau bot yang diblokir akan gagal dan dihitung sebagai “tidak bisa dihapus” beserta alasannya di laporan. Paling banyak 3.000 pesan dicoba per proses; sisanya dilaporkan sebagai tidak dicoba. Bot tidak mengklaim riwayat Telegram pengguna sudah bersih total.

### 22.6 Anti-duplikasi fitur baru

| Risiko | Penjaga |
|---|---|
| Satu foto bukti diproses berulang | `attach_proof` hanya menerima status `pending_payment`; bukti kedua ditolak |
| Struk ganda untuk transaksi lama | backfill memakai `NOT EXISTS` + `issue()` idempoten + `UNIQUE(order_kind, order_id)` |
| Dua struk untuk satu transaksi | `receipts` UNIQUE(`order_kind`, `order_id`) + nomor struk unik |
| Struk terkirim dua kali ke pembeli/channel | status `pending → sending → sent/failed` diklaim dengan UPDATE bersyarat |
| Notifikasi pembayaran berulang | transisi status atomik + `claim_event()` untuk channel |
| Bot restart saat mengirim | job `receipt_retry` mengulang baris `pending/failed`; status `sending` yang macet > 15 menit direset |
| Pesan ganda dari Telegram | `processed_updates` (sudah ada) |

### 22.7 Uji manual yang disarankan

1. Buat pesanan, kirim foto bukti → foto tampil lagi di chat, admin menerima foto + ringkasan.
2. Buka detail pesanan sebagai admin → 🖼️ Lihat Bukti Pembayaran tampil ukuran penuh.
3. Verifikasi pembayaran → pesanan diproses provider.
4. Selesaikan pesanan (atau ubah status ke `completed`) → struk PNG masuk ke pembeli.
5. Atur channel → struk transaksi berikutnya masuk ke channel; 🧪 Tes Koneksi hijau.
6. Matikan “Kirim Struk ke Channel” → transaksi berikutnya hanya mengirim ke pembeli.
7. Matikan/nyalakan notifikasi pesanan dan pembayaran.
8. Hapus chat satu pengguna → pesan bot yang tercatat dicoba dihapus massal di Telegram hanya untuk pengguna itu, laporan berhasil/gagal beserta alasannya tampil, riwayat pengguna lain dan data transaksi tetap ada.
9. Bersihkan riwayat 7/30/90 hari → pesan bot yang lebih lama dari batas dicoba dihapus massal di Telegram untuk pengguna terdampak, laporan berhasil/gagal beserta alasannya tampil, pesan baru dan riwayat pengguna tanpa pesan lama tetap ada.
10. Hapus semua riwayat → backup dibuat, pesan bot yang tercatat dicoba dihapus di Telegram **untuk semua pengguna**, laporan berhasil/gagal tampil, `orders/payments/receipts` tidak berubah.
11. Dari akun pelanggan, buka 🧹 Hapus Riwayat Chat Saya → konfirmasi, pesan bot di chat itu dicoba dihapus, laporan tampil, dan riwayat pengguna lain tidak berubah.
12. Panggil ulang verifikasi/struk → tidak ada pesan atau struk kedua.
13. Panel Admin → 🧾 Buat Struk Transaksi Lama → struk transaksi lama dibuat, tombol yang sama ditekan dua kali tidak menambah struk.

### 22.8 Batasan yang jujur

- Uji langsung ke Telegram/DOKU/provider nokos membutuhkan token bot, kredensial DOKU, API key provider nokos, dan channel sungguhan; lingkungan pengembangan ini hanya memverifikasi lewat `python tools/selfcheck.py` (187 pemeriksaan) dan objek keyboard/DB, bukan aplikasi Telegram asli.
- Pembayaran DOKU diverifikasi lewat **Check Status API** resmi (polling tiap 60 detik + tombol Cek Status). Bot ini tidak menjalankan server HTTP webhook karena dijalankan dengan polling di Termux/VPS tanpa domain publik; jangan menganggap foto bukti sebagai pengganti verifikasi DOKU.
- Telegram membatasi penghapusan pesan bot (48 jam). Pesan yang lebih lama tetap ada di chat pengguna meski baris database-nya sudah dihapus.
- Perubahan channel hanya berlaku untuk transaksi **berikutnya**; struk lama yang sudah ditandai `skipped` tidak dikirim ulang ke channel baru.

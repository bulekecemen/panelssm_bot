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
14. [Menu Admin](#14-panel-admin)
15. [Notifikasi Otomatis](#15-notifikasi-otomatis)
16. [Database, Transaksi & Backup](#16-database-transaksi--backup)
17. [Keamanan](#17-keamanan)
18. [Pengujian](#18-pengujian)
19. [Troubleshooting](#19-troubleshooting)
20. [Layanan Nokos (Nomor Virtual)](#20-layanan-nokos-nomor-virtual)
21. [Pembayaran Transfer Bank + Kode Unik](#21-pembayaran-transfer-bank-pribadi--kode-unik)
22. [Struk Pembelian, Channel Telegram & Kelola Riwayat Chat](#22-struk-pembelian-channel-telegram--kelola-riwayat-chat)
23. [Pengalaman UI/UX (Upgrade)](#23-pengalaman-uiux-upgrade)
24. [Animasi: GIF, Sticker & Confetti](#24-animasi-gif-sticker--confetti)
25. [Jumlah ➖/➕, Timer, Info Bot & Wajib Join](#25-jumlah--timer-per-detik-info-bot--wajib-join-channel)
26. [Bahasa, Saldo, Notifikasi Stok & Mini App](#26-bahasa-saldo-notifikasi-stok--mini-app)

---

## 1. Ringkasan Fitur

| Kebutuhan | Implementasi |
|---|---|
| Bahasa & library | Python 3, `python-telegram-bot` v21 (async), `httpx`, `aiosqlite`, `python-dotenv` |
| Struktur | Modular: `handlers/` (pelanggan), `admin/` (menu admin), `services/` (logika bisnis), `keyboards/`, `utils/` |
| Katalog | Ambil kategori & layanan dari API provider, tampilkan nama, ID, harga jual, deskripsi, min/max order, estimasi pengerjaan |
| Pencarian | Tombol 🔍 Cari Layanan + command `/search` |
| Harga | Markup global %, markup nominal, markup per kategori, markup per layanan, harga manual per layanan, semua memakai `Decimal` |
| Pembelian | Kategori → layanan → detail → link target → jumlah (tombol ➖/➕ atau ketik) → validasi → ringkasan → konfirmasi → invoice |
| Nokos | Nomor virtual via API penyedia nomor: negara → layanan → operator → invoice → verifikasi admin → nomor dibeli otomatis → kode SMS dipantau (lihat [bagian 20](#20-layanan-nokos-nomor-virtual)) |
| Bendera negara | Setiap negara provider nokos diberi emoji bendera menurut ISO 3166-1 alpha-2 (`utils/flags.py`); kode tak dikenal memakai 🌐 |
| Platform | **Menu Layanan** menampilkan grid 3 kolom berisi 23 platform (Instagram, YouTube, TikTok, Facebook, Website Traffic, Telegram, Spotify, Twitter/X, Shopee, Kick, Twitch, WhatsApp, Threads, LinkedIn, SoundCloud, Snack Video, Reddit, Pinterest, Snapchat, Likee, Google, Discord, CapCut), lalu **Lainnya** dan **🏠 Menu**. Tiap platform membuka sub-kategori + daftar gabungannya dengan pagination |
| Tampilan | Semua tombol berwarna Bot API 9.4 (`style`) dengan bentuk pil seragam. Warna berputar `primary` → `success` → `danger` untuk setiap tombol, dihitung dari detik saat layar dibuat, jadi tampilan tiap detik berbeda. Aksi utama satu baris sendiri, navigasi 2–3 tombol per baris, tombol keluar di baris bawah; teks penjelas panjang memakai blockquote |
| Anti-duplikasi | `update_id` Telegram, pembayaran, OTP, bukti foto, dan struk diproses tepat sekali; status pengiriman struk disimpan di SQLite sehingga aman setelah restart |
| Pembayaran | Manual: transfer bank, QRIS (dengan gambar), e-wallet, lainnya. Tanpa deposit/saldo. Webhook pembayaran generik bisa melunasi pesanan otomatis |
| Verifikasi | Bukti foto diteruskan ke admin, admin pilih **Verifikasi** / **Tolak**. Foto bukti bisa dibuka lagi dari detail pesanan pelanggan maupun menu admin |
| Struk | Struk pembelian **PNG** otomatis (desain Canva-inspired, logo & 16 informasi transaksi) setelah pesanan selesai; bisa dibuka lagi dari riwayat |
| Channel Telegram | Struk & notifikasi toko dikirim otomatis ke channel yang diatur admin dari panel (lihat [bagian 22](#22-struk-pembelian-channel-telegram--kelola-riwayat-chat)) |
| Kelola chat | Menu admin untuk menghapus riwayat percakapan tersimpan per pengguna / per rentang waktu / semua, tanpa menyentuh data transaksi |
| Pengiriman | Otomatis ke API provider **hanya setelah** verifikasi; idempoten (tidak mungkin dobel) |
| Status | Menunggu Pembayaran, Menunggu Verifikasi, Ditolak, Sedang Diproses, Pending, Processing, Completed, Partial, Canceled, Failed |
| Panel admin | Dashboard, statistik, pesanan, verifikasi, layanan, kategori, markup, provider, pembayaran, pengguna, broadcast, pengaturan, laporan, backup |
| Notifikasi | Ke pelanggan dan admin pada setiap perubahan penting (lihat [bagian 15](#15-notifikasi-otomatis)) |
| Data | SQLite dengan WAL + transaksi, backup otomatis & manual |
| Keamanan | Token/API key hanya di `.env`, menu admin berbasis Telegram ID, validasi input, harga dihitung dari database, kunci status atomik |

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
│   ├── history.py           # Riwayat status & riwayat bukti pembayaran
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

### 6.3 Mode webhook Telegram (opsional)

Bot memakai long polling secara bawaan. Untuk webhook, isi `WEBHOOK_URL` di
`.env`, pasang nginx + HTTPS, lalu restart bot:

```env
WEBHOOK_URL=https://bot.domainanda.com
WEBHOOK_PATH=telegram/webhook
WEBHOOK_LISTEN=127.0.0.1
WEBHOOK_PORT=8443
WEBHOOK_SECRET=hasil-openssl-rand-hex-32
```

`WEBHOOK_URL` boleh URL dasar atau URL penuh; path webhook ganda dibuang
otomatis. Panduan lengkap dari DNS, Cloudflare, Certbot, nginx, sampai systemd
ada di **PANDUAN-WEBHOOK.md**. Contoh konfigurasi nginx:
`deploy/nginx-telegram-webhook.conf`.

Mengosongkan `WEBHOOK_URL` dan restart akan mengembalikan bot ke polling;
webhook lama dihapus otomatis.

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
| `PAYMENT_EXPIRE_MINUTES` | — | `30` | Masa berlaku nominal berkode (menit) |
| `STATUS_SYNC_INTERVAL` | — | `300` | Interval cek status ke provider (detik) |
| `HTTP_TIMEOUT` | — | `30` | Timeout request API provider |
| `BACKUP_INTERVAL_HOURS` | — | `24` | Interval backup otomatis |
| `BACKUP_KEEP` | — | `14` | Jumlah file backup yang disimpan |
| `MENU_BANNER` | — | `assets/banner.jpg` | Banner menu utama: URL `https://`, `file_id` Telegram, atau path file lokal. Bisa juga diganti dari **Menu Admin → ⚙️ Pengaturan Bot → 🖼️ Banner Menu** (kirim foto) |
| `USERBOT_BOT_TOKEN` | — | — | Token bot manajemen PyroUbot (bot terpisah dari `BOT_TOKEN`; lihat bagian 29) |
| `USERBOT_API_ID` | — | — | API ID dari https://my.telegram.org untuk PyroUbot |
| `USERBOT_API_HASH` | — | — | API Hash dari https://my.telegram.org untuk PyroUbot |
| `USERBOT_OWNER_ID` | — | admin pertama | Telegram ID owner PyroUbot |
| `USERBOT_MAX_BOT` | — | `60` | Batas jumlah userbot PyroUbot |
| `USERBOT_LOGS_GROUP` | — | — | ID grup log PyroUbot (opsional) |
| `USERBOT_DB_PATH` | — | `data/pyroubot.db` | Path database SQLite PyroUbot |

**Penting:** nilai `DEFAULT_MARKUP_*`, `PAYMENT_EXPIRE_MINUTES`, dan `STATUS_SYNC_INTERVAL` hanya dipakai saat database **pertama kali** dibuat. Setelah itu ubah melalui menu admin.

Jangan pernah membagikan isi `.env` atau meng-commit-nya (sudah masuk `.gitignore`).

## 8. Konfigurasi Admin

1. Jalankan bot, kirim `/start`, lalu `/id` → catat **Telegram ID** kamu.
2. Isi `ADMIN_IDS` di `.env`, contoh `ADMIN_IDS=123456789` (boleh lebih dari satu, pisahkan koma).
3. Restart bot.
4. Kirim `/admin` atau tekan tombol **🛠️ Menu Admin** di menu utama.

Akses panel dicek pada setiap callback dan setiap input admin — pengguna lain tidak bisa membuka panel meski menekan tombol lama. API key provider selalu ditampilkan tersamarkan.

## 9. Konfigurasi API SMM

### 9.1 Menambah API SMM

Menu Admin → **🔌 API SMM** → **➕ Tambah API SMM**, lalu kirim:

Untuk **API SMM bawaan** cukup API Key dan Secret Key saja:

```
API_KEY|SECRET_KEY
```

Nama (`SMMUtama`), URL (`https://pusatpanelsmm.com/api/json.php`), dan adapter bawaan diisi otomatis.

Untuk API SMM lain, kirim format lengkap:

```
Nama|URL|API_KEY|SECRET_KEY|adapter|config_json
```

- `SECRET_KEY`: hanya untuk API SMM yang memerlukannya. Boleh dikosongkan untuk API SMM lain.
- `adapter`: `standard` (default), `perfectpanel`, `pusatpanel`, atau `custom`. Jika dikosongkan, URL `pusatpanelsmm.com` otomatis memakai adapter bawaan.
- `config_json`: opsional, lihat contoh di bawah.

Format lama `Nama|URL|API_KEY|adapter|config_json` tetap didukung.

Setelah tersimpan:

1. Buka API SMM → **🧪 Tes Koneksi** (membaca saldo dan/atau daftar layanan).
2. Buka API SMM → **🔄 Sinkron Layanan** (mengisi kategori & layanan ke database).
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

### 9.3 Menyesuaikan API SMM yang berbeda

**Jangan mengasumsikan semua API SMM identik.** Sesuaikan lewat `config_json` (di menu API SMM → **🧩 Ubah Adapter/Config**):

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

- `"method": "GET"` bila API SMM memakai GET.
- `"service_fields"` untuk memetakan nama field respons (`id`, `name`, `rate`, `category`, `min`, `max`, `description`, `avg_time`).
- `"extra_params"` untuk parameter tambahan yang diwajibkan API SMM.

Jika API SMM memakai bentuk payload yang sama sekali berbeda (bukan form/query standar), tambahkan adapter baru di `services/smm_api.py` lalu daftarkan di `ADAPTERS`. Struktur `SMMAdapter` sudah memisahkan transport (`_request`) dari normalisasi data, sehingga mudah diperluas tanpa menyentuh handler.

### 9.4 API SMM bawaan (api_key + secret_key)

Bot sudah menyertakan adapter bawaan untuk API:

```
POST https://pusatpanelsmm.com/api/json.php
Field: api_key, secret_key, action
Respons: {"status": true|false, "data": ...}
```

Cara menambahkan:

1. Ambil **API KEY** dan **SECRET KEY** di halaman *Profil Saya* penyedia.
2. Menu Admin → **🔌 API SMM** → **➕ Tambah API SMM**, lalu kirim cukup:

```
API_KEY|SECRET_KEY
```

Format lengkap berikut juga tetap diterima:

```
SMMUtama|https://pusatpanelsmm.com/api/json.php|API_KEY|SECRET_KEY|pusatpanel
```

3. Buka API SMM → **🧪 Tes Koneksi** (adapter memanggil `action=profile` untuk saldo dan `action=services` untuk daftar layanan).
4. Buka API SMM → **🔄 Sinkron Layanan**.
5. Kunci bisa diisi lewat tombol, tanpa mengetik format: di daftar API SMM tekan
   **🔑 Tambah API Key** atau **🗝️ Tambah Secret Key**, pilih API SMM, lalu kirim
   nilainya. Bisa juga dari detail API SMM (**🔑 Tambah/Perbarui API Key**,
   **🗝️ Tambah/Perbarui Secret Key**). Pesan yang berisi kunci langsung dihapus
   bot setelah disimpan, jadi kunci tidak tertinggal di riwayat chat.

Pemetaan aksi yang dipakai bot:

| Kebutuhan bot | Aksi API SMM | Parameter |
|---|---|---|
| Daftar layanan | `services` | `api_key`, `secret_key` |
| Buat pesanan | `order` | `service`, `data` (link/username target), `quantity` |
| Cek status | `status` | `id` |
| Saldo / profil | `profile` | - |
| Batalkan pesanan | `cancel` | `order` |

Catatan:

- Field layanan `price` dibaca sebagai harga modal per 1.000 unit, `note` sebagai deskripsi, dan `category` sebagai kategori.
- Jika API SMM membalas `{"status": false, "data": {"msg": ...}}`, pesan `msg` ditampilkan apa adanya ke admin/pelanggan dan pesanan ditandai gagal dikirim (tidak pernah dianggap sukses).
- Secret key disimpan di database dan hanya ditampilkan tersamarkan di menu admin.

### 9.5 Perilaku sinkronisasi

- Kategori baru dibuat otomatis dari field kategori layanan (API SMM standar tidak menyediakan endpoint kategori terpisah).
- Nama, harga provider, min/max, deskripsi, estimasi diperbarui.
- **Markup & status aktif yang diatur admin tidak diubah** saat sinkronisasi.
- Layanan yang tidak lagi dikembalikan provider otomatis dinonaktifkan (tidak dijual) tetapi riwayat pesanan lama tetap utuh.

## 10. Konfigurasi Metode Pembayaran

Ada dua mode pembayaran:

- **Manual** (bawaan): tidak ada deposit, saldo, maupun Telegram Payments.
  Setelah invoice terbit, pembeli memilih metode aktif yang dikelola admin,
  melihat rekening/QRIS, mentransfer sendiri, lalu mengirim foto bukti ke bot.
- **Pembayaran otomatis** (opsional, lihat bagian di bawah): gateway ZANNPAY
  atau TOKOSHOPP membuat transaksi untuk setiap invoice, menampilkan QRIS atau
  kanal lain, lalu memverifikasi pembayaran otomatis lewat polling dan webhook.

Kedua mode tetap berjalan berdampingan dan **dipisah di layar pembeli**. Layar
pilihan pembayaran hanya memuat dua tombol berurutan:

```
[ 💳 PEMBAYARAN OTOMATIS ]
[ 🧾 PEMBAYARAN MANUAL ]
```

**Pembayaran Otomatis** membuka gateway aktif (ZANNPAY atau TOKOSHOPP): bot
membuat transaksi, mengirim gambar QRIS atau tautan pembayaran ke chat, lalu
menampilkan nama toko, nominal, status, batas waktu, dan cara bayar, ditambah
tombol **🔄 CEK PEMBAYARAN** dan **❌ BATALKAN PEMBAYARAN**. ZANNPAY juga
menawarkan pilihan kanal selain QRIS (mis. virtual account atau e-wallet) bila
merchant mengaktifkannya.
**Pembayaran Manual** membuka bank/QRIS/e-wallet yang diverifikasi admin; bukti
transfer tetap dikirim ke admin dan pesanan baru diproses setelah disetujui.
Daftar metode di menu admin juga dikelompokkan dengan cara yang sama.
`callback_data` baru hanya `pmo:<order>:a|m` (pilih kelompok), `nks:pmo:...`
untuk nokos, dan `pkc:<order>:<method>` (batalkan pembayaran); flow manual lama
(`pm:<order>:<method>`, `payproof`, `paydone`, `paycancel`) tidak berubah.
Kanal ZANNPAY dipilih lewat `pmc:<order>:<method>:<kode>`.

### 10.1 Auto hapus pesan menu

Setiap kali pembeli atau admin berpindah menu, layar baru dikirim lebih dulu,
lalu pesan layar sebelumnya dihapus. Pengiriman layar untuk satu chat diantrikan
sehingga hanya ada satu tampilan menu aktif. Bila pesan lama sudah lewat 48 jam
atau bot tidak punya hak menghapus, kegagalan diabaikan tanpa menghentikan bot.

Pesan sementara (konfirmasi batal, perintah tidak dikenal, info akun, catatan
pembatalan QRIS) dihapus otomatis setelah **⏱️ Auto Hapus Pesan** di
**⚙️ Pengaturan Bot** (bawaan 45 detik, `0` = mati). Bukti transfer, struk,
notifikasi admin, dan data transaksi **tidak** ikut dihapus.

QRIS yang masih aktif tidak dihapus tanpa pembatalan: tombol
**❌ BATALKAN PEMBAYARAN** memeriksa status ke provider lebih dulu (bila sudah
dibayar, transaksi diselesaikan, bukan dibatalkan), menutup transaksi di
gateway, lalu mengganti tampilan QRIS dengan layar pilihan pembayaran.

Menu Admin → **💳 Metode Pembayaran** (tombolnya juga ada di layar
**🏦 Rekening Transfer**):

- **📱 Tambah QRIS** — sekali tekan: bot membuat metode QRIS statis bernama
  `QRIS All Payment` (detail + instruksi scan siap pakai), lalu langsung meminta
  **gambar QR toko**. Kirim fotonya dan QRIS langsung tampil di layar pembeli.
  Tidak ada nomor rekening atau payload QR yang ditanam di kode; gambar QR
  disimpan sebagai `file_id` milik bot.
- **➕ Tambah Metode** — format `jenis|label|detail|instruksi`
  (`bank`, `qris`, `ewallet`, `other`). Contoh:
  `bank|BCA 1234567890|a.n. NAMA PEMILIK|Transfer sesuai nominal lalu kirim bukti`.
- **Aktif/Nonaktif** — metode nonaktif langsung hilang dari layar pembeli.
- **✏️ Ubah Label & Detail** — nama metode, nama bank, nomor rekening, nama pemilik.
- **📝 Ubah Instruksi** — instruksi pembayaran yang tampil di bawah detail metode.
- **🖼️ Ganti Gambar QRIS** — kirim foto QRIS; gambar ikut terkirim ke pembeli.
- **🗑️ Hapus Metode** — label pada pesanan lama tetap tersimpan.

Semua perubahan langsung dipakai bot tanpa restart karena dibaca dari database.
Bila belum ada metode aktif, pembeli diarahkan ke **📞 Hubungi Admin** dan daftar
metode admin menawarkan **📱 Tambah QRIS**.

Di layar pembeli, metode `qris` menampilkan gambar QR plus **Nominal Bayar**
(bukan "Nominal Transfer") dan instruksi scan. Bila gambar QR belum diunggah,
pembeli diberi tahu untuk menghubungi admin — tidak ada layar QRIS kosong.

### Pembayaran otomatis ZANNPAY (opsional)

Metode berjenis `zannpay` membuat transaksi lewat API ZANNPAY untuk setiap
invoice:

1. Menu Admin → **⚙️ Pengaturan Payment Gateway** → **💠 ZANNPAY** (tombol ini
   juga ada di **💳 Metode Pembayaran** dan **⚙️ Pengaturan Bot**).
2. Isi **Merchant ID**, **Secret Key**, dan (opsional) **PIN**, lalu tekan
   **🧪 Tes Koneksi API**. Rahasia disimpan **terenkripsi** di tabel `settings`,
   hanya ditampilkan sebagian, dan pesan berisi rahasia dihapus otomatis.
3. Tekan **➕ Aktifkan Metode** untuk menambahkan metode pembayaran ZANNPAY.
4. Pembeli memilih metode ZANNPAY. Bot menampilkan daftar kanal dari
   `payment_methods` (QRIS lebih dulu, lalu kanal lain yang tersedia). Setelah
   kanal dipilih, bot memanggil aksi `new` dan menampilkan QRIS (dirender lokal
   dari `qr_content`) atau tautan `checkout_url`.
5. Job `zannpay_sync` memeriksa aksi `status` tiap 20 detik; webhook
   `POST /webhook/pay/zannpay` juga bisa melunasi lebih cepat. Saat status
   `Success`, pesanan langsung dilunasi dan diteruskan ke provider.

Catatan:

- Signature: `sha256(merchant + secret_key + trx_id)` untuk `new`/`status`/
  `cancel`, `sha256(merchant + secret_key + pin)` untuk `profile`, dan
  `sha256(merchant + secret_key)` untuk `payment_methods`. Webhook wajib lolos
  verifikasi signature; event yang sama hanya diproses sekali dan dibalas HTTP
  200 `{"status": true}`.
- `type_fee = merchant` agar pembeli membayar tepat sebesar total pesanan.
  Nominal minimum Rp1.000.
- `trx_id` buatan bot (`INV-...-<epoch>`) unik per percobaan; ID server ZANNPAY
  disimpan di `zannpay_orders.transaction_id`.
- Callback URL memakai `ZANNPAY_CALLBACK_URL`, lalu `WEBHOOK_URL` +
  `/webhook/pay/zannpay`; tanpa URL publik, polling tetap berjalan.
- Nominal yang diterima berbeda dari tagihan tidak dilunasi otomatis; admin
  diberi tahu sekali untuk memeriksa dashboard.

### Pembayaran otomatis SekaliPay (dihapus)

Menu gateway merchant SekaliPay sudah dihapus dari panel admin. Tombol yang
dihapus: **💳 SEKALIPAY** di Payment Gateway, **💳 Pengaturan SEKALIPAY** di
Pengaturan Bot, dan **💳 SEKALIPAY** di daftar Metode Pembayaran. Tombol API
key, secret key, kode metode, callback/return URL, dan tes koneksi juga ikut
dihapus. Yang tersisa hanya **🛒 SEKALIPAY RESELLER**.

Modul `services/sekalipay_pay.py`, `services/sekalipay_flow.py`, dan webhook
`/webhook/pay/sekalipay` masih ada agar pesanan lama yang memakai metode ini
tetap bisa lunas. Tidak ada tombol admin baru untuk mengaturnya.

### Katalog SekaliPay Reseller (opsional)

Menu **🛍️ Katalog Produk** menjual produk dari **SekaliPay Reseller API**
(`https://sekalipay.com/api`). Ini terpisah dari gateway merchant di atas:
katalog dan order memakai saldo reseller, bukan tagihan QRIS merchant.

Alur:

1. Katalog disinkronkan dari `GET /v1/item?per_page=all` ke tabel
   `skp_categories`, `skp_products`, dan `skp_variants` (upsert per ID API).
2. Pembeli memilih salah satu kelompok tetap (**🔎 SEMUA**, **🛍️ Aplikasi
   Premium**, **🎮 Game**, **💳 E-Wallet**, **📱 Nokos / Nomor Virtual**,
   **📶 Top Up & Digital Services**, **🎟️ Voucher**, **📈 SMM**, **🧾 Tagihan
   (PPOB)**) lalu memilih varian
   langsung dari daftar datar 8 item per halaman. Chip filter (region Game,
   jenis SMM, operator Digital, dan seterusnya) serta tombol **🔎 Cari**
   menyaring varian tanpa mengubah nama, SKU, atau harga dari API. Tombol
   **Cek ID** muncul hanya bila `validation.available` bernilai true.
3. Bot membuat invoice lokal. Pembeli memilih channel top up reseller dari
   `GET /v1/balance/channels` (QRIS, VA, e-wallet) atau transfer bank manual.
   Channel `status: off` tetap tampil, ditandai tidak tersedia.
4. Saat channel dipilih, bot membuat invoice `POST /v1/balance` sebesar harga
   pesanan. `ref_id` unik dan tidak diganti saat percobaan ulang. Nominal
   divalidasi terhadap `minimum`/`maximum` channel.
5. Job `skp_topup` (25 detik) memantau `GET /v1/balance/mutations`
   (`type=topup`, `direction=credit`). Saat kredit cocok dengan invoice lokal,
   pesanan ditandai lunas lalu langsung dikirim ke `POST /v1/trx` memakai
   `ref_id` tetap (`PENELSSMSTORE-SKP-...`). Satu pesanan tidak pernah
   dikirim dua kali. Untuk transfer manual, admin menekan
   **✅ Tandai Lunas & Kirim** lebih dulu.
6. Status dan hasil diperbarui dari webhook `POST /webhook/sekalipay/orders`
   atau job rekonsiliasi tiap 60 detik. Lisensi/SN/SMM hanya dikirim ke
   pemilik pesanan.

Konfigurasi:

1. Menu Admin → **⚙️ Pengaturan Payment Gateway** → **🛒 SEKALIPAY RESELLER**.
2. Isi **API Key Reseller** (disimpan terenkripsi). Reseller API tidak
   memakai secret key, signature, atau HMAC.
3. Isi **Callback URL** `https://domain-anda/webhook/sekalipay/orders`, tekan
   **📤 Daftarkan Callback URL**, lalu **🧪 Kirim Test Webhook**.
4. Tekan **🔄 Sinkronkan Katalog** dan atur **💲 Markup Harga**.
5. Aktifkan `PAY_WEBHOOK_ENABLED=1` dan port webhook seperti bagian 12.2
   panduan Pterodactyl.

Catatan:

- Webhook tidak memakai secret/signature. Bot tidak percaya isi payload:
  untuk `ref_id` yang dikenal, status diambil ulang dengan
  `GET /v1/trx/{ref_id}`. Event disimpan idempoten di `skp_webhook_events`.
- `ref_id` tidak pernah diganti saat timeout; status direkonsiliasi dengan
  `GET /v1/trx/{ref_id}`.
- Harga modal tidak pernah ditampilkan ke pembeli. Markup kategori mengalahkan
  markup global; snapshot modal/harga jual disimpan di `skp_orders`.
- Harga katalog dibaca apa adanya dari `price` API reseller. Markup bawaan SKP
  adalah **0%**, jadi harga jual sama dengan dokumentasi API sampai admin
  mengubahnya di **SEKALIPAY RESELLER → 💲 Markup Harga**.
- Autentikasi pembayaran **hanya** header `X-APIKEY`. Tidak ada secret key,
  `X-Signature`, `X-Timestamp`, atau HMAC. API key gateway merchant
  (`mk_...`) tidak dipakai lagi; key reseller yang sama dipakai untuk katalog,
  top up, dan transaksi produk.
- Saldo reseller, channel top up, dan mutasi bisa dilihat di panel admin.
- Pembeli memilih channel langsung dari layar pembayaran pesanan. Bot memakai
  `amount` dari respons `POST /v1/balance` sebagai total bayar, dan
  `expired_at` dari respons sebagai batas waktu. Bila harga pesanan di bawah
  `minimum` channel, channel itu ditolak dengan pesan batas nominal.
- Top up saldo reseller (admin): pilih channel aktif di
  **💰 Saldo & Mutasi → ➕ Top Up**, kirim nominal, lalu bayar lewat link/QR.
  Tagihan disimpan di `skp_topups` dengan `ref_id` unik (tidak diganti saat
  gagal/timeout). Job 25 detik mencocokkan kredit di
  `GET /v1/balance/mutations` lalu menandai `paid`.
- Bila pesanan tertahan karena saldo kurang (`submit_failed`), buka detail
  pesanan → **💳 Top Up Saldo**. Setelah kredit masuk, pesanan itu dikirim
  otomatis dengan `ref_id` yang sama (tidak dobel).
- Tagihan top up memakai `amount` dari respons `POST /v1/balance` (bukan
  hitungan sendiri); `expired_at` dari respons menjadi batas bayar.
- Bila respons pertama belum memberi `payment_link`/`qr_link`, bot mengulang
  `POST /v1/balance` dengan `ref_id` yang sama (maksimal 2 kali lagi), bukan
  membuat tagihan baru. Bila link tetap kosong, invoice dibiarkan pending dan
  bot memberi pesan jelas; pakai tombol 🔄 Cek Pembayaran.
- Layar 💰 Saldo & Mutasi menampilkan maksimal 5 top up yang masih pending,
  masing-masing dengan tombol cek pembayaran.
- Tagihan channel top up SKP disimpan di `skp_topups`. Tabel
  `skp_gateway_orders` hanya menyimpan tagihan gateway merchant lama; tidak
  ada tagihan baru yang dibuat ke sana. Pembeli bisa menekan
  **🔄 Cek Pembayaran** kapan saja.
- Bila respons pertama belum memberi link/QR, invoice tetap pending dengan
  `ref_id` yang sama; jangan buat tagihan baru. Cek Pembayaran akan
  mencocokkan kredit yang masuk.
- Kategori API dipetakan ke kolom `skp_categories.group_key` (8 kelompok
  tetap). Bila nama kategori tidak dikenal, kelompok ditentukan dari nama
  produknya, lalu dari `order_process: smm`. Pemetaan dihitung ulang setiap
  katalog dibuka, jadi kategori lama yang kelompoknya usang ikut diperbaiki
  tanpa perlu sinkron penuh. Di **🧩 Kelompok Katalog** admin melihat status
  semua kelompok; tanda ⭕ berarti kelompok itu belum punya varian aktif. Kategori lama tanpa `group_key` diisi otomatis saat menu katalog
  dibuka. Urutan item A–Z dan warna tombol berulang tetap (tidak acak).
- Periksa pemetaan dari Telegram: Menu Admin → 🛒 SEKALIPAY RESELLER →
  **🧩 Kelompok Katalog**. Dari terminal server, jalankan
  `PYTHONPATH=. python tools/skp_groups.py`; kategori bertanda LAINNYA perlu
  tambahan kata kunci.
- Produk **SMM** dipetakan dari kategori API (`order_process: smm`) dan diberi
  chip platform Instagram, TikTok, YouTube, Facebook, Telegram, Twitter/X,
  serta Shopee. Pesanan SMM dikirim dengan `note` JSON sesuai dokumentasi:
  `{"target": ..., "opt_smm": [...], "comment_smm": ...}`. Field tambahan
  masuk `opt_smm`; isian field komentar masuk `comment_smm`.
- Kelompok **📱 Nokos / Nomor Virtual** hanya menampilkan produk yang memang
  dikirim API katalog SekaliPay dan namanya memuat nokos, nomor virtual, atau
  OTP. Dokumentasi reseller SekaliPay tidak memuat produk nokos tersendiri,
  jadi bila API tidak mengirimnya kelompok ini tidak muncul. Untuk itu menu
  katalog menampilkan tombol **📱 Nokos / Nomor Virtual** yang membuka layanan
  Nokos milik bot (provider sendiri, tidak berubah).
- Tagihan pascabayar menjalankan `POST /v1/trx/inquiry` saat pesanan lunas,
  lalu mengirim `inquiry_token` ke `POST /v1/trx`. Bila nominal tagihan dari
  server lebih besar dari yang dibayar, pesanan ditahan (`submit_failed`) dan
  admin diberi tahu untuk refund.
- Batasan: stock lock dan leaderboard belum punya menu bot.
  Endpoint tersebut bisa dipanggil dari dashboard SekaliPay.

### Webhook pembayaran generik

Bot belum punya saldo/deposit pengguna, jadi webhook ini melunasi **pesanan
SMM dan nokos**, bukan menambah saldo.

- Aktifkan dengan env `PAY_WEBHOOK_SECRET`. Tanpa secret, endpoint membalas 503.
- Alamat: `POST https://domain-anda/webhook/pay/<nama-gateway>`
  (misal `/webhook/pay/tripay`; tanpa nama memakai `generic`).
- Signature: header `X-Signature` (atau `X-Webhook-Signature`,
  `X-Callback-Signature`, `X-Hub-Signature-256`) berisi
  `sha256=<hex HMAC-SHA256(body mentah, PAY_WEBHOOK_SECRET)>`.
- Field yang dibaca: referensi (`reference`/`invoice`/`merchant_ref`/
  `external_id`/`order_id`), status (`status`/`payment_status`/
  `transaction_status`), nominal (`amount`/`total`/`gross_amount`/
  `total_amount`), dan ID gateway (`id`/`transaction_id`/`invoice_id`). Field di
  dalam objek `data` juga dibaca.
- Status lunas: `paid`, `success`, `settlement`, `settled`, `completed`,
  `capture`, `captured`. Status gagal: `failed`, `expired`, `cancel`,
  `cancelled`, `denied`.
- Lunas → nominal dicek terhadap `pay_amount`/`total_price`, pesanan ditandai
  `awaiting_verification`, lalu dilunasi lewat `approve_payment` yang idempoten.
  Nominal beda tidak dilunasi (500, gateway boleh mengulang).
- Gagal/kedaluwarsa → hanya pesanan `pending_payment` yang ditutup
  (`payment_expired`) dan pelanggan diberi notifikasi.
- Semua event dicatat di tabel `pay_webhooks` dengan `fingerprint` unik, jadi
  event yang sama tidak diproses dua kali.
- Webhook dari layanan lain (n8n, Make, skrip, website) memakai URL
  `/webhook/pay/<nama>`. Secret bisa dibedakan per layanan lewat
  `PAY_WEBHOOK_SECRETS` (`nama:secret,nama2:secret2`), dan selain HMAC body
  (`X-Signature`) endpoint menerima token di `X-Webhook-Token` atau
  `?token=`. Aktifkan dengan `PAY_WEBHOOK_ENABLED=1`.
- Admin bisa melihat 10 event terakhir dengan **/webhooklog**.
- Balasan HTTP: 200 diproses/duplikat, 400 payload tidak valid, 401 signature
  salah, 404 referensi tidak ditemukan, 500 gagal diproses, 503 secret kosong.
- **Batas waktu pembayaran**: Menu Admin → **⚙️ Pengaturan Bot** → **⏰ Batas Bayar** (5–10080 menit).
- Nominal transfer = total belanja + kode unik 3 digit. Kode unik tetap
  dialokasikan di database walaupun tidak selalu ditampilkan besar-besar.

## 11. Alur Pembelian & Verifikasi

1. Pelanggan memilih kategori.
2. Memilih layanan.
3. Bot menampilkan detail (harga/1K, min/max, estimasi, deskripsi).
4. Pelanggan memasukkan link/username target.
5. Pelanggan mengatur jumlah pesanan dengan tombol **➖ / ➕**, atau mengetik angka. Langkah tombol: sepersepuluh jumlah minimal.
6. Bot memvalidasi link dan jumlah (min/max layanan).
7. Bot menampilkan ringkasan pembelian.
8. Pelanggan menekan **Konfirmasi Pesanan**.
9. Bot membuat invoice (`INV-YYYYMMDD-XXXX`) dengan batas waktu.
10. Pelanggan memilih metode pembayaran (rekening bank atau QRIS tampil di chat).
11. Pelanggan membayar manual, lalu menekan **📤 Kirim Bukti Pembayaran** dan mengirim foto.
12. Bukti disimpan dengan ID pesanan, diteruskan ke semua admin bersama ringkasan
    (nama pelanggan, invoice, nominal, metode, waktu, dan nomor bukti ke-berapa).
13. Admin memeriksa bukti transfer, lalu memilih **Verifikasi**, **Tolak** (dengan
    alasan), atau **🔁 Minta Kirim Ulang** (dengan catatan).
14. Jika **Verifikasi**: status pembayaran menjadi `paid`, pesanan berstatus `queued`.
15. Bot mengirim pesanan ke API provider secara otomatis dan menyimpan ID-nya.
16. Bot mengirim struk + notifikasi ke pelanggan, admin, dan channel.

Pengamanan:

- Tombol konfirmasi tidak membawa harga — harga selalu dihitung ulang dari database.
- Bukti kedua saat status masih `awaiting_verification` ditolak (klik berulang aman).
- Bukti boleh dikirim ulang **hanya** setelah ditolak atau diminta admin, tetap
  memakai invoice yang sama; tidak ada pesanan/struk baru.
- Semua bukti lama tersimpan dan diberi nomor (bukti ke-1, ke-2, ...). Admin dapat
  membuka **🖼️ Riwayat Bukti** dan membandingkannya.
- Invoice kedaluwarsa tidak bisa dibayar dan tidak diproses.
- Pembayaran ditolak → tidak ada pengiriman ke provider.
- Verifikasi memakai klaim atomik (`UPDATE ... WHERE payment_status = 'awaiting_verification'`), jadi klik ganda atau dua admin bersamaan hanya menghasilkan satu pengiriman.
- Pengiriman provider memakai klaim atomik kedua (`order_status IN ('queued','submission_failed')`).
- Jika API provider gagal, status menjadi `submission_failed`; admin bisa **🚀 Kirim ke Provider** untuk mencoba lagi (tetap satu kali per percobaan sukses).
- Setiap transisi status dicatat di `order_status_history` (pelaku, status lama/baru,
  catatan, waktu) sehingga bot dan menu admin selalu sinkron.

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

Pengaturan tersedia di Menu Admin → **🏷️ Harga & Markup** (global), **📂 Kelola Kategori** (per kategori), **🛍️ Kelola Layanan** (per layanan, termasuk aktif/nonaktif dan reset markup).

## 13. Status Pesanan

**Status pembayaran** (`payment_status`):

| Nilai | Tampilan |
|---|---|
| `pending_payment` | Menunggu Pembayaran |
| `awaiting_verification` | Menunggu Verifikasi Admin |
| `resend_requested` | Menunggu Pengiriman Ulang Bukti |
| `paid` | Pembayaran Diterima |
| `rejected` | Pembayaran Ditolak |
| `expired` | Kedaluwarsa |

**Status pesanan** (`order_status`):

| Nilai | Tampilan |
|---|---|
| `waiting_payment` | Menunggu Pembayaran |
| `waiting_verification` | Menunggu Verifikasi Admin |
| `waiting_resend` | Menunggu Pengiriman Ulang Bukti |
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

## 14. Menu Admin

Buka dengan `/admin`. Menu:

- **📊 Dashboard** — pengguna, total pesanan, antrean verifikasi, pesanan berjalan, pendapatan & keuntungan bulan ini, jumlah layanan/kategori/provider/metode, plus peringatan konfigurasi.
- **📈 Statistik & 📑 Laporan Transaksi** — hari ini / 7 hari / 30 hari / semua: pendapatan, modal, keuntungan, rata-rata transaksi, layanan terlaris, rincian status.
- **🧾 Daftar Pesanan** — filter semua/verifikasi/diproses/selesai; detail lengkap, bukti transfer, keuntungan per pesanan.
- **💳 Verifikasi Pembayaran** — antrean bukti; **Verifikasi** / **Tolak** (alasan).
- **🛍️ Kelola Layanan** — cari, lihat detail, aktif/nonaktif, markup persen/nominal, harga manual, reset markup.
- **📂 Kelola Kategori** — aktif/nonaktif, markup per kategori.
- **🏷️ Harga & Markup** — markup global dan penjelasan prioritas.
- **🔌 API Provider** — tambah/ubah URL/API key/secret key/config, tes koneksi, sinkron layanan, cek saldo, jadikan default, aktif/nonaktif.
- **💳 Metode Pembayaran** — tambah/ubah/hapus, aktif/nonaktif, label + detail
  rekening (bank, nomor, nama pemilik), instruksi pembayaran, dan gambar QRIS.
  Semua perubahan langsung dipakai bot. Antrean bukti punya tombol **Verifikasi**,
  **Tolak**, **🔁 Minta Kirim Ulang**, **💵 Catat Nominal Diterima**, dan
  **🖼️ Riwayat Bukti**.
- **👥 Kelola Pengguna** — daftar, jumlah pesanan, total pembayaran, blokir/buka blokir.
- **📢 Broadcast** — kirim pesan ke semua pengguna aktif dengan jeda anti flood. Proses berjalan di latar belakang (bot tetap melayani pengguna lain), progres & ringkasan dikirim ke chat admin, dan pesan yang HTML-nya ditolak Telegram otomatis dikirim ulang sebagai teks biasa.
- **⚙️ Pengaturan Bot** — nama toko, tagline menu, info toko, banner menu (kirim foto atau URL), kontak admin, kontak tambahan (WhatsApp, Instagram, dll — satu baris `Label|URL`, maksimal 6), panduan, batas bayar, interval sinkron status (langsung diterapkan).
- **💾 Backup** — backup manual database.
- Pada detail pesanan: verifikasi/tolak, **🖼️ Lihat Bukti Pembayaran** (buka foto ukuran penuh), kirim ulang ke provider, sinkron status, ubah status manual (pending/processing/completed/partial/canceled/failed), dan batalkan pesanan dengan alasan.
- **📢 Pengaturan Channel Telegram** — tambah/ubah/hapus channel, aktif/nonaktif struk, notifikasi pesanan, notifikasi pembayaran, format caption, tes koneksi, dan cek izin bot.
- **🧹 Kelola Chat Bot** — hapus riwayat chat satu pengguna, bersihkan riwayat lebih dari 7/30/90 hari, atau hapus semua (dengan backup otomatis lebih dulu).

## 15. Notifikasi Otomatis

**Ke pelanggan:** pesanan dibuat (invoice), bukti sedang diverifikasi, pembayaran disetujui, pembayaran ditolak, pesanan sedang diproses (ID provider), perubahan status, selesai/partial/canceled/failed, invoice kedaluwarsa, pembatalan oleh admin.

**Ke admin:** pesanan baru, bukti pembayaran masuk (foto diteruskan + ringkasan), antrean verifikasi, pembayaran terverifikasi tetapi pengiriman gagal, pesanan berhasil dikirim ke provider, perubahan status akhir, dan error API yang membuat pengiriman gagal.

Semua pengiriman melewati pembatas laju per chat (`utils/throttle.py`): minimal ±1,05 detik antar-pesan ke chat yang sama, sehingga ketukan tombol beruntun tidak memicu HTTP 429. Pesan panjang dipotong dengan `clip_html_text` agar tag/entity HTML tetap valid dan notifikasi tidak hilang karena `BadRequest`.

**Ke channel Telegram (opsional):** pesanan baru, bukti pembayaran masuk, pembayaran berhasil/gagal, pesanan diproses, selesai, gagal, pembelian nomor virtual, dan OTP diterima. Foto bukti transfer dan kode OTP **tidak** dipublikasikan ke channel; struk yang dikirim hanya memuat informasi aman untuk dibagikan. Setiap grup notifikasi bisa dinyalakan/dimatikan dari menu admin.

## 16. Database, Transaksi & Backup

SQLite dalam mode **WAL** dengan `foreign_keys` dan `busy_timeout`. Semua penulisan penting dibungkus `BEGIN IMMEDIATE` + commit/rollback.

Tabel: `users`, `providers`, `categories`, `services`, `payment_methods`,
`orders`, `payments`, `nokos_orders`, `nokos_payments`, `order_status_history`,
`settings`, `audit_log`, `processed_updates`, `processed_events`,
`receipts`, `chat_logs`.

- `payments` / `nokos_payments`: satu baris per pengiriman bukti (kolom
  `attempt` = bukti ke-1, ke-2, ...), jadi riwayat kirim ulang tidak pernah
  menimpa bukti lama.
- `order_status_history`: riwayat transisi status pesanan beserta pelaku.
- `payment_methods.instructions`: instruksi pembayaran per metode.

- Data bertahan setelah restart (file `data/penelssmstore.db`).
- Bukti transfer disimpan sebagai `file_id` Telegram + referensi pesan, pengirim (`sender_id`), nominal, dan waktu; gambar tetap tersedia di chat dan bisa dibuka kembali dari detail pesanan.
- Struk disimpan di `receipts` (satu baris per transaksi) beserta `file_id` hasil kiriman agar bisa dikirim ulang dari riwayat.
- **Backup otomatis** setiap `BACKUP_INTERVAL_HOURS` ke `backups/`, menyimpan `BACKUP_KEEP` file terakhir.
- **Backup dikirim ke chat pribadi admin**: dengan `BACKUP_SEND_TO_ADMIN=1` (bawaan), file `.db` dikirim ke setiap ID di `ADMIN_IDS` setelah backup otomatis. File di atas 45 MB tidak dikirim (batas Bot API 50 MB); admin hanya menerima pemberitahuan agar mengambil file dari `backups/`. Set `BACKUP_SEND_TO_ADMIN=0` untuk mematikan.
- **Backup manual**: Menu Admin → 💾.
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
- **Pembayaran**: verifikasi memakai `UPDATE ... WHERE payment_status IN (...)` di dalam `BEGIN IMMEDIATE`, jadi satu invoice hanya diproses sekali oleh satu verifikasi admin.
- **OTP nokos**: kode hanya dinotifikasi bila berbeda dari `sms_code` terakhir yang tersimpan di pesanan.
- **Kunci idempoten tambahan**: tabel `processed_events` menyediakan `claim_event()` untuk kunci notifikasi channel, sehingga satu kejadian tidak pernah dikirim dua kali.
- **Satu instance**: `main.py` mengambil lock `data/bot.lock`; bila masih dipegang proses lain, bot berhenti dengan pesan jelas alih-alih polling ganda.
- Catatan update lebih tua dari 7 hari dibersihkan otomatis oleh job harian `cleanup_updates`.

## 17. Keamanan

- Token bot & API key hanya di `.env` (tidak pernah dikirim ke pengguna; API key ditampilkan tersamarkan di menu admin).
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

Hasil pada build ini: **294 pemeriksaan lulus**, mencakup:

- perhitungan markup, prioritas markup, harga manual, pembulatan ke atas;
- validasi link & jumlah;
- pesanan **tidak** dikirim ke provider sebelum verifikasi;
- bukti pembayaran, penolakan bukti ganda saat masih menunggu verifikasi;
- kirim ulang bukti setelah ditolak / diminta admin: invoice tetap sama, bukti
  lama tersimpan, bukti baru bernomor ke-2 dan ke-3, status kembali ke menunggu
  verifikasi, serta riwayat status mencatat permintaan kirim ulang;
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
- pembayaran manual: kode unik tidak memakai kode order aktif, nominal = total + kode, dan bukti ganda saat menunggu verifikasi ditolak sehingga verifikasi tidak dobel;
- alur tombol pembayaran manual diuji langsung lewat handler: **payproof** membuka mode unggah bukti hanya untuk pemilik invoice, **paydone** mengubah status menjadi menunggu verifikasi tanpa membuat bukti kedua saat ditekan ulang, dan **paycancel** membatalkan invoice yang belum dibayar (ketukan kedua ditolak);
- pra-verifikasi bukti: nominal yang dicatat admin dari mutasi dibandingkan dengan tagihan berkode (sesuai/kurang/lebih), nominal nol ditolak, pencatatan ditolak setelah lunas, foto bukti yang sama terdeteksi sudah dipakai pesanan SMM **atau** nokos lain (pesanan sendiri tidak dianggap duplikat), bukti tanpa foto ditandai, dan tombol **💵 Catat Nominal Diterima** terpasang di detail pesanan;
- mode polling menghapus webhook lama lebih dulu agar tidak gagal `409 Conflict`;
- pesanan berbayar yang macet di `submitting` (SMM) atau `buying` (nokos) karena proses berhenti saat memanggil provider ditandai gagal-kirim setelah 15 menit, admin diberi tahu untuk memeriksa panel provider lebih dulu, tidak ada pengiriman/pembelian ulang otomatis, dan hasil provider yang datang terlambat tetap disimpan agar pesanan tidak dikirim/beli dobel (mekanismenya dipusatkan di `services/recovery.py`);
- pesanan hasil pemulihan yang ternyata **sudah ada** di provider bisa diisi ID pesanan/nomor-nya dari Menu Admin (tombol **Isi ID Provider** di detail pesanan SMM, **Isi ID Provider** di detail nokos); ID yang tersimpan membuat tombol kirim/beli ulang hilang sehingga pesanan tidak dobel, dengan validasi format, audit log, dan notifikasi pelanggan;
- penghapusan riwayat chat per pengguna/semua **tidak** menghapus pesanan, pembayaran, bukti, atau struk;
- konsistensi tampilan tombol (bagian `[12b]`): seluruh 356 tombol di `keyboards/` hanya memakai gaya `success`/`primary`/`danger`, tidak ada label yang masih memakai penanda warna 🔵/🟡/🟢/🔴, ketiga warna terpakai sesuai peran, dan tombol netral tetap ada;
- anti aksi palsu per keyboard (bagian `[12c]`): setiap fungsi di `keyboards/` dipindai dan gagal bila satu keyboard merender `callback_data` yang sama dua kali, sementara cabang `if`/`else` yang saling eksklusif (mis. sakelar layanan Nokos, `return` lebih awal) tidak ikut ditandai;
- jangkauan pembayaran QRIS (bagian `[12d]`): tombol **💳 Metode Pembayaran** ada di Menu Admin dan layar Rekening Transfer, tombol **📱 Tambah QRIS** tersedia di daftar metode, preset membuat metode `qris` aktif lengkap dengan instruksi, dan menekannya dua kali tidak membuat metode ganda;
- pilihan pembayaran (bagian `[12f]`): tombol **💳 PEMBAYARAN OTOMATIS** tampil di atas **🧾 PEMBAYARAN MANUAL** (SMM & nokos), kartu QRIS hanya memuat tombol cek & batal tanpa tautan browser, kata "panel" tidak lagi tampil di label tombol, waktu auto hapus dibaca dengan batas aman, pesan sementara benar-benar dihapus, dan setelah pembayaran dibatalkan transaksi lama ditutup serta QRIS baru bisa dibuat;
- pembayaran otomatis ZANNPAY (bagian `[12k]`): tombol pengaturan ZANNPAY ada di urutan atas daftar metode dan menu Payment Gateway, signature SHA-256 diuji, kanal selain QRIS bisa dipilih pembeli, dan transaksi disimpan di `zannpay_orders`;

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
| "Format daftar layanan tidak dikenali" | Sesuaikan `actions`/`service_fields` di config provider (bagian 9.3). |
| API error 401/403 | API key salah atau IP VPS belum di-whitelist provider. |
| Tes ZANNPAY gagal 401/403 | Merchant ID atau secret key salah/dicabut. Salin ulang dari dashboard ZANNPAY, lalu tes lagi. |
| Tes ZANNPAY gagal 429 | Batas `payment_methods` 1 request / 2 menit. Tunggu dua menit lalu tes lagi. |
| Harga tidak berubah | Lakukan sinkron layanan; markup admin tidak ditimpa sync. |
| Pelanggan tidak bisa bayar | Pastikan minimal satu metode pembayaran aktif. |
| Alert `Error bot: NetworkError: httpx.ReadError` | Gangguan koneksi Telegram sesaat, bukan bug bot. Sejak versi terbaru error ini hanya dicatat di log (tidak lagi dikirim sebagai alert admin). Bila berulang, cek koneksi/DNS server dan `HTTP_TIMEOUT`. |
| Pembayaran tidak pernah lunas | Status lunas hanya berubah lewat **Verifikasi** admin. Buka **💳 Verifikasi Pembayaran**, cocokkan nominal bukti dengan mutasi rekening bank sungguhan, lalu verifikasi. |
| `database is locked` | Jangan buka database dengan tool lain saat bot berjalan; gunakan fitur backup. |
| Gambar QRIS tidak muncul | `file_id` hanya valid untuk bot yang sama; upload ulang gambar setelah mengganti token. |
| Bot mati setelah keluar Termux | Gunakan `termux-wake-lock`, tmux, dan nonaktifkan optimasi baterai; lihat bagian 5.6. |
| Service gagal start | Cek path di unit (`/opt/PENELSSMSTORE`), user `penelssm`, dan permission `logs/`. Lihat `journalctl -u penelssmstore -n 50`. |
| Bot jalan tapi PyroUbot diam | `USERBOT_BOT_TOKEN`, `USERBOT_API_ID`, atau `USERBOT_API_HASH` belum diisi. Cek log untuk pesan "Bot manajemen PyroUbot tidak dijalankan". Untuk memakai userbot: login lewat `/start` di bot manajemen PyroUbot. |
| `Conflict: terminated by other getUpdates` setelah menambah PyroUbot | `USERBOT_BOT_TOKEN` memakai token yang sama dengan `BOT_TOKEN`. Buat bot lain di @BotFather untuk bot manajemen PyroUbot. |
| Bot berhenti dengan traceback di `get_me` / `_do_post` saat start | Koneksi awal ke Telegram gagal (DNS, internet, atau proxy server). Versi terbaru `main.py` menunggu lalu mencoba lagi tanpa berhenti, dan mencatat jenis error aslinya di log. Bila pesannya `InvalidToken`, periksa `BOT_TOKEN`. |
| `RuntimeError: There is no current event loop in thread 'MainThread'` | Terjadi di Python 3.14 karena `asyncio` tidak lagi membuat event loop otomatis. Versi terbaru `main.py` sudah membuat loop sebelum `run_polling()`; pastikan file `main.py` paling baru, lalu jalankan ulang. |
| `TypeError: '>' not supported between instances of 'str' and 'int'` saat start | Nilai angka di `.env` (`BACKUP_INTERVAL_HOURS`, `STATUS_SYNC_INTERVAL`, `PAYMENT_EXPIRE_MINUTES`, `HTTP_TIMEOUT`, `BACKUP_KEEP`) dulu dibaca sebagai teks. Versi terbaru `config.py` membacanya sebagai angka dan memakai nilai default bila isian tidak valid; `git pull` lalu jalankan ulang. |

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
5. Admin memverifikasi melalui **Menu Admin → 📱 Pesanan Nokos**.
6. Setelah verifikasi, bot membeli nomor dari provider dan mengirim nomornya ke pelanggan.
7. Pelanggan menekan **🔄 Cek SMS** (bot juga memantau SMS otomatis tiap 60 detik),
   lalu **✅ Selesai** setelah kode diterima.

### Pengaturan

| Pengaturan | Default | Keterangan |
|---|---|---|
| `nokos_enabled` | `1` | Aktif/nonaktif layanan (tombol di menu admin) |
| `nokos_api_key` | kosong | Token API penyedia nomor virtual, bisa juga lewat `.env` `FIVESIM_API_KEY` |
| `nokos_kurs` | `16000` | Kurs rupiah per 1 USD |
| `nokos_markup_percent` | `35` | Markup jual di atas modal |

Semua pengaturan di atas dapat diubah dari **Menu Admin → Pengaturan Bot →
📱 Nokos**. Tombol **🧪 Tes Koneksi Provider** menampilkan saldo akun provider.

> Pastikan saldo akun provider mencukupi. Jika saldo habis atau nomor sedang kosong,
> pembelian gagal dan admin dapat mencoba ulang dari detail pesanan nokos.

## 21. Pembayaran Manual: Transfer Bank, QRIS Statis & E-Wallet

> **Tidak ada pembayaran otomatis.** Bot tidak memakai payment gateway, QRIS
> dinamis, maupun pembacaan mutasi rekening. Setiap pembayaran diperiksa
> manual oleh admin dari foto bukti yang dikirim pembeli lewat bot.

### 21.1 Konsep inti

- Semua metode pembayaran dikelola admin di **💳 Metode Pembayaran**: transfer
  bank, QRIS statis (gambar), e-wallet, atau metode lain.
- Order SMM & nokos yang menunggu pembayaran mendapat **kode unik 3 digit**
  (100–999) dengan nominal bayar = total belanja + kode unik.
  Contoh: total **Rp30.000** → transfer **Rp30.147**.
- Kode unik diambil di dalam transaksi `BEGIN IMMEDIATE` dan dicek terhadap
  semua order aktif (SMM & nokos), jadi dua order tidak mungkin memakai
  nominal yang sama.
- Batas bayar berlaku (bawaan 30 menit, bisa diubah). Lewat batas waktu order
  menjadi `expired`, kode unik bebas lagi, dan pembeli harus membuat order baru.
- Status lunas **hanya** berasal dari keputusan admin (**Verifikasi**) di panel.
  Tidak ada proses otomatis yang melunasi order.

### 21.2 Konfigurasi `.env`

```env
BANK_NAME=BCA
BANK_ACCOUNT_NUMBER=1234567890
BANK_ACCOUNT_HOLDER=NAMA_SESUAI_BUKU_REKENING
PAYMENT_EXPIRE_MINUTES=30
UNIQUE_CODE_MIN=100
UNIQUE_CODE_MAX=999
```

Nilai rekening di `.env` hanya **bawaan awal**. Setelah bot berjalan, semuanya
dapat diubah dari menu admin (tersimpan di tabel `settings`, menang atas
`.env`).

### 21.3 Mengubah rekening dari Menu Admin

**Menu Admin → 🏦 Rekening Transfer**:

- **🏦 Nama Bank**, **🔢 No. Rekening**, **👤 Nama Pemilik Rekening**;
- **🔻 Kode Unik Min** / **🔺 Kode Unik Max** (rentang kode unik yang dialokasikan);
- **⚙️ Pengaturan Bot** → **⏰ Batas Bayar** untuk mengubah batas waktu.

Setelah rekening diisi, kartu pembayaran pelanggan langsung memakai rekening
baru tanpa restart. Nomor rekening di pengaturan panel disamarkan
(`BCA •••• 7890`); nomor lengkap hanya dikirim ke pembeli pada kartu transfer.

### 21.4 Kartu pembayaran pelanggan

Order `pending_payment` menampilkan daftar metode aktif. Setelah metode dipilih:

```
💳 BCA 1234567890

Invoice: INV-20261208-0001
Total Belanja: Rp30.000
Kode Unik: +147
Nominal Transfer: Rp30.147
Batas Bayar: 08/12/2026 09:00

Transfer persis sesuai nominal di atas, termasuk kode unik. ...
```

Metode QRIS statis menampilkan gambar QRIS (`payment_methods.image_file_id`)
yang diunggah admin lewat **🖼️ Ganti Gambar QRIS**; metode e-wallet menampilkan
nomor/detail akun sebagai teks. Semua teks metode berasal dari database.

Tombol: **📤 Kirim Bukti Pembayaran**, **✅ Saya sudah bayar** (menandai menunggu
verifikasi, **bukan** lunas), **📞 Hubungi Admin**, **❌ Batalkan order**
(melepas kode unik), **⬅️ Ganti Metode**, dan **🔎 Cek Pesanan**.

Layar **📞 Hubungi Admin** menampilkan tombol **💬 Chat Admin** (Telegram) dan
satu tombol untuk setiap kontak tambahan, misalnya **🔗 WhatsApp**. Admin mengisi
kontak tambahan di **⚙️ Pengaturan Bot → 🔗 Kontak Tambahan (WA/IG)**, satu
kontak per baris: `Label|URL` (contoh: `WhatsApp|https://wa.me/628123456789`).
Hanya URL `http://` atau `https://` yang diterima, maksimal 6 kontak. Kirim `-`
untuk mengosongkan daftar.

### 21.5 Alur verifikasi manual

1. Pembeli memilih metode, mentransfer sendiri sesuai nominal, lalu mengirim
   foto bukti lewat **📤 Kirim Bukti Pembayaran**.
2. Bot menyimpan bukti (`file_id`, pengirim, nominal, metode, waktu, nomor
   bukti) lalu meneruskan foto + ringkasannya ke semua admin.
3. Admin membuka **💳 Verifikasi Pembayaran** atau detail pesanan. Antrean dan
   detail menampilkan **pra-verifikasi**: nominal tagihan berkode, status
   pencatatan nominal, selisih kurang/lebih, dan peringatan bila foto bukti yang
   sama sudah dipakai pesanan lain (SMM maupun nokos).
4. Admin menekan **💵 Catat Nominal Diterima** dan mengirim nominal yang
   benar-benar masuk menurut mutasi rekening/e-wallet. Angka ini disimpan di
   baris bukti (`payments.amount`, `amount_source = 'received'`) dan dicatat di
   `audit_log`, sehingga bot bisa menunjukkan selisihnya.
5. Admin memilih **Verifikasi**, **Tolak** (dengan alasan), atau
   **🔁 Minta Kirim Ulang**.
6. **Verifikasi** menjadikan pembayaran `paid` dan pesanan dikirim ke provider;
   **Tolak** menghentikan pesanan tanpa pengiriman.

Admin **wajib** mencocokkan nominal bukti dengan mutasi rekening bank sungguhan
(mobile banking/ATM) sebelum menekan Verifikasi — bot tidak membaca mutasi
rekening. Pra-verifikasi hanya membandingkan angka yang dicatat admin; ia tidak
membuktikan dana benar-benar masuk.

### 21.6 Skenario uji

| # | Skenario | Hasil yang diharapkan |
|---|---|---|
| 1 | Bukti transfer Rp30.147 untuk order Rp30.000 + kode 147 | admin memverifikasi → order `paid`, struk terkirim |
| 2 | Bukti Rp30.000 (tanpa kode) | admin menolak/minta kirim ulang; order tidak lunas |
| 3 | Bukti dikirim dua kali saat menunggu verifikasi | bukti kedua ditolak; tidak ada verifikasi ganda |
| 4 | Verifikasi setelah order `expired` | ditolak; pembeli harus membuat order baru |
| 5 | Dua admin menekan Verifikasi bersamaan | hanya satu pengiriman ke provider |
| 6 | Tombol "Saya sudah bayar" tanpa foto bukti | status `awaiting_verification`, **bukan** lunas |
| 7 | Metode dinonaktifkan admin | hilang dari daftar metode pembeli |

Uji otomatis: `python tools/selfcheck.py` (286 pemeriksaan, termasuk alokasi
kode unik dan anti-duplikasi verifikasi).

### 21.7 Batasan jujur

- Rekening pribadi tidak punya API resmi bank, jadi verifikasi selalu manual.
  Jangan menganggap pesan "sudah transfer" sebagai bukti lunas.
- Nominal berkode membantu admin mencocokkan transfer, tetapi tetap harus
  diperiksa pada mutasi rekening bank sendiri di luar bot.
- Jangan pernah menampilkan saldo atau data rekening orang lain ke pembeli;
  bukti pembayaran hanya diteruskan ke admin.

## 22. Struk Pembelian, Channel Telegram & Kelola Riwayat Chat

### 22.1 Bukti pembayaran berupa foto

1. Pelanggan membuat pesanan → bot menampilkan daftar metode pembayaran aktif.
2. Pelanggan memilih metode, melihat rekening/QRIS + nominal berkode, lalu transfer sendiri.
3. Pelanggan menekan **📤 Kirim Bukti Pembayaran** dan mengirim **foto** bukti ke chat bot.
4. Bot menyimpan `file_id` foto, `chat_id` pengirim (`payments.sender_id`), ID pesanan, nominal, metode, tanggal, waktu, dan nomor bukti (`attempt`).
5. Bot menampilkan kembali foto itu di chat dengan status “Menunggu Verifikasi Admin”, lalu meneruskan foto + ringkasan ke semua admin.
6. Admin membuka **Daftar Pesanan → detail → 🖼️ Lihat Bukti Pembayaran** atau **🖼️ Riwayat Bukti**, lalu memilih **Verifikasi**, **Tolak**, atau **🔁 Minta Kirim Ulang**.

Mengirim foto **tidak** otomatis melunasi invoice. Status lunas berasal dari
keputusan admin (bagian 21).

Bila bukti ditolak atau diminta ulang, pelanggan menerima notifikasi berisi
alasan/catatan admin dan tombol **📤 Kirim Ulang Bukti**. Bukti baru disimpan
sebagai bukti ke-2, ke-3, dan seterusnya pada invoice yang sama; bukti lama tidak
dihapus dan tidak bisa ditimpa. Pesanan tidak pernah dibuat ulang dan struk tidak
diterbitkan ulang hanya karena kirim ulang bukti.

Pelanggan dapat membuka lagi seluruh riwayat bukti lewat **detail pesanan →
🖼️ Lihat Bukti Transfer**, dan admin lewat **🖼️ Riwayat Bukti**.

### 22.2 Struk pembelian PNG

Struk dibuat otomatis begitu pembayaran berstatus **lunas** (`payment_status = paid`) — setelah verifikasi admin — dan tetap dicek ulang saat pesanan selesai. Struk **tidak** dibuat untuk pesanan `pending_payment`, `canceled`, `failed`, atau kedaluwarsa.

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
STORE_NAME=PENELSSMSTORE      # nama pada struk (kosong = nama bot di menu admin)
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

Transaksi yang sudah `paid` + `completed` **sebelum** fitur struk aktif tidak punya baris `receipts`. Menu Admin → **🧾 Buat Struk Transaksi Lama** menampilkan jumlah transaksi tersebut, lalu tombol konfirmasi membuat struknya (maksimal 50 per sekali jalan; tekan lagi bila masih ada sisa).

Mekanisme ini aman dijalankan berulang:

- hanya baris yang benar-benar belum ada yang dibuat (`NOT EXISTS` + `UNIQUE(order_kind, order_id)`), jadi struk yang sudah ada tidak pernah diduplikasi dan nomornya tidak berubah;
- syarat `paid` + `completed` diperiksa ulang oleh `receipts.issue()` untuk setiap transaksi;
- struk lama **tidak dikirim otomatis** ke pembeli/channel (status pengiriman `skipped`) agar tidak menjadi spam; pembeli bisa membukanya sendiri dari menu riwayat;
- setiap proses menulis audit `receipt_backfill` berisi jumlah dibuat/dilewati/gagal/sisa.

### 22.3 Mengatur channel Telegram

Menu Admin → **📢 Pengaturan Channel Telegram**:

| Fitur | Tombol |
|---|---|
| Tambah/ubah channel | ➕ Tambah/Ubah Channel (username `@nama`, `t.me/nama`, atau ID `-100…`) |
| Hapus channel | 🗑️ Hapus Channel (dengan konfirmasi) |
| Lihat channel aktif | Tampil di halaman pengaturan |
| Kirim struk | ✅/🚫 Kirim Struk ke Channel |
| Notifikasi pesanan | ✅/🚫 Notifikasi Pesanan |
| Notifikasi pembayaran | ✅/🚫 Notifikasi Pembayaran |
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

Menu Admin → **🧹 Kelola Chat Bot** menampilkan jumlah pesan tersimpan, jumlah pengguna, dan rentang waktunya. Tersedia:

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
13. Menu Admin → 🧾 Buat Struk Transaksi Lama → struk transaksi lama dibuat, tombol yang sama ditekan dua kali tidak menambah struk.

### 22.8 Batasan yang jujur

- Uji langsung ke Telegram/provider nokos membutuhkan token bot, API key provider, rekening nyata, dan channel sungguhan; lingkungan pengembangan ini memverifikasi lewat `python tools/selfcheck.py` (294 pemeriksaan), skrip integrasi DB, dan objek keyboard, bukan aplikasi Telegram asli. Panggilan API gateway ZANNPAY/TOKOSHOPP diuji dengan klien palsu — transaksi LIVE sungguhan membutuhkan kredensial merchant dan QRIS aktif.
- Semua pembayaran diverifikasi manual oleh admin. Bot tidak membaca mutasi rekening bank, jadi admin harus mencocokkan nominal bukti dengan mutasi rekening sungguhan sebelum menekan Verifikasi. Jangan pernah menganggap screenshot sebagai bukti lunas.
- Telegram membatasi penghapusan pesan bot (48 jam). Pesan yang lebih lama tetap ada di chat pengguna meski baris database-nya sudah dihapus.
- Perubahan channel hanya berlaku untuk transaksi **berikutnya**; struk lama yang sudah ditandai `skipped` tidak dikirim ulang ke channel baru.


---

## 23. Pengalaman UI/UX (Upgrade)

Upgrade ini hanya memakai fitur resmi Telegram Bot API; tidak ada animasi atau
status palsu.

### 23.1 Yang berubah

| Bagian | Perilaku baru |
|---|---|
| Grid platform | Menu Layanan: 23 platform, 3 tombol per baris, tombol **Lainnya** dan **🏠 Menu** selebar layar |
| Filter platform | Setiap layanan dipetakan ke satu platform dari nama layanan (nama kategori hanya dipakai bila nama layanan tidak menyebut platform). Menu platform dan sub-kategorinya (`pc:<slug>:<kategori>:<halaman>`) hanya memuat layanan platform itu, jadi menekan TikTok atau Instagram tidak menampilkan layanan platform lain, termasuk kategori campuran seperti `Likes` atau `Facebook - Live Stream` |
| Nokos | Negara & produk 3 kolom, 9 per halaman, tombol **Lainnya** dan **🏠 Menu** |
| Warna tombol | Semua tombol (pengguna, admin, nokos, struk) berputar `primary` → `success` → `danger`, dihitung dari detik saat layar dibuat |
| Label kategori | Spasi di dalam `[ ]` dibuang dan nama dipotong rapi, 2 tombol per baris agar tidak terlalu panjang |
| Navigasi | Layar baru **mengedit pesan utama yang sama** (`edit_message_text`, `edit_message_caption`, atau `edit_message_media`) untuk semua menu pengguna, nokos, Shopee, dan seluruh panel admin; kirim + hapus hanya bila pesan lama memang tidak bisa diedit |
| Sambutan `/start` | Loading inisialisasi server 10 tahap (`services/start_loading.py`): bar `0%` → `100%` selama 9–11 detik, quote acak dalam `<blockquote>`, lalu **pesan yang sama** berubah menjadi menu utama |
| Bar loading | Setiap pesan loading dibungkus `<blockquote>`; bar naik 0% → 20% → 60% → 80% → 90% → 100% tiap 0,35 detik (`helpers.loading`) dan berhenti saat menu siap atau pesan dihapus. Pesan tampil minimal 1,4 detik (`helpers.wait_loading`) supaya bar sempat terlihat |
| Status memuat | Teks bertahap di pesan yang sama saat aksi lambat: `⏳ Memeriksa pesanan…` → `📝 Membuat invoice…` → `💳 Menyiapkan pembayaran…`, juga saat cek status dan cek pembayaran otomatis |
| Favorit | Tombol **⭐ Simpan Favorit** / **💔 Hapus Favorit** di detail layanan dan daftar **⭐ Favorit** di menu utama (disimpan per akun Telegram) |
| Indikator proses | `sendChatAction` (typing) sebelum memuat katalog, riwayat, detail pesanan, dan kartu pembayaran |
| Progress pesanan | Bar teks persentase dari status asli, mis. `[■■■■■■■□□□] 75%` + tahap ✅/🔄/⬜ |
| Hitung mundur | Baris `⏳ Sisa waktu: 09:59` di kartu pembayaran; job mengedit pesan tiap 45 detik sampai lunas, batal, atau kedaluwarsa |
| Struk | Tombol **🧾 Lihat Pesanan**, **📋 Salin ID** (`copy_text`), dan **🏠 Menu** di struk pembeli; layar menampilkan `🧾 Menyiapkan struk…` sebelum struk dikirim |
| Broadcast | Admin → 📢 Broadcast Pesan untuk pengumuman maintenance/kendala |

### 23.2 Loading START & MENU UTAMA (inisialisasi server)

- Modul: `services/start_loading.py`. Hanya dipakai oleh perintah `/start`
  (`begin_by_reply`) dan tombol **MENU UTAMA** `m:home` (`begin`); submenu lain,
  katalog, pesanan, pembayaran, riwayat, admin, dan pagination tidak memakainya.
- 10 tahap: 0% Menghubungkan ke server → 10% Memeriksa koneksi → 20%
  Menginisialisasi sistem → 30% Memuat konfigurasi → 40% Memeriksa database →
  50% Menyiapkan layanan → 60% Memuat komponen menu → 70% Menyiapkan
  antarmuka → 80% Memverifikasi sistem → 90% Menyelesaikan inisialisasi →
  100% Server siap, membuka menu utama.
- Jeda tiap tahap 0,9–1,2 detik (`asyncio.sleep`), total ±10 detik (target
  8–12 detik). Menu hanya dibuka setelah progres 100%; bila data/database gagal,
  pesan menampilkan `❌ SERVER BELUM SIAP` + tombol **Coba Lagi**, bukan klaim
  "server siap".
- Satu `asyncio.Lock` per pengguna: tekan beruntun tidak menjalankan dua
  animasi. Quote acak dari 60 koleksi (Indonesia + Inggris), sama selama satu
  sesi loading, dan tidak diulang dua kali berurutan untuk pengguna yang sama.
- Semua pembaruan memakai `edit_message_text` pada pesan yang sama; rate limit
  (`RetryAfter`) ditunggu, `message is not modified` dianggap berhasil, dan task
  animasi selalu berhenti setelah selesai, gagal, atau dibatalkan.

### 23.3 Sistem navigasi global (satu pesan aktif)

- Setiap chat punya **satu pesan menu aktif**. `helpers.render` menyimpan
  `chat_id` → `message_id` (`helpers.active_message_id`). Pesan yang **ditekan**
  selalu diperbarui lebih dulu, jadi perubahan tampak di tempat yang benar dan
  tidak berkedip di pesan lama di atasnya.
- `helpers.remember_message` mencatat maksimal 8 pesan layar terakhir per chat.
  Setelah setiap layar berhasil diedit atau dikirim, `helpers.prune_screens`
  menghapus catatan menu lama yang masih tertinggal (mis. sisa kirim+hapus yang
  gagal atau menu dari /start sebelumnya). Hasilnya: satu menu per chat, tanpa
  menu ganda di atas layar baru.
- Indikator `sendChatAction` **tidak** dikirim untuk callback tombol, karena
  hanya berkedip di atas layar lalu hilang. Indikator tetap dipakai untuk alur
  pesan biasa yang butuh waktu.
- Jenis edit mengikuti jenis pesan: teks memakai `edit_message_text`, pesan
  bergambar memakai `edit_message_caption` (bila teksnya muat) atau
  `edit_message_media`. Pesan yang isinya sama (`message is not modified`)
  dianggap berhasil dan tidak memicu kirim ulang atau error.
- Bila pesan aktif sudah dihapus/kedaluwarsa, pencatatan dilepas dan layar
  baru dikirim terkontrol (kirim lalu hapus pesan lama) supaya tidak ada menu
  bertumpuk. Pengguna lain tidak tersentuh.
- Semua router callback (`adm:`, `nks:`, `skp:`, `m:`, katalog, pesanan)
  dibungkus `helpers.serialized_callback`: satu proses callback per chat dan
  callback yang masih berjalan tidak dijalankan dua kali. Setiap callback
  tetap dijawab lewat `answerCallbackQuery` (`helpers.safe_answer`).
- Menu utama (`show_main`) memakai jalur yang sama: rich message diedit di
  tempat pada pesan aktif, dan teks biasa lewat `helpers.render`.

### 23.4 Batasan Telegram yang harus dipahami

- Telegram tidak bisa mengubah warna tombol pada pesan yang sudah terkirim
  kapan saja. Warna baru muncul saat layar dibuat ulang (setiap tombol ditekan).
- Tidak ada animasi transisi, slide, atau spinner permanen di inline keyboard.
  `sendChatAction` hanya tampil beberapa detik.
- Tombol berwarna (`style`) dan **📋 Salin ID** (`copy_text`) hanya tampil di
  aplikasi Telegram yang mendukung Bot API 9.4/7.11. Klien lama melihat tombol
  biasa tanpa warna; tombol salin tidak berfungsi di klien lama.
- Hitung mundur dihitung dari `payment_deadline` di database. Bot tidak
  menyatakan lunas hanya karena waktu habis atau karena pengguna mengirim bukti.
- Edit pesan dibatasi rate limit Telegram; karena itu hitung mundur memakai
  interval 45 detik, bukan 1 detik.

### 23.3 Uji manual cepat

1. `/start` → pesan loading berubah jadi menu tanpa pesan baru menumpuk.
2. Menu Layanan → grid 3 kolom → pilih platform → kategori → layanan → target → jumlah → konfirmasi. Perhatikan status `⏳ Memeriksa pesanan…` lalu `💳 Menyiapkan pembayaran…`.
3. Buka detail layanan → **⭐ Simpan Favorit** → Menu Utama → **⭐ Favorit** → layanan muncul → buka detail → **💔 Hapus Favorit**.
3. Tekan tombol Back/Home berulang → hanya satu pesan menu yang berubah, tanpa menu lama tertinggal di atas.
4. Buat pesanan, buka pembayaran → baris **Sisa waktu** muncul dan berkurang tiap 45 detik.
5. Selesaikan pembayaran → hitung mundur berhenti karena status berubah.
6. Pesanan selesai → struk PNG dengan tombol Lihat Pesanan / Salin ID / Menu.

---

## 24. Animasi: GIF, Sticker & Confetti

Tiga fitur animasi resmi Telegram Bot API. Semua media diatur admin; **tidak
ada file_id yang ditanam di kode**. Selama media kosong, bot tidak mengirim
animasi apa pun.

### 24.1 Event dan media

| Event | Kapan dikirim | Key GIF | Key sticker |
|---|---|---|---|
| `welcome` | `/start` (di latar belakang) | `anim_welcome_gif` | `anim_welcome_sticker` |
| `loading` | Menu dibuka lewat tombol Menu/Home | `anim_loading_gif` | `anim_loading_sticker` |
| `catalog` | Membuka kategori, platform, pencarian | `anim_catalog_gif` | — |
| `processing` | Pesanan sedang diproses | `anim_processing_gif` | `anim_processing_sticker` |
| `verifying` | Tombol Cek Pembayaran otomatis | `anim_verifying_gif` | — |
| `success` | Transaksi berhasil | `anim_success_gif` | `anim_success_sticker` |
| `failed` | Pembayaran ditolak / pesanan gagal | `anim_failed_gif` | `anim_failed_sticker` |
| `celebration` | Confetti: lunas, pesanan dibuat, pesanan selesai | `anim_celebration_gif` | `anim_celebration_sticker` |

Confetti memakai media `celebration`; bila kosong, `success` dipakai sebagai
cadangan. Tanpa media confetti, tidak ada pesan tambahan (notifikasi
keberhasilan yang sudah ada tetap menjadi pesan utama).

### 24.2 Konfigurasi dari panel admin

1. Buka **Menu Admin → ⚙️ Pengaturan Bot → 🎬 Animasi (GIF & Sticker)**.
2. Tekan tombol **GIF** atau **Sticker** pada event yang diinginkan.
3. Kirim file medianya ke bot, atau kirim URL `https://…`.
4. Ketik `-` untuk mengosongkan satu media.
5. Tombol **🚫 Matikan Animasi** menghentikan semua animasi tanpa menghapus media.
6. Tombol **▶️ Tes Media Sambutan** mengirim media sambutan ke chat admin.

Alternatif lewat `.env` (cadangan bila panel belum dipakai):

```
ANIMATIONS_ENABLED=1
ANIMATIONS_COOLDOWN_SECONDS=10
ANIM_WELCOME_GIF=
ANIM_WELCOME_STICKER=
ANIM_LOADING_GIF=
ANIM_CATALOG_GIF=
ANIM_PROCESSING_GIF=
ANIM_VERIFYING_GIF=
ANIM_SUCCESS_GIF=
ANIM_FAILED_GIF=
ANIM_CELEBRATION_GIF=
ANIM_CELEBRATION_STICKER=
```

### 24.3 Perilaku teknis

- GIF dikirim dengan `send_animation`, sticker dengan `send_sticker`
  (animated `.tgs`/`.webm` didukung Telegram).
- `file_id` hasil kiriman pertama diingat per proses, jadi media tidak diunggah
  ulang. Mengganti media di panel otomatis memakai file baru.
- Jeda anti-spam: 4 detik antar sticker dan `animations_cooldown_seconds`
  (bawaan 10 detik) per event. Event berbeda (mis. sambutan lalu loading menu)
  tetap tampil berurutan; event yang sama tidak berulang.
- Bila media `welcome` kosong, `/start` memakai media `loading` agar animasi
  pembuka tetap muncul.
- Confetti hanya dikirim setelah status benar-benar tersimpan: `payment_status =
  'paid'` atau `order_status = 'completed'`. Penjaga `claim_event` membuat satu
  pesanan hanya dirayakan sekali meski webhook/retry memanggil ulang.
- Semua kegagalan Telegram hanya dicatat di log; alur pembayaran dan pesanan
  tidak pernah dibatalkan karena animasi.
- Fitur bonus belum ada di proyek ini, jadi confetti bonus belum dipicu. Event
  `celebration` bisa dipakai untuk itu bila bonus ditambahkan nanti.

### 24.4 Uji manual

1. Isi `anim_welcome_gif`/`anim_welcome_sticker` lewat panel, lalu `/start`.
2. Buka Menu Layanan dan katalog → GIF `loading` dan `catalog` muncul.
3. Buat pesanan → pesan confetti “PESANAN BERHASIL DIBUAT” (bila media diisi).
4. Verifikasi pembayaran → confetti “PEMBELIAN BERHASIL”. Ulangi verifikasi →
   confetti tidak muncul dua kali.
5. Tolak pembayaran → GIF `failed`.
6. Selesaikan pesanan → confetti “PESANAN SELESAI”.

## 25. Jumlah ➖/➕, Timer per Detik, Info Bot & Wajib Join Channel

### 25.1 Tombol jumlah & batas minimum

- Tombol ➖/➕ menambah/mengurangi **100** unit. Layanan yang rentangnya
  (maks − min) lebih kecil dari 100 memakai langkah 1 agar tidak melewati batas
  layanan.
- Angka di antara tombol hanya penampil (`m:qty_cur`). Jumlah asli disimpan di
  sesi pengguna, dan harga selalu dihitung ulang dari data layanan di database.
- Total di bawah **Rp1.000** ditolak di backend (`pricing.below_minimum`), baik
  di layar jumlah, ringkasan, maupun `orders.create_order`. Invoice tidak dibuat
  dan tidak ada permintaan ke gateway.
- Tombol ➖ berhenti di `min_order`, tombol ➕ berhenti di `max_order`.

### 25.2 Timer pembayaran per detik

- `COUNTDOWN_STEP = 1`: satu pesan pembayaran yang sama diedit tiap detik
  (`edit_message_text`/`edit_message_caption`), bukan pesan baru.
- Sisa waktu dihitung dari `payment_deadline` di database, jadi tetap benar
  setelah bot restart atau saat layar dibuka lagi.
- Timer berhenti saat status pembayaran berubah, pesan hilang, atau waktu habis.
- Bila Telegram membatasi edit (`RetryAfter`), timer tidak mati: edit diulang
  setelah jeda yang diminta Telegram. Pesan yang tidak berubah (`not modified`)
  juga tidak menghentikan timer.
- Saat waktu habis, baris waktu diganti `⌛ WAKTU PEMBAYARAN HABIS`. Status
  pesanan tetap ditentukan job kedaluwarsa dan verifikasi gateway, bukan timer.

### 25.3 Menu Info Bot

- Tombol **ℹ️ Info Bot** di menu utama (`m:info`) menampilkan satu baris per
  data: Owner Tag, Member Username, Versi, Commit, Status bot, Pesanan saya,
  Transaksi saya, Total pengguna, Total pesanan, Pesanan lunas, Total
  transaksi, Channel toko, Status akses.
- **Owner Tag** diambil dari akun Telegram ID admin pertama di `ADMIN_IDS`:
  `@username`, atau nama akun bila username kosong. Hasilnya disimpan 5 menit.
- **Member Username** diambil dari akun yang sedang membuka bot: `@username`,
  atau nama depan bila username kosong.
- **Pesanan saya** menghitung semua pesanan pengguna itu (pending sampai
  gagal) dari `orders` + `nokos_orders` lewat `user_telegram_id`.
- **Transaksi saya** menjumlahkan `total_price` pesanan pengguna itu yang
  `payment_status = 'paid'` saja.
- Tiap baris berbentuk `• Label: nilai` dan **tidak** memakai `<pre>` atau
  spasi penyejajar. Font Telegram di sebagian HP tidak monospace, jadi tabel
  berkolom selalu rusak di sana.
- Baris **Versi** memakai `APP_VERSION` (variabel tab Startup). Baris **Commit**
  adalah hash git singkat yang dibaca dari folder `.git`; `tidak diketahui`
  berarti kode diunggah manual tanpa `.git` (isi `GIT_COMMIT` untuk mengatasinya).
- Semua angka dari database (`services/info.py`); tidak ada angka statis.
- Tombol **🔄 REFRESH INFORMASI** mengambil data baru di pesan yang sama.
- Data dimuat dengan pesan loading ber-quote (`helpers.loading`) yang
  **diedit menjadi menu akhir** (`helpers.finish_loading`). Bila gagal, pesan
  itu menjadi pemberitahuan error dengan tombol coba lagi.

### 25.4 Wajib join Channel Store & Testimoni

Atur di **Menu Admin → Pengaturan Bot**:

| Pengaturan | Arti |
|---|---|
| `force_join_enabled` | `1` = wajib join, `0` = mati (bawaan) |
| `store_channel_id` | ID (`-100…`) atau `@username` Channel Store |
| `store_channel_url` | Tautan tombol gabung Channel Store |
| `testimoni_channel_id` | ID atau `@username` Channel Testimoni |
| `testimoni_channel_url` | Tautan tombol gabung Channel Testimoni |

- Bot **harus menjadi admin** di kedua channel, jika tidak `get_chat_member`
  gagal dan akses tetap ditutup.
- Diperiksa ulang di **setiap tombol menu** (`m:…`), tombol katalog
  (`cat|ig|pf|c|s|d|buy|srch|fav:`), tombol pesanan (`co|pm|…|payproof:`), dan
  **menu Nokos** (`nks:…`, `/nokos`). Pengguna yang keluar channel harus
  membuka akses lagi lewat **🔄 CEK KEANGGOTAAN**.
- Tombol yang tetap boleh dipakai tanpa join: `home`, `info`, `info:refresh`,
  `access`, `access:check`, `guide`, `contact`, `delchat`.
- **Admin/owner** (`ADMIN_IDS`) tidak pernah diwajibkan bergabung. Info Bot
  menulis `Status akses: Tidak diwajibkan` untuk mereka.
- Syarat ini hanya aktif bila `force_join_enabled = 1`; `0` membuat semua
  pengguna melihat `Status akses: Tidak diwajibkan`.
- Hasil **sudah bergabung** disimpan di cache memori 30 detik
  (`JOIN_CACHE_SECONDS`). Hasil **belum bergabung** dan error tidak pernah
  disimpan, jadi user yang baru join langsung terbaca. Tombol **🔄 CEK
  KEANGGOTAAN** selalu memeriksa ulang tanpa cache. Jadi user yang keluar
  channel kehilangan akses paling lambat 30 detik setelah pemeriksaan terakhir.
- Tanpa join → layar 🔒 dengan tombol gabung, **🔄 CEK KEANGGOTAAN**, dan kembali.
- Status `LEFT`/`KICKED`, ID salah, atau error jaringan **tidak pernah** membuka
  akses.
- ID pengguna diambil dari `effective_user.id`, bukan dari `callback_data`.

### 25.5 Memastikan versi yang jalan

- Saat start, log menulis `Versi bot: 1.1.0 (2d6da86)`. Di panel, baris ini ada
  di **Console** dan `logs/bot.log`.
- Bandingkan hash dengan commit terbaru di GitHub (`git log --oneline -1`).
  Hash berbeda = kode di server belum diperbarui.
- Menu **ℹ️ Info Bot** menampilkan angka yang sama di baris Versi dan Commit.
- `APP_VERSION` diisi dari variabel tab Startup. Naikkan nilainya saat rilis
  baru. Hash commit tidak perlu diisi; bot membacanya dari `.git`.

### 25.6 Uji manual

1. Pilih layanan, kirim target, tekan ➕ dua kali → jumlah naik 200 dan total
   berubah. Tekan ➖ sampai batas minimum → berhenti di `min_order`.
2. Pilih layanan murah sampai total < Rp1.000 → muncul peringatan, tidak ada
   invoice, tidak ada tombol konfirmasi.
3. Buat invoice → amati `⏳ Sisa waktu` berubah tiap detik di pesan yang sama.
4. Tutup layar lalu buka **Cek Pesanan** → sisa waktu melanjutkan, bukan mulai
   dari awal.
5. Buka **ℹ️ Info Bot** → tabel rapi, tekan REFRESH → angka diperbarui.
6. Aktifkan wajib join, isi kedua channel, lalu tekan **Menu Layanan** dengan
   akun yang belum join → layar 🔒 muncul. Join, tekan **CEK KEANGGOTAAN** →
   akses terbuka. Keluar dari channel, tekan Menu Layanan lagi → ditolak.

---

## 26. Bahasa, Saldo, Notifikasi Stok & Mini App

### 26.1 Bahasa (Indonesia, English, Melayu, 中文)

- Tombol **🌐 Bahasa / Language / 语言** di menu utama membuka 4 pilihan.
- Pilihan disimpan di kolom `users.lang`; bahasa aktif diberi ✅.
- Label menu utama, layar bahasa, layar saldo, dan pesan notifikasi stok
  memakai bahasa pilihan. Nama layanan, katalog, dan teks buatan admin tetap
  memakai teks aslinya (tidak diterjemahkan otomatis).
- Semua teks ada di `utils/i18n.py`; tambah kunci baru di sana bila perlu.

### 26.2 Saldo pengguna (ditambahkan admin)

- Menu Admin → **👥 Kelola Pengguna** → pilih pengguna →
  **💰 Tambah / Kurangi Saldo**.
- Kirim `50000` untuk menambah, `-10000` untuk mengurangi. Saldo tidak boleh
  minus.
- Setiap perubahan dicatat di `balance_logs` (nominal, catatan, admin, waktu)
  dan pengguna menerima pesan saldo baru.
- Pengguna melihat saldo dan 5 mutasi terakhir lewat **💰 Saldo Saya**.
- **Saldo bisa dipakai membayar invoice.** Saat membuka metode pembayaran,
  tombol **💰 Bayar dengan Saldo** muncul bila saldo cukup. Nominal dipotong
  dalam satu transaksi database bersama penandaan lunas, jadi saldo tidak bisa
  terpotong dua kali; bila stok/API gagal, pesanan tetap tercatat lunas dan
  admin diberi tahu.
- Saldo yang dipakai dicatat sebagai mutasi negatif di `balance_logs` dengan
  `ref = order:<id>` dan `kind = order`.
- **Pengembalian saldo.** Bila pesanan order yang dibayar dengan saldo
  dibatalkan admin, diubah ke Canceled/Failed, atau gagal di provider, saldo
  dikembalikan otomatis tepat sekali (`ref = refund:order:<id>`,
  `kind = refund`). Pesanan berstatus Completed tidak pernah dikembalikan.
  Admin juga punya tombol **💸 Kembalikan Saldo** di detail pesanan untuk
  pengembalian manual; tombol hanya tampil bila pesanan benar-benar dibayar
  dengan saldo.
- Bahasa layar layanan, katalog, pesanan, dan pesan pembayaran ikut bahasa
  pengguna (Inggris, Melayu, Cina). Nama layanan/produk dari API tetap asli.

### 26.3 Notifikasi stok katalog

- Varian dengan stok 0 menampilkan **🔔 Beri Tahu Saya** (bukan tombol pesan).
- Pendaftar disimpan di `stock_alerts`. Job `stock_alerts` berjalan tiap 10
  menit; saat `skp_variants.stock > 0` dan status `active`, pendaftar diberi
  tahu sekali, lalu barisnya dihapus.
- Stok -1 (tanpa batas) tidak pernah dianggap habis.

### 26.4 Mini App

- Halaman statis `miniapp/index.html` + data `GET /miniapp/catalog.json`
  disajikan oleh `webhook.py`. Isinya katalog SKP aktif dengan harga jual
  (markup sudah dihitung) dan status stok.
- Isi **Menu Admin → Pengaturan Bot → 🌐 URL Mini App** dengan URL https
  halaman itu, contoh `https://domainkamu.com/miniapp`. Bot harus berjalan
  dengan `WEBHOOK_URL` https agar halaman ini bisa dibuka.
- Setelah URL disimpan, tombol **🌐 Mini App** muncul di menu utama. Kirim `-`
  untuk mematikan tombol.

### 26.5 Uji manual

1. Menu → 🌐 Bahasa → pilih English → label menu berubah dan tetap sama
   setelah kirim /start ulang.
2. Admin → Kelola Pengguna → tambah saldo 50000 → pengguna menerima pesan dan
   **Saldo Saya** menampilkan Rp50.000. Coba `-60000` → ditolak.
3. Buka produk berstok 0 → tekan 🔔 → naikkan stok varian di server
   (`UPDATE skp_variants SET stock = 5 …`) → tunggu job → pesan masuk.
4. Isi URL Mini App lalu tekan tombolnya di menu utama di HP.
5. Isi saldo pengguna ≥ total invoice → buka pembayaran → tekan
   **💰 Bayar dengan Saldo** → saldo berkurang dan status pesanan berubah.
   Tekan sekali lagi → ditolak ("sudah dibayar").
6. Salin `data/bot.db` lama (sebelum fitur ini) ke folder `data/`, jalankan
   bot → migrasi menambah kolom `balance`/`lang` dan tabel baru tanpa error.

## 27. Pengendali Laju Telegram (anti `Flood control exceeded`)

Gejala di panel Pterodactyl:

```
telegram.error.RetryAfter: Flood control exceeded. Retry in 85 seconds
```

Penyebabnya: bot mengirim layar, notifikasi, dan struk dari banyak jalur
(handler, service, scheduler) tanpa satu pengendali terpusat. Ketukan tombol
beruntun membuat puluhan permintaan sekaligus, Telegram membalas HTTP 429,
lalu error itu naik ke handler sehingga pengguna melihat "Error bot".

Perbaikan:

- `utils/telegram_request.py` membungkus lapisan HTTP python-telegram-bot
  (`ThrottledRequest`). Semua metode — kirim pesan, edit pesan, foto, struk,
  notifikasi — otomatis memakai aturan yang sama.
- Maksimal 20 permintaan/detik secara global, dan satu chat dijeda 0,3 detik
  antar kiriman. Layar menu tetap memakai jeda 1,05 detik di
  `utils/throttle.py`.
- Saat Telegram membalas 429, SEMUA permintaan ditahan sampai waktu yang
  diberikan Telegram lewat, lalu permintaan yang ditolak dicoba ulang maksimal
  2 kali. Retry tidak pernah dilakukan sebelum waktunya.
- Bila Telegram meminta tunggu lebih dari 120 detik, permintaan dilempar dan
  error handler mencatatnya sebagai peringatan. Pengguna dan admin TIDAK
  dikirimi pesan error untuk kasus ini.
- Retry hanya untuk `RetryAfter`. Error lain (pesan tidak berubah, pesan sudah
  dihapus, jaringan) tidak diulang supaya tidak ada pesan ganda.
- Log memuat nama metode, chat, dan lama tunggu. Token bot tidak pernah
  dicatat.

## 28. Deposit Saldo (Manual & Otomatis)

Alur manual: pengguna memilih nominal → transfer ke rekening owner → mengirim
foto bukti → admin menyetujui → saldo bertambah tepat satu kali.

Alur otomatis: pengguna memilih nominal → memilih gateway (ZANNPAY, SekaliPay,
TOKOSHOPP) → bot membuat QRIS/tagihan → webhook atau job `deposit_sync` (20
detik) memeriksa pembayaran → saldo bertambah tepat satu kali. Saldo hanya dari
pembayaran gateway yang nominalnya sesuai; bukti foto tidak dipakai.

- Tabel baru `deposits` (kode unik `DEP…`, nominal, status, bukti, admin,
  waktu). Tabel dibuat otomatis saat bot start, termasuk pada database lama.
- `balance_logs` mendapat kolom `ref` dan `kind`. Kredit deposit memakai
  `ref = deposit:<id>` dengan indeks unik, jadi satu deposit tidak bisa masuk
  dua kali meskipun dua admin menekan Setujui bersamaan.
- Status: `pending`, `approved`, `rejected`, `canceled`. Saldo hanya berubah
  pada `approved`, di dalam satu transaksi database.
- Bukti pembayaran tidak menambah saldo. Hanya admin yang boleh menyetujui.
- Pengguna melihat riwayat deposit di layar **💳 Isi Saldo** (dari **Saldo
  Saya**).
- Admin menerima foto bukti + tombol **✅ Setujui / ❌ Tolak**, dan daftar
  deposit masuk ada di **Menu Admin → 💳 Deposit Masuk**.
- Pengguna dan admin mendapat notifikasi sesuai bahasa pengguna.

Pengaturan owner (**Menu Admin → Pengaturan Bot**):

- `deposit_manual_enabled` — `1` aktif, `0` mati (bawaan mati).
- `deposit_auto_enabled` — `1` untuk menampilkan deposit otomatis. Metode hanya
  muncul bila kredensial gateway sudah diisi. Bawaan mati.
- Tabel `deposit_payments` menyimpan tagihan gateway per deposit. Satu deposit
  hanya punya satu tagihan aktif; baris diklaim dengan `status = 'pending'`,
  jadi webhook dan polling tidak bisa mengkredit dua kali.
- Nominal gateway yang kurang dari nominal deposit ditandai `mismatch`, tidak
  menambah saldo, dan admin diberi tahu.
- Tagihan kedaluwarsa/dibatalkan menutup depositnya (`canceled`).
- Deposit yang masih `pending` bisa dibuka lagi dari layar **💳 Isi Saldo**
  lewat tombol **⏳ Lihat Tagihan** (tagihan otomatis) atau layar instruksi
  manual. Detail deposit otomatis di admin punya tombol **🔄 Cek Gateway**.
- Tagihan yang sudah `paid`/`mismatch` tidak bisa dibuat ulang, jadi uang tidak
  masuk dua kali. Bila pembayaran masuk setelah deposit ditutup, admin diberi
  tahu dan saldo tidak diubah otomatis.
- Bila saldo belum cukup saat membayar invoice, layar pembayaran menampilkan
  tombol **💳 Isi Saldo** yang langsung membuka menu deposit.
- `deposit_min` dan `deposit_max` — batas nominal rupiah.
- `deposit_instructions` — instruksi transfer manual. Boleh memakai `{code}`.
  Kosongkan dengan `-` untuk memakai data **Rekening Transfer**.

### 28.1 Uji manual

1. Admin → Pengaturan Bot → **💳 Deposit Manual** → kirim `1`.
2. Menu → 💰 Saldo Saya → 💳 Isi Saldo → pilih nominal → transfer sesuai
   instruksi → tekan **📤 Kirim Bukti Pembayaran** → kirim foto.
3. Pastikan saldo pengguna **belum** bertambah.
4. Admin → 💳 Deposit Masuk → pilih deposit → **✅ Setujui** → saldo
   bertambah satu kali dan pengguna menerima pesan.
5. Tekan Setujui lagi (atau minta admin lain) → ditolak, saldo tidak berubah.
6. Tolak deposit lain → saldo tidak berubah dan pengguna diberi tahu.

Uji deposit otomatis (butuh kredensial gateway asli):

1. Admin → Pengaturan Bot → **⚡ Deposit Otomatis** → kirim `1`.
2. Menu → 💰 Saldo Saya → 💳 Isi Saldo → pilih nominal → pilih gateway.
3. Bayar QRIS/link yang tampil. Tunggu job atau tekan **🔄 Cek Pembayaran**.
4. Pastikan saldo bertambah satu kali dan pengguna menerima pesan.
5. Kirim webhook yang sama lagi → saldo tidak bertambah lagi.

### 28.2 Uji otomatis

```
PYTHONPATH=. .venv/bin/python tools/test_deposits.py
```

Menguji: deposit pending tidak menambah saldo, approve mengkredit sekali,
approve ganda ditolak, dua approve bersamaan hanya satu kredit, deposit batal
tidak bisa disetujui, `ref` ledger ganda ditolak, nominal tidak sah, 26 kunci
terjemahan deposit lengkap 4 bahasa, dan pengendali laju menghormati jeda
global.

## 29. Userbot (PyroUbot)

Userbot bot ini memakai paket **PyroUbot** lengkap (folder `PyroUbot/`,
45 modul dari paket yang dikirim: bot manajemen, inline help, admin,
broadcast, stiker, translate, vc, dll.). Kode userbot lama (login OTP di
panel admin dan menu Saved Messages) sudah dihapus dan diganti PyroUbot.

Cara kerja:

- `main.py` menjalankan PyroUbot di latar saat bot mulai
  (`PyroUbot.runtime.start()`).
- Ada dua klien: **bot manajemen** (token `USERBOT_BOT_TOKEN`, bot terpisah
  dari bot toko) dan **userbot** (akun Telegram pribadi yang login lewat bot
  manajemen).
- Data PyroUbot disimpan di SQLite `data/pyroubot.db` (terpisah dari
  database toko). Tidak perlu MongoDB.
- PyroUbot juga bisa dijalankan mandiri: `python -m PyroUbot`.

Owner bisa melihat status PyroUbot (bot manajemen aktif atau belum, token/API
terisi atau belum, jumlah userbot) beserta petunjuk singkat login di panel
admin: `/admin` → **🤖 Userbot**.

### 29.1 Persiapan

1. Buat bot baru di @BotFather untuk bot manajemen PyroUbot. Jangan pakai
   token yang sama dengan `BOT_TOKEN` bot toko: dua poller dengan token sama
   akan saling berebut update.
2. Isi `.env` (atau tab Startup Pterodactyl):

| Variabel | Wajib | Keterangan |
|---|---|---|
| `USERBOT_BOT_TOKEN` | ✅ | Token bot manajemen PyroUbot |
| `USERBOT_API_ID` | ✅ | API ID dari https://my.telegram.org |
| `USERBOT_API_HASH` | ✅ | API Hash dari https://my.telegram.org |
| `USERBOT_OWNER_ID` | — | Telegram ID owner; kosong = admin pertama |
| `USERBOT_MAX_BOT` | — | Batas jumlah userbot (bawaan 60) |
| `USERBOT_LOGS_GROUP` | — | ID grup log PyroUbot (opsional) |
| `USERBOT_DEVS` | — | Daftar ID developer, pisahkan spasi |
| `USERBOT_BLACKLIST_CHAT` | — | ID grup yang diblokir (bawaan dari kode asli) |
| `USERBOT_RMBG_API` | — | API remove.bg untuk modul stiker |

3. Jalankan `pip install -r requirements.txt`, lalu restart bot.

Egg Pterodactyl baru yang sudah memuat semua variabel `USERBOT_*` di tab
Startup ada di `deploy/egg-penelssmstore-userbot-pterodactyl.json`. Impor
egg lewat **Admin Panel → Nests → Import Egg**, lalu buat server dengan egg
tersebut. Kolom `USERBOT_*` di tab Startup boleh dikosongkan bila nilainya
ingin diisi lewat file `.env`.

### 29.2 Login userbot

Buka bot manajemen PyroUbot → kirim `/start` → tekan tombol buat userbot →
kirim nomor `+62…` → kirim kode OTP (boleh dengan spasi, contoh
`1 2 3 4 5`) → (bila ada) password 2FA. Userbot aktif dan tersimpan di
database PyroUbot, lalu tersambung lagi otomatis saat bot restart. Admin
dan masa aktif diatur dari bot manajemen (`/start`, `.addadmin`, `.prem`,
dll.) atau dari userbot.

Owner (`USERBOT_OWNER_ID`) selalu bisa membuat userbot tanpa perlu masuk
daftar premium. Bila bot manajemen tidak membalas `/start`, buka `/admin` →
**🤖 Userbot**: di sana tertulis alasan bot gagal start (token/API kosong
atau pesan error Telegram), dan periksa apakah username di log
`[PyroUbot] Bot manajemen aktif: @...` sama dengan bot yang kamu chat.

### 29.3 Perintah userbot

Semua perintah modul PyroUbot bisa dipakai di **Saved Messages, chat
pribadi, dan grup**, selama pesannya dikirim dari akun userbot sendiri
(filter `filters.me`), sama seperti kode aslinya. Prefix bawaan `.` dan bisa
diubah dengan `.prefix [simbol]`.

Contoh: `.help` (menu inline lewat bot manajemen), `.alive`, `.ping`,
`.addadmin`, `.broadcast`, `.notes`, `.tr`, `.mmf`, dll. Daftar lengkap ada
di `.help` (bila bot manajemen aktif) atau di file `PyroUbot/modules/*.py`
(`__HELP__`).

Catatan: notifikasi pesanan otomatis lewat userbot lama (SMM, nokos,
deposit) sudah tidak ada karena seluruh kode userbot lama diganti PyroUbot.
Notifikasi pelanggan dari bot toko tetap berjalan seperti biasa.

### 29.3.1 Bila perintah userbot tidak menjawab

1. Pastikan bot sudah di-restart setelah update kode. Userbot yang login
   setelah modul dimuat kini langsung mendapat handler, tetapi restart tetap
   diperlukan setelah memperbarui kode.
2. Buka `/admin` → **🤖 Userbot**. Bot manajemen harus **Aktif** dan jumlah
   userbot tersambung harus lebih dari 0.
3. Kirim perintah dari akun userbot sendiri di Saved Messages. Akun lain tidak
   akan memicu perintah (filter `filters.me`).
4. Cek log/Console:
   - `[PyroUbot] Bot manajemen aktif: @...` → bot manajemen jalan.
   - `[INFO] - (<id>) - STARTED` → userbot tersambung.
   - `Modul PyroUbot <nama> gagal dimuat: ...` → dependensi belum terpasang.
     Jalankan ulang `pip install -r requirements.txt` (atau Reinstall Server
     di Pterodactyl).
   - `ERROR: Could not install packages due to an OSError: [Errno 28]
     No space left on device` → kuota disk server penuh saat memasang paket.
     `opencv-python-headless` dan `numpy` (±115 MB) sudah dihapus dari
     `requirements.txt` karena hanya dipakai perintah `.tiny` (gif/mp4).
     `py-tgcalls`/`ntgcalls` (±140 MB) dan `uvloop` (±17 MB) juga dihapus;
     tanpa `py-tgcalls`, modul panggilan suara (`vctools`) tidak dimuat,
     modul lain tetap jalan. Hapus folder `deps/` lewat File Manager
     Pterodactyl (atau Reinstall Server), tarik kode terbaru, lalu Start.
     Egg baru menghapus `deps/` lama sebelum memasang ulang dan menarik kode
     sebelum `pip`; bot juga menghapus `deps/` lama saat pasang ulang
     otomatis. Bila masih penuh, naikkan **Disk Space** server atau hapus
     file lama di `/home/container` (backup, log, file sesi).
   - `ModuleNotFoundError: No module named 'aiohttp'` (atau modul lain) →
     dependensi belum lengkap, biasanya karena `pip` masih memakai
     `requirements.txt` lama sebelum kode terbaru ditarik. Bot kini mencoba
     memasang ulang `requirements.txt` otomatis saat PyroUbot gagal diimpor
     (lihat log `Dependensi PyroUbot selesai dipasang`). Pastikan kode sudah
     terbaru (`BRANCH=main`), `AUTO_UPDATE=1` di tab Startup, lalu restart.
   - `Userbot <nama> gagal tersambung: ...` → sesi tidak valid. Login ulang
     lewat bot manajemen.
5. Coba perintah tanpa prefix lain: `.ping`, lalu `.help`. Bila prefix pernah
   diubah dan lupa, kirim `.prefix .` untuk kembali ke titik. Bila prefix sudah
   bukan `.`, pakai prefix yang terakhir dipakai (misal `!help`).

### 29.4 Uji otomatis

```
PYTHONPATH=. .venv/bin/python tools/test_userbot.py
```

Menguji konfigurasi, database SQLite PyroUbot, prefix/perintah, pemuatan
semua modul, fallback `ask`/keyboard, dan siklus hidup runtime.

## 30. Saldo, log, banner, dan hak admin

### 30.1 Saldo nokos

Pesanan nokos dapat dibayar dengan saldo bila saldo cukup. Potongan saldo,
status lunas, dan pembelian nomor berjalan dalam satu alur. Saldo hanya
dipotong sekali karena mutasi dicatat di `balance_logs` dengan `ref =
nokos:<id>`. Tombol **💰 Bayar dengan Saldo** hanya muncul bila saldo cukup.

Aturan potongan sama untuk SMM dan nokos: saldo hanya memotong `total_price`
(harga belanja). Kode unik tidak ikut terpotong karena kode itu hanya penanda
transfer bank. Kode unik tetap tersimpan pada pesanan.

### 30.2 Perintah `/saldo` dan `/riwayat`

- `/saldo` — saldo tersedia dan 10 mutasi terakhir.
- `/riwayat` — ringkasan transaksi SMM dan nokos terbaru, dengan tombol ke
  riwayat lengkap.

### 30.3 Riwayat penyesuaian saldo dan Log Sistem

Menu Admin → **💰 Riwayat Saldo** menampilkan semua mutasi saldo (nominal,
pengguna, admin, catatan, waktu) serta **📊 Rekap per Admin**: jumlah mutasi,
total masuk, dan total keluar per admin.

Menu Admin → **🗂️ Log Sistem** menampilkan `audit_log` terbaru: waktu, aksi,
aktor, dan detail. Halaman dibagi 12 catatan.

### 30.4 Banner per layanan

Halaman detail layanan menampilkan banner 16:9 yang dibuat otomatis dari nama
layanan, kategori, harga jual per 1K, batas minimal/maksimal, estimasi, dan
deskripsi. Gambar disimpan di `data/banners` agar tidak dibuat ulang. Bila
Pillow tidak tersedia, layar tetap tampil sebagai teks.

### 30.5 Hak admin

Menu Admin → **👥 Hak Admin** (khusus owner) mengatur bagian menu yang boleh
dibuka tiap admin di `ADMIN_IDS`. Bagian yang bisa diatur: pesanan & pembayaran,
saldo & deposit, layanan/API SMM, payment gateway, kelola pengguna, pengaturan
bot, broadcast, dan log sistem. Owner selalu punya semua hak. Admin tanpa baris
di tabel `admin_roles` memakai semua hak, jadi perilaku lama tidak berubah.

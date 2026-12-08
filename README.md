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
21. [Pembayaran Transfer Bank + Kode Unik](#21-pembayaran-transfer-bank-pribadi--kode-unik)
22. [Struk Pembelian, Channel Telegram & Kelola Riwayat Chat](#22-struk-pembelian-channel-telegram--kelola-riwayat-chat)
23. [QRIS Dinamis per Pesanan](#23-qris-dinamis-per-pesanan)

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
| `MENU_BANNER` | — | `assets/banner.jpg` | Banner menu utama: URL `https://`, `file_id` Telegram, atau path file lokal. Bisa juga diganti dari **Panel Admin → ⚙️ Pengaturan Bot → 🖼️ Banner Menu** (kirim foto) |

**Penting:** nilai `DEFAULT_MARKUP_*`, `PAYMENT_EXPIRE_MINUTES`, dan `STATUS_SYNC_INTERVAL` hanya dipakai saat database **pertama kali** dibuat. Setelah itu ubah melalui panel admin.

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

Seluruh pembayaran bersifat **manual**: tidak ada payment gateway, deposit,
saldo, Telegram Payments, maupun QRIS dinamis. Setelah invoice terbit, pembeli
memilih salah satu metode aktif yang dikelola admin, melihat rekening/QRIS,
mentransfer sendiri, lalu mengirim foto bukti ke bot.

Panel Admin → **💳 Metode Pembayaran**:

- **➕ Tambah Metode** — format `jenis|label|detail|instruksi`
  (`bank`, `qris`, `ewallet`, `other`). Contoh:
  `bank|BCA 1234567890|a.n. NAMA PEMILIK|Transfer sesuai nominal lalu kirim bukti`.
- **Aktif/Nonaktif** — metode nonaktif langsung hilang dari layar pembeli.
- **✏️ Ubah Label & Detail** — nama metode, nama bank, nomor rekening, nama pemilik.
- **📝 Ubah Instruksi** — instruksi pembayaran yang tampil di bawah detail metode.
- **🖼️ Ganti Gambar QRIS** — kirim foto QRIS; gambar ikut terkirim ke pembeli.
- **🔴 Hapus Metode** — label pada pesanan lama tetap tersimpan.

Semua perubahan langsung dipakai bot tanpa restart karena dibaca dari database.
Bila belum ada metode aktif, pembeli diarahkan ke **📞 Hubungi Admin**.

- **Batas waktu pembayaran**: Panel Admin → **⚙️ Pengaturan Bot** → **⏰ Batas Bayar** (5–10080 menit).
- Nominal transfer = total belanja + kode unik 3 digit. Kode unik tetap
  dialokasikan di database walaupun tidak selalu ditampilkan besar-besar.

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
10. Pelanggan memilih metode pembayaran (rekening bank atau QRIS tampil di chat).
11. Pelanggan membayar manual, lalu menekan **📤 Kirim Bukti Transfer** dan mengirim foto.
12. Bukti disimpan dengan ID pesanan, diteruskan ke semua admin bersama ringkasan
    (nama pelanggan, invoice, nominal, metode, waktu, dan nomor bukti ke-berapa).
13. Admin memeriksa mutasi/bukti, lalu memilih **Verifikasi**, **Tolak** (dengan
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
  catatan, waktu) sehingga bot dan panel admin selalu sinkron.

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
- **💳 Metode Pembayaran** — tambah/ubah/hapus, aktif/nonaktif, label + detail
  rekening (bank, nomor, nama pemilik), instruksi pembayaran, dan gambar QRIS.
  Semua perubahan langsung dipakai bot. Antrean bukti punya tombol **Verifikasi**,
  **Tolak**, **🔁 Minta Kirim Ulang**, dan **🖼️ Riwayat Bukti**.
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

Tabel: `users`, `providers`, `categories`, `services`, `payment_methods`,
`orders`, `payments`, `nokos_orders`, `nokos_payments`, `order_status_history`,
`mutations`, `settings`, `audit_log`, `processed_updates`, `processed_events`,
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
- **Pembayaran**: verifikasi memakai `UPDATE ... WHERE payment_status IN (...)` di dalam `BEGIN IMMEDIATE`, jadi satu invoice hanya diproses sekali (verifikasi admin maupun mutasi bank).
- **OTP nokos**: kode hanya dinotifikasi bila berbeda dari `sms_code` terakhir yang tersimpan di pesanan.
- **Kunci idempoten tambahan**: tabel `processed_events` menyediakan `claim_event()` untuk kunci seperti `mutation:<id>` sehingga satu mutasi tidak pernah melunasi dua order.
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

Hasil pada build ini: **256 pemeriksaan lulus**, mencakup:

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
- idempotensi mutasi bank: satu mutasi hanya melunasi satu order, CSV/payload yang diunggah ulang dilewati;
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
| Mutasi tidak pernah cocok | Cek nominal (total + kode) dan sumber mutasi di panel. Dengan `csv_import`, unggah CSV terbaru lewat `/unggah_mutasi` lalu lihat `/mutasi`. |
| Webhook mutasi menolak request | `WEBHOOK_TOKEN` di `.env` harus sama dengan token di URL aggregator; endpoint hanya menerima `POST /mutasi?token=...`. |
| `database is locked` | Jangan buka database dengan tool lain saat bot berjalan; gunakan fitur backup. |
| Gambar QRIS tidak muncul | `file_id` hanya valid untuk bot yang sama; upload ulang gambar setelah mengganti token. |
| Bot mati setelah keluar Termux | Gunakan `termux-wake-lock`, tmux, dan nonaktifkan optimasi baterai; lihat bagian 5.6. |
| Service gagal start | Cek path di unit (`/opt/PENELSSMSTORE`), user `penelssm`, dan permission `logs/`. Lihat `journalctl -u penelssmstore -n 50`. |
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

## 21. Pembayaran Transfer Bank Pribadi + Kode Unik

> **DOKU sudah tidak dipakai.** Kredensial, endpoint, tombol, job sinkronisasi,
> dan rekonsiliasi pembayaran online lama sudah dihapus dari kode. Metode resmi
> sekarang adalah **transfer ke rekening bank pribadi pemilik toko** dengan
> kode unik nominal. Catatan ini disimpan sebagai riwayat perubahan.

### 21.1 Konsep inti

- Setiap order yang menunggu pembayaran mendapat **kode unik 3 digit acak**
  (100–999). Nominal bayar = total belanja + kode unik.
  Contoh: total **Rp30.000** → transfer **Rp30.147**.
- Kode unik diambil di dalam transaksi `BEGIN IMMEDIATE` dan dicek terhadap
  semua order aktif (SMM & nokos), jadi dua order tidak mungkin memakai
  nominal yang sama.
- Nominal berkode berlaku **30 menit** (bisa diubah di `.env` atau panel
  admin). Lewat batas waktu order menjadi `expired`, kode otomatis bebas, dan
  pembeli harus membuat order baru.
- Status lunas **hanya** berasal dari mutasi rekening yang nominalnya persis
  cocok. Screenshot bukti transfer hanya pelengkap dan tidak pernah melunasi
  order.

### 21.2 Konfigurasi `.env`

```env
BANK_NAME=BCA
BANK_ACCOUNT_NUMBER=1234567890
BANK_ACCOUNT_HOLDER=NAMA_SESUAI_BUKU_REKENING
PAYMENT_EXPIRE_MINUTES=30
UNIQUE_CODE_MIN=100
UNIQUE_CODE_MAX=999

# csv_import | webhook_aggregator | sms_forwarder
MUTATION_PROVIDER=csv_import

# Wajib untuk webhook_aggregator / sms_forwarder
WEBHOOK_TOKEN=ganti-token-panjang-acak
MUTATION_WEBHOOK_HOST=0.0.0.0
MUTATION_WEBHOOK_PORT=8080
```

Nilai rekening di `.env` hanya **bawaan awal**. Setelah bot berjalan, semuanya
dapat diubah dari panel admin (tersimpan di tabel `settings`, menang atas
`.env`).

### 21.3 Mengubah rekening dari Panel Admin

**Panel Admin → 🏦 Rekening & Mutasi**:

- **Nama Bank**, **No. Rekening**, **Nama Pemilik Rekening**;
- **Kode Unik Min/Max** dan **Batas Bayar (menit)**;
- **Sumber Mutasi** (`csv_import`, `webhook_aggregator`, `sms_forwarder`);
- **Mutasi Belum Cocok** untuk melihat antrean dan perintah `/cocokkan`.

Setelah rekening diisi, kartu pembayaran pelanggan langsung memakai rekening
baru tanpa restart. Nomor rekening di pengaturan panel disamarkan
(`BCA •••• 7890`); nomor lengkap hanya dikirim ke pembeli pada kartu transfer.

### 21.4 Kartu pembayaran pelanggan

Order `pending_payment` menampilkan:

```
🏦 Transfer Bank — BCA
No. Rekening: 1234567890
Atas Nama: NAMA PEMILIK
Total Belanja: Rp30.000
Kode Unik: +147
Nominal Transfer: Rp30.147   ← tebal
Batas Bayar: 08/12/2026 09:00

Transfer persis sesuai nominal termasuk 3 digit terakhir. Jangan dibulatkan.
Biaya transfer/admin bank ditanggung pembeli agar nominal yang masuk tetap sama.
```

Tombol: **✅ Saya sudah transfer** (menandai menunggu verifikasi, **bukan**
lunas) dan **❌ Batalkan order** (melepas kode unik).

### 21.5 Sumber data mutasi

Semua sumber memakai matcher yang sama di `services/mutations.py`.

| Provider | Cara kerja | Kelebihan | Kekurangan |
|---|---|---|---|
| `csv_import` | Admin export mutasi dari mobile banking lalu kirim file CSV/TXT lewat `/unggah_mutasi` | Gratis, paling andal, tanpa server publik | Tidak real-time; harus upload berkala |
| `webhook_aggregator` | Aggregator mutasi (Moota/sejenisnya) mengirim `POST /mutasi?token=...` | Otomatis penuh | Berbayar, butuh domain/port publik |
| `sms_forwarder` | SMS notifikasi bank diteruskan Tasker/gateway ke `POST /sms?token=...` atau `/sms?text=...` | Cukup HP admin | Bergantung sinyal & keandalan HP |

Endpoint webhook/SMS hanya dijalankan bila provider dipilih, memakai
`http.server` bawaan Python (tanpa dependensi baru) pada `MUTATION_WEBHOOK_PORT`
dengan token `WEBHOOK_TOKEN`. Payload mentah disimpan di kolom
`mutations.raw_payload` untuk audit. Mengubah **Sumber Mutasi** dari panel
tersimpan langsung, tetapi endpoint HTTP baru aktif setelah bot di-restart.

Contoh payload aggregator:

```json
{"amount": 30147, "note": "TRANSFER MASUK", "created_at": "2026-12-08T08:14:00+07:00"}
```

Contoh SMS yang diterima:

```
BCA: Kredit Rp30.147 ke rekening 1234567890 pada 08/12/2026 08:14
```

### 21.6 Aturan pencocokan

Mutasi dilunasi otomatis hanya bila **semua** syarat terpenuhi:

1. `amount == order pay_amount` (total + kode unik, rupiah penuh);
2. waktu mutasi di antara `created_at` dan `payment_deadline` (toleransi 5
   menit setelah batas waktu);
3. belum ada order lain yang memakai kode tersebut;
4. mutasi belum pernah dipakai (`status = terpakai`).

Hasil lain:

| Kondisi | Status order | Tindakan |
|---|---|---|
| Nominal persis + dalam window | `dibayar` (`payment_status = paid`) | Proses layanan, struk + notifikasi DM & channel |
| Nominal beda / kode lain / kurang / lebih | tetap `pending_payment` lalu `expired` | Tidak diproses; pembeli diminta membuat order baru |
| Mutasi tidak ada di sumber data | tidak berubah | Masuk antrean `unmatched`, admin mencocokkan manual |
| Mutasi cocok tetapi order sudah `expired` | `manual_review` | Tidak diproses otomatis; admin putuskan |
| Dua mutasi untuk satu order | `paid` + `duplicate_payment` bertambah | Layanan tetap sekali; kelebihan dicatat untuk refund |

Mutasi yang sama (file/payload diunggah ulang) tidak diproses dua kali:
`mutations.dedupe_key` unik dan `processed_events` mengunci
`mutation:<id>`.

### 21.7 Perintah admin

```text
/unggah_mutasi                 → instruksi, lalu kirim file CSV/TXT
/mutasi                        → antrean mutasi unmatched/manual_review
/cocokkan <id_mutasi> <id_order> → cocokkan manual (nominal wajib sama)
```

Panel: **🏦 Rekening & Mutasi → 🧾 Mutasi Belum Cocok**.

Order yang sudah `expired` lalu dicocokkan manual akan menjadi
`manual_review`, bukan otomatis lunas.

### 21.8 Export CSV dari mobile banking

1. **BCA mobile** → Mutasi Rekening → pilih rentang tanggal → **Unduh/Export**
   → CSV atau Excel (simpan sebagai CSV).
2. **Mandiri Livin'** → Rekening → Mutasi → **Download** → CSV/PDF.
3. **BRI BRImo** → Informasi Rekening → Mutasi → **Export** → CSV.
4. **BNI mobile** → Rekening → Mutasi → **Unduh** → CSV.

Parser menerima pemisah `,`, `;`, atau tab, serta file tanpa header dengan
urutan **tanggal, nominal, keterangan**. Contoh:

```csv
Tanggal;Nominal;Keterangan
08/12/2026 08:14;30.147;TRANSFER MASUK DRAGON
08/12/2026 08:20;50.000;TRANSFER MASUK LAIN
```

Yang dianggap pembayaran hanya nominal **positif/masuk**; baris pengeluaran
diabaikan. Format PDF belum diparse — simpan/ekspor ulang sebagai CSV.

### 21.9 Skenario uji

| # | Skenario | Hasil yang diharapkan |
|---|---|---|
| 1 | Mutasi persis Rp30.147 untuk order Rp30.000 + kode 147 | `paid`, mutasi `terpakai`, struk terkirim |
| 2 | Mutasi Rp30.000 (tanpa kode) | tidak cocok, order tetap menunggu, masuk `unmatched` |
| 3 | Mutasi Rp30.200 (lebih) atau Rp30.100 (kurang) | tidak cocok, tidak diproses |
| 4 | Mutasi datang setelah 30 menit | order `expired`, mutasi `manual_review`, admin diberi tahu |
| 5 | Dua mutasi nominal sama untuk satu order | order tetap `paid` sekali, `duplicate_payment` +1, admin diberi tahu |
| 6 | CSV berisi dua mutasi valid sekaligus | dua order lunas dalam satu unggahan, ringkasan impor menampilkan 2 cocok |
| 7 | CSV yang sama diunggah dua kali | unggahan kedua dihitung `duplicate`, tidak ada order kedua |
| 8 | Tombol "Saya sudah transfer" tanpa mutasi | status `awaiting_verification`, **bukan** lunas |

Uji otomatis: `python tools/selfcheck.py` (256 pemeriksaan, termasuk parser,
kode unik, matcher, dan dedupe mutasi).

### 21.10 Batasan jujur

- Rekening pribadi **tidak punya API resmi bank**. Verifikasi otomatis hanya
  mungkin lewat salah satu sumber mutasi di atas; tanpa sumber itu, keputusan
  lunas harus manual.
- `csv_import` bukan real-time. Pelanggan yang menekan "Saya sudah transfer"
  tetap menunggu sampai admin mengunggah mutasi.
- Webhook/SMS membutuhkan port yang dapat dijangkau aggregator/Tasker. Di
  Termux tanpa IP publik, gunakan `csv_import` atau terowongan (cloudflared).
- Jangan pernah menampilkan saldo atau mutasi milik orang lain ke pembeli;
  notifikasi mutasi hanya dikirim ke admin.

## 22. Struk Pembelian, Channel Telegram & Kelola Riwayat Chat

### 22.1 Bukti pembayaran berupa foto

1. Pelanggan membuat pesanan → bot menampilkan daftar metode pembayaran aktif.
2. Pelanggan memilih metode, melihat rekening/QRIS + nominal berkode, lalu transfer sendiri.
3. Pelanggan menekan **📤 Kirim Bukti Transfer** dan mengirim **foto** bukti ke chat bot.
4. Bot menyimpan `file_id` foto, `chat_id` pengirim (`payments.sender_id`), ID pesanan, nominal, metode, tanggal, waktu, dan nomor bukti (`attempt`).
5. Bot menampilkan kembali foto itu di chat dengan status “Menunggu Verifikasi Admin”, lalu meneruskan foto + ringkasan ke semua admin.
6. Admin membuka **Daftar Pesanan → detail → 🖼️ Lihat Bukti Pembayaran** atau **🖼️ Riwayat Bukti**, lalu memilih **Verifikasi**, **Tolak**, atau **🔁 Minta Kirim Ulang**.

Mengirim foto **tidak** otomatis melunasi invoice. Status lunas berasal dari
keputusan admin (atau mutasi rekening yang nominalnya persis cocok, bagian 21).

Bila bukti ditolak atau diminta ulang, pelanggan menerima notifikasi berisi
alasan/catatan admin dan tombol **📤 Kirim Ulang Bukti**. Bukti baru disimpan
sebagai bukti ke-2, ke-3, dan seterusnya pada invoice yang sama; bukti lama tidak
dihapus dan tidak bisa ditimpa. Pesanan tidak pernah dibuat ulang dan struk tidak
diterbitkan ulang hanya karena kirim ulang bukti.

Pelanggan dapat membuka lagi seluruh riwayat bukti lewat **detail pesanan →
🖼️ Lihat Bukti Transfer**, dan admin lewat **🖼️ Riwayat Bukti**.

### 22.2 Struk pembelian PNG

Struk dibuat otomatis begitu pembayaran berstatus **lunas** (`payment_status = paid`) — setelah verifikasi admin maupun pencocokan mutasi transfer bank — dan tetap dicek ulang saat pesanan selesai. Struk **tidak** dibuat untuk pesanan `pending_payment`, `canceled`, `failed`, atau kedaluwarsa.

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

- Uji langsung ke Telegram/provider nokos membutuhkan token bot, API key provider, rekening nyata, dan channel sungguhan; lingkungan pengembangan ini memverifikasi lewat `python tools/selfcheck.py` (256 pemeriksaan), skrip integrasi DB, dan objek keyboard, bukan aplikasi Telegram asli.
- Verifikasi otomatis pembayaran bergantung pada sumber mutasi (CSV/webhook/SMS). Tanpa salah satunya, rekening pribadi tidak bisa "mendengar" transfer sendiri dan admin harus memverifikasi manual. Jangan pernah menganggap screenshot sebagai pengganti data mutasi.
- Telegram membatasi penghapusan pesan bot (48 jam). Pesan yang lebih lama tetap ada di chat pengguna meski baris database-nya sudah dihapus.
- Perubahan channel hanya berlaku untuk transaksi **berikutnya**; struk lama yang sudah ditandai `skipped` tidak dikirim ulang ke channel baru.

## 23. QRIS Dinamis per Pesanan

> Pembayaran utama sekarang **QRIS dinamis**: satu QRIS statis pribadi diubah
> per order sehingga nominal (total + kode unik) muncul sendiri saat discan.
> Transfer bank tetap tersedia sebagai cadangan bila QRIS belum diisi.

### 23.1 Konsep & alur

- `STATIC_QRIS_PAYMENT_STRING` (string mentah QRIS statis pribadi) disimpan
  **hanya di server**: `.env` atau Panel Admin. Yang dikirim ke pembeli hanya
  gambar QR hasil olahan.
- Setiap order menunggu bayar mendapat kode unik 100–999; `pay_amount = total
  + kode` (contoh Rp30.000 + 147 = **Rp30.147**).
- QR dibuat dari payload statis:
  1. Tag `01` diubah `11` → `12` (statis → dinamis).
  2. Tag `54` berisi nominal disisipkan **sebelum Tag 58**.
  3. CRC16-CCITT Tag `63` dihitung ulang, payload di-decode ulang untuk
     memastikan CRC dan posisi tag benar.
- Bot mengirim **foto QR** + caption (invoice, nominal persis, batas waktu,
  instruksi “scan dan bayar persis, jangan dibulatkan”) dengan tombol
  **✅ Saya sudah bayar**. Tombol itu hanya menandai `awaiting_verification`;
  status lunas tetap berasal dari mutasi rekening.
- Mutasi dengan nominal **persis** `pay_amount` di dalam jendela waktu →
  `paid`, layanan diproses, struk dikirim ke DM + channel admin dengan baris
  metode `QRIS Dinamis — Rp30.147`.
- Order kedaluwarsa (30 menit) → `expired`, kode bebas, file QR dihapus. Order
  baru membuat kode, payload, dan CRC baru.
- Bila string QRIS belum diisi/tidak sah, order otomatis memakai kartu
  **transfer bank** (fitur lama) agar toko tidak berhenti.

### 23.2 Konfigurasi `.env`

```env
STATIC_QRIS_PAYMENT_STRING=00020101021126...
QR_EXPIRE_MINUTES=30
QR_LOGO_PATH=assets/logo_small.png
QR_IMAGE_DIR=receipts/qris/
QR_PIXEL_BOX=10
```

- `STATIC_QRIS_PAYMENT_STRING` — payload mentah, **bukan** gambar. Jangan
  pernah menempelkannya di chat publik atau commit ke Git.
- `QR_EXPIRE_MINUTES` — fallback bila `PAYMENT_EXPIRE_MINUTES` kosong; nilai
  yang dipakai order tetap satu: `payment_expire_minutes` (bisa diubah di
  panel admin).
- `QR_LOGO_PATH` — logo kecil di tengah QR (opsional). Bila file tidak ada,
  QR dibuat tanpa logo. Logo ditempel dengan bantalan putih dan error
  correction level H agar tetap terbaca.
- Dependensi baru: `qrcode==8.0` (sudah ada di `requirements.txt` dan
  `requirements-termux.txt`; Pillow sudah dipakai struk).

Mengubah dari panel: **Panel Admin → 🏦 Rekening & Mutasi → 📱 String QRIS
Statis**. Kirim string payload; kirim `-` untuk mematikan QRIS dan kembali ke
transfer bank. Panel menampilkan status validasi (mis. “Tag 01 = 12, harus
11”) tanpa membocorkan isi payload ke log audit.

### 23.3 Fungsi inti — `services/qris_dynamic.py`

| Fungsi | Kegunaan |
|---|---|
| `parse_tlv(payload)` | Memecah payload menjadi `[(tag, value, raw)]`, memvalidasi panjang tiap tag. |
| `set_tag_value(payload, tag, value)` | Mengganti/menyisipkan tag; tag baru masuk urut, sehingga `54` jatuh sebelum `58`. CRC dihitung ulang bila Tag 63 sudah ada. |
| `crc16_ccitt(payload)` | CRC16-CCITT (CCITT-FALSE), poly `0x1021`, init `0xFFFF`, 4 hex huruf besar. |
| `build_dynamic_qris(static_payload, amount)` | Ubah Tag 01 → 12, sisipkan Tag 54, hitung ulang Tag 63, lalu decode ulang + verifikasi. |
| `render_qr_png(payload, path)` | Render PNG (qrcode + Pillow), quiet zone 4 modul, opsional logo. Menolak payload dengan CRC salah. |
| `prepare_order_qr(settings, amount, kind)` | Bangun payload + file sementara; `(None, None)` bila QRIS tidak aktif. |
| `place_order_qr(temp, kind, order_id)` | Pindahkan file ke `receipts/qris/<kind>-<id>.png`. |
| `remove_qr_image(path)` | Hapus QR saat order kedaluwarsa. |
| `qris_config(settings)` | Konfigurasi efektif (panel admin menang atas `.env`) + alasan bila tidak valid. |

Contoh CRC (sama dengan implementasi):

```python
def crc16_ccitt(payload: str) -> str:
    crc = 0xFFFF
    for byte in payload.encode("utf-8"):
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return f"{crc:04X}"
```

Tag `63` selalu dihitung atas payload **termasuk** `6304`:
`payload_akhir = isi_tanpa_63 + "6304" + crc16_ccitt(isi_tanpa_63 + "6304")`.

### 23.4 Contoh transformasi payload (data uji)

Payload statis (dummy, bukan QRIS asli):

```text
00020101021126590014ID.CO.QRIS.WWW01189360000000000000000215ID10200000000005204581253033605802ID5908TOKO UJI6007JAKARTA61051011063043355
```

Urutan tag: `00, 01, 26, 52, 53, 58, 59, 60, 61, 63`.

1. Sesudah **Tag 01 → 12** (CRC otomatis dihitung ulang):

```text
00020101021226590014ID.CO.QRIS.WWW01189360000000000000000215ID10200000000005204581253033605802ID5908TOKO UJI6007JAKARTA61051011063042D63
```

2. Sesudah **Tag 54 = 30147** disisipkan sebelum Tag 58 (CRC dihitung ulang):

```text
00020101021226590014ID.CO.QRIS.WWW01189360000000000000000215ID10200000000005204581253033605405301475802ID5908TOKO UJI6007JAKARTA61051011063044CD5
```

3. Hasil final `build_dynamic_qris(statis, 30147)` sama dengan langkah 2 (CRC
   sudah final): urutan tag `00, 01, 26, 52, 53, 54, 58, 59, 60, 61, 63`.
   Tag 54 `0530147` = panjang 5, nilai `30147`; Tag 63 = `4CD5`.

### 23.5 Cara mengambil string QRIS statis

1. Buka aplikasi dompet/bank yang memiliki QRIS penerimaan (DANA, OVO, GoPay,
   ShopeePay, Livin’ Mandiri, BRImo, BCA mobile, dan sejenisnya), masuk ke
   menu **QRIS / Terima Pembayaran / Terima Uang**, lalu tampilkan QRIS
   pribadi toko.
2. Simpan **gambar** QR tersebut (screenshot/unduh), bukan langsung dipakai
   bot.
3. Baca isi QR dengan aplikasi pembaca QR yang menampilkan **teks/payload**
   (banyak “QR Scanner” di Play Store punya opsi “Show content/Text”). String
   yang benar diawali `000201...` dan diakhiri 4 digit CRC.
4. Salin string itu ke `STATIC_QRIS_PAYMENT_STRING` di `.env` **atau** kirim
   lewat Panel Admin → String QRIS Statis.
5. Uji: buat order kecil, scan QR dari bot dengan aplikasi bank lain, pastikan
   nominal muncul persis dan nama merchant sesuai. Batalkan order uji setelah
   selesai (tombol ❌) supaya kode uniknya bebas.

Catatan: sebagian aplikasi tidak menampilkan payload mentah di menu. Cara
yang paling pasti adalah memakai fitur ekspor/decode QRIS dari dashboard
merchant/aggregator, atau pembaca QR yang memang menampilkan isi mentah.
Jangan mengetik ulang string secara manual — satu karakter salah membuat CRC
ditolak.

### 23.6 Skenario uji

| # | Skenario | Hasil yang diharapkan |
|---|---|---|
| 1 | Order total Rp30.000 | QR dibuat; decode: Tag 01 = `12`, Tag 54 = `30147`, Tag 63 valid |
| 2 | Scan dengan aplikasi bank | Nominal Rp30.147 tampil; nama merchant sama dengan QRIS sumber |
| 3 | Mutasi Rp30.147 dalam 30 menit | `paid`, layanan diproses, struk ke DM + channel dengan metode `QRIS Dinamis — Rp30.147` |
| 4 | Mutasi Rp30.000 (tanpa kode) | Ditolak; order tetap menunggu sampai kedaluwarsa |
| 5 | Mutasi Rp31.000 (dibulatkan) | Ditolak; layanan tidak dikirim |
| 6 | Mutasi cocok setelah order kedaluwarsa | `manual_review`, admin yang memutuskan |
| 7 | QR kedaluwarsa lalu order baru | Kode, nominal, payload, dan checksum berbeda; file QR lama terhapus |
| 8 | Pembayaran ganda nominal sama | `duplicate_payment` +1, layanan tetap sekali |
| 9 | String QRIS salah / Tag 01 = 12 | QR tidak dirender; order memakai transfer bank dan panel menampilkan alasan |

### 23.7 Batasan yang jujur

- **Tidak ada callback pembayaran.** QRIS statis pribadi bukan merchant resmi
  dengan API; Tag 54 hanya membuat aplikasi pembaca **menampilkan** nominal.
  Konfirmasi dana tetap dari sumber mutasi (CSV/webhook aggregator/SMS) seperti
  bagian 21.
- Modifikasi payload di luar jalur resmi penyedia berisiko: sebagian aplikasi
  atau versi QRIS dapat menolak/mengabaikan Tag 54, dan ketentuan penyedia
  dapat melarang perubahan manual. Uji dengan nominal kecil di HP sendiri
  sebelum dipakai pembeli.
- Beberapa QRIS statis sudah “dinamis” dari penyedia (Tag 01 = `12`) atau
  memuat tag merchant khusus. Bot **menolak** mengubahnya dan meminta
  integrasi API penyedia; QR rusak tidak pernah dikirim.
- String QRIS adalah rahasia pembayaran. Jangan membagikannya; siapa pun yang
  memilikinya dapat membuat QR atas nama toko. Hanya gambar QR per order yang
  dikirim ke pembeli.
- Uji end-to-end ke aplikasi bank, Telegram asli, dan mutasi nyata tidak
  mungkin dilakukan di lingkungan pengembangan; verifikasi di sini berupa
  `tools/selfcheck.py` (256 pemeriksaan), termasuk CRC vektor uji, decode
  ulang, render PNG, dan pembuatan order QRIS.

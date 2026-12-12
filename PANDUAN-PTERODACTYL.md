# Panduan Instal Pterodactyl Panel sampai Bot Jalan

Panduan ini memasang **Pterodactyl Panel 1.x (stabil)** dan **Wings** di VPS Ubuntu, lalu memasang bot **PENELSSMSTORE** di dalam panel.

- Panel = website pengatur server.
- Wings = penjalan server (bot Anda jalan di sini).
- Bot memakai **long polling** secara bawaan, jadi tidak butuh port atau domain sendiri. Mode webhook opsional, lihat bagian 12.1.

Contoh domain yang dipakai di sini:

| Bagian | Contoh |
|---|---|
| Panel | `panel.domainanda.com` |
| Wings / node | `node.domainanda.com` |

Ganti kedua nama itu dengan domain Anda. Arahkan **A record** keduanya ke IP VPS.

Waktu pengerjaan: sekitar 30–60 menit.

---

## 0. Yang harus disiapkan

- VPS **Ubuntu 22.04 atau 24.04**, akses `root` (atau `sudo`).
- Minimal **2 GB RAM** dan **20 GB disk**. Bot butuh sedikit, tetapi Wings dan Docker memakai RAM. **4 GB RAM** lebih aman kalau server lain akan ditambah.
- Paket VPS yang dipilih adalah **VPS hosting** (akses root penuh), bukan **Game Panel**. Game Panel adalah panel siap pakai milik provider, jadi Anda tidak bisa memasang Pterodactyl sendiri di dalamnya.
- Domain dengan 2 subdomain (panel dan node).
- Token bot dari [@BotFather](https://t.me/BotFather).
- ID Telegram admin (bisa dilihat dari command `/id` setelah bot jalan).
- Virtualisasi **KVM**. Wings tidak jalan di OpenVZ/LXC tanpa dukungan Docker. Cek dengan:

```bash
systemd-detect-virt
```

Kalau hasilnya `openvz` atau `lxc`, minta provider mengaktifkan Docker, atau ganti VPS.

---

## 0.1 Instal cepat (satu baris)

Bagian ini memasang panel **dan** Wings otomatis. Skrip ini buatan komunitas, bukan tim Pterodactyl resmi, tetapi aktif dirawat dan banyak dipakai. Dengan satu perintah, skrip memasang PHP 8.3, MariaDB, nginx, Redis, Docker, panel, dan Wings.

Syarat:

- VPS **baru** (belum ada nginx, PHP, atau MySQL lain).
- Debian 12/13 atau Ubuntu 22.04/24.04, akses `root`.
- Domain panel sudah diarahkan ke IP VPS.
- Port **80** dan **443** terbuka (port 80 dipakai untuk membuat SSL).

Jalankan:

```bash
bash <(curl -s https://pterodactyl-installer.se)
```

Urutan pilihan:

1. Pilih **Install both [0] and [1] on the same machine (wings script runs after panel)**.
2. Isi domain panel, misal `panel.domainanda.com`.
3. Setujui pembuatan SSL Let's Encrypt (pilih **yes**).
4. Isi email dan password admin panel. Catat keduanya.
5. Isi password database, atau biarkan skrip membuat sendiri.
6. Tunggu proses selesai. Skrip mencatat log di `/var/log/pterodactyl-installer.log`.

Setelah skrip selesai, lanjut ke bagian **8. Buat node di Panel** untuk menghubungkan Wings, lalu bagian **9** dan seterusnya untuk memasang bot.

Kalau ada yang salah, jalankan perintah yang sama lagi dan pilih menu **Uninstall**.

Sumber dan status versi skrip: <https://github.com/pterodactyl-installer/pterodactyl-installer>

Bagian 1 sampai 7 di bawah adalah cara manual. Pakai cara manual kalau ingin mengatur setiap langkah sendiri, atau kalau instal cepat gagal.

---

## 1. Pasang paket dasar

### Ubuntu 24.04

```bash
apt update && apt -y upgrade
apt -y install software-properties-common curl ca-certificates gnupg tar unzip git \
  php8.3 php8.3-{common,cli,gd,mysql,mbstring,bcmath,xml,fpm,curl,zip} \
  mariadb-server nginx redis-server certbot python3-certbot-nginx
```

### Ubuntu 22.04

Tambahkan repo PHP lebih dulu:

```bash
apt -y install software-properties-common
LC_ALL=C.UTF-8 add-apt-repository -y ppa:ondrej/php
apt update
apt -y install php8.3 php8.3-{common,cli,gd,mysql,mbstring,bcmath,xml,fpm,curl,zip} \
  mariadb-server nginx redis-server certbot python3-certbot-nginx tar unzip git
```

Pasang Composer 2:

```bash
curl -sS https://getcomposer.org/installer | php -- --install-dir=/usr/local/bin --filename=composer
composer --version
```

---

## 2. Unduh Panel

```bash
mkdir -p /var/www/pterodactyl
cd /var/www/pterodactyl
curl -Lo panel.tar.gz https://github.com/pterodactyl/panel/releases/latest/download/panel.tar.gz
tar -xzvf panel.tar.gz
chmod -R 755 storage/* bootstrap/cache/
```

---

## 3. Buat database

```bash
mariadb -u root -p
```

Kalau prompt password muncul dan belum pernah diisi, tekan Enter.

```sql
CREATE USER 'pterodactyl'@'127.0.0.1' IDENTIFIED BY 'GANTI_PASSWORD_KUAT';
CREATE DATABASE panel;
GRANT ALL PRIVILEGES ON panel.* TO 'pterodactyl'@'127.0.0.1' WITH GRANT OPTION;
exit
```

---

## 4. Konfigurasi Panel

```bash
cd /var/www/pterodactyl
cp .env.example .env
COMPOSER_ALLOW_SUPERUSER=1 composer install --no-dev --optimize-autoloader
php artisan key:generate --force
```

Simpan `APP_KEY`. Tanpa kunci ini data terenkripsi tidak bisa dipulihkan:

```bash
grep APP_KEY .env
```

Isi konfigurasi:

```bash
php artisan p:environment:setup
```

Jawaban yang dipakai:

- App URL: `https://panel.domainanda.com`
- Timezone: `Asia/Jakarta`
- Session driver: `redis`
- Cache driver: `redis`
- Redis host: `127.0.0.1`, port `6379`

```bash
php artisan p:environment:database
```

- Host: `127.0.0.1`
- Port: `3306`
- Nama database: `panel`
- User: `pterodactyl`
- Password: sama dengan langkah 3

```bash
php artisan p:environment:mail
```

Isi SMTP kalau perlu email. Kalau tidak, pilih `mail`.

Buat tabel dan data awal:

```bash
php artisan migrate --seed --force
```

Buat akun admin panel:

```bash
php artisan p:user:make
```

Atur izin file:

```bash
chown -R www-data:www-data /var/www/pterodactyl/*
```

---

## 5. Nginx dan HTTPS

Hapus situs default, lalu buat `/etc/nginx/sites-available/pterodactyl.conf`:

```nginx
server {
    listen 80;
    server_name panel.domainanda.com;
    root /var/www/pterodactyl/public;
    index index.php;

    client_max_body_size 100m;
    client_body_timeout 120s;
    sendfile off;

    location / {
        try_files $uri $uri/ /index.php?$query_string;
    }

    location ~ \.php$ {
        fastcgi_split_path_info ^(.+\.php)(/.+)$;
        fastcgi_pass unix:/run/php/php8.3-fpm.sock;
        fastcgi_index index.php;
        include fastcgi_params;
        fastcgi_param PHP_VALUE "upload_max_filesize = 100M \n post_max_size=100M";
        fastcgi_param SCRIPT_FILENAME $document_root$fastcgi_script_name;
        fastcgi_param HTTP_PROXY "";
        fastcgi_intercept_errors off;
        fastcgi_read_timeout 300;
    }

    location ~ /\.ht {
        deny all;
    }
}
```

Aktifkan lalu pasang sertifikat:

```bash
rm -f /etc/nginx/sites-enabled/default
ln -s /etc/nginx/sites-available/pterodactyl.conf /etc/nginx/sites-enabled/
nginx -t && systemctl reload nginx
certbot --nginx -d panel.domainanda.com
```

Buka `https://panel.domainanda.com`. Halaman login harus muncul.

---

## 6. Cron dan queue worker

```bash
crontab -e
```

Tambahkan:

```cron
* * * * * php /var/www/pterodactyl/artisan schedule:run >> /dev/null 2>&1
```

Buat `/etc/systemd/system/pteroq.service`:

```ini
[Unit]
Description=Pterodactyl Queue Worker
After=redis-server.service

[Service]
User=www-data
Group=www-data
Restart=always
ExecStart=/usr/bin/php /var/www/pterodactyl/artisan queue:work --queue=high,standard,low --sleep=3 --tries=3
StartLimitInterval=180
StartLimitBurst=30
RestartSec=5s

[Install]
WantedBy=multi-user.target
```

Jalankan:

```bash
systemctl enable --now redis-server
systemctl daemon-reload
systemctl enable --now pteroq
systemctl status pteroq --no-pager
```

---

## 7. Pasang Wings

```bash
curl -sSL https://get.docker.com/ | CHANNEL=stable bash
systemctl enable --now docker
docker info | grep -i "server version"
```

Unduh Wings:

```bash
mkdir -p /etc/pterodactyl
curl -L -o /usr/local/bin/wings "https://github.com/pterodactyl/wings/releases/latest/download/wings_linux_amd64"
chmod u+x /usr/local/bin/wings
wings --version
```

Kalau VPS memakai ARM, ganti `amd64` menjadi `arm64`.

---

## 8. Buat node di Panel

1. Login panel sebagai admin.
2. Buka **Admin → Nodes → Create New**.
3. Isi:
   - Name: `node-1`
   - FQDN: `node.domainanda.com`
   - Port: `8080`
   - Daemon Server File Directory: `/var/lib/pterodactyl/volumes`
   - Memory: sesuai RAM VPS (misal `2048` MB)
   - Disk: `20000` MB
4. Simpan.
5. Buka tab **Configuration**. Salin isi blok konfigurasi ke `/etc/pterodactyl/config.yml`.

   Cara cepat: tekan **Generate Token**, salin perintah `bash ...` yang muncul, lalu jalankan di VPS. Perintah itu membuat `config.yml` dan sertifikat Wings.

6. Buka tab **Allocation**, tambahkan IP VPS dan port yang akan dipakai server.

   Cari IP dengan:

```bash
hostname -I | awk '{print $1}'
```

   Jangan pakai `127.0.0.1`.

7. Di tab **Configuration**, pastikan SSL aktif. Kalau sertifikat belum ada, buat dulu:

```bash
certbot certonly --nginx -d node.domainanda.com
```

   Lalu di `config.yml`:

```yaml
api:
  host: 0.0.0.0
  port: 8080
  ssl:
    enabled: true
    cert: /etc/letsencrypt/live/node.domainanda.com/fullchain.pem
    key: /etc/letsencrypt/live/node.domainanda.com/privkey.pem
```

Uji Wings:

```bash
wings --debug
```

Tunggu sampai muncul pesan bahwa Wings siap, lalu `Ctrl+C`.

Jadikan service `/etc/systemd/system/wings.service`:

```ini
[Unit]
Description=Pterodactyl Wings Daemon
After=docker.service
Requires=docker.service
PartOf=docker.service

[Service]
User=root
WorkingDirectory=/etc/pterodactyl
LimitNOFILE=4096
PIDFile=/var/run/wings/daemon.pid
ExecStart=/usr/local/bin/wings
Restart=on-failure
StartLimitInterval=180
StartLimitBurst=30
RestartSec=5s

[Install]
WantedBy=multi-user.target
```

```bash
systemctl daemon-reload
systemctl enable --now wings
systemctl status wings --no-pager
```

Buka port firewall:

```bash
ufw allow 22/tcp
ufw allow 80/tcp
ufw allow 443/tcp
ufw allow 8080/tcp
ufw enable
```

Kalau server bot nanti memakai port lain, buka juga port itu.

Buka **Admin → Nodes**, status node harus hijau.

---

## 9. Import egg bot

File egg ada di repo: `deploy/egg-penelssmstore-pterodactyl.json`.

1. Buka **Admin → Nests**.
2. Pilih nest (misal **Software**), tekan **Import Egg**.
3. Unggah `deploy/egg-penelssmstore-pterodactyl.json`.
4. Simpan.

Catatan: file ini harus ada di komputer Anda. Unduh dari repo GitHub, atau minta admin repo meng-commit file itu.

---

## 10. Buat server bot

1. **Admin → Servers → Create New**.
2. Isi:
   - Name: `PENELSSMSTORE`
   - Owner: akun Anda
   - Egg: `PENELSSMSTORE - Bot Telegram SMM Panel`
   - Docker image: `Python 3.12`
   - Startup command: biarkan bawaan egg
   - Allocation: satu port bebas
   - Memory: `512` MB, Disk: `2000` MB sudah cukup
3. Tekan **Create Server**.

---

## 11. Isi variabel Startup

Buka server → tab **Startup**. Isi:

| Variabel | Nilai |
|---|---|
| Bot Token | token dari @BotFather |
| Admin Telegram ID | ID Telegram Anda |
| Nama Toko | nama toko Anda |
| Versi Bot | `1.1.0` (naikkan saat rilis baru) |
| Zona Waktu | `Asia/Jakarta` |
| URL Repository | `https://github.com/bulekecemen/panelssm_bot.git` |
| Branch Repository | `main` |
| File Utama | `main.py` |
| Auto Update | `1` (bot menarik kode baru setiap start) |
| Upload Manual | `0` |

Simpan.

---

## 12. Jalankan bot

1. Tekan **Start**.
2. Buka tab **Console**.
3. Tunggu proses selesai: panel memasang `git`, meng-clone repo, lalu memasang dependensi ke folder `deps/`.
4. Tanda berhasil: console menampilkan `Versi bot: 1.1.0 (hash)` lalu
   `Memulai polling Telegram…`. Bandingkan hash dengan commit terbaru di GitHub.

Lalu di Telegram:

1. Kirim `/start` ke bot Anda.
2. Kirim `/admin` untuk membuka panel admin bot.
3. Di panel admin, isi:
   - **API SMM**: URL dan API key provider.
   - **Metode Pembayaran**: transfer bank, QRIS, atau ZANNPAY.
   - **Rekening & Mutasi**: nama bank, nomor, pemilik.
   - **Pengaturan Bot**: nama toko, banner, animasi.
4. Uji dengan satu pesanan kecil.

Bawaan bot memakai **long polling**. Bot cukup punya koneksi keluar ke internet, tanpa domain dan tanpa port terbuka.

Kalau ingin bot memakai **webhook**, lanjut ke bagian 12.1. Kalau tidak, langsung ke bagian 13.

---

## 12.1 Mode webhook (opsional)

Webhook berarti Telegram mengirim pesan ke URL bot Anda, bukan bot yang bertanya ke Telegram. Bot ini sudah mendukung keduanya. Mode dipilih otomatis dari isi `WEBHOOK_URL`:

- `WEBHOOK_URL` kosong → long polling.
- `WEBHOOK_URL` terisi → webhook.

Webhook butuh 3 hal: port yang bisa diakses dari internet, domain, dan HTTPS.
Panduan lengkap dari DNS sampai systemd ada di **PANDUAN-WEBHOOK.md**;
contoh konfigurasi nginx ada di `deploy/nginx-telegram-webhook.conf`.

### Langkah 1 — Buka port di server bot

1. Buka server bot di panel → tab **Network**.
2. Tambahkan **Allocation** (port). Catat port host, misal `25570`.
3. Port container `8443` dipetakan ke port host itu. Di panel, isi allocation `0.0.0.0:25570` dan catat pasangannya.

### Langkah 2 — Pasang nginx dan HTTPS di VPS

Di VPS panel (atau VPS lain yang punya domain), buat file `/etc/nginx/sites-available/bot`:

```nginx
server {
    listen 80;
    server_name bot.domainanda.com;

    location / {
        proxy_pass http://127.0.0.1:25570;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

Ganti `25570` dengan port host dari langkah 1. Lalu:

```bash
ln -s /etc/nginx/sites-available/bot /etc/nginx/sites-enabled/bot
nginx -t && systemctl reload nginx
certbot --nginx -d bot.domainanda.com
```

Arahkan A record `bot.domainanda.com` ke IP VPS lebih dulu.

### Langkah 3 — Isi variabel di tab Startup

| Variabel | Nilai |
|---|---|
| Mode Webhook | `https://bot.domainanda.com` |
| Port Webhook | `8443` |
| Path Webhook | `telegram/webhook` |
| Secret Webhook | hasil `openssl rand -hex 32` |

`Mode Webhook` boleh URL dasar (`https://bot.domainanda.com`) atau URL penuh
(`https://bot.domainanda.com/telegram/webhook`). Bot membuang path webhook dari
URL agar tidak menjadi ganda.

Restart server. Console akan menampilkan
`Memulai webhook Telegram di https://bot.domainanda.com/telegram/webhook…`.

### Langkah 4 — Cek

```bash
curl -s "https://api.telegram.org/bot<TOKEN>/getWebhookInfo"
```

Hasil yang benar: `"url": "https://bot.domainanda.com/telegram/webhook"` dan
`"last_error_message"` tidak ada.

### Kembali ke polling

Kosongkan **Mode Webhook**, lalu restart. Bot menghapus webhook lama sendiri, jadi tidak ada error `409 Conflict`.

### Kalau webhook gagal

| Gejala | Solusi |
|---|---|
| `last_error_message: 502` | Bot tidak menerima koneksi. Cek port host di panel dan `proxy_pass` di nginx. |
| `last_error_message: 404` | `Path Webhook` tidak sama dengan `location` di nginx. |
| Webhook benar, bot diam | `WEBHOOK_SECRET` di Startup berbeda dengan yang dipakai saat webhook dipasang. Kosongkan secret atau restart bot. |
| `409 Conflict` | Masih ada instance bot lain dengan token sama. Hentikan. |

---

## 12.2 Webhook pembayaran & webhook dari layanan lain

Bot bisa menerima event dari gateway pembayaran apa pun atau dari layanan otomasi (n8n, Make, Zapier, skrip sendiri, form website). Tidak perlu ubah kode: nama layanan cukup ditulis di URL.

### Langkah 1 — Aktifkan endpoint di bot

Tab **Startup** server bot:

| Variabel | Nilai |
|---|---|
| Mode Webhook Pembayaran | `1` |
| Port Webhook Pembayaran | `8445` |
| Secret Webhook Pembayaran | hasil `openssl rand -hex 32` |
| Secret per Provider | kosong, atau misal `n8n:rahasia1,tripay:rahasia2` |

Bila **Mode Webhook Pembayaran** masih `0`, event tidak diterima. Pembayaran tetap dicek otomatis tiap 20 detik, jadi QRIS tetap lunas tanpa webhook.

### Langkah 2 — Buka port 8445

1. Panel → **Admin → Nodes → node Anda → Allocations**.
2. Buat allocation dengan port **8445** (sama dengan **Port Webhook Pembayaran**).
3. Buka server bot → tab **Network** → tambahkan allocation `IP_VPS:8445`.

Pterodactyl memakai nomor port yang sama di host dan di container, jadi kedua angka harus sama.

### Langkah 3 — Domain dan HTTPS

Arahkan A record `pay.domainanda.com` ke IP VPS, lalu di VPS:

```bash
sudo tee /etc/nginx/sites-available/pay >/dev/null <<'EOF'
server {
    listen 80;
    server_name pay.domainanda.com;

    location / {
        proxy_pass http://127.0.0.1:8445;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
EOF
sudo ln -sf /etc/nginx/sites-available/pay /etc/nginx/sites-enabled/pay
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d pay.domainanda.com
```

Uji: `curl https://pay.domainanda.com/` harus menjawab `Payment webhook OK`.

### Langkah 4 — URL untuk tiap layanan

```
https://pay.domainanda.com/webhook/pay/<nama>
```

`<nama>` = huruf kecil, angka, `-` atau `_`, maksimal 32 karakter. Contoh: `/webhook/pay/n8n`, `/webhook/pay/tripay`, `/webhook/pay/website`.

### Langkah 5 — Isi data yang dikirim

Kirim **POST** dengan body JSON. Minimal dua field:

| Field | Isi |
|---|---|
| `reference` | Nomor invoice pesanan, contoh `INV-20261211-0001` |
| `status` | `paid`, `expired`, atau `pending` |
| `amount` | Nominal (opsional, tetapi dianjurkan) |

Nama field lain juga diterima: `invoice`, `merchant_ref`, `external_id`, `order_id`. Status yang dianggap lunas: `paid`, `success`, `settlement`, `settled`, `completed`, `capture`. Status gagal: `failed`, `expire`, `expired`, `cancel`, `canceled`, `deny`. Status tunggu: `pending`, `process`, `processing`.

Nominal harus sama dengan tagihan pesanan. Bila beda, pesanan tidak dilunasi.

### Langkah 6 — Keamanan: pilih satu cara

**Cara A — tanda tangan HMAC** (paling aman). Kirim header:

```
X-Signature: sha256=<hmac-sha256 dari body mentah memakai secret>
```

**Cara B — token** (untuk layanan yang tidak bisa membuat HMAC). Kirim secret apa adanya lewat salah satu dari:

```
X-Webhook-Token: <secret>
atau URL: https://pay.domainanda.com/webhook/pay/n8n?token=<secret>
```

Secret tiap layanan diatur di **Secret per Provider**, format `nama:secret` dipisah koma. Layanan yang tidak tercantum memakai **Secret Webhook Pembayaran**.

### Langkah 7 — Uji dengan curl

```bash
BODY='{"reference":"INV-20261211-0001","status":"paid","amount":35604}'
SIG=$(printf '%s' "$BODY" | openssl dgst -sha256 -hmac "SECRET_ANDA" -hex | awk '{print $2}')
curl -sS -X POST "https://pay.domainanda.com/webhook/pay/n8n" \
  -H "Content-Type: application/json" \
  -H "X-Signature: sha256=$SIG" \
  -d "$BODY"; echo
```

Versi token:

```bash
curl -sS -X POST "https://pay.domainanda.com/webhook/pay/n8n?token=SECRET_ANDA" \
  -H "Content-Type: application/json" -d "$BODY"; echo
```

### Langkah 8 — Cek event yang masuk

Di Telegram, kirim **/webhooklog** (khusus admin). Bot menampilkan 10 event terakhir beserta status dan alasan gagal. Data lengkap ada di tabel `pay_webhooks`.

| Balasan HTTP | Arti |
|---|---|
| 200 | Diproses atau duplikat |
| 400 | Body bukan JSON, atau `reference`/`status` kosong |
| 401 | Signature atau token salah |
| 404 | Invoice tidak ditemukan |
| 500 | Gagal diproses, misal nominal beda |
| 503 | Secret belum diisi |

---

## 13. Kalau ada masalah

| Gejala | Penyebab dan solusi |
|---|---|
| Panel error 502 | PHP-FPM mati. Jalankan `systemctl restart php8.3-fpm`. Cek `php8.3-fpm.sock` ada di `/run/php/`. |
| Panel tampil tanpa CSS | `APP_URL` salah. Perbaiki di `.env`, lalu `php artisan config:clear`. |
| Node merah / Wings offline | Wings mati atau sertifikat salah. Jalankan `wings --debug` dan baca error. |
| Bot tidak membalas | Token salah, atau ada dua bot dengan token sama. Cek console: `Conflict: terminated by other getUpdates`. Hentikan instance lain. |
| Bot mati setelah restart | Pastikan server tetap hidup setelah restart VPS. Cek status server di panel. |
| Struk gagal / error Pillow | Tekan **Reinstall Server**, atau hapus folder `deps/` lalu **Start**. |
| Database hilang setelah reinstall | Jangan hapus folder `data/`. Backup rutin lewat menu admin bot. |

Perintah berguna:

```bash
journalctl -u wings -f                 # log Wings
journalctl -u pteroq -f                # log queue panel
tail -f /var/log/nginx/pterodactyl.app-error.log
```

---

## 14. Keamanan

- Jangan bagikan `APP_KEY`, token bot, atau isi `.env`.
- Pakai password panjang untuk akun panel dan database.
- Aktifkan 2FA di akun panel.
- Backup database panel: `mysqldump -u root -p panel > panel.sql`.
- Backup data bot: folder `data/`, `logs/`, `backups/` di server bot.

---

## Rujukan resmi

- Panel: https://docs.pterodactyl.io/v1/panel/getting-started
- Web server: https://docs.pterodactyl.io/v1/panel/webserver-configuration
- Wings: https://docs.pterodactyl.io/v1/wings/installing
- Rilis panel: https://github.com/pterodactyl/panel/releases

Panduan ini disusun dari dokumentasi resmi Pterodactyl dan kode proyek ini. Langkahnya belum diuji di VPS Anda.

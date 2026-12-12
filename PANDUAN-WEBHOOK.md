# Panduan Webhook Telegram — PENELSSMSTORE

Panduan ini cocok dengan bot di repo ini. Bot memakai `python-telegram-bot`
dan sudah mendukung long polling maupun webhook. Tidak ada handler yang perlu
ditulis ulang.

## Hasil audit bot ini

| Hal | Nilai |
|---|---|
| Library | `python-telegram-bot` (lihat `requirements.txt`) |
| Entry point | `main.py` |
| Mode | Long polling bila `WEBHOOK_URL` kosong; webhook bila terisi |
| Port webhook Telegram | `WEBHOOK_PORT`, bawaan `8443` |
| Path webhook | `WEBHOOK_PATH`, bawaan `webhook` (panduan memakai contoh `telegram/webhook`) |
| Alamat webhook | `WEBHOOK_URL` + `/` + `WEBHOOK_PATH` |
| Secret | `WEBHOOK_SECRET`, dikirim Telegram di header `X-Telegram-Bot-Api-Secret-Token` |
| Port webhook pembayaran | `PAY_WEBHOOK_PORT`, bawaan `8445` (terpisah) |
| Data | SQLite di folder `data/` |
| Service VPS | `deploy/penelssmstore.service` |
| Nginx contoh | `deploy/nginx-telegram-webhook.conf` |

Bot menolak dua instance sekaligus (file lock di `data/`). Saat beralih dari
webhook ke polling, bot otomatis menghapus webhook lama.

## Nilai yang harus Anda ganti

| Kunci | Contoh | Ganti dengan |
|---|---|---|
| Domain | `bot.domainanda.com` | subdomain Anda |
| IP VPS | `203.0.113.10` | IP VPS Anda |
| Port internal | `8443` | port bot Anda |
| Path | `telegram/webhook` | boleh tetap |

Jangan kirim token bot, password, API key, atau secret ke chat.

---

## Tahap 1 — Periksa VPS dan kode bot

Jalankan di **Termux** (SSH ke VPS), bukan di dalam bot:

```bash
ssh user@IP_VPS
lsb_release -a
uname -m
curl -4 -s https://ifconfig.me; echo
sudo ss -tulpn | grep -E ':80|:443|:8443'
systemctl is-active nginx
python3 --version
```

Jalankan di **folder bot di VPS**:

```bash
cd /opt/PENELSSMSTORE
git log --oneline -3
grep -E '^(WEBHOOK|PAY_WEBHOOK)' .env
systemctl status penelssmstore --no-pager
```

Hasil yang diharapkan:

- Ubuntu 22.04 atau 24.04.
- Port `80` dan `443` dipakai nginx (atau kosong bila nginx belum ada).
- `WEBHOOK_URL` masih kosong → bot masih polling.
- Service bot aktif.

Kirim hasilnya sebelum lanjut. Jangan ubah apa pun di tahap ini.

## Tahap 2 — DNS di Cloudflare

1. Login Cloudflare → pilih domain → **DNS → Records**.
2. **Add record**: Type `A`, Name `bot`, IPv4 `IP_VPS`, TTL Auto.
3. Proxy: **DNS Only** (awan abu-abu) sampai sertifikat jadi.
4. Simpan.

Cek di Termux:

```bash
dig +short bot.domainanda.com
```

Hasil yang benar: satu baris IP VPS Anda. Bila kosong, tunggu 1–5 menit lalu
ulangi.

## Tahap 3 — Siapkan Ubuntu

Di **VPS**:

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y nginx certbot python3-certbot-nginx
sudo systemctl enable --now nginx
sudo ufw allow OpenSSH
sudo ufw allow 'Nginx Full'
sudo ufw status
```

Hasil yang diharapkan: `Nginx Full` dan `OpenSSH` berstatus ALLOW. Bila provider
punya firewall sendiri (panel), buka juga port 80 dan 443 di sana.

## Tahap 4 — HTTPS

Pastikan DNS sudah benar, lalu di **VPS**:

```bash
sudo certbot --nginx -d bot.domainanda.com
```

Pilih redirect HTTP ke HTTPS bila ditanya. Cek:

```bash
sudo certbot renew --dry-run
curl -I https://bot.domainanda.com
```

Hasil yang diharapkan: sertifikat tersimpan, renew dry-run sukses. `curl`
menjawab `404` (belum ada rute) atau `502` (bot belum jalan). Keduanya berarti
HTTPS sudah aktif.

Setelah sertifikat valid, Anda boleh mengaktifkan proxy Cloudflare (awan
oranye) dan memilih **SSL/TLS → Full (strict)**.

## Tahap 5 — Nginx reverse proxy

Di **VPS**, dari folder bot:

```bash
cd /opt/PENELSSMSTORE
sudo cp deploy/nginx-telegram-webhook.conf /etc/nginx/sites-available/penelssmstore
sudo nano /etc/nginx/sites-available/penelssmstore
```

Ganti:

- `bot.domainanda.com` → subdomain Anda.
- `127.0.0.1:8443` → alamat bot Anda.

Lalu:

```bash
sudo ln -s /etc/nginx/sites-available/penelssmstore /etc/nginx/sites-enabled/
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx
```

Hasil yang diharapkan: `syntax is ok` dan `test is successful`.

Bila bot di **Pterodactyl**, `proxy_pass` memakai port host allocation, bukan
`127.0.0.1:8443`. Lihat PANDUAN-PTERODACTYL bagian 12.1.

## Tahap 6 — Isi `.env` bot

Di **VPS**, folder bot:

```bash
cd /opt/PENELSSMSTORE
cp .env .env.backup-$(date +%F)
nano .env
```

Isi:

```env
WEBHOOK_URL=https://bot.domainanda.com
WEBHOOK_PATH=telegram/webhook
WEBHOOK_LISTEN=127.0.0.1
WEBHOOK_PORT=8443
WEBHOOK_SECRET=ISI_SECRET_ACAK
```

Buat secret tanpa menampilkannya di layar:

```bash
openssl rand -hex 32
```

Salin hasilnya ke `WEBHOOK_SECRET`. Jangan tulis secret di chat atau commit.

Catatan:

- `WEBHOOK_URL` boleh URL dasar atau URL penuh. Bot membuang path ganda.
- `WEBHOOK_LISTEN=127.0.0.1` hanya bila nginx ada di VPS yang sama.
- Di Pterodactyl, `WEBHOOK_LISTEN` tetap `0.0.0.0` dan port harus sama dengan
  allocation.

## Tahap 7 — Jalankan dan daftarkan webhook

Bot mendaftarkan webhook sendiri saat start. Tidak perlu `setWebhook` manual.

```bash
sudo systemctl restart penelssmstore
sleep 3
journalctl -u penelssmstore -n 30 --no-pager
```

Hasil yang diharapkan: log berisi `Memulai webhook Telegram di
https://bot.domainanda.com/telegram/webhook`.

Bila memakai Pterodactyl: restart server dari panel, lalu lihat Console.

## Tahap 8 — Verifikasi

Di **Termux** (token dibaca dari variabel, tidak ditampilkan):

```bash
read -rsp "Token bot: " TG_TOKEN; echo
curl -s "https://api.telegram.org/bot$TG_TOKEN/getWebhookInfo" | python3 -m json.tool
```

Periksa:

- `url` = `https://bot.domainanda.com/telegram/webhook`
- `pending_update_count` kecil dan tidak terus naik
- `last_error_message` tidak ada

Uji secret ditolak:

```bash
curl -s -o /dev/null -w '%{http_code}\n' -X POST \
  https://bot.domainanda.com/telegram/webhook \
  -H 'Content-Type: application/json' -d '{}'
```

Hasil yang diharapkan: `403` (secret salah atau tidak ada).

Uji di Telegram, berurutan:

1. `/start`
2. Kirim teks biasa.
3. Tekan satu tombol inline (callback query).
4. Kirim foto bila fitur struk dipakai.

Jangan anggap selesai hanya karena `setWebhook` menjawab `ok: true`. Pesan harus
benar-benar dibalas bot.

## Tahap 9 — Jalankan 24 jam

### VPS langsung

```bash
sudo cp deploy/penelssmstore.service /etc/systemd/system/
sudo nano /etc/systemd/system/penelssmstore.service   # sesuaikan User & path
sudo systemctl daemon-reload
sudo systemctl enable --now penelssmstore
sudo systemctl status penelssmstore --no-pager
```

Log: `journalctl -u penelssmstore -f`.

### Pterodactyl

Jangan membuat service systemd kedua. Jalankan satu server saja dari panel,
pasang allocation sesuai `WEBHOOK_PORT`, lalu arahkan nginx ke port host itu.

## Tahap 10 — Troubleshooting

| Gejala | Penyebab | Perbaikan |
|---|---|---|
| `dig` kosong | DNS belum propagasi | Tunggu, cek record A di Cloudflare |
| Certbot gagal | Port 80 tertutup atau DNS salah | Buka 80, cek `dig`, ulangi |
| `502 Bad Gateway` | Bot mati atau port salah | `systemctl status penelssmstore`, cocokkan `WEBHOOK_PORT` dan `proxy_pass` |
| `404` | Path nginx ≠ `WEBHOOK_PATH` | Samakan `location` dan `WEBHOOK_PATH` |
| `403` | Secret tidak cocok | Samakan `WEBHOOK_SECRET` di `.env`, restart |
| `400` | Body bukan JSON Telegram | Pastikan request dari Telegram, bukan browser |
| Bot diam, webhook benar | Secret berubah setelah webhook terdaftar | Restart bot agar webhook didaftarkan ulang |
| `409 Conflict` | Polling dan webhook aktif bersamaan | Hentikan instance lain; bot hanya satu |
| `pending_update_count` naik | Nginx salah rute | Cek access log `/var/log/nginx/penelssmstore-webhook.access.log` |
| Cloudflare 52x | SSL mode salah | Pakai **Full (strict)** setelah origin valid |

Melihat log:

```bash
sudo tail -f /var/log/nginx/penelssmstore-webhook.error.log
journalctl -u penelssmstore -f
```

## Tahap 11 — Rollback

Kembali ke polling:

```bash
cd /opt/PENELSSMSTORE
nano .env          # kosongkan WEBHOOK_URL
sudo systemctl restart penelssmstore
```

Bot menghapus webhook lama sendiri. Nginx boleh tetap terpasang.

Kembalikan `.env` lama bila perlu:

```bash
cp .env.backup-YYYY-MM-DD .env
sudo systemctl restart penelssmstore
```

## Webhook pembayaran (terpisah)

Webhook pembayaran (SekaliPay, ZANNPAY, TOKOSHOPP) memakai port lain dan rute
`/webhook/pay/<provider>`. Aktifkan hanya bila perlu:

```env
PAY_WEBHOOK_ENABLED=1
PAY_WEBHOOK_PORT=8445
PAY_WEBHOOK_SECRET=ISI_SECRET_ACAK
```

Port `8445` harus berbeda dari `8443`, terbuka di firewall, dan diteruskan
nginx ke bot. Callback SekaliPay Reseller tetap:
`https://domainanda/webhook/sekalipay/orders`.

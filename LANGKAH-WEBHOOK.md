# Langkah Webhook Telegram — PENELSSMSTORE

Panduan untuk bot yang berjalan di panel Pterodactyl. Nginx dan HTTPS dipasang
di VPS host. Ganti `bot.domainanda.com` dengan subdomain Anda dan `IP_VPS`
dengan IP VPS. Jangan kirim token atau secret ke chat.

## A. Cek server di panel

1. Buka server bot → **Console**. Pastikan bot berjalan tanpa error.
2. Buka tab **Network**. Catat allocation, misalnya `0.0.0.0:25570 → 8443`.
   - Angka kanan (`8443`) = port container. Ini nilai **Port Webhook**.
   - Angka kiri (`25570`) = port host. Ini nilai `proxy_pass` di nginx.
3. Buka tab **Startup**. Catat nilai Mode/Port/Path/Secret Webhook.
4. Buka tab **Files** → `.env`. Pastikan `WEBHOOK_URL` kosong bila bot masih polling.

## B. DNS Cloudflare

1. Cloudflare → domain → **DNS → Records**.
2. Add record: Type `A`, Name `bot`, IPv4 `IP_VPS`, TTL Auto.
3. Proxy: **DNS Only** (awan abu-abu).
4. Simpan.
5. Cek: `dig +short bot.domainanda.com` harus keluar IP VPS.

## C. Nginx dan HTTPS di VPS host

SSH ke VPS yang memegang domain:

```bash
sudo apt update && sudo apt install -y nginx certbot python3-certbot-nginx
sudo systemctl enable --now nginx
sudo ufw allow OpenSSH
sudo ufw allow 'Nginx Full'
```

Buat konfigurasi:

```nginx
server {
    listen 80;
    server_name bot.domainanda.com;

    location = /telegram/webhook {
        limit_except POST { deny all; }
        proxy_pass http://127.0.0.1:25570/telegram/webhook;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    location / { return 404; }
}
```

Ganti `25570` dengan port host dari tab Network. Path harus sama dengan
**Path Webhook**.

```bash
sudo nano /etc/nginx/sites-available/penelssmstore
sudo ln -s /etc/nginx/sites-available/penelssmstore /etc/nginx/sites-enabled/
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d bot.domainanda.com
```

Setelah sertifikat valid, proxy Cloudflare boleh dinyalakan (awan oranye) dengan
**SSL/TLS → Full (strict)**.

Bila nginx ada di VPS lain: ganti `127.0.0.1:25570` dengan `IP_VPS_PANEL:25570`,
buka port itu di firewall host panel, dan batasi akses ke IP nginx.

## D. Isi tab Startup

| Variabel | Nilai |
|---|---|
| Mode Webhook | `https://bot.domainanda.com` |
| Port Webhook | `8443` (port container allocation) |
| Path Webhook | `telegram/webhook` |
| Secret Webhook | hasil `openssl rand -hex 32` |

Buat secret di Termux atau VPS: `openssl rand -hex 32`. Salin hasilnya ke kolom
Secret. Jangan tulis secret di chat.

`Mode Webhook` boleh URL dasar atau URL penuh. `WEBHOOK_LISTEN` tidak perlu
diisi di panel; nilainya `0.0.0.0` agar port container bisa dijangkau.

## E. Restart dan cek log

1. Tekan **Restart** di panel.
2. Buka **Console**.
3. Log harus memuat:
   `Memulai webhook Telegram di https://bot.domainanda.com/telegram/webhook`.

Bila log menampilkan peringatan `WEBHOOK_SECRET kosong`, isi Secret di Startup
lalu restart.

## F. Verifikasi

Di Termux:

```bash
read -rsp "Token bot: " TG_TOKEN; echo
curl -s "https://api.telegram.org/bot$TG_TOKEN/getWebhookInfo" | python3 -m json.tool
```

Cek:

- `url` = `https://bot.domainanda.com/telegram/webhook`
- `last_error_message` kosong
- `pending_update_count` tidak terus naik

Uji secret:

```bash
curl -s -o /dev/null -w '%{http_code}\n' -X POST \
  https://bot.domainanda.com/telegram/webhook \
  -H 'Content-Type: application/json' -d '{}'
```

Harus `403`.

Uji di Telegram: `/start`, teks biasa, satu tombol inline, satu foto.

## G. Webhook pembayaran (bila dipakai)

1. Tab **Network** → tambah allocation, misalnya host `25571` → container `8445`.
2. Tab **Startup**:

```env
PAY_WEBHOOK_ENABLED=1
PAY_WEBHOOK_PORT=8445
PAY_WEBHOOK_SECRET=hasil-openssl-rand-hex-32
```

3. Tambah `location /webhook/` di nginx ke port host `25571`.
4. Restart, lalu cek endpoint pembayaran dari browser atau `curl`.

Callback SekaliPay Reseller tetap:
`https://domainanda/webhook/sekalipay/orders`.

## H. Bila gagal

| Gejala | Perbaikan |
|---|---|
| `dig` kosong | Tunggu DNS, cek record A |
| Certbot gagal | Buka port 80 di VPS host, cek DNS |
| `502 Bad Gateway` | Bot mati, allocation salah, atau `proxy_pass` bukan port host |
| `404` | Path nginx ≠ **Path Webhook** |
| `403` | Secret di Startup berbeda; isi ulang lalu restart |
| Bot diam | Restart agar webhook didaftarkan ulang |
| `409 Conflict` | Ada instance bot lain; hentikan |
| Cloudflare 52x | Pakai SSL **Full (strict)** |
| Log kosong | Buka Console, cek crash saat start |

## I. Kembali ke polling

1. Kosongkan **Mode Webhook** di Startup.
2. Restart server.

Bot menghapus webhook lama sendiri. Nginx boleh tetap terpasang.

## Catatan

File `.md` ini tidak perlu diunggah ke server. Ini panduan untuk Anda. Bot hanya
butuh variabel Startup di atas.

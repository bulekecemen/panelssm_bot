# Panduan Menjalankan Bot Toko dan PyroUbot Berdampingan

Deployment utama memakai **long polling** (`WEBHOOK_URL` kosong). Bot toko
memakai `BOT_TOKEN`; PyroUbot memakai bot manajemen terpisah
(`USERBOT_BOT_TOKEN`) dengan `USERBOT_API_ID` dan `USERBOT_API_HASH`.

## Mode 1: Embedded (bawaan)

`main.py` menjalankan bot toko lalu menjalankan PyroUbot di latar.

```env
USERBOT_EMBEDDED_ENABLED=1
USERBOT_BOT_TOKEN=token_bot_manajemen
USERBOT_API_ID=1234567
USERBOT_API_HASH=api_hash
USERBOT_OWNER_ID=id_telegram_kamu
```

Startup Pterodactyl cukup menjalankan `python main.py`. Jangan jalankan
`python -m PyroUbot` bersamaan dengan mode ini (token sama akan saling
berebut update, error 409).

## Mode 2: Proses terpisah

1. Set `USERBOT_EMBEDDED_ENABLED=0` di `.env` / tab Startup.
2. Jalankan bot toko: `python main.py`.
3. Jalankan PyroUbot di proses lain:
   - systemd: salin `deploy/pyroubot.service` ke `/etc/systemd/system/`,
     lalu `systemctl daemon-reload && systemctl enable --now pyroubot`.
   - Pterodactyl: satu startup command hanya menjalankan satu proses. Pakai
     process manager yang menjalankan dua proses, misalnya
     `deploy/termux-supervisor.sh` di Termux atau `supervisord` di VPS:
     ```ini
     [program:bot]
     command=python /home/container/main.py
     [program:pyroubot]
     command=python -m PyroUbot
     ```

## Dependensi ringan (disk Pterodactyl)

`requirements.txt` berisi dependensi bot toko sekaligus dependensi PyroUbot
yang ringan (tanpa `py-tgcalls`/`ntgcalls` ±140 MB, `uvloop`, `opencv`,
`numpy`). `requirements-userbot.txt` adalah daftar minimum khusus PyroUbot
(dipakai bila `requirements.txt` tidak ada). Saat dependensi PyroUbot hilang,
`main.py` memasang ulang `requirements.txt` ke folder `deps` bila sisa disk
minimal 200 MB. Bila disk penuh:

```bash
rm -rf deps
python -m pip cache purge
rm -rf /tmp/pip-*
python -m pip install --no-cache-dir --disable-pip-version-check \
  -r requirements-userbot.txt
```

Jangan hapus `data/`, `.env`, `receipts/`, `backups/`, atau
`data/.secretbox.key`.

## Cek cepat setelah restart

- Log bot toko: `... aktif. Admin terdaftar: ...`
- Log PyroUbot: `[PyroUbot] Bot manajemen aktif: @username`
- `/admin` → **🤖 Userbot**: bot manajemen 🟢 Aktif, token ✅, API ✅.
- Kirim `/start` ke bot manajemen, lalu login userbot dengan nomor dan OTP.

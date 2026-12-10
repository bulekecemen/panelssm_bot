# Panduan Integrasi Atlantic H2H ke Bot Telegram

Dokumen ini berisi ringkasan teknis API Atlantic H2H dan panduan implementasi Bot Telegram untuk layanan PPOB: lihat harga, beli produk prabayar, cek tagihan pascabayar, bayar tagihan, dan cek status transaksi.

Sumber kebenaran dokumen ini hanya lampiran dokumentasi resmi pada Bagian 5 prompt. Setiap hal yang tidak ada di lampiran ditandai **[BELUM TERDOKUMENTASI]** dan tidak diisi dengan karangan.

---

## 1. Ringkasan Eksekutif

Atlantic H2H adalah API HTTP sederhana untuk produk PPOB. Semua endpoint memakai **POST** dengan body **form-urlencoded**, autentikasi lewat field `api_key` **di body** (bukan header), dan balasan berupa JSON dengan pola `status` (boolean), `message`, `data`, dan `code` (numerik).

Ada dua kelompok produk:

| Kelompok | Isi | Endpoint utama | Ciri field |
|---|---|---|---|
| **Prabayar** | Pulsa, PLN token, voucher game, dan sejenisnya | `/layanan/price_list` (`type=prabayar`), `/transaksi/create`, `/transaksi/status` | `name`, `provider`, `price`, `target`, `sn` |
| **Pascabayar** | Tagihan PLN, HP, BPJS, internet | `/layanan/price_list` (`type=pascabayar`), `/transaksi/tagihan`, `/transaksi/tagihan/bayar`, `/transaksi/status` | `layanan`, `admin`, `komisi`, `customer_no`, `total_tagihan` |

Dua aturan yang berlaku di seluruh alur:

1. **`pending` bukan sukses.** Kode `202` dan status `pending` hanya berarti transaksi sudah diterima dan sedang diproses. Status akhir harus dipastikan lewat `/transaksi/status`.
2. **`reff_id` adalah kunci idempotensi.** Satu `reff_id` hanya boleh dipakai untuk satu transaksi. Untuk pascabayar, `reff_id` saat cek tagihan **wajib sama** dengan saat bayar.

### Arsitektur yang diusulkan

```mermaid
flowchart LR
    U[Pengguna Telegram] -->|command & tombol| B[Bot Telegram<br/>python-telegram-bot]
    B -->|validasi, state, format pesan| S[Backend bot<br/>service layer + database]
    S -->|POST form-urlencoded<br/>api_key di body| A[Atlantic H2H<br/>https://atlantich2h.com]
    A -->|JSON status/message/data/code| S
    S -->|simpan id, reff_id, status| D[(Database lokal<br/>SQLite/PostgreSQL)]
    S -->|teks & inline keyboard| B
```

`api_key` hanya hidup di backend (environment variable atau tabel setelan terenkripsi). Pengguna Telegram tidak pernah menerima, melihat, atau mengirim `api_key`.

---

## 2. Diagram Alur

### 2.1 Alur prabayar

```mermaid
sequenceDiagram
    autonumber
    participant U as Pengguna
    participant B as Bot
    participant A as Atlantic API
    participant D as Database

    U->>B: /harga (prabayar)
    B->>A: POST /layanan/price_list {type=prabayar}
    A-->>B: 200, data[] (price, status available/empty)
    B-->>U: daftar produk (inline keyboard)
    U->>B: pilih produk
    U->>B: kirim target (nomor/ID)
    B->>B: validasi target & limit_price
    U->>B: konfirmasi
    B->>D: simpan reff_id (unik) status=created
    B->>A: POST /transaksi/create {code, reff_id, target, limit_price}
    A-->>B: 202, data.id, data.status=pending
    B->>D: simpan id Atlantic, status=pending
    B-->>U: "Transaksi diproses, mohon tunggu"
    loop polling sampai final atau batas waktu
        B->>A: POST /transaksi/status {id, type=prabayar}
        A-->>B: data.status pending/success/failed
    end
    alt success
        B->>D: status=success, simpan sn
        B-->>U: tampilkan sn
    else failed
        B->>D: status=failed, simpan pesan
        B-->>U: tampilkan alasan gagal, tanpa klaim sukses
    else masih pending setelah batas waktu
        B-->>U: "Masih diproses, cek /status <reff_id> nanti"
    end
```

### 2.2 Alur pascabayar

```mermaid
sequenceDiagram
    autonumber
    participant U as Pengguna
    participant B as Bot
    participant A as Atlantic API
    participant D as Database

    U->>B: /tagihan
    B->>A: POST /layanan/price_list {type=pascabayar}
    A-->>B: data[] (code, layanan, admin, status)
    B-->>U: pilih layanan (inline keyboard)
    U->>B: kirim customer_no
    B->>B: buat reff_id baru & simpan
    B->>A: POST /transaksi/tagihan {code, reff_id, customer_no}
    A-->>B: 200, nama_pelanggan, total_tagihan, detail
    B->>D: simpan tagihan (reff_id, total, nama)
    B-->>U: tampilkan nama pelanggan + rincian + total
    U->>B: konfirmasi bayar
    B->>A: POST /transaksi/tagihan/bayar {code, reff_id SAMA, customer_no}
    A-->>B: 200, status=pending
    B->>D: status=pending
    B-->>U: "Pembayaran diproses"
    loop polling
        B->>A: POST /transaksi/status {id, type=pascabayar}
        A-->>B: status final
    end
    B-->>U: hasil akhir + sn bila ada
```

Perhatikan: **cek tagihan dan bayar memakai `reff_id` yang sama**. Kalau pengguna menekan "Bayar" dua kali, bot tidak boleh mengirim request baru dengan `reff_id` baru.

---

## 3. Spesifikasi Endpoint Lengkap

Spesifikasi umum:

| Item | Nilai |
|---|---|
| Base URL | `https://atlantich2h.com` |
| Metode | `POST` untuk semua endpoint |
| Header | `Content-Type: application/x-www-form-urlencoded` |
| Autentikasi | field `api_key` di body |
| Balasan | JSON: `status` (boolean), `message`, `data`, `code` (numerik) |
| Status transaksi | `pending`, `success`, `failed` |

Tabel ringkas:

| No | Endpoint POST | Fungsi | Parameter wajib |
|---|---|---|---|
| 1 | `/layanan/price_list` | Daftar harga prabayar/pascabayar | `api_key`, `type`; `code` opsional |
| 2 | `/transaksi/create` | Buat transaksi prabayar | `api_key`, `code`, `reff_id`, `target`; `limit_price` opsional |
| 3 | `/transaksi/status` | Cek status transaksi | `api_key`, `id`, `type` |
| 4 | `/transaksi/tagihan` | Cek tagihan pascabayar | `api_key`, `code`, `reff_id`, `customer_no` |
| 5 | `/transaksi/tagihan/bayar` | Bayar tagihan pascabayar | `api_key`, `code`, `reff_id`, `customer_no` |

### 3.1 `POST /layanan/price_list`

**Parameter body**

| Field | Tipe | Wajib | Contoh | Keterangan |
|---|---|---|---|---|
| `api_key` | string | Ya | `{API_KEY}` | API key dari dashboard Atlantic |
| `type` | string | Ya | `prabayar` | `prabayar` atau `pascabayar` |
| `code` | string | Tidak | `PLN50` | Untuk mengambil detail satu layanan |

**Field respons prabayar**

| Field | Tipe | Keterangan |
|---|---|---|
| `status` | boolean | Status pemanggilan API |
| `message` | string | Pesan tambahan (tidak ada di contoh) |
| `data` | array | Daftar produk |
| `code` | number | `200` pada contoh |
| `data[].code` | string | Kode produk, dipakai di `/transaksi/create` |
| `data[].name` | string | Nama produk, mis. `PLN 100.000` |
| `data[].category` | string | Kategori, mis. `PLN`, `Games` |
| `data[].type` | string | Jenis, mis. `Umum`, `Membership` |
| `data[].provider` | string | Penyedia, mis. `PLN` |
| `data[].price` | string | Harga dalam rupiah sebagai teks, mis. `"100113"` |
| `data[].note` | string | Petunjuk input tujuan |
| `data[].status` | string | `available` atau `empty` |
| `data[].img_url` | string | URL gambar produk |

**Field respons pascabayar**

| Field | Tipe | Keterangan |
|---|---|---|
| `data[].code` | string | Kode layanan, dipakai di `/transaksi/tagihan` dan bayar |
| `data[].type` | string | Jenis, mis. `pln`, `hp`, `padam` |
| `data[].category` | string | Nama kategori, mis. `PLN PASCABAYAR` |
| `data[].layanan` | string | Nama layanan, mis. `Pln Pascabayar` |
| `data[].admin` | string | Biaya administrasi |
| `data[].komisi` | string | Komisi |
| `data[].note` | string | Catatan |
| `data[].status` | string | `available` atau `empty` |

Perbedaan penting: produk prabayar punya `name` + `provider` + `price`; produk pascabayar punya `layanan` + `admin` + `komisi`. Harga akhir pascabayar **tidak** diambil dari price list, tetapi dari `total_tagihan` pada respons cek tagihan.

**cURL**

```bash
curl -sS -X POST 'https://atlantich2h.com/layanan/price_list' \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  --data-urlencode 'api_key={API_KEY}' \
  --data-urlencode 'type=prabayar'
```

```bash
curl -sS -X POST 'https://atlantich2h.com/layanan/price_list' \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  --data-urlencode 'api_key={API_KEY}' \
  --data-urlencode 'type=pascabayar'
```

### 3.2 `POST /transaksi/create` (prabayar)

**Parameter body**

| Field | Tipe | Wajib | Contoh | Keterangan |
|---|---|---|---|---|
| `api_key` | string | Ya | `{API_KEY}` | API key |
| `code` | string | Ya | `PLN50` | Kode produk dari price list |
| `reff_id` | string | Ya | `{REFF_ID}` | ID unik dari sistem bot |
| `target` | string | Ya | `0123456789` | Nomor/ID pelanggan tujuan |
| `limit_price` | int | Tidak | `52000` | Batas harga maksimum yang mau dibayar |

**Field respons**

| Field | Tipe | Keterangan |
|---|---|---|
| `status` | boolean | `true` pada contoh |
| `message` | string | Mis. `Transaksi diproses` |
| `data.id` | string | ID transaksi Atlantic, dipakai untuk cek status |
| `data.reff_id` | string | `reff_id` milik bot, harus sama dengan yang dikirim |
| `data.layanan` | string | Nama layanan |
| `data.code` | string | Kode produk |
| `data.target` | string | Nomor tujuan |
| `data.price` | string | Harga yang dipakai |
| `data.sn` | string/null | Nomor seri; `null` bila belum ada |
| `data.status` | string | `pending`, `success`, atau `failed` |
| `data.created_at` | string | `YYYY-MM-DD HH:MM:SS`, tanpa zona waktu |
| `code` | number | `202` pada contoh (diproses) |

Catatan konsistensi dokumentasi: daftar field resmi juga menyebut `status_transaksi` dan `code_status`, sedangkan contoh JSON memakai `data.status` dan `code`. Bot harus membaca `data.status` (sesuai contoh) dan memperlakukan nama lain sebagai **[BELUM TERDOKUMENTASI]**. Konversi status harus toleran: `pending`/`202` → proses belum selesai.

**cURL**

```bash
curl -sS -X POST 'https://atlantich2h.com/transaksi/create' \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  --data-urlencode 'api_key={API_KEY}' \
  --data-urlencode 'code=PLN50' \
  --data-urlencode 'reff_id={REFF_ID}' \
  --data-urlencode 'target=0123456789' \
  --data-urlencode 'limit_price=52000'
```

### 3.3 `POST /transaksi/status`

**Parameter body**

| Field | Tipe | Wajib | Contoh | Keterangan |
|---|---|---|---|---|
| `api_key` | string | Ya | `{API_KEY}` | API key |
| `id` | string | Ya | `IDTrxExample123456789` | ID dari Atlantic |
| `type` | string | Ya | `prabayar` | `prabayar` atau `pascabayar` |

**Field respons**

| Field | Tipe | Keterangan |
|---|---|---|
| `status` | boolean | Status pemanggilan API |
| `data.id` | string | ID Atlantic |
| `data.reff_id` | string | ID bot |
| `data.layanan` | string | Nama layanan |
| `data.code` | string | Kode produk |
| `data.target` | string | Nomor tujuan |
| `data.price` | string | Harga |
| `data.sn` | string | Nomor seri; terisi saat sukses |
| `data.status` | string | `pending`, `success`, `failed` |
| `data.created_at` | string | Waktu dibuat |
| `code` | number | `200` pada contoh |

Penting: `code: 200` hanya menandakan request berhasil. Status transaksi ada di `data.status`. Jadi `code: 200` + `data.status: pending` **bukan** sukses.

**cURL**

```bash
curl -sS -X POST 'https://atlantich2h.com/transaksi/status' \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  --data-urlencode 'api_key={API_KEY}' \
  --data-urlencode 'id=IDTrxExample123456789' \
  --data-urlencode 'type=prabayar'
```

### 3.4 `POST /transaksi/tagihan` (cek tagihan pascabayar)

**Parameter body**

| Field | Tipe | Wajib | Contoh | Keterangan |
|---|---|---|---|---|
| `api_key` | string | Ya | `{API_KEY}` | API key |
| `code` | string | Ya | `PPLN` | Kode dari price list pascabayar |
| `reff_id` | string | Ya | `{REFF_ID}` | ID unik bot; dipakai ulang saat bayar |
| `customer_no` | string | Ya | `1234567890123` | Nomor/ID pelanggan |

**Field respons (umum)**

| Field | Tipe | Keterangan |
|---|---|---|
| `status` | boolean | Status pemanggilan |
| `data.reff_id` | string | `reff_id` bot |
| `data.nomor_pelanggan` | string | Nomor pelanggan |
| `data.nama_pelanggan` | string | Nama pelanggan; tampilkan ke user untuk verifikasi |
| `data.code` | string | Kode layanan |
| `data.harga` | number | Harga pokok tagihan |
| `data.biaya_admin` | number | Biaya admin |
| `data.total_tagihan` | number | Total yang harus dibayar |
| `data.detail` | object | Rincian; isinya berbeda per layanan |
| `code` | number | `200` pada contoh |

Rincian `detail` menurut contoh:

| Layanan | Isi `detail` |
|---|---|
| PLN | `tarif`, `daya`, `lembar_tagihan`, `detail[]` berisi `periode`, `nilai_tagihan`, `admin`, `denda` |
| BPJS | `jumlah_peserta`, `lembar_tagihan`, `detail[]` berisi `periode` |
| Internet | `lembar_tagihan`, `detail[]` berisi `periode`, `nilai_tagihan`, `admin` |

Format `detail` untuk layanan lain **[BELUM TERDOKUMENTASI]**. Bot sebaiknya menampilkan `detail` sebagai teks generik atau hanya field yang dikenal, tanpa mengasumsikan struktur baru.

**cURL**

```bash
curl -sS -X POST 'https://atlantich2h.com/transaksi/tagihan' \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  --data-urlencode 'api_key={API_KEY}' \
  --data-urlencode 'code=PPLN' \
  --data-urlencode 'reff_id={REFF_ID}' \
  --data-urlencode 'customer_no=1234567890123'
```

### 3.5 `POST /transaksi/tagihan/bayar`

**Parameter body**

| Field | Tipe | Wajib | Contoh | Keterangan |
|---|---|---|---|---|
| `api_key` | string | Ya | `{API_KEY}` | API key |
| `code` | string | Ya | `PPLN` | Kode layanan yang sama |
| `reff_id` | string | Ya | `{REFF_ID}` | **Sama** dengan saat cek tagihan |
| `customer_no` | string | Ya | `1234567890123` | Nomor pelanggan yang sama |

**Field respons**

| Field | Tipe | Keterangan |
|---|---|---|
| `status` | boolean | Status pemanggilan |
| `data.reff_id` | string | ID bot |
| `data.nomor_pelanggan` | string | Nomor pelanggan |
| `data.nama_pelanggan` | string | Nama pelanggan |
| `data.code` | string | Kode layanan |
| `data.harga` | string | Harga |
| `data.sn` | string | Nomor seri |
| `data.status` | string | `pending`, `success`, `failed` |
| `data.created_at` | string | Waktu transaksi |
| `code` | number | `200` pada contoh |

Contoh ini mengembalikan `code: 200` dengan `data.status: pending`. Artinya kode HTTP-level bukan penentu hasil; polling tetap wajib.

Catatan: respons contoh **tidak memuat `data.id`**. Tanpa `id`, pemanggilan `/transaksi/status` dengan parameter `id` tidak bisa dilakukan untuk transaksi pascabayar ini. Cara resmi mendapatkan `id` pascabayar **[BELUM TERDOKUMENTASI]**. Asumsi kerja (ditandai asumsi, bukan fakta): simpan `reff_id` dan cek status lewat jalur yang nanti dijelaskan dokumentasi resmi; jangan menebak endpoint baru.

**cURL**

```bash
curl -sS -X POST 'https://atlantich2h.com/transaksi/tagihan/bayar' \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  --data-urlencode 'api_key={API_KEY}' \
  --data-urlencode 'code=PPLN' \
  --data-urlencode 'reff_id={REFF_ID}' \
  --data-urlencode 'customer_no=1234567890123'
```

---

## 4. Rancangan Bot Telegram

### 4.1 Command

| Command | Fungsi |
|---|---|
| `/start` | Sapaan, tombol menu utama |
| `/menu` | Menu utama: harga, beli, tagihan, bayar, status, bantuan |
| `/harga` | Submenu prabayar/pascabayar, lalu daftar produk |
| `/beli` | Mulai alur prabayar (pilih produk → target → konfirmasi) |
| `/tagihan` | Mulai alur cek tagihan pascabayar |
| `/bayar` | Lanjutkan pembayaran tagihan yang sudah dicek |
| `/status` | `/status <reff_id>` untuk cek transaksi milik user |
| `/bantuan` | Cara pakai, batas waktu, dan kontak admin |

### 4.2 State machine

```mermaid
stateDiagram-v2
    [*] --> MENU
    MENU --> PILIH_KATEGORI: /harga
    PILIH_KATEGORI --> PILIH_PRODUK: prabayar/pascabayar
    PILIH_PRODUK --> INPUT_TARGET: pilih produk prabayar
    INPUT_TARGET --> KONFIRMASI: target valid
    KONFIRMASI --> PROSES: user tekan Bayar
    KONFIRMASI --> MENU: batal
    PROSES --> SELESAI: status final
    PROSES --> POLLING: masih pending

    PILIH_PRODUK --> INPUT_CUSTOMER: pilih layanan pascabayar
    INPUT_CUSTOMER --> CEK_TAGIHAN: kirim customer_no
    CEK_TAGIHAN --> KONFIRMASI_BAYAR: tagihan ditemukan
    CEK_TAGIHAN --> INPUT_CUSTOMER: tagihan tidak ditemukan
    KONFIRMASI_BAYAR --> PROSES: konfirmasi
    KONFIRMASI_BAYAR --> MENU: batal
    POLLING --> SELESAI: final / batas waktu
    SELESAI --> MENU: selesai
```

Rekomendasi teknis: satu `ConversationHandler` per alur, `per_user=True`, dengan timeout (mis. 5 menit) supaya state tidak menggantung. Data sementara disimpan di `context.user_data`, bukan di pesan.

### 4.3 Contoh format pesan

**Daftar harga prabayar**

```
📦 PLN
1. PLN 50.000 — Rp50.113 ✅
2. PLN 100.000 — Rp100.113 ✅
3. Token 200.000 — stok habis ⛔

Pilih produk lewat tombol di bawah.
```

**Konfirmasi prabayar**

```
🧾 Konfirmasi Pembelian
Produk : PLN 50.000
Tujuan : 0123456789
Harga  : Rp50.113
Ref    : BOT-PRE-1735038000123-A1B2C3

Tekan Bayar untuk melanjutkan. Transaksi yang sudah dikirim tidak bisa dibatalkan.
```

**Sukses prabayar**

```
✅ Transaksi Berhasil
Produk : PLN 50.000
Tujuan : 0123456789
SN     : 1234-5678-9012-3456
Ref    : BOT-PRE-1735038000123-A1B2C3
```

**Gagal**

```
❌ Transaksi Gagal
Produk : PLN 50.000
Tujuan : 0123456789
Alasan : <message dari API atau "status failed">
Ref    : BOT-PRE-1735038000123-A1B2C3

Hubungi admin bila saldo sudah terpotong.
```

**Cek tagihan**

```
📄 Tagihan Ditemukan
Layanan : PLN Pascabayar
Pelanggan: USER123 (1234567890123)
Periode : 202403
Tagihan : Rp99.486
Admin   : Rp2.750
Total   : Rp102.236

Lanjut bayar?
```

`sn` hanya dikirim ke `chat_id` pemilik transaksi.

### 4.4 Inline keyboard

- Kategori: `[Prabayar] [Pascabayar]`
- Produk: satu tombol per produk, `callback_data` pendek seperti `buy:PLN50` (jangan taruh `api_key`, harga, atau data sensitif lain di `callback_data`; Telegram membatasinya 64 byte).
- Konfirmasi: `[✅ Bayar] [❌ Batal]`
- Hasil: `[🔄 Cek Status] [🏠 Menu]`

Harga dan status stok selalu diambil ulang dari server saat tombol ditekan; `callback_data` hanya membawa kode produk.

### 4.5 Pemetaan aksi ke endpoint

| Aksi bot | Endpoint | Catatan |
|---|---|---|
| Buka `/harga` | `/layanan/price_list` | Cache singkat (mis. 5 menit) agar tidak spam |
| Pilih produk prabayar | — | Data dari cache, validasi `status=available` |
| Kirim target + konfirmasi | `/transaksi/create` | Kirim `limit_price` |
| Cek status / polling | `/transaksi/status` | Butuh `data.id` |
| Pilih layanan pascabayar | `/layanan/price_list` (`type=pascabayar`) | Hanya `status=available` |
| Kirim `customer_no` | `/transaksi/tagihan` | Buat `reff_id` baru |
| Konfirmasi bayar | `/transaksi/tagihan/bayar` | `reff_id` sama |
| `/status <reff_id>` | `/transaksi/status` | Hanya untuk transaksi milik `chat_id` itu |

---

## 5. Panduan Implementasi Teknis

Contoh memakai Python 3.11, `python-telegram-bot` v20+, dan `httpx`. Prinsipnya sama untuk `aiogram` atau `requests`.

### 5.1 Klien API

```python
import os
import httpx

BASE_URL = "https://atlantich2h.com"
API_KEY = os.environ["ATLANTIC_API_KEY"]  # jangan hardcode

class AtlanticError(Exception):
    pass

async def call(path: str, payload: dict) -> dict:
    data = {"api_key": API_KEY, **payload}
    async with httpx.AsyncClient(timeout=20) as client:
        resp = await client.post(
            f"{BASE_URL}{path}",
            data=data,  # otomatis form-urlencoded
        )
    if resp.status_code >= 500:
        raise AtlanticError("Server Atlantic sedang gangguan.")
    try:
        body = resp.json()
    except ValueError:
        raise AtlanticError("Balasan Atlantic bukan JSON.")
    if not body.get("status"):
        # message milik Atlantic; jangan tampilkan api_key
        raise AtlanticError(str(body.get("message") or "Permintaan ditolak."))
    return body
```

### 5.2 Ambil price list

```python
async def price_list(kind: str) -> list[dict]:
    body = await call("/layanan/price_list", {"type": kind})
    items = body.get("data") or []
    return [i for i in items if str(i.get("status")) == "available"]
```

Produk `empty` tidak ditampilkan sebagai tombol aktif, atau ditampilkan dengan label "stok habis" dan tombol nonaktif.

### 5.3 Buat transaksi prabayar

```python
import secrets, time

def new_reff_id(kind: str) -> str:
    # asumsi: panjang maksimum reff_id tidak dibatasi dokumentasi
    return f"BOT-{kind}-{int(time.time() * 1000)}-{secrets.token_hex(3).upper()}"

async def create_prabayar(code: str, target: str, limit_price: int, reff_id: str) -> dict:
    body = await call("/transaksi/create", {
        "code": code,
        "reff_id": reff_id,
        "target": target,
        "limit_price": limit_price,
    })
    return body["data"]
```

### 5.4 Polling status

```python
import asyncio

FINAL = {"success", "failed"}

async def poll_status(tx_id: str, kind: str, tries: int = 40) -> dict:
    delay = 5
    for _ in range(tries):
        body = await call("/transaksi/status", {"id": tx_id, "type": kind})
        data = body.get("data") or {}
        if str(data.get("status")).lower() in FINAL:
            return data
        await asyncio.sleep(delay)
        delay = min(delay + 5, 30)  # 5s, 10s, ... maks 30s
    return data  # masih pending
```

Polling berjalan di background task, bukan menahan handler update. Kirim pesan "diproses" lebih dulu, lalu edit pesan itu saat status final.

### 5.5 Cek tagihan dan bayar

```python
async def cek_tagihan(code: str, customer_no: str, reff_id: str) -> dict:
    body = await call("/transaksi/tagihan", {
        "code": code,
        "reff_id": reff_id,
        "customer_no": customer_no,
    })
    return body["data"]

async def bayar_tagihan(code: str, customer_no: str, reff_id: str) -> dict:
    body = await call("/transaksi/tagihan/bayar", {
        "code": code,
        "reff_id": reff_id,   # wajib sama dengan cek tagihan
        "customer_no": customer_no,
    })
    return body["data"]
```

Simpan total tagihan hasil cek. Sebelum bayar, tampilkan ulang total itu; jangan menghitung ulang dari price list.

### 5.6 Skema database

```sql
CREATE TABLE transactions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    reff_id       TEXT NOT NULL UNIQUE,   -- kunci idempotensi
    chat_id       INTEGER NOT NULL,       -- pemilik transaksi
    kind          TEXT NOT NULL,          -- 'prabayar' | 'pascabayar'
    code          TEXT NOT NULL,
    target        TEXT,                   -- nomor tujuan prabayar
    customer_no   TEXT,                   -- nomor pelanggan pascabayar
    atlantic_id   TEXT,                   -- data.id dari Atlantic
    amount        INTEGER,                -- harga / total_tagihan
    status        TEXT NOT NULL,          -- created|pending|success|failed|unknown
    sn            TEXT,
    last_message  TEXT,
    raw_response  TEXT,                   -- JSON terakhir, untuk audit
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    checked_at    TEXT
);
CREATE INDEX idx_tx_chat ON transactions(chat_id, created_at DESC);
CREATE INDEX idx_tx_status ON transactions(status);
```

Simpan `reff_id`, `atlantic_id`, `code`, `target`/`customer_no`, dan `status`. Kolom `raw_response` membantu saat pengguna mengeluh dan admin perlu bukti, tetapi jangan menyimpan `api_key` di sana.

### 5.7 Aturan idempotensi

1. Buat `reff_id` **sebelum** request pertama, simpan dengan `UNIQUE`.
2. Sebelum mengirim `/transaksi/create` atau `/transaksi/tagihan/bayar`, cek baris dengan `reff_id` itu. Jika sudah ada dan statusnya `pending`/`success`, jangan kirim lagi; tampilkan status yang ada.
3. Untuk pascabayar, satu `reff_id` mencakup cek tagihan **dan** pembayaran. Simpan total tagihan pada baris yang sama.
4. Tombol "Bayar" di Telegram bisa ditekan berkali-kali (double tap, jaringan lambat). Kunci dengan status baris: hanya status `created`/`quoted` yang boleh lanjut ke request bayar.
5. Format `reff_id`: `BOT-<PRE|PAS>-<epoch_ms>-<6 hex>`; hanya huruf, angka, dan tanda hubung. Batas panjang resmi **[BELUM TERDOKUMENTASI]**, jadi jaga di bawah 32 karakter (asumsi).

---

## 6. Penanganan Error & Kondisi Khusus

| Situasi | Respons API | Tindakan bot |
|---|---|---|
| API key salah/kosong | `status: false`, `message` dari Atlantic | Tampilkan "Gateway sedang tidak tersedia", beri tahu admin. Jangan bocorkan `message` mentah bila memuat detail internal |
| Saldo/limit tidak cukup | `status: false` | "Transaksi tidak bisa diproses saat ini", arahkan ke admin |
| Layanan `empty` | `data[].status: empty` | Tombol nonaktif, label "stok habis" |
| Harga melebihi `limit_price` | Ditentukan sebelum request | Bandingkan `price` dari cache dengan batas admin; tolak dengan pesan jelas |
| `target` tidak valid | `status: false` atau validasi lokal | Validasi format per layanan sebelum kirim; minta ulang |
| `code: 202` / `status: pending` | Diterima, belum final | Pesan "diproses", mulai polling, kirim hasil akhir nanti |
| `status: failed` | Final gagal | Tampilkan alasan bila ada. Jangan pernah menampilkan `sn` atau kata "berhasil" |
| Cek tagihan: pelanggan tidak ditemukan | `status: false` / `message` | "Nomor pelanggan tidak ditemukan. Periksa lagi." Kembali ke input |
| Total tagihan berubah antar cek dan bayar | Tidak terlihat dari lampiran | Bandingkan bila ada; jika beda, minta konfirmasi ulang. Perilaku resmi **[BELUM TERDOKUMENTASI]** |
| Timeout/5xx | Tidak ada JSON valid | Simpan status `unknown`, beri pesan "gangguan sementara", jangan kirim ulang otomatis tanpa cek status |
| Polling melewati batas waktu | Masih `pending` | Minta user cek `/status <reff_id>`; beri tahu admin |
| Double tap tombol Bayar | — | Idempotensi `reff_id` + kunci status baris |

Prinsip: satu transaksi satu `reff_id`; status hanya berubah maju (`created → pending → success/failed`), tidak pernah mundur.

---

## 7. Keamanan & Operasional

- **API key** hanya di environment variable (`ATLANTIC_API_KEY`) atau tabel setelan terenkripsi. Jangan tulis di kode, README contoh nyata, log, pesan error, atau balasan Telegram.
- **Jangan kirim `api_key` ke klien.** Semua panggilan lewat backend bot.
- **Sanitasi input**: `target` dan `customer_no` hanya angka (untuk meter/PLN/HP), panjang wajar (mis. 6–16 digit), tanpa spasi/karakter kontrol. Tolak input lain sebelum request.
- **Rate limit**: batasi `/harga` per user (mis. 1 kali/10 detik), batasi transaksi per `chat_id` per menit, dan pakai cache price list agar tidak membanjiri Atlantic.
- **Otorisasi data**: `/status` dan tampilan `sn` hanya untuk `chat_id` yang membuat transaksi. Jangan sediakan lookup lintas user.
- **Audit**: simpan waktu, endpoint, `reff_id`, dan status. Jangan simpan body mentah yang memuat `api_key`.
- **Retry**: hanya untuk kegagalan jaringan sebelum respons diterima, dan hanya setelah cek status. Jangan retry "buta" pada `/transaksi/create`.
- **Batas waktu**: hentikan polling pada batas yang jelas (mis. 10 menit), lalu tandai `unknown` dan beri tahu admin.

---

## 8. Checklist Pengujian

| No | Test case | Harapan |
|---|---|---|
| 1 | `/harga` prabayar | Daftar produk muncul dengan harga & status stok |
| 2 | `/harga` pascabayar | Daftar layanan muncul dengan `admin` |
| 3 | Produk `available` | Bisa dipilih dan lanjut ke input target |
| 4 | Produk `empty` | Tidak bisa dibeli, label stok habis |
| 5 | Target salah format | Ditolak sebelum request API |
| 6 | `limit_price` terlampaui | Ditolak dengan pesan jelas |
| 7 | Transaksi prabayar `pending` lalu `success` | Pesan "diproses", lalu hasil akhir + `sn` |
| 8 | Transaksi prabayar `pending` lalu `failed` | Pesan gagal, tanpa `sn` |
| 9 | Cek tagihan PLN | Nama pelanggan, periode, total tampil benar |
| 10 | Cek tagihan BPJS | Total dari `total_tagihan`, detail ditampilkan aman |
| 11 | Cek tagihan internet | Total & periode tampil |
| 12 | Bayar tagihan dengan `reff_id` sama | Request diterima, status diproses |
| 13 | Double tap bayar | Hanya satu request terkirim |
| 14 | API key salah | Pesan ramah, tidak ada kebocoran key |
| 15 | Nomor pelanggan salah | Pesan "tidak ditemukan", bisa ulangi |
| 16 | Timeout/5xx | Status `unknown`, tidak ada klaim sukses |
| 17 | `/status <reff_id>` milik user lain | Ditolak |

---

## 9. Batasan & Rencana Lanjutan

Fitur berikut disebut di navigasi resmi, tetapi detailnya tidak dilampirkan. Semua parameternya **[BELUM TERDOKUMENTASI]** dan tidak boleh ditebak:

| Fitur | Status | Manfaat untuk bot |
|---|---|---|
| Deposit — metode, create, cancel, status, instant | **[BELUM TERDOKUMENTASI]** | Isi saldo otomatis; bot bisa menjual tanpa saldo manual |
| Transfer — list bank, cek rekening, create, status | **[BELUM TERDOKUMENTASI]** | Validasi nama pemilik rekening dan pencairan otomatis |
| Webhook | **[BELUM TERDOKUMENTASI]** | Notifikasi status real-time, pengganti polling; lebih hemat request |
| Get Profile | **[BELUM TERDOKUMENTASI]** | Cek saldo & profil akun dari panel admin |

Sebelum mengimplementasikan fitur di atas, minta dokumentasi resminya (parameter, field respons, signature webhook, dan aturan idempotensi). Khusus webhook, signature dan skema verifikasi wajib diketahui agar tidak menerima notifikasi palsu.

Asumsi yang dipakai dokumen ini, ditandai eksplisit:

1. Panjang maksimum `reff_id` tidak dibatasi (dijaga < 32 karakter).
2. Status pascabayar bisa dipantau lewat `/transaksi/status` bila `id` tersedia.
3. `data.status` adalah field status yang benar, sesuai contoh JSON.
4. Harga prabayar dibaca dari `data[].price` (string) dan dikonversi ke integer sebelum perbandingan `limit_price`.

---

## Urutan Call API untuk Satu Transaksi Sukses

1. `POST /layanan/price_list` (`type=prabayar`) → pilih `code` dengan `status=available`.
2. Buat `reff_id` unik, simpan sebagai baris baru di database.
3. `POST /transaksi/create` (`code`, `reff_id`, `target`, `limit_price`) → simpan `data.id`, status `pending`.
4. Beri tahu pengguna bahwa transaksi diproses.
5. `POST /transaksi/status` (`id`, `type=prabayar`) berulang dengan jeda naik.
6. Saat `data.status=success` → simpan `sn`, kirim ke pemilik `chat_id`.
7. Saat `data.status=failed` → simpan alasan, kirim pesan gagal tanpa `sn`.
8. Bila tetap `pending` sampai batas waktu → tandai `unknown`, arahkan ke `/status <reff_id>`.

Untuk pascabayar, langkah 1 memakai `type=pascabayar`, lalu `POST /transaksi/tagihan`, konfirmasi pengguna, dan `POST /transaksi/tagihan/bayar` dengan **`reff_id` yang sama**, sebelum polling status.

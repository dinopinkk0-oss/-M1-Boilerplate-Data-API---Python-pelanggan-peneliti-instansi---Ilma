# Tugas 3 — Data Analyst (Python) | HI Spatial Geo API

Boilerplate satu file (`main.py`) untuk:

1. memilih dan **mengunci satu rilis** dari `/releases`;
2. menelusuri **seluruh kecamatan dan desa/kelurahan** di bawah satu kabupaten/kota
   memakai `/regions` per tingkat (`parent` hanya menyaring anak langsung);
3. membuat **ringkasan jumlah unit per level/type** dan persentase `has_boundary`,
   serta menulis **tabel seluruh unit wilayah** (`wilayah.csv`);
4. melakukan **reverse geocoding massal** dari CSV (`id,lat,lon`) memakai `/locate`;
5. menulis **CSV, GeoJSON, ringkasan JSON, grafik HTML, dan peta HTML**;
6. mencatat titik yang gagal (mis. di laut) tanpa menghentikan proses.

Hasil contoh memakai rilis **2027.Q1** dan **Kota Yogyakarta (`34.71`)**.

![Hasil terminal](docs/hasil_terminal.png)

![Grafik kelengkapan polygon](docs/grafik_kelengkapan.png)

Visual interaktif:

- [`outputs/grafik_kelengkapan.html`](outputs/grafik_kelengkapan.html)
- [`outputs/peta_lokasi.html`](outputs/peta_lokasi.html)

## Hasil eksekusi contoh

| Item | Nilai |
|---|---|
| Rilis | `2027.Q1` (2026-12-22) |
| Kabupaten/kota | `34.71` Kota Yogyakarta |
| Unit wilayah | 1 kota + 14 kecamatan + 45 desa/kelurahan = **60** |
| Unit punya polygon | **60/60 (100%)** pada contoh ini |
| Titik input | **60** baris (`input_lokasi.csv`) |
| Titik output | **60** baris (sama dengan input) |
| Berhasil di-locate | **56** |
| Gagal / di luar cakupan | **4** (`outside_coverage`, tetap tercatat) |
| Status batas kabupaten | `indicative` |
| Status batas titik | `indicative` (titik berhasil); `di luar cakupan` (titik gagal) |
| Request jaringan eksekusi pertama | 77 |
| Retry 429 | 0 |

Empat titik yang gagal adalah titik contoh di pesisir/laut (`id` 21, 22, 59, 60).
Barisnya tetap ada di CSV/GeoJSON dengan `error_code = outside_coverage`.

> Screenshot terminal di atas diambil dari **eksekusi ulang**: 77 cache hit dan
> 0 request jaringan. Eksekusi pertama memakai 77 request jaringan (tetap di
> bawah batas 30 request/menit karena jeda 2,05 detik).

## Cara menjalankan (≤ 5 menit dari clone)

Prasyarat: Python 3.12+ dan [uv](https://docs.astral.sh/uv/). Sebelum menjalankan,
daftar di dashboard HI Spatial, verifikasi email, lalu buat API key. API key hanya
ditampilkan sekali; langsung simpan ke `.env`.

```bash
git clone https://github.com/dinopinkk0-oss/-M1-Boilerplate-Data-API---Python-pelanggan-peneliti-instansi---Ilma.git
cd ./-M1-Boilerplate-Data-API---Python-pelanggan-peneliti-instansi---Ilma

# 1. Pasang dependency
uv sync

# 2. Siapkan .env (API key dari dashboard; hanya ditampilkan sekali)
cp .env.example .env
# edit .env lalu isi HISPATIAL_API_KEY
# HISPATIAL_BASE_URL sudah diarahkan ke https://sandbox-api.hispatial.id/v1

# 3. Jalankan
uv run main.py --input input_lokasi.csv --kabupaten 34.71
```

Eksekusi pertama memerlukan sekitar **3 menit** karena program menjaga laju
≈29 request/menit (batas 30/menit). Eksekusi berikutnya memakai cache dan selesai
dalam hitungan detik. Untuk mengunci rilis secara eksplisit:

```bash
uv run main.py --release 2027.Q1 --kabupaten 34.71
```

`HISPATIAL_BASE_URL` sebaiknya berakhiran `/v1` (sesuai kontrak). Kalau lupa,
klien menambahkan `/v1` otomatis dan mencatat peringatan di log.

Opsi lain: `--no-cache`, `--refresh-cache`, `--min-interval`, `--max-retries`,
`--retry-wait`, `--timeout`, `--log-level`. Lihat `uv run main.py --help`.

### Konfigurasi `.env`

```dotenv
HISPATIAL_BASE_URL=https://sandbox-api.hispatial.id/v1
HISPATIAL_API_KEY=isi_api_key_di_sini
```

Nilai opsional: `HISPATIAL_TIMEOUT`, `HISPATIAL_MAX_RETRIES`,
`HISPATIAL_MIN_INTERVAL`, `HISPATIAL_RETRY_WAIT`, `HISPATIAL_RELEASE`.

`.env` sudah masuk `.gitignore`. Kode tidak pernah menulis API key ke log,
output, atau pesan error. `.env.example` hanya berisi placeholder.

## Endpoint yang dipakai

Kontrak acuan: [`docs/openapi.json`](docs/openapi.json) — HI Spatial Geo API
**v0.3.0** (8 path). Kontrak live juga tersedia di
`https://sandbox-api.hispatial.id/openapi.json`. Path di bawah ini persis seperti
kontrak (berawalan `/v1`); `HISPATIAL_BASE_URL` sudah memuat `/v1`, dan klien
menambahkan `/v1` otomatis bila belum ada.

| Endpoint (sesuai openapi.json) | Parameter | Fungsi |
|---|---|---|
| `GET /v1/releases` | — | Memilih rilis; diambil `version` + `released_at` |
| `GET /v1/regions/{code}` | `release` | Detail kabupaten/kota, `centroid`, `bbox`, `has_boundary` |
| `GET /v1/regions` | `level=3&parent=34.71&page=&limit=500&release=` | Semua kecamatan |
| `GET /v1/regions` | `level=4&parent=<kecamatan>&page=&limit=500&release=` | Semua desa/kelurahan per kecamatan |
| `GET /v1/regions/{code}/boundary` | `release` | Hanya dipanggil setelah `has_boundary = true`; mengambil `boundary_status` |
| `GET /v1/locate` | `lat`, `lon`, `release` | Reverse geocoding 60 titik, satu per satu |

Endpoint yang **tersedia di kontrak tetapi tidak dipakai**:

- `GET /v1/regions/{code}/children` — alternatif untuk anak langsung; tidak dipakai
  karena di kontrak tidak punya `pagination`, sedangkan tugas meminta penelusuran
  `/v1/regions` per tingkat.
- `GET /v1/boundaries` — tidak perlu menarik semua polygon secara massal.
- `GET /v1/search` — tidak perlu pencarian berdasarkan nama.

Endpoint lama `/v1/wilayah/*`, parameter `?geometry=`, `/elevation`, dan
`/poi/nearby` **tidak ada** di kontrak v0.3.0 dan tidak dipakai.

## Output

```
outputs/
├── output_lokasi.csv          # 60 baris; kode & nama level 0-4, status batas, rilis
├── wilayah.csv                # tabel 60 unit: level, kode, nama, tipe, induk, has_boundary
├── output_lokasi.geojson      # 60 Feature; attribution/disclaimer di level atas
├── ringkasan_wilayah.json     # jumlah per level/type, % has_boundary, per kecamatan
├── metadata.json              # rilis, openapi_version, attribution, disclaimer, cek baris, SHA-256
├── grafik_kelengkapan.html    # grafik % polygon per kecamatan (interaktif)
└── peta_lokasi.html           # peta titik berhasil/gagal + popup level 0-4

docs/
├── hasil_terminal.txt/.png    # tangkapan layar hasil terminal
├── grafik_kelengkapan.png     # tangkapan layar grafik
└── openapi.json               # kontrak API yang dipakai
```

Kolom penting `output_lokasi.csv`:

- `id, lat, lon`
- `level0_code/name/type` … `level4_code/name/type`
- `matched_level`, `boundary_status`, `release`
- `status` (`ok`/`gagal`), `error_code`, `error_message`
- `attribution`, `disclaimer` (diulang per baris agar CSV tetap mandiri)

Setiap output yang menampilkan data menyertakan `meta.attribution`,
`meta.disclaimer`, dan status batas:

- terminal: blok **ATRIBUSI, DISCLAIMER, DAN STATUS BATAS**;
- CSV: kolom `boundary_status`, `attribution`, `disclaimer`;
- GeoJSON: field level atas + properti tiap fitur;
- HTML: footer grafik/peta;
- `metadata.json`: field `attribution`, `disclaimer`, `boundary_status_*`.

## Asumsi bentuk respons (sandbox v0.3.0, rilis 2027.Q1)

- Respons sukses memuat `data` dan `meta`. `meta.attribution` berupa array,
  `meta.disclaimer` berupa string, dan `meta.request_id` unik per request.
- `/v1/regions` mengembalikan `data` (array) + `pagination` (`page`, `limit`, `total`).
  `parent` hanya menyaring anak langsung, sehingga desa ditelusuri per kecamatan.
- `/v1/locate` mengembalikan `data.point`, `matched_level`, `boundary_status`, dan
  `hierarchy` level 0–4. Titik di luar cakupan mengembalikan **HTTP 404**
  `error.code = outside_coverage` (bukan HTTP 200 `data: null`).
- `/v1/regions/{code}/boundary` mengembalikan GeoJSON Feature; status batas ada di
  `data.properties.quality.boundary_status` (`final`/`indicative`). Endpoint ini
  hanya dipanggil untuk kabupaten/kota yang `has_boundary = true`.
- Sandbox tidak mengirim header `X-RateLimit-*`, `X-Data-Version`, atau
  `Retry-After` pada pengamatan ini. Klien tetap membacanya bila ada.
- Kode wilayah tidak ditemukan / parameter salah menghasilkan HTTP 400
  `invalid_params`; API key salah menghasilkan HTTP 401 `invalid_key`.

## Kuota, 429, dan cache

- Batas resmi: **30 request/menit** dan **5.000 request/bulan** per API key.
- Klien menjaga jeda minimum **2,05 detik** antar-request (≈29 request/menit).
- Bila tetap menerima **429**, klien menunggu `Retry-After`; jika header tidak
  ada, menunggu 60 detik, lalu mengulang (default maksimal 5 percobaan).
- Setiap respons sukses dan 4xx (kecuali 401) disimpan di `.cache_hispatial/`
  berdasarkan `base_url + path + params`. Menjalankan ulang tidak mengulang
  request yang sama.
- Titik dengan koordinat duplikat hanya di-locate sekali dalam satu eksekusi.
- Pagination memakai `limit=500` (batas maksimum `/regions`).

## Determinisme

Rilis dikunci (`release` dikirim ke semua request), data wilayah diurutkan
berdasarkan kode, urutan baris CSV mengikuti urutan input, dan cache membuat
request yang sama tidak diulang. Dua eksekusi dengan rilis yang sama menghasilkan
angka dan berkas data yang identik:

| Berkas | SHA-256 |
|---|---|
| `output_lokasi.csv` | `239f1064253aae9cd3d987078f14364c89a66cfec76d1cb972b1ae29e7be2205` |
| `wilayah.csv` | `b4a6be6d31c4c5319a839891efeefb80b23813386394005ccdf6402e3b8a2b10` |
| `output_lokasi.geojson` | `536f3792c47c9ec49d6c220e145d7e0cbcdf8bfae159690a90a0f02f5b44d570` |
| `ringkasan_wilayah.json` | `cc728ae0cef841228de726e82e16d0eeac5baceb63c6a0c79118d04003f0b02b` |

Catatan: HTML peta memakai ID internal Leaflet yang dibuat acak oleh `folium`,
jadi byte HTML peta bisa berbeda antar-jalankan; angka dan berkas data tetap sama.

## Jawaban pertanyaan pemahaman

**1. Apa beda `/locate`, `/search`, dan `/regions`?**

- `/locate` adalah **reverse geocoding**: masukannya koordinat (`lat`, `lon`),
  keluarannya wilayah yang memuat titik itu (`matched_level`, `hierarchy` level
  0–4, dan `boundary_status`). Dipakai untuk memberi kode wilayah pada daftar
  koordinat.
- `/search` adalah **pencarian wilayah berdasarkan nama** (`q`, opsional `level`),
  keluarannya daftar wilayah yang namanya cocok.
- `/regions` adalah **enumerasi wilayah berdasarkan struktur** (`level`, `parent`,
  `page`, `limit`), sedangkan `/regions/{code}` mengambil detail satu wilayah.
  Dipakai untuk menelusuri semua kecamatan/desa di bawah satu kabupaten/kota.

**2. Mengapa `code` harus selalu dibaca bersama versi rilis?**

Karena `code`, nama, dan batas wilayah adalah bagian dari **snapshot rilis**
tertentu. Kode yang sama bisa berubah makna atau atributnya antar-rilis (pemekaran,
koreksi kode, perubahan polygon), sehingga kode tanpa versi tidak bisa
direproduksi atau dibandingkan. Program mengambil `version` dari `/v1/releases`,
mengirimnya sebagai `release` ke semua request, dan menuliskannya di setiap baris
CSV/GeoJSON, `ringkasan_wilayah.json`, serta `metadata.json`.

**3. Mengapa `/locate` bisa berhenti di `matched_level: 3`?**

`matched_level` adalah **level terdalam yang berhasil dicocokkan**, bukan jaminan
selalu level 4. Titik bisa berhenti di kecamatan (level 3) bila desa/kelurahan di
area itu belum punya polygon (`has_boundary = false`) atau titik berada di bagian
kecamatan yang tidak tercakup polygon desa. Program tetap menulis level 0–3 dan
membiarkan kolom level 4 kosong untuk titik tersebut.

**4. Apa beda error `boundary_unavailable`, `outside_coverage`, dan `not_found`?**

Ketiganya bisa berstatus HTTP 404, tetapi artinya berbeda:

- `boundary_unavailable` — wilayahnya **ada**, tetapi polygon/batasnya tidak
  tersedia di rilis itu (mis. `has_boundary = false`). Wilayah tetap valid; cukup
  lewati permintaan boundary.
- `outside_coverage` — **koordinat** tidak berada di area yang dicakup rilis (mis.
  di laut atau di luar wilayah data). Ini error per titik pada `/locate`; baris
  tetap dicatat sebagai `gagal` dan proses lanjut.
- `not_found` — **resource/kode** yang diminta tidak ada di rilis tersebut,
  biasanya karena kode salah. Ini menandakan masalah input, bukan kualitas batas.

## Struktur proyek

```
main.py                 # seluruh program (klien, pagination, 429, tabel, output)
input_lokasi.csv        # 60 titik contoh (id, lat, lon), termasuk 2 titik laut
.env.example            # contoh konfigurasi tanpa API key
pyproject.toml          # dependency: requests, python-dotenv, folium
uv.lock
outputs/                # hasil contoh yang ikut di-commit
docs/                   # screenshot, grafik, openapi.json
README.md
```

## Catatan & batasan

- Data sandbox rilis **2027.Q1** adalah data wilayah nyata dari
  `cahyadsn/wilayah` + `cahyadsn/wilayah_boundaries`; polygon bersifat
  **indicative**, bukan referensi legal.
- Contoh ini memilih Kota Yogyakarta karena semua unitnya punya polygon
  (100%). Untuk kabupaten/kota lain, grafik akan menunjukkan variasi
  `has_boundary`.
- Wilayah dengan `has_boundary = false` tetap dihitung di ringkasan (`wilayah.csv`,
  tabel per level/type) tetapi **tidak** diminta boundary-nya. Untuk melihat variasi
  kelengkapan, jalankan dengan kabupaten/kota lain, misalnya
  `uv run main.py --kabupaten <kode>`.
- `main.py` tidak memakai endpoint elevasi/POI karena keduanya tidak termasuk
  Tugas 3 dan tidak ada di kontrak v0.3.0.
- Jalankan `uv run main.py --help` untuk daftar opsi lengkap.

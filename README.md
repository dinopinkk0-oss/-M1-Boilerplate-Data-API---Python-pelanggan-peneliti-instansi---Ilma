# Tugas 3 — Data Analyst (Python) | HI Spatial Geo API

Boilerplate satu file (`main.py`) untuk:

1. memilih dan **mengunci satu rilis** dari `/releases`;
2. menelusuri **seluruh kecamatan dan desa/kelurahan** di bawah satu kabupaten/kota
   memakai `/regions` per tingkat (`parent` hanya menyaring anak langsung);
3. membuat **ringkasan jumlah unit per level/type** dan persentase `has_boundary`;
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

Kontrak acuan: [`docs/openapi.json`](docs/openapi.json) (HI Spatial Geo API v0.3.0).

| Endpoint | Parameter | Fungsi |
|---|---|---|
| `GET /releases` | — | Memilih rilis; diambil `version` + `released_at` |
| `GET /regions/34.71` | `release` | Detail kabupaten/kota, centroid, `has_boundary` |
| `GET /regions` | `level=3&parent=34.71&page=&limit=500&release=` | Semua kecamatan |
| `GET /regions` | `level=4&parent=<kecamatan>&page=&limit=500&release=` | Semua desa/kelurahan per kecamatan |
| `GET /regions/34.71/boundary` | `release` | Hanya dipanggil setelah `has_boundary = true`; mengambil `boundary_status` |
| `GET /locate` | `lat&lon&release` | Reverse geocoding 60 titik, satu per satu |

Tidak dipakai: `/v1/wilayah/*`, parameter `?geometry=`, `/elevation`,
`/poi/nearby`. Tugas ini tidak membutuhkan elevasi/POI, dan endpoint lama
dilarang oleh aturan tugas.

## Output

```
outputs/
├── output_lokasi.csv          # 60 baris; kode & nama level 0-4, status batas, rilis
├── output_lokasi.geojson      # 60 Feature; attribution/disclaimer di level atas
├── ringkasan_wilayah.json     # jumlah per level/type, % has_boundary, per kecamatan
├── metadata.json              # rilis, attribution, disclaimer, cek baris, SHA-256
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
  `meta.disclaimer` berupa string.
- `/regions` mengembalikan `data` (array) + `pagination` (`page`, `limit`, `total`).
  `parent` hanya menyaring anak langsung, sehingga desa ditelusuri per kecamatan.
- `/locate` mengembalikan `data.point`, `matched_level`, `boundary_status`, dan
  `hierarchy` level 0–4. Titik di luar cakupan mengembalikan **HTTP 404**
  `error.code = outside_coverage` (bukan HTTP 200 `data: null`).
- `/regions/{code}/boundary` mengembalikan GeoJSON Feature; status batas ada di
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
| `output_lokasi.geojson` | `536f3792c47c9ec49d6c220e145d7e0cbcdf8bfae159690a90a0f02f5b44d570` |
| `ringkasan_wilayah.json` | `b10583dc2d3e3ba7cfaefb136fefac926d6ea21b097c11ff03fcbd64d202e15b` |

Catatan: HTML peta memakai ID internal Leaflet yang dibuat acak oleh `folium`,
jadi byte HTML peta bisa berbeda antar-jalankan; angka dan berkas data tetap sama.

## Jawaban pertanyaan pemahaman

**1. Mengapa penelusuran harus per tingkat?**
`parent` pada `/regions` hanya mengembalikan **anak langsung**. Desa/kelurahan
bukan anak langsung kabupaten/kota, melainkan anak kecamatan. Jadi urutannya:
kabupaten/kota → kecamatan (`level=3`) → desa/kelurahan (`level=4`).

**2. Mengapa rilis harus dikunci?**
Agar seluruh proses memakai versi data yang sama. `version` diambil dari
`/releases`, lalu dikirim sebagai `release` ke `/regions` dan `/locate`. Klien juga
memeriksa `meta.release` pada setiap respons; jika berbeda, proses dihentikan.
Dengan begitu hasil bisa direproduksi dan dibandingkan antar-waktu.

**3. Bagaimana 429 dan kuota ditangani?**
Program menjaga laju ~29 request/menit. Jika 429 tetap terjadi, klien membaca
`Retry-After`, menunggu, lalu mengulang. Bila header tidak ada, fallback 60 detik.
Cache dan deduplikasi koordinat mengurangi request yang tidak perlu.

**4. Apa beda `has_boundary` dan `boundary_status`?**
`has_boundary` menandakan apakah unit wilayah punya polygon. `boundary_status`
menunjukkan kualitas batas (`final` atau `indicative`). Program memeriksa
`has_boundary` dulu; boundary hanya diminta untuk unit yang benar-benar punya
polygon. Pada rilis ini status batas yang diamati adalah `indicative`.

**5. Bagaimana titik gagal diperlakukan?**
Titik di luar cakupan (mis. laut) tetap ditulis sebagai satu baris dengan
`status = gagal`, `error_code`, dan `error_message`. Proses lanjut ke titik
berikutnya. Jumlah baris output selalu sama dengan jumlah baris input (60 = 60).

**6. Mengapa tidak memakai `/v1/wilayah/*` atau `?geometry=`?**
Aturan tugas melarang endpoint lama tersebut. Kontrak v0.3.0 memakai `/regions`,
`/locate`, `/releases`, dan `/regions/{code}/boundary`.

**7. Bagaimana hasil dijamin sama saat dijalankan ulang?**
Rilis dikunci, data diurutkan berdasarkan kode, urutan CSV mengikuti input,
tidak ada timestamp di berkas data, dan cache mencegah request berulang. Tiga
berkas data utama memiliki SHA-256 yang sama pada dua eksekusi.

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
- `main.py` tidak memakai endpoint elevasi/POI karena keduanya tidak termasuk
  Tugas 3 dan tidak ada di kontrak v0.3.0.
- Jalankan `uv run main.py --help` untuk daftar opsi lengkap.

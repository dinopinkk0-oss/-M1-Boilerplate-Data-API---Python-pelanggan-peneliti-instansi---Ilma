# geospatial-api-client

Boilerplate Python untuk memperkaya file CSV berisi titik lokasi (`id, lat, lng`)
dengan data wilayah administratif dan elevasi dari Geospatial API. Proyek ini
juga menyertakan client HTTP kecil dan pengujian pytest untuk kontrak API v1.

## Prasyarat

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)

## Menjalankan dari clone (≤ 5 menit)

```bash
git clone <URL-REPOSITORI>
cd geospatial-api-client

# 1. Pasang dependensi (termasuk dev dependency pytest)
uv sync

# 2. Siapkan konfigurasi; minta URL & API key sandbox ke mentor lewat private chat
cp .env.example .env
# lalu isi:
# SANDBOX_BASE_URL=https://...
# API_KEY=...

# 3. Jalankan pengujian
uv run pytest

# 4. Jalankan CLI pada contoh input.csv
uv run geospatial-api-client
# Output default: output.csv dan output.geojson
```

Alternatif tanpa entry point script:

```bash
uv run python -m geospatial_api_client.cli --input input.csv \
  --output-csv output.csv --output-geojson output.geojson
```

`.env` sudah masuk `.gitignore`; jangan pernah meng-commit API key. `.env.example`
hanya berisi nama variabel kosong.

## Penggunaan CLI

```bash
uv run geospatial-api-client \
  --input input.csv \
  --output-csv output.csv \
  --output-geojson output.geojson
```

Format `input.csv`:

```csv
id,lat,lng
1,-7.81892,110.3739
```

Alur yang dilakukan CLI:

1. Membaca `input.csv` (`id`, `lat`, `lng`).
2. Memanggil `GET /reverse?lat=&lng=` per baris untuk provinsi, kabupaten/kota,
   dan kecamatan (desa mengikuti respons API, saat ini `null`).
3. Mengirim koordinat ke `GET /elevation?points=` per batch maksimal 100 titik.
4. Menulis `output.csv` dan `output.geojson` (FeatureCollection GeoJSON).
5. Menyertakan `attribution` dari respons API pada kolom CSV, properti fitur,
   dan field `attribution` di level atas GeoJSON.

Kolom `output.csv`:

`id, lat, lng, provinsi_kode, provinsi_nama, kabupaten_kode, kabupaten_nama,
kecamatan_kode, kecamatan_nama, desa_kode, desa_nama, elevasi, alasan, attribution`

Jika koordinat berada di laut/luar Indonesia, `data` bernilai `null` dan
`meta.alasan` ditulis ke kolom `alasan`. Jika request gagal (HTTP/network error),
baris tetap ditulis dengan kolom terkait kosong dan alasan kegagalan.

### Penanganan rate limit (429) dan kuota

Client membaca header `X-RateLimit-Limit`, `X-RateLimit-Remaining`, dan
`X-Data-Version` dari setiap respons lalu mencatatnya lewat logging. Untuk HTTP
429, client menunggu sesuai header `Retry-After` bila ada, atau memakai
exponential backoff (`1s, 2s, 4s`) hingga 3 kali percobaan ulang
(`max_retries=3`). Setelah habis, request mengembalikan `None` dan error dicatat.

## Penggunaan client sebagai library

```python
from geospatial_client import GeospatialAPIClient

with GeospatialAPIClient() as client:  # membaca .env
    hasil = client.reverse_geocode(-7.3167, 110.1747)
    print(client.last_rate_limit)
```

Konfigurasi juga bisa diberikan langsung (berguna untuk test):

```python
client = GeospatialAPIClient(base_url="https://...", api_key="...")
```

Fungsi per endpoint:

- `get_wilayah(level=None, parent=None, page=1, limit=100)` — limit 1–500
- `get_wilayah_detail(kode, include=None)` — mis. `include="geometry"`
- `search_wilayah(q, level=None, limit=100)` — `q` minimal 3 karakter
- `reverse_geocode(lat, lng)`
- `get_nearby_poi(lat, lng, radius=1000, kategori=None, limit=20)` — radius
  1–5000 m, limit 1–100
- `get_elevation(lat=None, lng=None, points=None)` — `points` maksimal 100
- `get_dataset_metadata()`

Semua method mengembalikan dict JSON respons, atau `None` jika terjadi error
HTTP/koneksi. Parameter bernilai `None` tidak dikirim ke API.

## Asumsi terhadap kontrak API

Kontrak hanya merinci bentuk respons `/reverse` dan format error. Asumsi yang
dipakai:

- Respons sukses berbentuk `{ data, meta, attribution }`, error
  `{ error: { code, message } }`.
- Error HTTP (400, 401, 404, 429, 5xx) atau kegagalan koneksi dicatat lalu
  method mengembalikan `None`.
- Bentuk respons `/wilayah`, `/wilayah/{kode}`, `/wilayah/search`,
  `/poi/nearby`, `/elevation`, dan `/meta/datasets` belum dirinci.
- Untuk `/elevation` dengan `points`, CLI mengasumsikan `data` berupa list yang
  urutannya sama dengan daftar `points`; ekstraktor juga menerima list angka,
  dict `{elevation|elevasi|elevation_m|value}`, atau list bersarang pada
  `results`/`points`/`items`.
- **Format encoding parameter `points` (mis. JSON string, daftar koordinat,
  atau format lain) belum dikonfirmasi ke mentor.** Client saat ini meneruskan
  nilai `points` apa adanya ke parameter query sesuai implementasi yang sudah
  ada, tanpa mengarang format baru. CLI sudah membagi batch per 100 titik, tetapi
  pemanggilan nyata ke `/elevation` perlu diverifikasi setelah format
  dikonfirmasi.

## Catatan status sandbox

Saat pengembangan, `SANDBOX_BASE_URL` di `.env` menunjuk ke layanan yang bukan
Geospatial API (semua endpoint kontrak mengembalikan HTTP 404, sementara
`/v1/models` mengembalikan daftar model LLM). Karena itu pengujian berjalan
dengan mock dan belum ada verifikasi end-to-end ke sandbox. Detailnya dicatat
di `FEEDBACK.md`. Perbarui `.env` bila mentor memberikan URL sandbox yang benar.

## Pengujian

```bash
uv run pytest
```

Test mencakup validasi parameter, pemanggilan tiap endpoint, respons sukses,
titik di laut (`data: null` + `meta.alasan`), error 400/401/404, kegagalan
koneksi, retry 429 dengan jeda, batas percobaan ulang, CLI (batch 100 titik,
output CSV/GeoJSON, attribution), dan context manager.

## Struktur proyek

```
src/geospatial_client/       # client HTTP (GeospatialAPIClient)
src/geospatial_api_client/   # CLI (entry point geospatial-api-client)
tests/                       # pytest
input.csv                    # contoh 24 titik
```

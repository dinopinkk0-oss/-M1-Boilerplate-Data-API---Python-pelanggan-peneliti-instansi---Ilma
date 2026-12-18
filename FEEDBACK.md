# Feedback Pelanggan — Geospatial API (rancangan v1)

Catatan dari sudut pandang pelanggan yang hanya memegang API key, `.env`, dan
kontrak API v1.

1. **Sandbox URL yang diberikan tidak mengarah ke Geospatial API.**
   `SANDBOX_BASE_URL` di `.env` (`https://router.ariaseta.com/v1`) mengembalikan
   HTTP 404 dengan body kosong untuk semua endpoint kontrak (`/meta/datasets`,
   `/wilayah`, `/reverse`, `/elevation`, `/poi/nearby`). Halaman root justru
   berupa aplikasi web, dan `/v1/models` mengembalikan daftar model LLM. Mohon
   konfirmasi URL sandbox yang benar. Akibatnya pengujian end-to-end belum bisa
   dilakukan dan `output.csv`/`output.geojson` belum bisa diverifikasi terhadap
   data nyata.

2. **Format parameter `points` untuk `/elevation` tidak dijelaskan.**
   Kontrak hanya menyebut `GET /elevation?lat=&lng= atau points=` dan maksimal
   100 titik. Tidak dijelaskan apakah `points` berupa JSON array, pasangan
   `lat,lng;lat,lng`, parameter berulang, atau format lain. Ini blocker untuk
   fitur batch elevasi. Saat ini kode tidak mengarang format baru dan menunggu
   konfirmasi mentor.

3. **Bentuk respons mayoritas endpoint belum dirinci.**
   Hanya `/reverse` yang punya contoh lengkap. Untuk `/wilayah`,
   `/wilayah/{kode}`, `/wilayah/search`, `/poi/nearby`, `/elevation`, dan
   `/meta/datasets` tidak ada contoh `data`, bentuk paginasi (`meta`), maupun
   nama field. Pelanggan harus menebak cara membaca elevasi dan daftar POI.

4. **Status error untuk "kode tidak ada" tidak konsisten dengan daftar error.**
   Kontrak menyebut error memakai HTTP 400, 401, 429, atau 5xx, tetapi tugas
   pengujian meminta kasus "kode tidak ada". Tidak jelas apakah kode wilayah
   yang tidak ditemukan menghasilkan 400, 404, atau 200 dengan `data: null`,
   dan bagaimana bentuk `error.code`-nya.

5. **Nilai `meta.alasan` untuk titik di laut/luar Indonesia tidak didaftar.**
   Kontrak hanya menyebut "alasan di meta.alasan" tanpa daftar nilai yang
   mungkin (enum) atau contoh teks. Pelanggan sulit membedakan "di luar
   Indonesia", "di laut", dan "data tidak tersedia" secara programatik.

6. **Perilaku rate limit tidak dirinci.**
   Header `X-RateLimit-Limit` dan `X-RateLimit-Remaining` disebutkan, tetapi
   tidak ada informasi satuan (per menit/per hari), apakah header `Retry-After`
   dikirim saat 429, dan apakah kuota dihitung per API key atau per IP. Ini
   memengaruhi strategi retry dan jeda batch.

7. **Detail error dan format `X-Data-Version` belum ada contoh.**
   Kontrak menyebut `{ error: { code, message } }` tanpa daftar kode error,
   contoh pesan, atau apakah ada detail field yang salah. Format nilai
   `X-Data-Version` vs `meta.versi_data` juga tidak dijelaskan apakah selalu
   sama.

8. **Tidak ada spesifikasi mesin (OpenAPI/Postman) atau contoh untuk `/elevation`.**
   Pelanggan hanya bisa membaca dokumen naratif. Menyediakan `openapi.json`
   atau contoh curl untuk setiap endpoint akan mengurangi tebakan saat
   implementasi dan pengujian.

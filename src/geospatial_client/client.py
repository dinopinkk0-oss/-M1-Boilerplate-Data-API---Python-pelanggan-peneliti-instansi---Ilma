import logging
import os
import time

import httpx
from dotenv import load_dotenv

logger = logging.getLogger(__name__)


class GeospatialAPIClient:
    """Client untuk mengakses Geospatial API."""

    def __init__(
        self,
        base_url=None,
        api_key=None,
        timeout=30.0,
        max_retries=3,
        retry_backoff=1.0,
    ):
        if base_url is None or api_key is None:
            load_dotenv()

        resolved_base_url = (
            base_url if base_url is not None else os.getenv("SANDBOX_BASE_URL", "")
        ).rstrip("/")
        resolved_api_key = (
            api_key if api_key is not None else os.getenv("API_KEY", "")
        )

        if not resolved_base_url:
            raise ValueError("SANDBOX_BASE_URL belum diatur di .env")

        if not resolved_api_key:
            raise ValueError("API_KEY belum diatur di .env")

        self.base_url = resolved_base_url
        self.max_retries = max(0, int(max_retries))
        self.retry_backoff = max(0.0, float(retry_backoff))
        self.last_rate_limit = {
            "limit": None,
            "remaining": None,
            "data_version": None,
        }
        self.client = httpx.Client(
            base_url=self.base_url,
            headers={
                "X-API-Key": resolved_api_key,
                "Accept": "application/json",
            },
            timeout=timeout,
        )

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()

    def _update_rate_limit(self, response):
        self.last_rate_limit = {
            "limit": response.headers.get("X-RateLimit-Limit"),
            "remaining": response.headers.get("X-RateLimit-Remaining"),
            "data_version": response.headers.get("X-Data-Version"),
        }
        return self.last_rate_limit

    def _retry_delay(self, response, attempt):
        retry_after = response.headers.get("Retry-After")
        if retry_after is not None:
            try:
                return max(0.0, float(retry_after))
            except ValueError:
                pass
        return self.retry_backoff * (2 ** attempt)

    def request(self, method, endpoint, params=None):
        """Mengirim HTTP request dan menangani respons API."""

        clean_params = {
            key: value for key, value in (params or {}).items() if value is not None
        }

        for attempt in range(self.max_retries + 1):
            try:
                response = self.client.request(
                    method=method,
                    url=endpoint,
                    params=clean_params or None,
                )
            except httpx.RequestError as error:
                logger.error("Connection Error: %s", error)
                return None

            # Informasi kuota dari header respons
            rate_limit = self._update_rate_limit(response)

            logger.info("HTTP Status: %s", response.status_code)
            logger.info("Rate Limit: %s", rate_limit)

            if response.status_code == 429 and attempt < self.max_retries:
                delay = self._retry_delay(response, attempt)
                logger.warning(
                    "Rate limit tercapai (429). Mencoba lagi dalam %.2f detik "
                    "(percobaan %d/%d).",
                    delay,
                    attempt + 1,
                    self.max_retries,
                )
                time.sleep(delay)
                continue

            try:
                response.raise_for_status()
            except httpx.HTTPStatusError as error:
                logger.error(
                    "HTTP Error: %s - %s",
                    error.response.status_code,
                    error.response.text,
                )
                return None

            try:
                return response.json()
            except ValueError as error:
                logger.error("Response bukan JSON yang valid: %s", error)
                return None

        return None

    def close(self):
        """Menutup koneksi HTTP."""
        self.client.close()

    def get_wilayah(self, level=None, parent=None, page=1, limit=100):
        """Mengambil daftar wilayah administratif."""
        if limit > 500 or limit < 1:
            raise ValueError("Limit wilayah harus antara 1–500")

        params = {
            "level": level,
            "parent": parent,
            "page": page,
            "limit": limit,
        }
        return self.request("GET", "/wilayah", params=params)

    def get_wilayah_detail(self, kode, include=None):
        """Mengambil detail wilayah berdasarkan kode."""
        params = {"include": include}
        return self.request("GET", f"/wilayah/{kode}", params=params)

    def search_wilayah(self, q, level=None, limit=100):
        """Mencari wilayah berdasarkan nama."""
        if len(q.strip()) < 3:
            raise ValueError("Kata pencarian minimal 3 karakter")

        params = {
            "q": q,
            "level": level,
            "limit": limit,
        }
        return self.request("GET", "/wilayah/search", params=params)

    def reverse_geocode(self, lat, lng):
        """Mencari informasi wilayah berdasarkan koordinat."""
        params = {"lat": lat, "lng": lng}
        return self.request("GET", "/reverse", params=params)

    def get_nearby_poi(self, lat, lng, radius=1000, kategori=None, limit=20):
        """Mencari POI di sekitar koordinat."""
        if not 1 <= radius <= 5000:
            raise ValueError("Radius harus antara 1–5000 meter")

        if not 1 <= limit <= 100:
            raise ValueError("Limit POI harus antara 1–100")

        params = {
            "lat": lat,
            "lng": lng,
            "radius": radius,
            "kategori": kategori,
            "limit": limit,
        }
        return self.request("GET", "/poi/nearby", params=params)

    def get_elevation(self, lat=None, lng=None, points=None):
        """Mengambil data elevasi satu atau beberapa titik."""
        if points is not None:
            if not 1 <= len(points) <= 100:
                raise ValueError("Jumlah titik elevation harus 1–100")

            params = {"points": points}
        else:
            if lat is None or lng is None:
                raise ValueError("lat dan lng wajib diisi")

            params = {"lat": lat, "lng": lng}

        return self.request("GET", "/elevation", params=params)

    def get_dataset_metadata(self):
        """Mengambil informasi versi dan lisensi dataset."""
        return self.request("GET", "/meta/datasets")

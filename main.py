#!/usr/bin/env python3
"""Tugas 3 - Data Analyst (Python): boilerplate HI Spatial Geo API.

Program satu file ini:
1. Memilih satu rilis dari /releases dan mengunci rilis itu untuk semua request.
2. Menelusuri seluruh kecamatan dan desa/kelurahan di bawah satu kabupaten/kota
   memakai /regions per tingkat (parent hanya menyaring anak langsung).
3. Membuat ringkasan jumlah unit per level/type dan persentase has_boundary.
4. Melakukan reverse geocoding massal dari CSV (id, lat, lon) memakai /locate.
5. Menulis CSV, GeoJSON, ringkasan JSON, grafik HTML, dan peta HTML.
6. Mencatat titik yang gagal (mis. di laut) tanpa menghentikan proses.

Jalankan:
    uv sync
    cp .env.example .env      # isi HISPATIAL_API_KEY
    uv run main.py --input input_lokasi.csv --kabupaten 34.71
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import logging
import os
import sys
import textwrap
import time
from collections import Counter
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import quote

import requests
from dotenv import load_dotenv

LOGGER = logging.getLogger("hispatial")

OPENAPI_VERSION = "0.3.0"
PER_POINT_LOCATE_ERRORS = frozenset({"outside_coverage", "not_found"})

LEVEL_NAMES = {
    0: "negara",
    1: "provinsi",
    2: "kabupaten/kota",
    3: "kecamatan",
    4: "desa/kelurahan",
}
LEVEL_FIELDS = {
    0: ("level0_code", "level0_name", "level0_type"),
    1: ("level1_code", "level1_name", "level1_type"),
    2: ("level2_code", "level2_name", "level2_type"),
    3: ("level3_code", "level3_name", "level3_type"),
    4: ("level4_code", "level4_name", "level4_type"),
}
CSV_FIELDS = [
    "id",
    "lat",
    "lon",
    *[field for level in range(5) for field in LEVEL_FIELDS[level]],
    "matched_level",
    "boundary_status",
    "release",
    "status",
    "error_code",
    "error_message",
    "attribution",
    "disclaimer",
]


# ---------------------------------------------------------------------------
# Error & cache
# ---------------------------------------------------------------------------


class ApiError(RuntimeError):
    """Kesalahan HTTP/API yang membawa kode error dari body respons."""

    def __init__(
        self,
        status: int | None,
        code: str,
        message: str,
        *,
        body: Any = None,
        meta: Mapping[str, Any] | None = None,
        path: str | None = None,
        params: Mapping[str, Any] | None = None,
    ) -> None:
        self.status = status
        self.code = str(code)
        self.message = str(message)
        self.body = body
        self.meta = dict(meta or {})
        self.path = path
        self.params = dict(params or {})
        super().__init__(f"[{status}] {self.code}: {self.message}")

    @classmethod
    def from_response(
        cls,
        status: int,
        body: Any,
        raw_text: str,
        path: str,
        params: Mapping[str, Any],
    ) -> "ApiError":
        error = body.get("error") if isinstance(body, dict) else None
        meta = body.get("meta") if isinstance(body, dict) else None

        if isinstance(error, dict):
            code = error.get("code") or error.get("name") or f"http_{status}"
            message = error.get("message") or raw_text or f"HTTP {status}"
        elif isinstance(error, str) and error:
            code, message = f"http_{status}", error
        elif isinstance(body, str) and body.strip():
            code, message = f"http_{status}", body.strip()
        else:
            code, message = f"http_{status}", raw_text or f"HTTP {status}"

        return cls(
            status,
            str(code),
            str(message),
            body=body,
            meta=meta if isinstance(meta, dict) else None,
            path=path,
            params=params,
        )


class ResponseCache:
    """Cache JSON di disk supaya request yang sama tidak diulang."""

    def __init__(self, directory: Path | None) -> None:
        self.directory = directory
        if self.directory is not None:
            self.directory.mkdir(parents=True, exist_ok=True)

    @property
    def enabled(self) -> bool:
        return self.directory is not None

    def clear(self) -> None:
        if self.directory is None:
            return
        for path in self.directory.glob("*.json"):
            path.unlink(missing_ok=True)

    def _path(self, key: str) -> Path:
        assert self.directory is not None
        return self.directory / f"{key}.json"

    def get(self, key: str) -> dict[str, Any] | None:
        if self.directory is None:
            return None
        path = self._path(key)
        if not path.exists():
            return None
        try:
            with path.open(encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def put(self, key: str, record: Mapping[str, Any]) -> None:
        if self.directory is None:
            return
        path = self._path(key)
        tmp = path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(record, handle, ensure_ascii=False)
        tmp.replace(path)


def cache_key(base_url: str, path: str, params: Mapping[str, Any]) -> str:
    payload = json.dumps(
        {"base_url": base_url, "path": path, "params": params},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def normalize_base_url(base_url: str) -> str:
    """Pastikan base URL berakhir dengan /v1 sesuai kontrak openapi.json."""
    base_url = (base_url or "").strip().rstrip("/")
    if not base_url:
        raise ValueError("HISPATIAL_BASE_URL belum diatur di .env")
    if not base_url.endswith("/v1"):
        normalized = f"{base_url}/v1"
        LOGGER.warning(
            "HISPATIAL_BASE_URL belum berakhiran /v1; memakai %s sesuai kontrak "
            "openapi.json.",
            normalized,
        )
        return normalized
    return base_url


# ---------------------------------------------------------------------------
# Klien API
# ---------------------------------------------------------------------------


class HispatialClient:
    """Klien kecil untuk HI Spatial Geo API.

    Tanggung jawab: autentikasi X-API-Key, pagination, jeda antar-request,
    penanganan 429 (Retry-After), retry 5xx/jaringan, cache, dan error.
    """

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        timeout: float = 30.0,
        max_retries: int = 5,
        min_interval: float = 2.05,
        retry_wait: float = 60.0,
        cache_dir: Path | None = None,
        session: requests.Session | None = None,
    ) -> None:
        base_url = normalize_base_url(base_url)
        if not (api_key or "").strip():
            raise ValueError("HISPATIAL_API_KEY belum diatur di .env")

        self.base_url = base_url
        self.timeout = max(1.0, float(timeout))
        self.max_retries = max(0, int(max_retries))
        self.min_interval = max(0.0, float(min_interval))
        self.retry_wait = max(1.0, float(retry_wait))
        self.cache = ResponseCache(cache_dir)
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "X-API-Key": api_key.strip(),
                "Accept": "application/json",
                "User-Agent": "hispatial-tugas3/1.0",
            }
        )

        self.expected_release: str | None = None
        self.attributions: list[str] = []
        self.disclaimers: list[str] = []
        self.last_rate_limit: dict[str, str] = {}
        self.request_count = 0
        self.cache_hits = 0
        self.retry_429_count = 0
        self._last_request_at = 0.0

    def __enter__(self) -> "HispatialClient":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    def close(self) -> None:
        self.session.close()

    # -- internal ---------------------------------------------------------

    def _throttle(self) -> None:
        if self.min_interval <= 0:
            return
        elapsed = time.monotonic() - self._last_request_at
        wait = self.min_interval - elapsed
        if wait > 0:
            time.sleep(wait)

    def _mark_request_time(self) -> None:
        self._last_request_at = time.monotonic()

    def _remember_meta(self, meta: Any) -> None:
        if not isinstance(meta, dict):
            return
        attribution = meta.get("attribution")
        if isinstance(attribution, str):
            attribution = [attribution]
        if isinstance(attribution, list):
            for item in attribution:
                text = str(item).strip()
                if text and text not in self.attributions:
                    self.attributions.append(text)
        disclaimer = meta.get("disclaimer")
        if isinstance(disclaimer, str) and disclaimer.strip():
            text = disclaimer.strip()
            if text not in self.disclaimers:
                self.disclaimers.append(text)

    def _update_rate_limit(self, response: requests.Response) -> None:
        for header in ("X-RateLimit-Limit", "X-RateLimit-Remaining", "X-Data-Version"):
            value = response.headers.get(header)
            if value is not None:
                self.last_rate_limit[header] = value

    @staticmethod
    def _parse_body(response: requests.Response) -> Any:
        try:
            return response.json()
        except ValueError:
            text = (response.text or "").strip()
            return text if text else None

    @staticmethod
    def _retry_after_seconds(response: requests.Response) -> float | None:
        value = response.headers.get("Retry-After")
        if not value:
            return None
        try:
            return max(0.0, float(value))
        except ValueError:
            pass
        try:
            moment = parsedate_to_datetime(value)
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            return max(0.0, (moment - datetime.now(timezone.utc)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return None

    @staticmethod
    def _backoff_seconds(attempt: int) -> float:
        return min(30.0, 2.0 * (2**attempt))

    def _release_matches(self, body: Any) -> bool:
        if self.expected_release is None or not isinstance(body, dict):
            return True
        meta = body.get("meta")
        if not isinstance(meta, dict):
            return True
        release = meta.get("release")
        if release is None:
            return True
        return str(release) == self.expected_release

    # -- public -----------------------------------------------------------

    def request(
        self,
        path: str,
        params: Mapping[str, Any] | None = None,
        *,
        use_cache: bool = True,
    ) -> Any:
        clean_params = {
            key: value
            for key, value in (params or {}).items()
            if value is not None and value != ""
        }
        key = cache_key(self.base_url, path, clean_params)

        if use_cache and self.cache.enabled:
            cached = self.cache.get(key)
            if cached is not None:
                self.cache_hits += 1
                status = int(cached.get("status", 200))
                body = cached.get("body")
                if isinstance(body, dict):
                    self._remember_meta(body.get("meta"))
                if status >= 400:
                    raise ApiError.from_response(
                        status, body, "", path, clean_params
                    )
                return body

        last_error: ApiError | None = None
        url = f"{self.base_url}{path}"

        for attempt in range(self.max_retries + 1):
            self._throttle()
            try:
                response = self.session.get(
                    url, params=clean_params or None, timeout=self.timeout
                )
            except requests.RequestException as exc:
                self._mark_request_time()
                last_error = ApiError(
                    None, "network_error", str(exc), path=path, params=clean_params
                )
                LOGGER.warning(
                    "Koneksi gagal (%s). Percobaan %d/%d.",
                    exc.__class__.__name__,
                    attempt + 1,
                    self.max_retries + 1,
                )
            else:
                self._mark_request_time()
                self.request_count += 1
                self._update_rate_limit(response)

                if response.status_code == 429:
                    delay = self._retry_after_seconds(response)
                    if delay is None:
                        delay = self.retry_wait
                    self.retry_429_count += 1
                    LOGGER.warning(
                        "429 rate limit. Menunggu %.1f detik lalu mencoba lagi "
                        "(percobaan %d/%d).",
                        delay,
                        attempt + 1,
                        self.max_retries + 1,
                    )
                    if attempt < self.max_retries:
                        time.sleep(delay)
                        continue
                    body = self._parse_body(response)
                    self._remember_meta(
                        body.get("meta") if isinstance(body, dict) else None
                    )
                    raise ApiError.from_response(
                        429, body, response.text, path, clean_params
                    )

                if 500 <= response.status_code < 600:
                    body = self._parse_body(response)
                    self._remember_meta(
                        body.get("meta") if isinstance(body, dict) else None
                    )
                    last_error = ApiError.from_response(
                        response.status_code, body, response.text, path, clean_params
                    )
                    LOGGER.warning(
                        "HTTP %d. Percobaan %d/%d.",
                        response.status_code,
                        attempt + 1,
                        self.max_retries + 1,
                    )
                else:
                    body = self._parse_body(response)
                    self._remember_meta(
                        body.get("meta") if isinstance(body, dict) else None
                    )

                    if not self._release_matches(body):
                        raise ApiError(
                            response.status_code,
                            "release_mismatch",
                            (
                                "API mengembalikan rilis yang berbeda dari yang "
                                f"dikunci ({self.expected_release})."
                            ),
                            body=body,
                            meta=body.get("meta") if isinstance(body, dict) else None,
                            path=path,
                            params=clean_params,
                        )

                    if response.status_code >= 400:
                        error = ApiError.from_response(
                            response.status_code,
                            body,
                            response.text,
                            path,
                            clean_params,
                        )
                        if self.cache.enabled and response.status_code != 401:
                            self.cache.put(
                                key,
                                {"status": response.status_code, "body": body},
                            )
                        raise error

                    if not isinstance(body, (dict, list)):
                        raise ApiError(
                            response.status_code,
                            "invalid_json",
                            "Respons sukses bukan JSON yang valid.",
                            body=body,
                            path=path,
                            params=clean_params,
                        )

                    if self.cache.enabled:
                        self.cache.put(key, {"status": 200, "body": body})
                    return body

            if attempt < self.max_retries:
                delay = self._backoff_seconds(attempt)
                LOGGER.warning("Mencoba lagi dalam %.1f detik.", delay)
                time.sleep(delay)

        raise last_error or ApiError(
            None, "request_failed", "Request gagal setelah beberapa percobaan."
        )

    def get_releases(self) -> dict[str, Any]:
        return self.request("/releases")

    def get_regions(
        self,
        *,
        level: int | None = None,
        parent: str | None = None,
        page: int = 1,
        limit: int = 100,
        release: str | None = None,
    ) -> dict[str, Any]:
        if page < 1:
            raise ValueError("page minimal 1")
        if not 1 <= limit <= 500:
            raise ValueError("limit harus antara 1 dan 500")
        return self.request(
            "/regions",
            {
                "level": level,
                "parent": parent,
                "page": page,
                "limit": limit,
                "release": release,
            },
        )

    def iter_regions(
        self,
        *,
        level: int | None = None,
        parent: str | None = None,
        release: str | None = None,
        page_size: int = 500,
    ) -> Iterable[dict[str, Any]]:
        page = 1
        seen: set[str] = set()
        while True:
            payload = self.get_regions(
                level=level,
                parent=parent,
                page=page,
                limit=page_size,
                release=release,
            )
            data = payload.get("data") or []
            new_items = 0
            for item in data:
                if not isinstance(item, dict):
                    continue
                code = str(item.get("code") or "")
                if code and code in seen:
                    continue
                if code:
                    seen.add(code)
                new_items += 1
                yield item

            pagination = payload.get("pagination") or {}
            total = pagination.get("total")
            if not data:
                break
            if total is not None:
                try:
                    if page * page_size >= int(total):
                        break
                except (TypeError, ValueError):
                    pass
            if len(data) < page_size or new_items == 0:
                break
            page += 1

    def get_region(self, code: str, *, release: str | None = None) -> dict[str, Any]:
        if not code:
            raise ValueError("Kode wilayah wajib diisi")
        safe_code = quote(str(code), safe=".")
        return self.request(f"/regions/{safe_code}", {"release": release})

    def get_region_boundary(
        self, code: str, *, release: str | None = None
    ) -> dict[str, Any]:
        if not code:
            raise ValueError("Kode wilayah wajib diisi")
        safe_code = quote(str(code), safe=".")
        return self.request(
            f"/regions/{safe_code}/boundary", {"release": release}
        )

    def locate(
        self, lat: float, lon: float, *, release: str | None = None
    ) -> dict[str, Any]:
        if not -90 <= float(lat) <= 90:
            raise ValueError("lat harus berada di antara -90 dan 90")
        if not -180 <= float(lon) <= 180:
            raise ValueError("lon harus berada di antara -180 dan 180")
        return self.request(
            "/locate", {"lat": lat, "lon": lon, "release": release}
        )


# ---------------------------------------------------------------------------
# Konfigurasi & utilitas
# ---------------------------------------------------------------------------


def env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        LOGGER.warning("Nilai %s=%r bukan angka; memakai default %s.", name, raw, default)
        return default


def env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        LOGGER.warning("Nilai %s=%r bukan angka; memakai default %s.", name, raw, default)
        return default


def pick_release(
    client: HispatialClient, requested: str | None
) -> dict[str, Any]:
    payload = client.get_releases()
    releases = payload.get("data") or []
    if not releases:
        raise ApiError(None, "no_release", "Tidak ada rilis pada /releases.")

    by_version: dict[str, dict[str, Any]] = {}
    for item in releases:
        if isinstance(item, dict) and item.get("version"):
            by_version[str(item["version"])] = item

    if requested:
        if requested not in by_version:
            pilihan = ", ".join(sorted(by_version)) or "(kosong)"
            raise ValueError(
                f"Rilis {requested!r} tidak tersedia. Pilihan: {pilihan}"
            )
        return by_version[requested]

    return max(
        by_version.values(),
        key=lambda item: (
            str(item.get("released_at") or ""),
            str(item.get("version") or ""),
        ),
    )


def read_points(path: str | Path) -> list[dict[str, Any]]:
    path = Path(path)
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError("File input kosong atau tidak punya header")

        normalized = {
            str(name).strip().lower(): name for name in reader.fieldnames if name
        }
        missing = {"id", "lat"} - set(normalized)
        lon_key = normalized.get("lon") or normalized.get("lng")
        if missing or lon_key is None:
            raise ValueError(
                "Header input wajib berisi id, lat, dan lon "
                "(atau lng untuk kompatibilitas)."
            )

        id_key = normalized["id"]
        lat_key = normalized["lat"]
        points: list[dict[str, Any]] = []
        for line_no, row in enumerate(reader, start=2):
            id_value = str(row.get(id_key) or "").strip()
            lat_raw = str(row.get(lat_key) or "").strip()
            lon_raw = str(row.get(lon_key) or "").strip()
            if not id_value and not lat_raw and not lon_raw:
                continue

            error: str | None = None
            try:
                lat = float(lat_raw)
                lon = float(lon_raw)
            except ValueError:
                lat = lon = None
                error = f"koordinat bukan angka (baris {line_no})"
            else:
                if not -90 <= lat <= 90:
                    error = f"lat di luar -90..90 (baris {line_no})"
                elif not -180 <= lon <= 180:
                    error = f"lon di luar -180..180 (baris {line_no})"

            points.append(
                {
                    "id": id_value,
                    "lat_raw": lat_raw,
                    "lon_raw": lon_raw,
                    "lat": lat,
                    "lon": lon,
                    "input_error": error,
                }
            )

    if not points:
        raise ValueError("File input tidak berisi data")
    return points


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# Pengumpulan wilayah & ringkasan
# ---------------------------------------------------------------------------


def collect_kabupaten(
    client: HispatialClient, kabupaten_code: str, release: str
) -> dict[str, Any]:
    kab_payload = client.get_region(kabupaten_code, release=release)
    kabupaten = kab_payload.get("data")
    if not isinstance(kabupaten, dict):
        raise ApiError(
            None,
            "invalid_response",
            f"Detail kabupaten/kota {kabupaten_code} tidak berisi data.",
        )

    LOGGER.info(
        "Mengambil kecamatan di bawah %s %s...",
        kabupaten.get("code"),
        kabupaten.get("name"),
    )
    kecamatan = sorted(
        client.iter_regions(level=3, parent=kabupaten_code, release=release),
        key=lambda item: str(item.get("code") or ""),
    )
    if not kecamatan:
        raise ApiError(
            None,
            "no_kecamatan",
            f"Tidak ada kecamatan di bawah {kabupaten_code}.",
        )

    desa_rows: list[dict[str, Any]] = []
    per_kecamatan: list[dict[str, Any]] = []
    for index, kec in enumerate(kecamatan, start=1):
        kec_code = str(kec.get("code") or "")
        desa = sorted(
            client.iter_regions(level=4, parent=kec_code, release=release),
            key=lambda item: str(item.get("code") or ""),
        )
        with_boundary = sum(1 for item in desa if item.get("has_boundary"))
        total = len(desa)
        LOGGER.info(
            "[%d/%d] %s %s: %d desa/kelurahan (%d punya polygon)",
            index,
            len(kecamatan),
            kec_code,
            kec.get("name"),
            total,
            with_boundary,
        )
        per_kecamatan.append(
            {
                "code": kec_code,
                "name": str(kec.get("name") or ""),
                "type": str(kec.get("type") or ""),
                "has_boundary": bool(kec.get("has_boundary")),
                "total_desa": total,
                "desa_has_boundary": with_boundary,
                "pct_desa_has_boundary": (
                    round(100.0 * with_boundary / total, 2) if total else 0.0
                ),
            }
        )
        for item in desa:
            desa_rows.append(
                {
                    **item,
                    "kecamatan_code": kec_code,
                    "kecamatan_name": str(kec.get("name") or ""),
                }
            )

    units = [kabupaten, *kecamatan, *desa_rows]
    level_counts = Counter(int(item.get("level") or 0) for item in units)
    type_counts = Counter(str(item.get("type") or "tidak diketahui") for item in units)

    by_level_boundary: dict[int, dict[str, Any]] = {}
    for level in sorted(level_counts):
        subset = [item for item in units if int(item.get("level") or 0) == level]
        with_boundary = sum(1 for item in subset if item.get("has_boundary"))
        by_level_boundary[level] = {
            "total": len(subset),
            "with_boundary": with_boundary,
            "pct": round(100.0 * with_boundary / len(subset), 2) if subset else 0.0,
        }

    with_boundary_total = sum(1 for item in units if item.get("has_boundary"))
    boundary_status = None
    if kabupaten.get("has_boundary"):
        try:
            boundary_payload = client.get_region_boundary(
                kabupaten_code, release=release
            )
            boundary_data = boundary_payload.get("data") or {}
            properties = boundary_data.get("properties") or {}
            quality = properties.get("quality") or {}
            boundary_status = quality.get("boundary_status")
        except ApiError as error:
            LOGGER.warning(
                "Gagal mengambil boundary %s: %s: %s",
                kabupaten_code,
                error.code,
                error.message,
            )

    return {
        "kabupaten": kabupaten,
        "kecamatan": kecamatan,
        "desa": desa_rows,
        "per_kecamatan": per_kecamatan,
        "level_counts": dict(sorted(level_counts.items())),
        "type_counts": dict(sorted(type_counts.items())),
        "by_level_boundary": dict(sorted(by_level_boundary.items())),
        "overall_boundary": {
            "total": len(units),
            "with_boundary": with_boundary_total,
            "pct": (
                round(100.0 * with_boundary_total / len(units), 2) if units else 0.0
            ),
        },
        "boundary_status_kabupaten": boundary_status,
    }


# ---------------------------------------------------------------------------
# Reverse geocoding massal
# ---------------------------------------------------------------------------


def empty_location_row(point: Mapping[str, Any], release: str) -> dict[str, Any]:
    lat_value = point.get("lat")
    lon_value = point.get("lon")
    row: dict[str, Any] = {
        "id": point.get("id") or "",
        "lat": f"{lat_value:.6f}" if isinstance(lat_value, float) else point.get("lat_raw", ""),
        "lon": f"{lon_value:.6f}" if isinstance(lon_value, float) else point.get("lon_raw", ""),
        "matched_level": "",
        "boundary_status": "",
        "release": release,
        "status": "",
        "error_code": "",
        "error_message": "",
        "attribution": "",
        "disclaimer": "",
    }
    for level in range(5):
        code_field, name_field, type_field = LEVEL_FIELDS[level]
        row[code_field] = ""
        row[name_field] = ""
        row[type_field] = ""
    return row


def geocode_points(
    client: HispatialClient, points: Sequence[Mapping[str, Any]], release: str
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    rows: list[dict[str, Any]] = []
    coordinate_cache: dict[tuple[float, float], tuple[Any, ApiError | None]] = {}
    locate_calls = 0
    coordinate_cache_hits = 0

    for index, point in enumerate(points, start=1):
        row = empty_location_row(point, release)
        if point.get("input_error"):
            row["status"] = "gagal"
            row["boundary_status"] = "tidak tersedia"
            row["error_code"] = "invalid_input"
            row["error_message"] = str(point["input_error"])
            rows.append(row)
            continue

        lat = float(point["lat"])
        lon = float(point["lon"])
        coordinate = (round(lat, 7), round(lon, 7))

        if coordinate in coordinate_cache:
            payload, error = coordinate_cache[coordinate]
            coordinate_cache_hits += 1
        else:
            try:
                payload = client.locate(lat, lon, release=release)
                error = None
            except ApiError as caught:
                payload = None
                error = caught
            coordinate_cache[coordinate] = (payload, error)
            locate_calls += 1

        if error is not None:
            if error.status in (401, 403, 429) or error.status is None:
                raise error
            if error.code not in PER_POINT_LOCATE_ERRORS:
                raise error
            row["status"] = "gagal"
            row["boundary_status"] = (
                "di luar cakupan" if error.code == "outside_coverage" else "tidak tersedia"
            )
            row["error_code"] = error.code
            row["error_message"] = error.message
        else:
            data = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(data, dict):
                row["status"] = "gagal"
                row["boundary_status"] = "tidak tersedia"
                row["error_code"] = "data_kosong"
                row["error_message"] = "Respons /locate tidak berisi data."
            else:
                row["status"] = "ok"
                row["matched_level"] = data.get("matched_level") or ""
                row["boundary_status"] = data.get("boundary_status") or ""
                for item in data.get("hierarchy") or []:
                    if not isinstance(item, dict):
                        continue
                    try:
                        level = int(item.get("level"))
                    except (TypeError, ValueError):
                        continue
                    if level not in LEVEL_FIELDS:
                        continue
                    code_field, name_field, type_field = LEVEL_FIELDS[level]
                    row[code_field] = item.get("code") or ""
                    row[name_field] = item.get("name") or ""
                    row[type_field] = item.get("type") or ""

        if index % 10 == 0 or index == len(points):
            LOGGER.info("Geocoding %d/%d titik...", index, len(points))
        rows.append(row)

    attribution = "; ".join(client.attributions)
    disclaimer = "; ".join(client.disclaimers)
    for row in rows:
        row["attribution"] = attribution
        row["disclaimer"] = disclaimer

    return rows, {
        "input_rows": len(points),
        "output_rows": len(rows),
        "unique_coordinates": len({(point.get("lat"), point.get("lon")) for point in points}),
        "locate_calls": locate_calls,
        "coordinate_cache_hits": coordinate_cache_hits,
    }


# ---------------------------------------------------------------------------
# Penulisan output
# ---------------------------------------------------------------------------


def write_csv_output(path: Path, rows: Sequence[Mapping[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=CSV_FIELDS,
            extrasaction="ignore",
            lineterminator="\n",
            restval="",
        )
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in CSV_FIELDS})


REGION_CSV_FIELDS = [
    "level",
    "code",
    "name",
    "type",
    "parent_code",
    "parent_name",
    "has_boundary",
]


def write_regions_csv(path: Path, summary: Mapping[str, Any]) -> int:
    """Tulis tabel seluruh unit wilayah (kabupaten/kota, kecamatan, desa)."""
    units = [summary["kabupaten"], *summary["kecamatan"], *summary["desa"]]
    names = {
        str(unit.get("code") or ""): str(unit.get("name") or "") for unit in units
    }
    ordered = sorted(units, key=lambda unit: str(unit.get("code") or ""))
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=REGION_CSV_FIELDS,
            extrasaction="ignore",
            lineterminator="\n",
        )
        writer.writeheader()
        for unit in ordered:
            parent_code = str(unit.get("parent_code") or "")
            writer.writerow(
                {
                    "level": unit.get("level") or "",
                    "code": unit.get("code") or "",
                    "name": unit.get("name") or "",
                    "type": unit.get("type") or "",
                    "parent_code": parent_code,
                    "parent_name": names.get(parent_code, ""),
                    "has_boundary": str(bool(unit.get("has_boundary"))).lower(),
                }
            )
    return len(ordered)


def write_geojson_output(
    path: Path,
    rows: Sequence[Mapping[str, Any]],
    release: Mapping[str, Any],
    attribution: Sequence[str],
    disclaimer: str,
    boundary_status_kabupaten: str | None,
) -> None:
    features = []
    for row in rows:
        geometry = None
        lat_text = str(row.get("lat") or "").strip()
        lon_text = str(row.get("lon") or "").strip()
        try:
            lat = float(lat_text)
            lon = float(lon_text)
        except ValueError:
            lat = lon = None
        else:
            geometry = {"type": "Point", "coordinates": [lon, lat]}

        properties = dict(row)
        properties["lat"] = lat
        properties["lon"] = lon
        properties["release"] = release.get("version")
        properties["attribution"] = list(attribution)
        properties["disclaimer"] = disclaimer
        features.append(
            {
                "type": "Feature",
                "geometry": geometry,
                "properties": properties,
            }
        )

    boundary_statuses = sorted(
        {str(row.get("boundary_status")) for row in rows if row.get("boundary_status")}
    )
    collection = {
        "type": "FeatureCollection",
        "name": "Tugas 3 - Reverse geocoding HI Spatial",
        "release": release.get("version"),
        "released_at": release.get("released_at"),
        "citation": release.get("citation"),
        "attribution": list(attribution),
        "disclaimer": disclaimer,
        "boundary_status_kabupaten": boundary_status_kabupaten,
        "boundary_status_titik": boundary_statuses,
        "features": features,
    }
    with path.open("w", encoding="utf-8") as handle:
        json.dump(collection, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def write_summary_output(
    path: Path,
    summary: Mapping[str, Any],
    release: Mapping[str, Any],
    attribution: Sequence[str],
    disclaimer: str,
) -> None:
    payload = {
        "tugas": "Tugas 3 - Data Analyst (Python)",
        "openapi_version": OPENAPI_VERSION,
        "release": release.get("version"),
        "released_at": release.get("released_at"),
        "citation": release.get("citation"),
        "attribution": list(attribution),
        "disclaimer": disclaimer,
        "kabupaten": {
            key: summary["kabupaten"].get(key)
            for key in ("code", "name", "type", "has_boundary", "centroid", "bbox")
        },
        "level_counts": summary["level_counts"],
        "type_counts": summary["type_counts"],
        "by_level_boundary": summary["by_level_boundary"],
        "overall_boundary": summary["overall_boundary"],
        "boundary_status_kabupaten": summary["boundary_status_kabupaten"],
        "per_kecamatan": summary["per_kecamatan"],
    }
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


# ---------------------------------------------------------------------------
# Tabel terminal
# ---------------------------------------------------------------------------


def _wrap_cell(value: Any, width: int) -> list[str]:
    text = "" if value is None else str(value)
    if not text:
        return [""]
    lines: list[str] = []
    for part in text.split("\n"):
        wrapped = textwrap.wrap(
            part, width=max(1, width), break_long_words=True, break_on_hyphens=False
        )
        lines.extend(wrapped or [""])
    return lines


def render_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[Any]],
    max_widths: Sequence[int] | None = None,
    aligns: Sequence[str] | None = None,
) -> str:
    if max_widths is None:
        max_widths = [40] * len(headers)
    aligns = list(aligns or ["l"] * len(headers))

    widths = [max(1, len(str(header))) for header in headers]
    wrapped_headers = [
        _wrap_cell(header, max_widths[index]) for index, header in enumerate(headers)
    ]
    wrapped_rows: list[list[list[str]]] = []
    for row in rows:
        wrapped = [
            _wrap_cell(value, max_widths[index]) for index, value in enumerate(row)
        ]
        wrapped_rows.append(wrapped)
        for index, lines in enumerate(wrapped):
            for line in lines:
                widths[index] = max(widths[index], len(line))
    for index, lines in enumerate(wrapped_headers):
        for line in lines:
            widths[index] = max(widths[index], len(line))
    widths = [min(width, max_widths[index]) for index, width in enumerate(widths)]

    def border() -> str:
        return "+" + "+".join("-" * (width + 2) for width in widths) + "+"

    def format_line(cells: Sequence[str]) -> str:
        padded = []
        for index, cell in enumerate(cells):
            if aligns[index] == "r":
                padded.append(cell.rjust(widths[index]))
            else:
                padded.append(cell.ljust(widths[index]))
        return "| " + " | ".join(padded) + " |"

    output = [border()]
    header_lines = [
        [wrapped_headers[index][line] for index in range(len(headers))]
        for line in range(max(len(lines) for lines in wrapped_headers))
    ]
    for line in header_lines:
        output.append(format_line(line))
    output.append(border())

    for wrapped in wrapped_rows:
        height = max(len(lines) for lines in wrapped)
        for line_no in range(height):
            cells = [
                wrapped[index][line_no] if line_no < len(wrapped[index]) else ""
                for index in range(len(headers))
            ]
            output.append(format_line(cells))
    output.append(border())
    return "\n".join(output)


def print_release_info(release: Mapping[str, Any], kabupaten_code: str) -> None:
    print("=" * 78)
    print("TUGAS 3 - DATA ANALYST (PYTHON) | HI SPATIAL GEO API")
    print("=" * 78)
    print(f"Rilis dikunci       : {release.get('version')} ({release.get('released_at')})")
    print(f"Kabupaten/kota      : {kabupaten_code}")
    print(f"Kontrak API         : openapi.json v{OPENAPI_VERSION} (docs/openapi.json)")
    changelog = str(release.get("changelog") or "")
    if changelog:
        print("Changelog singkat  : " + textwrap.shorten(changelog, width=110))
    citation = str(release.get("citation") or "")
    if citation:
        print("Citation rilis     : " + textwrap.shorten(citation, width=110))
    print()


def print_summary_table(summary: Mapping[str, Any]) -> None:
    level_rows = []
    for level, count in summary["level_counts"].items():
        boundary = summary["by_level_boundary"].get(level, {})
        level_rows.append(
            [
                level,
                LEVEL_NAMES.get(level, "?"),
                count,
                boundary.get("with_boundary", 0),
                f"{boundary.get('pct', 0):.1f}%",
            ]
        )
    print("Ringkasan jumlah unit per level")
    print(
        render_table(
            ["Level", "Tipe", "Jumlah", "Punya polygon", "% polygon"],
            level_rows,
            max_widths=[6, 18, 10, 15, 12],
            aligns=["r", "l", "r", "r", "r"],
        )
    )
    print()

    type_rows = [[name, count] for name, count in summary["type_counts"].items()]
    print("Ringkasan jumlah unit per type")
    print(
        render_table(
            ["Type", "Jumlah"],
            type_rows,
            max_widths=[18, 10],
            aligns=["l", "r"],
        )
    )
    print()

    kec_rows = [
        [
            item["code"],
            item["name"],
            item["total_desa"],
            item["desa_has_boundary"],
            f"{item['pct_desa_has_boundary']:.1f}%",
        ]
        for item in summary["per_kecamatan"]
    ]
    overall = summary["overall_boundary"]
    print("Kelengkapan polygon di tingkat kecamatan")
    print(
        render_table(
            ["Kode", "Kecamatan", "Desa/Kel", "Punya polygon", "% polygon"],
            kec_rows,
            max_widths=[12, 22, 10, 15, 12],
            aligns=["l", "l", "r", "r", "r"],
        )
    )
    print(
        f"Total: {overall['with_boundary']}/{overall['total']} unit punya polygon "
        f"({overall['pct']:.1f}%)."
    )
    print()


def print_region_table(summary: Mapping[str, Any]) -> None:
    units = [summary["kabupaten"], *summary["kecamatan"], *summary["desa"]]
    names = {
        str(unit.get("code") or ""): str(unit.get("name") or "") for unit in units
    }
    ordered = sorted(units, key=lambda unit: str(unit.get("code") or ""))
    rows = [
        [
            unit.get("level") or "",
            unit.get("code") or "",
            unit.get("name") or "",
            unit.get("type") or "",
            names.get(str(unit.get("parent_code") or ""), "-"),
            "ya" if unit.get("has_boundary") else "tidak",
        ]
        for unit in ordered
    ]
    print("Tabel seluruh unit wilayah (kabupaten/kota, kecamatan, desa/kelurahan)")
    print(
        render_table(
            ["Lv", "Kode", "Nama", "Tipe", "Induk", "Polygon"],
            rows,
            max_widths=[3, 12, 30, 18, 24, 8],
            aligns=["r", "l", "l", "l", "l", "l"],
        )
    )
    print()


def print_location_table(rows: Sequence[Mapping[str, Any]]) -> None:
    table_rows = []
    for row in rows:
        if row.get("status") == "ok":
            status = "OK"
        else:
            status = f"GAGAL ({row.get('error_code') or '?'})"
        batas = row.get("boundary_status") or "-"
        if batas == "tidak tersedia":
            batas = "-"
        table_rows.append(
            [
                row.get("id"),
                row.get("lat"),
                row.get("lon"),
                row.get("level0_name") or "-",
                row.get("level1_name") or "-",
                row.get("level2_name") or "-",
                row.get("level3_name") or "-",
                row.get("level4_name") or "-",
                batas,
                status,
            ]
        )

    print("Tabel reverse geocoding (level 0-4; kode lengkap ada di CSV)")
    print(
        render_table(
            [
                "ID",
                "Lat",
                "Lon",
                "L0 Negara",
                "L1 Provinsi",
                "L2 Kab/Kota",
                "L3 Kecamatan",
                "L4 Desa/Kel",
                "Batas",
                "Status",
            ],
            table_rows,
            max_widths=[5, 9, 10, 10, 17, 18, 17, 17, 10, 22],
        )
    )
    print()


def print_data_footer(
    client: HispatialClient,
    release: Mapping[str, Any],
    summary: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
) -> None:
    print("=" * 78)
    print("ATRIBUSI, DISCLAIMER, DAN STATUS BATAS")
    print("=" * 78)
    if client.attributions:
        for item in client.attributions:
            print("Sumber data :", item)
    else:
        print("Sumber data : (meta.attribution tidak tersedia pada respons)")
    if client.disclaimers:
        for item in client.disclaimers:
            print("Disclaimer  :", item)
    else:
        print("Disclaimer  : (meta.disclaimer tidak tersedia pada respons)")

    status_kab = summary.get("boundary_status_kabupaten") or "tidak tersedia"
    status_titik = sorted(
        {str(row.get("boundary_status")) for row in rows if row.get("boundary_status")}
    )
    print(f"Status batas kabupaten : {status_kab}")
    print(
        "Status batas titik     : "
        + (", ".join(status_titik) if status_titik else "tidak tersedia")
    )
    print(f"Rilis data             : {release.get('version')}")
    print()

    print("KUOTA & KINERJA")
    if client.last_rate_limit:
        print("Header kuota :", json.dumps(client.last_rate_limit, ensure_ascii=False))
    else:
        print(
            "Header kuota : tidak dikirim sandbox; jeda lokal "
            f"{client.min_interval:.2f} detik/request untuk menjaga batas 30/menit."
        )
    print(
        f"Request jaringan: {client.request_count}; cache hit: {client.cache_hits}; "
        f"retry 429: {client.retry_429_count}"
    )
    print("=" * 78)


# ---------------------------------------------------------------------------
# Grafik & peta (nilai tambah)
# ---------------------------------------------------------------------------


def write_completeness_chart(
    path: Path,
    summary: Mapping[str, Any],
    release: Mapping[str, Any],
    attribution: Sequence[str],
    disclaimer: str,
) -> None:
    kab = summary["kabupaten"]
    rows = summary["per_kecamatan"]
    overall = summary["overall_boundary"]
    level_counts = summary["level_counts"]
    status_kab = summary.get("boundary_status_kabupaten") or "tidak tersedia"

    bar_rows = []
    for item in rows:
        pct = float(item["pct_desa_has_boundary"])
        color = f"hsl({max(0, min(120, pct * 1.2)):.0f}, 68%, 42%)"
        bar_rows.append(
            f"""
      <div class="bar-row">
        <div class="bar-label" title="{html.escape(item['code'])}">{html.escape(item['name'])}</div>
        <div class="bar-track">
          <div class="bar-fill" style="width:{pct:.2f}%;background:{color}"></div>
        </div>
        <div class="bar-value">{pct:.0f}% <span>({item['desa_has_boundary']}/{item['total_desa']})</span></div>
      </div>"""
        )

    type_rows = "".join(
        f"<tr><td>{html.escape(name)}</td><td>{count}</td></tr>"
        for name, count in summary["type_counts"].items()
    )
    level_rows = "".join(
        f"<tr><td>{level}</td><td>{LEVEL_NAMES.get(level, '?')}</td>"
        f"<td>{count}</td><td>{summary['by_level_boundary'].get(level, {}).get('with_boundary', 0)}</td>"
        f"<td>{summary['by_level_boundary'].get(level, {}).get('pct', 0):.1f}%</td></tr>"
        for level, count in summary["level_counts"].items()
    )
    attribution_html = "<br>".join(html.escape(item) for item in attribution)
    title = f"Kelengkapan Polygon Desa/Kelurahan - {kab.get('name')} ({release.get('version')})"

    document = f"""<!doctype html>
<html lang="id">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
  :root {{ color-scheme: light; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
         background: #f5f7f6; color: #1b2a22; }}
  header {{ background: #123c2c; color: #f1f7f3; padding: 28px 32px; }}
  header h1 {{ margin: 0 0 8px; font-size: 24px; }}
  header p {{ margin: 3px 0; color: #cfe2d6; font-size: 14px; }}
  main {{ max-width: 1040px; margin: 0 auto; padding: 28px 20px 48px; }}
  .cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
            gap: 14px; margin-bottom: 24px; }}
  .card {{ background: #fff; border: 1px solid #dbe5df; border-radius: 12px;
           padding: 16px 18px; box-shadow: 0 1px 2px rgba(0,0,0,.04); }}
  .card .label {{ color: #5b7166; font-size: 13px; }}
  .card .value {{ font-size: 26px; font-weight: 700; margin-top: 4px; }}
  section {{ background: #fff; border: 1px solid #dbe5df; border-radius: 12px;
             padding: 20px 22px; margin-bottom: 20px; box-shadow: 0 1px 2px rgba(0,0,0,.04); }}
  h2 {{ margin: 0 0 14px; font-size: 18px; }}
  .bar-row {{ display: grid; grid-template-columns: 190px 1fr 96px;
              gap: 12px; align-items: center; margin: 8px 0; }}
  .bar-label {{ font-size: 13px; text-align: right; color: #33473d; }}
  .bar-track {{ background: #e6ece8; border-radius: 999px; height: 18px; overflow: hidden; }}
  .bar-fill {{ height: 100%; border-radius: 999px; transition: width .2s; }}
  .bar-value {{ font-size: 13px; font-variant-numeric: tabular-nums; }}
  .bar-value span {{ color: #6a7d73; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 14px; }}
  th, td {{ padding: 9px 12px; border-bottom: 1px solid #e6ece8; text-align: left; }}
  th {{ background: #f0f4f1; color: #33473d; }}
  td:not(:first-child), th:not(:first-child) {{ text-align: right; }}
  footer {{ max-width: 1040px; margin: 0 auto 40px; padding: 0 20px;
            color: #5b7166; font-size: 12px; line-height: 1.55; }}
  a {{ color: #146c43; }}
  .note {{ background: #fff8e6; border: 1px solid #f0dfae; border-radius: 10px;
           padding: 12px 14px; font-size: 13px; color: #5a4a1a; margin-top: 10px; }}
</style>
</head>
<body>
<header>
  <h1>Kelengkapan Polygon Desa/Kelurahan</h1>
  <p><b>{html.escape(str(kab.get('code')))} - {html.escape(str(kab.get('name')))}</b>
     | rilis <b>{html.escape(str(release.get('version')))}</b>
     | {html.escape(str(release.get('released_at')))}</p>
  <p>Status batas kabupaten/kota: <b>{html.escape(str(status_kab))}</b>
     | {level_counts.get(2, 0)} kab/kota, {level_counts.get(3, 0)} kecamatan,
     {level_counts.get(4, 0)} desa/kelurahan</p>
</header>
<main>
  <div class="cards">
    <div class="card"><div class="label">Unit wilayah</div><div class="value">{overall['total']}</div></div>
    <div class="card"><div class="label">Punya polygon</div><div class="value">{overall['with_boundary']}</div></div>
    <div class="card"><div class="label">Persentase polygon</div><div class="value">{overall['pct']:.1f}%</div></div>
    <div class="card"><div class="label">Kecamatan</div><div class="value">{level_counts.get(3, 0)}</div></div>
  </div>

  <section>
    <h2>Persentase desa/kelurahan yang punya polygon per kecamatan</h2>
    {''.join(bar_rows)}
    <div class="note">Persentase = jumlah desa/kelurahan dengan <code>has_boundary = true</code>
      dibagi total desa/kelurahan di kecamatan tersebut. Polygon tidak diminta massal;
      program hanya meminta boundary kabupaten/kota setelah memeriksa <code>has_boundary</code>.</div>
  </section>

  <section>
    <h2>Ringkasan per level</h2>
    <table>
      <thead><tr><th>Level</th><th>Tipe</th><th>Jumlah</th><th>Punya polygon</th><th>%</th></tr></thead>
      <tbody>{level_rows}</tbody>
    </table>
  </section>

  <section>
    <h2>Ringkasan per type</h2>
    <table>
      <thead><tr><th>Type</th><th>Jumlah</th></tr></thead>
      <tbody>{type_rows}</tbody>
    </table>
    <div class="note">Lihat juga <a href="peta_lokasi.html">peta titik lokasi</a>,
      <a href="output_lokasi.csv">CSV hasil</a>, dan
      <a href="output_lokasi.geojson">GeoJSON hasil</a>.</div>
  </section>
</main>
<footer>
  <b>Attribution:</b><br>{attribution_html}<br><br>
  <b>Disclaimer:</b> {html.escape(disclaimer or '(tidak tersedia)')}<br><br>
  <b>Status batas:</b> kabupaten/kota = {html.escape(str(status_kab))};
  status per titik ada di kolom <code>boundary_status</code> pada CSV/GeoJSON.<br>
  <b>Citation rilis:</b> {html.escape(str(release.get('citation') or '-'))}
</footer>
</body>
</html>
"""
    path.write_text(document, encoding="utf-8")


def write_map(
    path: Path,
    rows: Sequence[Mapping[str, Any]],
    summary: Mapping[str, Any],
    release: Mapping[str, Any],
    attribution: Sequence[str],
    disclaimer: str,
) -> bool:
    try:
        import folium
    except ImportError:  # pragma: no cover - folium ada di dependency
        LOGGER.warning("folium tidak terpasang; peta dilewati.")
        return False

    kab = summary["kabupaten"]
    centroid = kab.get("centroid") or {}
    center_lat = centroid.get("lat")
    center_lon = centroid.get("lon")
    if center_lat is None or center_lon is None:
        valid = [
            (float(row["lat"]), float(row["lon"]))
            for row in rows
            if row.get("status") == "ok"
        ]
        if valid:
            center_lat = sum(item[0] for item in valid) / len(valid)
            center_lon = sum(item[1] for item in valid) / len(valid)
        else:
            center_lat, center_lon = -2.5, 118.0

    map_object = folium.Map(
        location=[center_lat, center_lon],
        zoom_start=12,
        control_scale=True,
        tiles="OpenStreetMap",
    )

    titik = folium.FeatureGroup(name="Titik reverse geocoding", show=True)
    for row in rows:
        try:
            lat = float(row.get("lat"))
            lon = float(row.get("lon"))
        except (TypeError, ValueError):
            continue
        ok = row.get("status") == "ok"
        color = "green" if ok else "red"
        popup_lines = [
            f"<b>ID {html.escape(str(row.get('id')))}</b>",
            f"{lat:.6f}, {lon:.6f}",
            f"Status: {html.escape(str(row.get('status')))}",
        ]
        for level in range(5):
            _, name_field, _ = LEVEL_FIELDS[level]
            name = row.get(name_field)
            if name:
                popup_lines.append(
                    f"L{level} {html.escape(LEVEL_NAMES[level])}: {html.escape(str(name))}"
                )
        popup_lines.append(
            f"Status batas: {html.escape(str(row.get('boundary_status') or '-'))}"
        )
        if row.get("error_code"):
            popup_lines.append(
                f"Error: {html.escape(str(row.get('error_code')))} - "
                f"{html.escape(str(row.get('error_message') or ''))}"
            )
        folium.CircleMarker(
            location=[lat, lon],
            radius=5 if ok else 6,
            color=color,
            weight=1,
            fill=True,
            fill_color=color,
            fill_opacity=0.8,
            popup=folium.Popup("<br>".join(popup_lines), max_width=320),
            tooltip=f"{row.get('id')} - {row.get('status')}",
        ).add_to(titik)

    titik.add_to(map_object)
    if center_lat is not None and center_lon is not None:
        folium.CircleMarker(
            location=[center_lat, center_lon],
            radius=9,
            color="#0b5cad",
            weight=2,
            fill=True,
            fill_color="#0b5cad",
            fill_opacity=0.25,
            tooltip=f"{kab.get('code')} {kab.get('name')}",
            popup=(
                f"<b>{html.escape(str(kab.get('name')))}</b><br>"
                f"Kode: {html.escape(str(kab.get('code')))}<br>"
                f"Rilis: {html.escape(str(release.get('version')))}"
            ),
        ).add_to(map_object)
    folium.LayerControl(collapsed=False).add_to(map_object)

    attribution_html = "<br>".join(html.escape(item) for item in attribution)
    legend = f"""
    <div style="position: fixed; top: 12px; left: 55px; z-index: 9999;
                background: rgba(255,255,255,.95); border: 1px solid #b9c6be;
                border-radius: 8px; padding: 10px 12px; font-size: 12px;
                font-family: system-ui, sans-serif; color: #1b2a22; max-width: 330px;">
      <b>Titik lokasi - rilis {html.escape(str(release.get('version')))}</b><br>
      <span style="color:#1a7f37;">&#9679;</span> berhasil di-locate &nbsp;
      <span style="color:#c62828;">&#9679;</span> gagal / di luar cakupan<br>
      <span style="color:#0b5cad;">&#9679;</span> pusat kabupaten/kota<br>
      <span style="color:#555;">Status batas kabupaten: {html.escape(str(summary.get('boundary_status_kabupaten') or 'tidak tersedia'))}</span>
    </div>
    """
    map_object.get_root().html.add_child(folium.Element(legend))

    footer = f"""
    <div style="position: fixed; bottom: 24px; left: 12px; z-index: 9999;
                background: rgba(255,255,255,.94); border: 1px solid #b9c6be;
                border-radius: 8px; padding: 8px 10px; font-size: 10.5px;
                line-height: 1.45; font-family: system-ui, sans-serif;
                color: #33473d; max-width: 560px;">
      <b>Attribution:</b> {attribution_html}<br>
      <b>Disclaimer:</b> {html.escape(disclaimer or '(tidak tersedia)')}
    </div>
    """
    map_object.get_root().html.add_child(folium.Element(footer))
    map_object.save(str(path))
    return True


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Tugas 3 Data Analyst: ringkasan wilayah, reverse geocoding massal, "
            "CSV/GeoJSON, grafik, dan peta dari HI Spatial Geo API."
        )
    )
    parser.add_argument(
        "--input",
        default="input_lokasi.csv",
        help="CSV input dengan header id, lat, lon (default: input_lokasi.csv)",
    )
    parser.add_argument(
        "--kabupaten",
        default="34.71",
        help="Kode kabupaten/kota yang ditelusuri (default: 34.71 Kota Yogyakarta)",
    )
    parser.add_argument(
        "--release",
        default=os.getenv("HISPATIAL_RELEASE") or None,
        help=(
            "Kunci versi rilis, mis. 2027.Q1. Default: rilis terbaru dari "
            "/releases atau HISPATIAL_RELEASE."
        ),
    )
    parser.add_argument(
        "--output-dir",
        default="outputs",
        help="Folder output (default: outputs)",
    )
    parser.add_argument(
        "--cache-dir",
        default=".cache_hispatial",
        help="Folder cache respons (default: .cache_hispatial)",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Jangan membaca/menulis cache respons.",
    )
    parser.add_argument(
        "--refresh-cache",
        action="store_true",
        help="Hapus cache lebih dulu, lalu isi ulang.",
    )
    parser.add_argument(
        "--min-interval",
        type=float,
        default=env_float("HISPATIAL_MIN_INTERVAL", 2.05),
        help="Jeda minimum antar-request dalam detik (default: 2.05).",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=env_int("HISPATIAL_MAX_RETRIES", 5),
        help="Jumlah percobaan ulang untuk 429/5xx/jaringan (default: 5).",
    )
    parser.add_argument(
        "--retry-wait",
        type=float,
        default=env_float("HISPATIAL_RETRY_WAIT", 60.0),
        help="Jeda fallback saat 429 tanpa header Retry-After (default: 60 dtk).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=env_float("HISPATIAL_TIMEOUT", 30.0),
        help="Timeout request dalam detik (default: 30).",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Level log (default: INFO).",
    )
    return parser


def run(args: argparse.Namespace) -> int:
    base_url = os.getenv("HISPATIAL_BASE_URL") or os.getenv("SANDBOX_BASE_URL") or ""
    api_key = os.getenv("HISPATIAL_API_KEY") or os.getenv("API_KEY") or ""
    if not base_url or not api_key:
        print(
            "HISPATIAL_BASE_URL / HISPATIAL_API_KEY belum diatur. "
            "Salin .env.example menjadi .env lalu isi nilainya.",
            file=sys.stderr,
        )
        return 1
    base_url = normalize_base_url(base_url)

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    cache_dir = None if args.no_cache else Path(args.cache_dir)
    if args.refresh_cache and cache_dir is not None:
        ResponseCache(cache_dir).clear()

    points = read_points(args.input)
    print(f"Input          : {args.input} ({len(points)} baris)")
    print(f"Base URL       : {base_url}")
    print(f"Cache          : {'nonaktif' if cache_dir is None else cache_dir}")
    print()

    with HispatialClient(
        base_url,
        api_key,
        timeout=args.timeout,
        max_retries=args.max_retries,
        min_interval=args.min_interval,
        retry_wait=args.retry_wait,
        cache_dir=cache_dir,
    ) as client:
        release = pick_release(client, args.release)
        release_version = str(release.get("version") or "")
        if not release_version:
            raise ValueError("Rilis dari /releases tidak punya field version.")
        client.expected_release = release_version

        print_release_info(release, args.kabupaten)
        LOGGER.info("Rilis %s dikunci untuk seluruh proses.", release_version)

        summary = collect_kabupaten(client, args.kabupaten, release_version)
        print_summary_table(summary)
        print_region_table(summary)

        rows, geocode_stats = geocode_points(client, points, release_version)
        if len(rows) != len(points):
            raise RuntimeError(
                f"Jumlah baris output ({len(rows)}) != input ({len(points)})."
            )
        print_location_table(rows)

        attribution = list(client.attributions)
        disclaimer = "; ".join(client.disclaimers)

        csv_path = output_dir / "output_lokasi.csv"
        geojson_path = output_dir / "output_lokasi.geojson"
        regions_path = output_dir / "wilayah.csv"
        summary_path = output_dir / "ringkasan_wilayah.json"
        metadata_path = output_dir / "metadata.json"
        chart_path = output_dir / "grafik_kelengkapan.html"
        map_path = output_dir / "peta_lokasi.html"

        write_csv_output(csv_path, rows)
        region_rows = write_regions_csv(regions_path, summary)
        write_geojson_output(
            geojson_path,
            rows,
            release,
            attribution,
            disclaimer,
            summary.get("boundary_status_kabupaten"),
        )
        write_summary_output(
            summary_path, summary, release, attribution, disclaimer
        )
        write_completeness_chart(
            chart_path, summary, release, attribution, disclaimer
        )
        map_written = write_map(
            map_path, rows, summary, release, attribution, disclaimer
        )

        hashes = {
            "output_lokasi.csv": sha256_file(csv_path),
            "output_lokasi.geojson": sha256_file(geojson_path),
            "wilayah.csv": sha256_file(regions_path),
            "ringkasan_wilayah.json": sha256_file(summary_path),
        }
        metadata = {
            "tugas": "Tugas 3 - Data Analyst (Python)",
            "openapi_version": OPENAPI_VERSION,
            "release": release,
            "kabupaten": {
                key: summary["kabupaten"].get(key)
                for key in ("code", "name", "type", "has_boundary", "centroid", "bbox")
            },
            "attribution": attribution,
            "disclaimer": disclaimer,
            "boundary_status_kabupaten": summary.get("boundary_status_kabupaten"),
            "boundary_status_titik": sorted(
                {str(row.get("boundary_status")) for row in rows if row.get("boundary_status")}
            ),
            "level_counts": summary["level_counts"],
            "type_counts": summary["type_counts"],
            "overall_boundary": summary["overall_boundary"],
            "geocoding": geocode_stats,
            "checks": {
                "input_rows": len(points),
                "output_rows": len(rows),
                "rows_equal": len(rows) == len(points),
                "region_units": region_rows,
            },
            "outputs": {
                "csv": str(csv_path),
                "geojson": str(geojson_path),
                "wilayah": str(regions_path),
                "ringkasan": str(summary_path),
                "grafik": str(chart_path),
                "peta": str(map_path) if map_written else None,
            },
            "hashes": hashes,
        }
        with metadata_path.open("w", encoding="utf-8") as handle:
            json.dump(metadata, handle, ensure_ascii=False, indent=2)
            handle.write("\n")

    print_data_footer(client, release, summary, rows)
    print("OUTPUT")
    print(f"  CSV        : {csv_path}")
    print(f"  Wilayah    : {regions_path}")
    print(f"  GeoJSON    : {geojson_path}")
    print(f"  Ringkasan  : {summary_path}")
    print(f"  Metadata   : {metadata_path}")
    print(f"  Grafik     : {chart_path}")
    print(f"  Peta       : {map_path if map_written else '(tidak dibuat)'}")
    print()
    print(f"Cek jumlah baris: input={len(points)} output={len(rows)} "
          f"({'SAMA' if len(rows) == len(points) else 'BEDA'})")
    print(f"SHA-256 CSV     : {metadata['hashes']['output_lokasi.csv']}")
    print(f"SHA-256 Wilayah : {metadata['hashes']['wilayah.csv']}")
    print(f"SHA-256 GeoJSON : {metadata['hashes']['output_lokasi.geojson']}")
    print(f"SHA-256 ringkasan: {metadata['hashes']['ringkasan_wilayah.json']}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    load_dotenv(Path(__file__).with_name(".env"))
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(levelname)s: %(message)s",
    )
    try:
        return run(args)
    except ApiError as error:
        LOGGER.error(
            "API error %s: %s: %s",
            error.status,
            error.code,
            error.message,
        )
        return 1
    except (ValueError, OSError) as error:
        LOGGER.error("%s", error)
        return 1
    except KeyboardInterrupt:
        LOGGER.error("Dibatalkan oleh pengguna.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())

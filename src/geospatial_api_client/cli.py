import argparse
import csv
import json
import logging
from pathlib import Path

from geospatial_client import GeospatialAPIClient

logger = logging.getLogger(__name__)

BATCH_SIZE = 100
LEVELS = ("provinsi", "kabupaten", "kecamatan", "desa")
CSV_COLUMNS = ["id", "lat", "lng"]
for _level in LEVELS:
    CSV_COLUMNS.extend([f"{_level}_kode", f"{_level}_nama"])
CSV_COLUMNS.extend(["elevasi", "alasan", "attribution"])


def _extract_attribution(payload):
    if not isinstance(payload, dict):
        return []
    value = payload.get("attribution")
    if isinstance(value, list):
        return [str(item) for item in value if item is not None]
    if isinstance(value, str) and value:
        return [value]
    return []


def _extract_single_elevation(item):
    if isinstance(item, (int, float)):
        return item
    if isinstance(item, dict):
        for key in ("elevation", "elevasi", "elevation_m", "value"):
            if key in item:
                return item[key]
    return None


def extract_elevation_values(payload, expected_count):
    """Mengubah respons /elevation menjadi daftar nilai sesuai urutan input.

    Bentuk response /elevation belum dirinci dalam kontrak API. Asumsi yang
    dipakai (lihat README): data berupa list yang urutannya sama dengan points.
    """
    if expected_count <= 0:
        return []

    if payload is None:
        return [None] * expected_count

    data = payload.get("data") if isinstance(payload, dict) and "data" in payload else payload
    if data is None:
        return [None] * expected_count

    if isinstance(data, list):
        values = [_extract_single_elevation(item) for item in data]
        return (values + [None] * expected_count)[:expected_count]

    if isinstance(data, dict):
        for key in ("results", "points", "items"):
            nested = data.get(key)
            if isinstance(nested, list):
                values = [_extract_single_elevation(item) for item in nested]
                return (values + [None] * expected_count)[:expected_count]

        value = _extract_single_elevation(data)
        if expected_count == 1:
            return [value]
        return [None] * expected_count

    if expected_count == 1:
        return [_extract_single_elevation(data)]
    return [None] * expected_count


def read_input(path):
    path = Path(path)
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError("File input kosong atau tidak memiliki header")

        required = {"id", "lat", "lng"}
        missing = required - set(reader.fieldnames)
        if missing:
            raise ValueError(
                "Kolom wajib pada input.csv tidak ditemukan: "
                + ", ".join(sorted(missing))
            )

        rows = []
        for line_no, row in enumerate(reader, start=2):
            try:
                lat = float(row["lat"])
                lng = float(row["lng"])
            except (TypeError, ValueError) as error:
                raise ValueError(
                    f"Koordinat tidak valid di baris {line_no}"
                ) from error

            rows.append(
                {
                    "id": row["id"],
                    "lat": row["lat"],
                    "lng": row["lng"],
                    "_lat": lat,
                    "_lng": lng,
                }
            )
    return rows


def _empty_record(row):
    record = {"id": row["id"], "lat": row["lat"], "lng": row["lng"]}
    for level in LEVELS:
        record[f"{level}_kode"] = ""
        record[f"{level}_nama"] = ""
    record["elevasi"] = ""
    record["alasan"] = ""
    record["attribution"] = []
    return record


def process_rows(rows, client, batch_size=BATCH_SIZE):
    records = []
    all_attributions = []

    def add_attribution(payload, record):
        attributions = _extract_attribution(payload)
        record["attribution"] = attributions
        for item in attributions:
            if item not in all_attributions:
                all_attributions.append(item)

    for row in rows:
        record = _empty_record(row)

        payload = client.reverse_geocode(row["_lat"], row["_lng"])
        if payload is None:
            record["alasan"] = "Gagal mengambil data reverse"
        else:
            add_attribution(payload, record)
            data = payload.get("data")
            if data is None:
                meta = payload.get("meta") or {}
                record["alasan"] = meta.get("alasan") or "Data wilayah tidak tersedia"
            elif isinstance(data, dict):
                for level in LEVELS:
                    area = data.get(level)
                    if isinstance(area, dict):
                        record[f"{level}_kode"] = area.get("kode") or ""
                        record[f"{level}_nama"] = area.get("nama") or ""

        records.append(record)

    for start in range(0, len(rows), batch_size):
        batch_rows = rows[start : start + batch_size]
        batch_records = records[start : start + batch_size]
        points = [
            {"lat": row["_lat"], "lng": row["_lng"]} for row in batch_rows
        ]
        payload = client.get_elevation(points=points)
        values = extract_elevation_values(payload, len(batch_rows))

        batch_attributions = _extract_attribution(payload)
        for item in batch_attributions:
            if item not in all_attributions:
                all_attributions.append(item)

        for record, value in zip(batch_records, values):
            if value is not None:
                record["elevasi"] = value
            elif payload is None and not record["alasan"]:
                record["alasan"] = "Gagal mengambil data elevasi"

        if batch_attributions:
            for record in batch_records:
                for item in batch_attributions:
                    if item not in record["attribution"]:
                        record["attribution"].append(item)

    return records, all_attributions


def write_csv(records, path):
    path = Path(path)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for record in records:
            output = {
                key: value for key, value in record.items() if key in CSV_COLUMNS
            }
            output["attribution"] = "; ".join(record.get("attribution", []))
            writer.writerow(output)


def write_geojson(records, all_attributions, path):
    features = []
    for record in records:
        properties = {
            "id": record["id"],
            "provinsi_kode": record["provinsi_kode"],
            "provinsi_nama": record["provinsi_nama"],
            "kabupaten_kode": record["kabupaten_kode"],
            "kabupaten_nama": record["kabupaten_nama"],
            "kecamatan_kode": record["kecamatan_kode"],
            "kecamatan_nama": record["kecamatan_nama"],
            "desa_kode": record["desa_kode"],
            "desa_nama": record["desa_nama"],
            "elevasi": record["elevasi"],
            "alasan": record["alasan"],
            "attribution": record.get("attribution", []),
        }
        features.append(
            {
                "type": "Feature",
                "geometry": {
                    "type": "Point",
                    "coordinates": [float(record["lng"]), float(record["lat"])],
                },
                "properties": properties,
            }
        )

    collection = {
        "type": "FeatureCollection",
        "attribution": all_attributions,
        "features": features,
    }
    with Path(path).open("w", encoding="utf-8") as handle:
        json.dump(collection, handle, ensure_ascii=False, indent=2)


def run(input_path, output_csv, output_geojson, client=None):
    rows = read_input(input_path)
    if not rows:
        raise ValueError("File input tidak memiliki data")

    owns_client = client is None
    if owns_client:
        client = GeospatialAPIClient()

    try:
        records, all_attributions = process_rows(rows, client)
    finally:
        if owns_client:
            client.close()

    write_csv(records, output_csv)
    write_geojson(records, all_attributions, output_geojson)
    logger.info(
        "Selesai memproses %d baris. Output: %s dan %s",
        len(records),
        output_csv,
        output_geojson,
    )
    return records, all_attributions


def build_parser():
    parser = argparse.ArgumentParser(
        description=(
            "Perkaya data CSV (id, lat, lng) dengan data wilayah dan elevasi "
            "dari Geospatial API."
        )
    )
    parser.add_argument(
        "--input",
        default="input.csv",
        help="Path file input CSV (default: input.csv)",
    )
    parser.add_argument(
        "--output-csv",
        default="output.csv",
        help="Path file output CSV (default: output.csv)",
    )
    parser.add_argument(
        "--output-geojson",
        default="output.geojson",
        help="Path file output GeoJSON (default: output.geojson)",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Level logging (default: INFO)",
    )
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(levelname)s: %(message)s",
    )
    try:
        run(
            args.input,
            args.output_csv,
            args.output_geojson,
        )
    except (ValueError, OSError) as error:
        logger.error("%s", error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

import csv
import json

from geospatial_api_client.cli import (
    extract_elevation_values,
    main,
    process_rows,
    read_input,
    run,
)


class FakeClient:
    def __init__(self):
        self.reverse_calls = []
        self.elevation_calls = []

    def reverse_geocode(self, lat, lng):
        self.reverse_calls.append((lat, lng))
        if lat < -8:
            return {
                "data": None,
                "meta": {"alasan": "Koordinat berada di luar wilayah Indonesia"},
                "attribution": [],
            }
        if lat == 0:
            return None
        return {
            "data": {
                "provinsi": {"kode": "33", "nama": "Jawa Tengah"},
                "kabupaten": {"kode": "33.23", "nama": "Kabupaten Temanggung"},
                "kecamatan": {"kode": "33.23.01", "nama": "Kecamatan X"},
                "desa": None,
            },
            "meta": {"level_tercapai": 3},
            "attribution": ["BPS & OCHA (COD-AB)"],
        }

    def get_elevation(self, points=None, lat=None, lng=None):
        self.elevation_calls.append(points)
        return {
            "data": [
                {"elevation": 500 + index} for index, _ in enumerate(points)
            ],
            "attribution": ["Kemendagri via cahyadsn/wilayah (MIT)"],
        }


def write_input(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "lat", "lng"])
        writer.writerows(rows)


def test_cli_generates_csv_and_geojson(tmp_path):
    input_path = tmp_path / "input.csv"
    output_csv = tmp_path / "output.csv"
    output_geojson = tmp_path / "output.geojson"
    write_input(
        input_path,
        [
            ["1", "-7.3167", "110.1747"],
            ["2", "-10.0", "100.0"],
        ],
    )
    fake = FakeClient()

    records, attributions = run(
        input_path, output_csv, output_geojson, client=fake
    )

    assert len(records) == 2
    assert len(fake.reverse_calls) == 2
    assert len(fake.elevation_calls) == 1
    assert "Kemendagri via cahyadsn/wilayah (MIT)" in attributions

    with output_csv.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[0]["id"] == "1"
    assert rows[0]["provinsi_nama"] == "Jawa Tengah"
    assert rows[0]["kabupaten_nama"] == "Kabupaten Temanggung"
    assert rows[0]["elevasi"] == "500"
    assert "BPS & OCHA (COD-AB)" in rows[0]["attribution"]
    assert rows[1]["id"] == "2"
    assert rows[1]["provinsi_nama"] == ""
    assert rows[1]["alasan"] == "Koordinat berada di luar wilayah Indonesia"

    geojson = json.loads(output_geojson.read_text(encoding="utf-8"))
    assert geojson["type"] == "FeatureCollection"
    assert "BPS & OCHA (COD-AB)" in geojson["attribution"]
    assert len(geojson["features"]) == 2
    assert geojson["features"][0]["geometry"] == {
        "type": "Point",
        "coordinates": [110.1747, -7.3167],
    }
    assert geojson["features"][0]["properties"]["elevasi"] == 500


def test_cli_batches_elevation_by_100_points(tmp_path):
    input_path = tmp_path / "input.csv"
    rows = [[str(i), str(-7.5 - i * 0.001), "110.3"] for i in range(205)]
    write_input(input_path, rows)
    fake = FakeClient()

    parsed = read_input(input_path)
    records, _ = process_rows(parsed, fake)

    assert len(records) == 205
    assert [len(batch) for batch in fake.elevation_calls] == [100, 100, 5]
    assert records[0]["elevasi"] == 500
    assert records[204]["elevasi"] == 504


def test_cli_reverse_failure_records_reason(tmp_path):
    input_path = tmp_path / "input.csv"
    write_input(input_path, [["1", "0", "110.3"]])
    fake = FakeClient()

    records, _ = process_rows(read_input(input_path), fake)

    assert records[0]["alasan"] == "Gagal mengambil data reverse"


def test_extract_elevation_values_variants():
    assert extract_elevation_values(None, 2) == [None, None]
    assert extract_elevation_values({"data": None}, 2) == [None, None]
    assert extract_elevation_values({"data": [{"elevation": 10}, 20]}, 2) == [10, 20]
    assert extract_elevation_values({"data": {"elevation": 42}}, 1) == [42]
    assert extract_elevation_values(
        {"data": {"results": [{"elevasi": 1}, {"elevasi": 2}]}}, 2
    ) == [1, 2]


def test_main_returns_error_for_missing_input(tmp_path):
    result = main(
        [
            "--input",
            str(tmp_path / "missing.csv"),
            "--output-csv",
            str(tmp_path / "out.csv"),
            "--output-geojson",
            str(tmp_path / "out.geojson"),
        ]
    )

    assert result == 1

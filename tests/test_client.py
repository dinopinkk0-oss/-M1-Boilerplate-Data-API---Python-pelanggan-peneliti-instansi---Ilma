import httpx
import pytest
from unittest.mock import Mock

import geospatial_client.client as client_module
from geospatial_client.client import GeospatialAPIClient


def make_response(status_code, json_body=None, headers=None):
    return httpx.Response(
        status_code,
        headers=headers or {},
        json=json_body,
        request=httpx.Request("GET", "https://example.com"),
    )


@pytest.fixture
def client():
    api = GeospatialAPIClient(
        base_url="https://api.test/v1",
        api_key="test-key",
        retry_backoff=0,
    )
    yield api
    api.close()


def test_missing_config_raises():
    with pytest.raises(ValueError):
        GeospatialAPIClient(base_url="", api_key="test-key")

    with pytest.raises(ValueError):
        GeospatialAPIClient(base_url="https://api.test/v1", api_key="")


def test_get_wilayah_limit_invalid(client):
    with pytest.raises(ValueError):
        client.get_wilayah(limit=501)


def test_search_wilayah_minimum_character(client):
    with pytest.raises(ValueError):
        client.search_wilayah("AB")


def test_poi_radius_invalid(client):
    with pytest.raises(ValueError):
        client.get_nearby_poi(-7.8, 110.3, radius=6000)


def test_poi_limit_invalid(client):
    with pytest.raises(ValueError):
        client.get_nearby_poi(-7.8, 110.3, limit=101)


def test_elevation_maximum_points(client):
    points = [{"lat": -7.8, "lng": 110.3}] * 101

    with pytest.raises(ValueError):
        client.get_elevation(points=points)


def test_elevation_requires_coordinates(client):
    with pytest.raises(ValueError):
        client.get_elevation()


def test_http_404_handling(client, monkeypatch):
    response = httpx.Response(
        404,
        request=httpx.Request("GET", "https://example.com")
    )

    monkeypatch.setattr(
        client.client,
        "request",
        Mock(return_value=response)
    )

    result = client.get_dataset_metadata()

    assert result is None


def test_wilayah_success_omits_none_params(client, monkeypatch):
    payload = {
        "data": [{"kode": "33", "nama": "Jawa Tengah"}],
        "meta": {"page": 1},
        "attribution": ["BPS & OCHA (COD-AB)"],
    }
    mock_request = Mock(
        return_value=make_response(
            200,
            payload,
            headers={
                "X-RateLimit-Limit": "100",
                "X-RateLimit-Remaining": "99",
                "X-Data-Version": "kemendagri-2025.2430",
            },
        )
    )
    monkeypatch.setattr(client.client, "request", mock_request)

    result = client.get_wilayah(limit=2)

    assert result == payload
    call_kwargs = mock_request.call_args.kwargs
    assert call_kwargs["url"] == "/wilayah"
    assert call_kwargs["params"] == {"page": 1, "limit": 2}
    assert client.last_rate_limit["remaining"] == "99"
    assert client.last_rate_limit["data_version"] == "kemendagri-2025.2430"


def test_wilayah_detail_include_geometry(client, monkeypatch):
    mock_request = Mock(return_value=make_response(200, {"data": {"kode": "33"}}))
    monkeypatch.setattr(client.client, "request", mock_request)

    result = client.get_wilayah_detail("33", include="geometry")

    assert result == {"data": {"kode": "33"}}
    assert mock_request.call_args.kwargs["url"] == "/wilayah/33"
    assert mock_request.call_args.kwargs["params"] == {"include": "geometry"}


def test_search_wilayah_success(client, monkeypatch):
    payload = {"data": [], "meta": {}, "attribution": []}
    mock_request = Mock(return_value=make_response(200, payload))
    monkeypatch.setattr(client.client, "request", mock_request)

    assert client.search_wilayah("Temanggung") == payload
    assert mock_request.call_args.kwargs["url"] == "/wilayah/search"
    assert mock_request.call_args.kwargs["params"] == {
        "q": "Temanggung",
        "limit": 100,
    }


def test_reverse_geocode_success(client, monkeypatch):
    payload = {
        "data": {
            "provinsi": {"kode": "33", "nama": "Jawa Tengah"},
            "kabupaten": {"kode": "33.23", "nama": "Kabupaten Temanggung"},
            "kecamatan": {"kode": "33.23.xx", "nama": "..."},
            "desa": None,
        },
        "meta": {"level_tercapai": 3, "versi_data": "kemendagri-2025.2430"},
        "attribution": ["BPS & OCHA (COD-AB)"],
    }
    mock_request = Mock(return_value=make_response(200, payload))
    monkeypatch.setattr(client.client, "request", mock_request)

    result = client.reverse_geocode(-7.3167, 110.1747)

    assert result == payload
    assert mock_request.call_args.kwargs["url"] == "/reverse"
    assert mock_request.call_args.kwargs["params"] == {
        "lat": -7.3167,
        "lng": 110.1747,
    }


def test_reverse_geocode_sea_point_returns_data_null(client, monkeypatch):
    payload = {
        "data": None,
        "meta": {"alasan": "Koordinat berada di luar wilayah Indonesia"},
        "attribution": [],
    }
    mock_request = Mock(return_value=make_response(200, payload))
    monkeypatch.setattr(client.client, "request", mock_request)

    result = client.reverse_geocode(-10.0, 100.0)

    assert result == payload
    assert result["data"] is None
    assert "alasan" in result["meta"]


def test_nearby_poi_success(client, monkeypatch):
    payload = {"data": [], "meta": {}, "attribution": []}
    mock_request = Mock(return_value=make_response(200, payload))
    monkeypatch.setattr(client.client, "request", mock_request)

    assert client.get_nearby_poi(-7.8, 110.3, radius=500, limit=5) == payload
    assert mock_request.call_args.kwargs["params"] == {
        "lat": -7.8,
        "lng": 110.3,
        "radius": 500,
        "limit": 5,
    }


def test_http_400_handling(client, monkeypatch):
    response = make_response(
        400,
        {"error": {"code": "BAD_REQUEST", "message": "Parameter tidak valid"}},
    )
    monkeypatch.setattr(client.client, "request", Mock(return_value=response))

    assert client.reverse_geocode("abc", 110.0) is None


def test_http_401_handling(client, monkeypatch):
    response = make_response(
        401,
        {"error": {"code": "UNAUTHORIZED", "message": "API key salah"}},
    )
    monkeypatch.setattr(client.client, "request", Mock(return_value=response))

    assert client.get_dataset_metadata() is None


def test_connection_error_handling(client, monkeypatch):
    mock_request = Mock(side_effect=httpx.ConnectError("connection refused"))
    monkeypatch.setattr(client.client, "request", mock_request)

    assert client.get_dataset_metadata() is None


def test_rate_limit_429_retries_after_delay(client, monkeypatch):
    sleeps = []
    monkeypatch.setattr(client_module.time, "sleep", lambda seconds: sleeps.append(seconds))

    first = make_response(
        429,
        {"error": {"code": "RATE_LIMIT", "message": "Terlalu banyak request"}},
        headers={"Retry-After": "2"},
    )
    second = make_response(200, {"data": {"ok": True}})
    mock_request = Mock(side_effect=[first, second])
    monkeypatch.setattr(client.client, "request", mock_request)

    result = client.get_dataset_metadata()

    assert result == {"data": {"ok": True}}
    assert sleeps == [2.0]
    assert mock_request.call_count == 2


def test_rate_limit_429_returns_none_after_max_retries(client, monkeypatch):
    sleeps = []
    monkeypatch.setattr(client_module.time, "sleep", lambda seconds: sleeps.append(seconds))

    responses = [
        make_response(429, {"error": {"code": "RATE_LIMIT", "message": "x"}})
        for _ in range(client.max_retries + 1)
    ]
    mock_request = Mock(side_effect=responses)
    monkeypatch.setattr(client.client, "request", mock_request)

    assert client.get_dataset_metadata() is None
    assert mock_request.call_count == client.max_retries + 1
    assert len(sleeps) == client.max_retries


def test_context_manager_closes_client():
    with GeospatialAPIClient(
        base_url="https://api.test/v1",
        api_key="test-key",
    ) as api:
        assert api.client.is_closed is False
    assert api.client.is_closed is True

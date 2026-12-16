"""Synthetic parser/projection checks and verified local Natural Earth resources."""

import json
from types import SimpleNamespace

import pytest

from elowen.analysis.cartography import (
    CartographyLayer,
    MapFeature,
    _coordinates,
    _feature_stream,
    load_natural_earth,
    project,
    simplify_coordinates,
    unproject,
)


def test_geojson_feature_stream_reads_synthetic_collection_incrementally(tmp_path):
    path = tmp_path / "synthetic.geojson"
    path.write_text(json.dumps({
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "properties": {"name": "Synthetic", "padding": "x" * (128 * 1024)},
            "geometry": {"type": "Polygon", "coordinates": [[[-1, 2], [3, 2], [3, 5], [-1, 2]]]}}],
    }), encoding="utf-8")
    features = tuple(_feature_stream(path))
    assert len(features) == 1
    assert features[0]["properties"]["name"] == "Synthetic"
    assert len(features[0]["properties"]["padding"]) == 128 * 1024
    points = _coordinates(features[0]["geometry"], tolerance=0)
    assert points == (((-1.0, 2.0), (3.0, 2.0), (3.0, 5.0), (-1.0, 2.0)),)


def test_geojson_geometry_rejects_invalid_coordinate_ranges():
    with pytest.raises(ValueError, match="Out-of-range"):
        _coordinates({"type": "Point", "coordinates": [181, 0]}, tolerance=0)


def test_spatial_grid_returns_only_intersecting_synthetic_features():
    features = (
        MapFeature("near", "near", (-2, -2, 2, 2), (((-2, -2), (2, 2)),)),
        MapFeature("far", "far", (98, 38, 102, 42), (((98, 38), (102, 42)),)),
    )
    grid = {(17, 8): (0,), (18, 9): (0,), (27, 12): (1,), (28, 13): (1,)}
    layer = CartographyLayer(features, grid)
    assert layer.query((-1, -1, 1, 1)) == (0,)
    assert layer.query((99, 39, 101, 41)) == (1,)


def test_projection_round_trips_equator_midlatitudes_and_dateline():
    for longitude, latitude in ((0, 0), (-99.133209, 19.432608), (180, 90), (-180, -90)):
        assert unproject(*project(longitude, latitude)) == pytest.approx((longitude, latitude))


def test_display_geometry_simplification_retains_more_detail_at_close_scale():
    source_ring = [
        (0.0, 0.0), (.005, 0.0), (.01, 0.0), (.5, 0.0), (.505, .005),
        (1.0, 0.0), (1.005, 0.0), (2.0, 0.0), (2.0, 1.0), (0.0, 1.0), (0.0, 0.0),
    ]
    original_ring = tuple(source_ring)
    overview = simplify_coordinates(source_ring, .1)
    regional = simplify_coordinates(source_ring, .01)
    detailed = simplify_coordinates(source_ring, 0)
    assert len(overview) < len(regional) < len(detailed) == len(source_ring)
    for simplified in (overview, regional, detailed):
        assert simplified[0] == original_ring[0]
        assert simplified[-1] == original_ring[-1]
        assert simplified[0] == simplified[-1]  # Polygon closure is retained.
    assert tuple(source_ring) == original_ring  # Simplification never mutates source coordinates.


def test_bundled_natural_earth_layers_verify_and_index_real_geography():
    data = load_natural_earth()
    from elowen.analysis.cartography import NATURAL_EARTH_DIR

    expected_counts = {"countries": 242, "provinces": 4_596, "places": 7_342}
    filenames = {
        "countries": "ne_50m_admin_0_countries.geojson",
        "provinces": "ne_10m_admin_1_states_provinces.geojson",
        "places": "ne_10m_populated_places_simple.geojson",
    }
    source_counts = {name: sum(1 for _ in _feature_stream(NATURAL_EARTH_DIR / filename))
        for name, filename in filenames.items()}
    loaded_layers = {"countries": data.countries, "provinces": data.provinces, "places": data.places}
    assert source_counts == expected_counts
    assert {name: len(layer.features) for name, layer in loaded_layers.items()} == source_counts
    assert {name: layer.grid_reference_count > 0 for name, layer in loaded_layers.items()} == {
        "countries": True, "provinces": True, "places": True}
    assert data.countries.query((-103, 14, -86, 33))
    assert data.provinces.query((-103, 14, -86, 33))
    assert data.places.query((-103, 14, -86, 33))
    assert all(-180 <= lon <= 180 and -90 <= lat <= 90
        for layer in (data.countries, data.provinces, data.places)
        for feature in layer.features for part in feature.parts for lon, lat in part)


@pytest.mark.parametrize("language", ("es", "en"))
def test_new_report_map_derivative_uses_offline_cartography_and_is_localized(
        tmp_path, language, monkeypatch):
    import elowen.reports.report_engine as report_module

    local_map = load_natural_earth()
    loaded = []
    monkeypatch.setattr(report_module, "load_natural_earth",
        lambda: loaded.append(local_map) or local_map)
    bundle = tmp_path / f"synthetic-report-{language}"
    bundle.mkdir()
    result = SimpleNamespace(observations=(
        SimpleNamespace(latitude=19.432608, longitude=-99.133209),
        SimpleNamespace(latitude=19.432608, longitude=-99.133209),
    ))
    engine = object.__new__(report_module.ReportEngine)
    charts = engine._make_charts({"summary": {"network": {}, "timeline": {}},
        "media_derived_artifacts": [], "geospatial_result": result}, bundle, language)
    chart = charts["geospatial_schematic"]
    assert chart.is_file() and chart.stat().st_size > 0
    assert loaded == [local_map]
    title = report_module._t(language, "geo_schematic_title")
    if language == "es":
        assert "Natural Earth" in title or "Contexto" in title
    else:
        assert "geographic" in title

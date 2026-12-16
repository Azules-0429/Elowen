"""Bounded, offline Natural Earth geometry loading shared by maps and reports."""

from __future__ import annotations

import hashlib
import json
import math
import re
import threading
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Iterator

from elowen.config import ASSETS_DIR


NATURAL_EARTH_VERSION = "5.1.2"
NATURAL_EARTH_DIR = ASSETS_DIR / "cartography" / f"natural-earth-{NATURAL_EARTH_VERSION}"
WORLD_WIDTH = 1200.0
WORLD_HEIGHT = 580.0
MAX_FEATURE_BYTES = 8 * 1024 * 1024
MAX_FEATURES = 250_000
MAX_VERTICES = 2_500_000
MAX_TOTAL_VERTICES = 2_000_000
MAX_TOTAL_GRID_REFERENCES = 2_000_000
_READ_CHUNK = 64 * 1024
_LOAD_LOCK = threading.Lock()

_LAYERS = {
    "countries": ("ne_50m_admin_0_countries.geojson", 3_083_490,
        "3e458fc036ad0a66411f2c1e6cac49c5d7bfb81cb1123bc513b22511a2b7fdeb", 1_000),
    "provinces": ("ne_10m_admin_1_states_provinces.geojson", 40_726_851,
        "22d0e3ad85eb3e27f17cabf8ba2d50e554fbc27a87796ff891d958185da62fb5", 30_000),
    "places": ("ne_10m_populated_places_simple.geojson", 4_932_147,
        "fd3fa867a320cbd5c5b6bb5bc550afeec2939fb2cef688e508007282a55ac42f", 250_000),
}
LICENSE_SHA256 = "2631b5b39b6d1acc56de75235109b5af2dbb4b0ac5a127b6f06185977247fd4b"


@dataclass(frozen=True)
class MapFeature:
    name: str
    name_es: str
    bounds: tuple[float, float, float, float]
    parts: tuple[tuple[tuple[float, float], ...], ...]


@dataclass(frozen=True)
class CartographyLayer:
    features: tuple[MapFeature, ...]
    grid: dict[tuple[int, int], tuple[int, ...]]
    grid_reference_count: int = 0

    def query(self, bounds: tuple[float, float, float, float]) -> tuple[int, ...]:
        min_lon, min_lat, max_lon, max_lat = bounds
        x0, x1 = _grid_x(min_lon), _grid_x(max_lon)
        y0, y1 = _grid_y(min_lat), _grid_y(max_lat)
        found: set[int] = set()
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                found.update(self.grid.get((x, y), ()))
        return tuple(index for index in sorted(found)
            if _bounds_intersect(self.features[index].bounds, bounds))


@dataclass(frozen=True)
class NaturalEarthData:
    countries: CartographyLayer
    provinces: CartographyLayer
    places: CartographyLayer


def _grid_x(longitude: float) -> int:
    return min(35, max(0, int((longitude + 180.0) / 10.0)))


def _grid_y(latitude: float) -> int:
    return min(17, max(0, int((latitude + 90.0) / 10.0)))


def _bounds_intersect(left, right) -> bool:
    return left[0] <= right[2] and left[2] >= right[0] and left[1] <= right[3] and left[3] >= right[1]


def _verify_resource(path: Path, expected_size: int, expected_hash: str) -> None:
    if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
        raise ValueError(f"Natural Earth resource must be a regular local file: {path.name}")
    if path.stat().st_size != expected_size:
        raise ValueError(f"Natural Earth resource size mismatch: {path.name}")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(_READ_CHUNK), b""):
            digest.update(block)
    if digest.hexdigest() != expected_hash:
        raise ValueError(f"Natural Earth resource SHA-256 mismatch: {path.name}")


def _feature_stream(path: Path) -> Iterator[dict]:
    """Decode one GeoJSON feature at a time without retaining the full collection."""
    decoder = json.JSONDecoder()
    with path.open("r", encoding="utf-8") as stream:
        prefix = stream.read(_READ_CHUNK)
        match = re.search(r'"features"\s*:\s*\[', prefix)
        root_type = re.search(r'"type"\s*:\s*"FeatureCollection"', prefix)
        if not match or not root_type or root_type.start() > match.start():
            raise ValueError(f"Invalid GeoJSON FeatureCollection: {path.name}")
        buffer = prefix[match.end():]
        eof = False
        while True:
            buffer = buffer.lstrip(" \t\r\n,")
            if buffer.startswith("]"):
                return
            while not buffer and not eof:
                chunk = stream.read(_READ_CHUNK)
                eof = not chunk
                buffer += chunk
                buffer = buffer.lstrip(" \t\r\n,")
            if not buffer:
                raise ValueError(f"Truncated GeoJSON feature array: {path.name}")
            if buffer.startswith("]"):
                return
            try:
                feature, end = decoder.raw_decode(buffer)
            except json.JSONDecodeError as exc:
                if eof or len(buffer) >= MAX_FEATURE_BYTES:
                    raise ValueError(f"Malformed or oversized GeoJSON feature: {path.name}") from exc
                chunk = stream.read(_READ_CHUNK)
                eof = not chunk
                buffer += chunk
                continue
            if end > MAX_FEATURE_BYTES:
                raise ValueError(f"Oversized GeoJSON feature: {path.name}")
            if not isinstance(feature, dict) or feature.get("type") != "Feature":
                raise ValueError(f"Invalid GeoJSON feature in {path.name}")
            yield feature
            buffer = buffer[end:]


def _simplify(points: list[tuple[float, float]], tolerance: float) -> tuple[tuple[float, float], ...]:
    if len(points) <= 2:
        return tuple(points)
    result = [points[0]]
    previous = points[0]
    threshold2 = tolerance * tolerance
    for point in points[1:-1]:
        if (point[0] - previous[0]) ** 2 + (point[1] - previous[1]) ** 2 >= threshold2:
            result.append(point)
            previous = point
    result.append(points[-1])
    return tuple(result)


def simplify_coordinates(points, tolerance: float) -> tuple[tuple[float, float], ...]:
    """Return a display-only simplified path; source geometry remains cached intact."""
    return _simplify(list(points), max(0.0, float(tolerance)))


def _coordinates(geometry: dict, tolerance: float) -> tuple[tuple[tuple[float, float], ...], ...]:
    if not isinstance(geometry, dict):
        raise ValueError("Invalid GeoJSON geometry object")
    kind = geometry.get("type")
    raw = geometry.get("coordinates")
    if not isinstance(raw, list):
        raise ValueError("Invalid GeoJSON coordinate arrays")
    if kind == "Point":
        rings = [[raw]]
    elif kind == "MultiPoint":
        rings = [[point] for point in raw]
    elif kind == "LineString":
        rings = [raw]
    elif kind == "MultiLineString" or kind == "Polygon":
        rings = raw
    elif kind == "MultiPolygon":
        if not all(isinstance(polygon, list) and all(isinstance(ring, list) for ring in polygon)
                for polygon in raw):
            raise ValueError("Invalid GeoJSON polygon coordinate arrays")
        rings = [ring for polygon in raw for ring in polygon]
    else:
        raise ValueError(f"Unsupported Natural Earth geometry type: {kind}")
    if not isinstance(rings, list):
        raise ValueError("Invalid coordinate arrays in Natural Earth resource")
    parts = []
    for ring in rings:
        if not isinstance(ring, list):
            raise ValueError("Invalid coordinate sequence in Natural Earth resource")
        points = []
        for pair in ring:
            if not isinstance(pair, list) or len(pair) < 2:
                raise ValueError("Invalid coordinate in Natural Earth resource")
            longitude, latitude = pair[:2]
            if (not isinstance(longitude, (int, float)) or isinstance(longitude, bool)
                    or not isinstance(latitude, (int, float)) or isinstance(latitude, bool)
                    or not math.isfinite(longitude) or not math.isfinite(latitude)
                    or not -180 <= longitude <= 180 or not -90 <= latitude <= 90):
                raise ValueError("Out-of-range coordinate in Natural Earth resource")
            points.append((float(longitude), float(latitude)))
        if points:
            parts.append(_simplify(points, tolerance))
    return tuple(parts)


def _load_layer(key: str, grid_limit: int) -> CartographyLayer:
    filename, size, digest, feature_limit = _LAYERS[key]
    path = NATURAL_EARTH_DIR / filename
    _verify_resource(path, size, digest)
    tolerance = 0.0
    features = []
    feature_count = 0
    vertices = 0
    for feature in _feature_stream(path):
        feature_count += 1
        if feature_count > feature_limit or feature_count > MAX_FEATURES:
            raise ValueError(f"Natural Earth feature limit exceeded: {path.name}")
        properties = feature.get("properties")
        geometry = feature.get("geometry")
        if not isinstance(properties, dict) or not isinstance(geometry, dict):
            raise ValueError(f"Invalid Natural Earth feature structure: {path.name}")
        parts = _coordinates(geometry, tolerance)
        vertices += sum(len(part) for part in parts)
        if vertices > MAX_VERTICES:
            raise ValueError(f"Natural Earth vertex limit exceeded: {path.name}")
        if not parts:
            continue
        longitudes = [point[0] for part in parts for point in part]
        latitudes = [point[1] for part in parts for point in part]
        if key == "places":
            lon, lat = parts[0][0]
            bounds = (lon, lat, lon, lat)
        else:
            bounds = (min(longitudes), min(latitudes), max(longitudes), max(latitudes))
        name = str(properties.get("name_en") or properties.get("NAME_EN") or
            properties.get("name") or properties.get("NAME") or properties.get("ADMIN") or
            properties.get("NAMEASCII") or "")[:160]
        name_es = str(properties.get("name_es") or properties.get("NAME_ES") or name)[:160]
        features.append(MapFeature(name, name_es, bounds, parts))
    if not features:
        raise ValueError(f"Natural Earth layer has no usable features: {path.name}")
    cells: dict[tuple[int, int], list[int]] = {}
    grid_references = 0
    for index, item in enumerate(features):
        min_lon, min_lat, max_lon, max_lat = item.bounds
        for x in range(_grid_x(min_lon), _grid_x(max_lon) + 1):
            for y in range(_grid_y(min_lat), _grid_y(max_lat) + 1):
                cells.setdefault((x, y), []).append(index)
                grid_references += 1
                if grid_references > grid_limit:
                    raise ValueError(f"Natural Earth spatial index limit exceeded: {path.name}")
    return CartographyLayer(tuple(features), {cell: tuple(items) for cell, items in cells.items()},
        grid_references)


@lru_cache(maxsize=1)
def _load_natural_earth() -> NaturalEarthData:
    """Load verified local resources; cache the simplified, indexed geometry once."""
    license_path = NATURAL_EARTH_DIR / "LICENSE.md"
    _verify_resource(license_path, 4_636, LICENSE_SHA256)
    grid_budget = MAX_TOTAL_GRID_REFERENCES
    countries = _load_layer("countries", grid_budget)
    grid_budget -= countries.grid_reference_count
    provinces = _load_layer("provinces", grid_budget)
    grid_budget -= provinces.grid_reference_count
    places = _load_layer("places", grid_budget)
    total_vertices = sum(len(part) for layer in (countries, provinces, places)
        for feature in layer.features for part in feature.parts)
    if total_vertices > MAX_TOTAL_VERTICES:
        raise ValueError("Natural Earth total geometry limit exceeded")
    return NaturalEarthData(countries, provinces, places)


def load_natural_earth() -> NaturalEarthData:
    """Serialize the first local load so GUI/report callers share one cache."""
    with _LOAD_LOCK:
        return _load_natural_earth()


def project(longitude: float, latitude: float) -> tuple[float, float]:
    return ((longitude + 180.0) / 360.0 * WORLD_WIDTH,
        (90.0 - latitude) / 180.0 * WORLD_HEIGHT)


def unproject(x: float, y: float) -> tuple[float, float]:
    return (x / WORLD_WIDTH * 360.0 - 180.0,
        90.0 - y / WORLD_HEIGHT * 180.0)

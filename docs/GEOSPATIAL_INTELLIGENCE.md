# Geospatial Intelligence R4.3

## Scope

Geospatial review is an offline, read-only view over one explicitly selected, completed EIE run. It reuses `EXIF_GPS_COORDINATE`, `COORDINATE_TEXT`, and `URL_TEXT` artifacts and the existing image metadata returned by the multimedia pipeline. It does not introduce a new EXIF reader, open a map link, geocode a place name, or request network resources.

The local parser recognizes explicit coordinate pairs, `geo:` URIs, and Google Maps links whose URL already contains coordinates. Recognized short links such as `maps.app.goo.gl` remain visible with `UNKNOWN_LOCATION`; they are never resolved. Coordinates must be finite and fall within latitude -90..90 and longitude -180..180. Other URL hosts do not produce location observations.

## Provenance and meaning

Each typed `GeospatialObservation` retains the case, evidence, work-copy, analysis, and EIE run IDs; the source message and conversation IDs where present; original value and offsets; observed participant label; original/local timestamp and timestamp quality; source reference and SHA-256; and, for physical image metadata, stable `attachment_id` and attachment SHA-256.

The UI distinguishes `SHARED_LOCATION` (message text, `geo:` URI, or coordinates embedded in a recognized map link), `DECLARED_METADATA` (EXIF GPS), and `UNKNOWN_LOCATION` (unresolved links or invalid coordinates). EXIF values remain declared and unauthenticated. A shared location or a marker does not establish where a person or device was physically present. Missing message-to-attachment links are not inferred.

The service accepts a typed investigation snapshot, verifies the WhatsApp analysis provenance before and after reading the selected EIE run, applies limits of 20,000 candidate messages, 40,000 artifacts, 20,000 readable images, 1 MiB per retained message, 64 MiB total original message text, and 10,000 observations, supports cooperative cancellation, and refuses results when the shared context changes. A limit is recorded in the result. `GeospatialResult` retains both the verified analysis source SHA-256 and the selected EIE result SHA-256; audit events contain these hashes, operator, stable IDs, result count, and limits, not message text, links, or extracted content. The structured result is an in-memory object prepared for later report integration. R4.3 does not modify report generators or add persistence tables.

## Offline map and limits

`OfflineMapView` is a Qt graphics view with graticules, coordinate markers, pan and zoom controls. R5.4.1 adds Natural Earth v5.1.2 country boundaries, admin-1 provinces/states, and populated places from the bundled local GeoJSON resources. It uses only Python's `json`, Qt graphics, and standard-library hashing; no web engine, tile service, external map client, or GIS dependency is used.

The review surface includes a searchable and filterable inventory, a chronological table, and a technical inspector. Message and attachment navigation passes stable IDs to the existing Conversation and Multimedia routes. The application retains its shared case/evidence/work-copy/analysis/EIE context, Forensic Studio theme tokens, light/dark support, and Spanish/English labels.

### R5.4 resource availability (historical checkpoint)

No Natural Earth vector data was found under the project assets; the known Cartopy and GeoPandas dataset locations in the project environment were also absent. This release therefore retains the app-authored schematic as a clearly labeled fallback; it does not claim country, province, coast, or locality boundary coverage. No dataset was fetched over the network or copied from an unverified source. When a licensed Natural Earth resource is provided locally, it must be versioned with source attribution, applicable license text, and a recorded SHA-256 before it can replace this fallback. Existing coordinate observations, exact values, source references, and message navigation remain separate from map rendering.

### R5.4.1 bundled cartography

The user-supplied Natural Earth v5.1.2 resources are in `assets/cartography/natural-earth-5.1.2/`. Their lengths, SHA-256 values, version declaration, and the accompanying public-domain license text are recorded in that directory's `README.md`. Runtime verifies all four files before parsing. GeoJSON is decoded feature by feature with size, feature, vertex, coordinate-range, and geometry-type checks. Validated coordinates are cached and indexed in 10-degree cells; display paths are simplified to zoom-dependent tolerances, and Qt paints only features intersecting the exposed viewport. Loading starts only when the map is first shown and runs in the shared Qt thread pool so ordinary application startup and the GUI thread remain responsive. Country/coast outlines appear at world scale, administrative lines and labels at regional zoom, and populated-place symbols/labels at closer zoom. Selecting observations retains existing stable IDs and the exact source coordinates; marker grouping remains display-only.

The exact feature counts in these hash-pinned source files are 242 countries, 4,596 admin-1 states/provinces, and 7,342 populated places. The validation test counts the original Feature members and requires equality with each loaded layer; any omission fails the test. The earlier `>10,000` places threshold was unrelated to this Natural Earth dataset and has been replaced with these source-backed checks.

If a resource is absent, linked, changed, malformed, over a configured bound, or has invalid coordinates, the vector map is disabled and the existing schematic remains. Both map titles explicitly identify the fallback. New report exports use the same verified local geometries when available; otherwise the figure states that it uses the schematic fallback. The figure is inventoried as an export derivative tied to the selected verified result, with a limitation that the base map is context and is not source evidence. Existing report bundles and historical result hashes are not rewritten.

The PyInstaller spec already includes the full `assets/` tree. The R5.4.1 build script additionally checks the four resource files' byte lengths and SHA-256 in the frozen `_internal/assets/cartography/natural-earth-5.1.2/` directory. This packaging check must pass in the independent Windows build.

R5.4 groups markers with exactly equal latitude/longitude for display. Every observation remains in the typed result and inventory; the group tooltip lists stable observation IDs. Selecting a group prompts for one source record before navigation; groups above 100 entries require selecting an inventory row. The zoom percentage describes the current view transform relative to the fitted observation extent, not a distance scale or ground resolution. Pan, wheel/buttons, recentering, and an expanded offline view operate only on local Qt graphics.

## Synthetic evidence and validation

`elowen.utils.synthetic_geospatial.build_synthetic_geospatial_zip()` creates a byte-reproducible ZIP containing a synthetic chat with a text coordinate, a Google Maps coordinate URL, an unresolved short link, a `geo:` URI, and a synthetic JPEG with EXIF GPS. The manifest records member hashes and the archive hash. No real names or locations are used.

`tests/test_cartography.py` covers a synthetic FeatureCollection, invalid coordinate rejection, projection round trips, and spatial-grid queries. A resource test verifies the real bundled Natural Earth layers, geometry ranges, and regional queries. The Qt regression waits for the asynchronous local load and checks that all three vector layers coexist with a synthetic observation marker. The report figure uses local cartography in new exports only.

To create an external demonstration fixture, choose a new empty directory outside the project, its `workspace/`, `datasets/`, the protected projects, and the backup directory:

```cmd
cd /d %USERPROFILE%\Documents\Elowen-Source
scripts\generate_synthetic_geospatial.cmd "%USERPROFILE%\Documents\Elowen-Geospatial-Synthetic"
```

No additional dependency was introduced. The automated tests use synthetic records and `tmp_path`; Qt offscreen checks do not replace interactive Windows visual review.

## Acceptance limits

- Existing EIE artifacts only; the selected EIE run must match case/evidence/analysis and work-copy context.
- Link parsing is syntactic and local. Unknown/short links do not yield coordinates.
- Coordinates, EXIF fields, participant labels, and dates retain source limitations; no identity, authorship, authenticity, or physical-presence inference is made.
- Results are not persisted as historical geospatial runs in this release candidate.
- The local schematic has no street-level, address, political-boundary, or routing detail.


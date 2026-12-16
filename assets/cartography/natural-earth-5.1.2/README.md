# Natural Earth local map resources

These source datasets are the Natural Earth v5.1.2 vector layers supplied for the R5.4.1 offline map. The application reads only these bundled files; it does not contact a tile server, geocoder, or other network service.

The accompanying `LICENSE.md` states that Natural Earth raster and vector map data are public domain and that attribution is optional. Elowen retains that license text alongside the resources. Attribution used in the application: “Made with Natural Earth.” Geographic boundaries and place labels are contextual cartography, not forensic evidence and not proof of presence, jurisdiction, or location accuracy.

## Resource inventory

| Layer | Features | Bytes | SHA-256 |
|---|---:|---:|---|
| `ne_50m_admin_0_countries.geojson` | 242 | 3,083,490 | `3e458fc036ad0a66411f2c1e6cac49c5d7bfb81cb1123bc513b22511a2b7fdeb` |
| `ne_10m_admin_1_states_provinces.geojson` | 4,596 | 40,726,851 | `22d0e3ad85eb3e27f17cabf8ba2d50e554fbc27a87796ff891d958185da62fb5` |
| `ne_10m_populated_places_simple.geojson` | 7,342 | 4,932,147 | `fd3fa867a320cbd5c5b6bb5bc550afeec2939fb2cef688e508007282a55ac42f` |
| `LICENSE.md` | — | 4,636 | `2631b5b39b6d1acc56de75235109b5af2dbb4b0ac5a127b6f06185977247fd4b` |

Feature counts above come from the exact local GeoJSON files whose byte lengths and SHA-256 values are listed in the same table. The cartography regression rescans parsed source Feature members and requires equality with loaded features, so any excluded feature fails validation. The expected counts are 242, 4,596, and 7,342 respectively; the populated-place count is the complete Natural Earth layer, not a reduced or invented set.

The application verifies each expected byte length and SHA-256 before parsing. A missing, changed, linked, malformed, or out-of-range layer disables the Natural Earth renderer and explicitly marks the schematic fallback. The GeoJSON FeatureCollections are read incrementally; validated source coordinates are cached and spatially indexed in memory, while display paths are simplified at zoom-dependent tolerances and queried by viewport. No source dataset is rewritten.

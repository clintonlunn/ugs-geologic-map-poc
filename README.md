# UGS Geologic Map — Cloud-Native Tile POC

Proof-of-concept for replacing UGS ArcGIS MapServer geologic map tiles with
cloud-native static files (PMTiles) rendered server-side by Mapnik.

**Test quad:** Richfield 30x60 minute quadrangle, Utah

## Approach

**Hybrid rendering:** vector tiles for solid fills + lines (crisp at any zoom),
raster tiles only for the 29 patterned units (hatching/stippling that can't be
faithfully reproduced with client-side fill-pattern).

### Raster layer (pattern overlay)
Pre-rendered with [Mapnik](https://mapnik.org/) as transparent PNGs — only the
29 patterned geologic units are rendered, everything else is transparent.
Packaged as [PMTiles](https://github.com/protomaps/PMTiles) for static hosting.

### Vector layers (everything else, rendered client-side by MapLibre)
- Unit polygon fills (170 units, solid colors)
- Contact lines (hairlines, solid + dashed)
- Fault lines (with dash/dashdot/dashdotdot styles)
- Fold axes (magenta, solid + dashed)
- Shorelines (cyan, solid + dashed)
- Strike/dip symbols, caldera margins, sinkholes
- Fault teeth, fold arrows
- Leader lines
- Annotation text outlines

## Results

### Full raster approach (`render_full.py`)
| Metric | Value |
|--------|-------|
| Tile size | 1024px (4x HI-DPI) |
| Zoom range | z8–z16 |
| Tile count | ~43,000 |
| Output size | ~340 MB (z8–z15), ~1 GB (z8–z16) |
| Render time | ~45 min (single-threaded) |

### Hybrid approach (`render_patterns.py`)
| Metric | Value |
|--------|-------|
| Tile size | 1024px (4x HI-DPI) |
| Zoom range | z8–z15 |
| Tile count | ~4,500 (skips ~6,500 blank) |
| Output size | ~275 MB (pattern overlay only) |
| Vector tiles | ~22 MB (all layers combined) |
| Total | ~297 MB |

At z13 (ArcGIS reference scale), line widths, dash patterns, and pattern fills
match the ArcGIS MapServer output closely.

## Repository Structure

```
render_full.py          # Full raster Mapnik rendering (all layers)
render_patterns.py      # Pattern-only raster rendering (hybrid approach)
data/                   # Source GeoJSON + ArcGIS renderer definitions
  units_style.geojson   # Unit polygons (5,259 features, fill colors + sym)
  contacts_style.geojson
  faults_style.geojson
  richfield_folds.geojson
  symbols_arc.geojson   # Point/line symbols (strike/dip, etc.)
  symbols_poly.geojson  # Polygon symbols (fault teeth, fold arrows)
  leaders.geojson       # Leader lines
  annotations.geojson   # Annotation text outlines
  renderers/            # ArcGIS symbol definitions (reference)
patterns/
  z13/                  # Native-resolution pattern fill PNGs (29 patterns)
output/                 # Build artifacts (git-ignored)
  vector/               # Small vector overlay PMTiles
  raster/               # Raster PMTiles (full + pattern-only)
viewer/
  compare3.html         # Full raster vs ArcGIS comparison
  compare5.html         # Hybrid (vector + raster patterns) vs ArcGIS
  proxy.js              # CORS proxy for ArcGIS reference tiles
```

## Prerequisites

- Python 3 with `python3-mapnik` (`apt install python3-mapnik`)
- [pmtiles CLI](https://github.com/protomaps/go-pmtiles) (`go install github.com/protomaps/go-pmtiles/cmd/pmtiles@latest`)
- Node.js (for the comparison viewer proxy)

## Usage

### Render tiles

```bash
# Full raster (all layers baked into raster)
python3 render_full.py

# Pattern-only raster (for hybrid approach)
python3 render_patterns.py
```

### View the result

```bash
# Serve PMTiles (both raster + vector)
pmtiles serve output/ --port 8765

# Start the CORS proxy for ArcGIS comparison (optional)
cd viewer && node proxy.js &

# Open the comparison viewer
npx serve viewer/ --port 8766
```

Then open:
- http://localhost:8766/compare3.html — Full raster vs ArcGIS
- http://localhost:8766/compare5.html — Hybrid vs ArcGIS

## Production Deployment

For the full state (~61 quads), estimated sizes:

| Approach | Size per quad | Statewide estimate |
|----------|---------------|-------------------|
| Full raster (z8–z15, 1024px) | ~340 MB | ~17 GB |
| Hybrid (patterns raster + vector) | ~297 MB | ~15 GB |
| Hybrid + WebP | ~150–200 MB | ~8–10 GB |

Hosted on GCS with CDN — cost is minimal (~$0.40/month storage).

## License

Source data from the Utah Geological Survey (UGS). Pattern images derived from
FGDC geologic map symbolization standards.

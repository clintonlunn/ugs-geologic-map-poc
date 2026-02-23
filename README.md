# UGS Geologic Map — Cloud-Native Tile POC

Proof-of-concept for replacing UGS ArcGIS MapServer geologic map tiles with
cloud-native static files (PMTiles) rendered server-side by Mapnik.

**Test quad:** Richfield 30x60 minute quadrangle, Utah

## Approach

Pre-render geologic map tiles with [Mapnik](https://mapnik.org/) to raster PNGs,
packaged as [PMTiles](https://github.com/protomaps/PMTiles) for static hosting.

Raster tiles include:
- Unit polygon fills (170 unique units, solid colors)
- Pattern fills (29 units with hatching/stippling/symbols)
- Contact lines (0.05pt hairlines, solid + dashed)
- Fault lines (0.8pt, with dash/dashdot/dashdotdot styles)
- Fold axes (0.8pt magenta, solid + dashed)

Vector overlays (separate PMTiles, rendered client-side by MapLibre):
- Strike/dip symbols, caldera margins, sinkholes
- Fault teeth, fold arrows
- Leader lines
- Annotation text outlines

## Results

| Metric | Value |
|--------|-------|
| Tile size | 1024px (4x HI-DPI) |
| Zoom range | z8–z16 |
| Tile count | ~43,000 |
| Output size | ~1 GB (raster PMTiles) |
| Render time | ~45 min (single-threaded) |

At z13 (ArcGIS reference scale), line widths, dash patterns, and pattern fills
match the ArcGIS MapServer output closely.

## Repository Structure

```
render_full.py          # Main Mapnik rendering script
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
viewer/
  compare3.html         # Side-by-side comparison: ours vs ArcGIS
  proxy.js              # CORS proxy for ArcGIS reference tiles
```

## Prerequisites

- Python 3 with `python3-mapnik` (`apt install python3-mapnik`)
- [pmtiles CLI](https://github.com/protomaps/go-pmtiles) (`go install github.com/protomaps/go-pmtiles/cmd/pmtiles@latest`)
- Node.js (for the comparison viewer proxy)

## Usage

### Generate pattern images for all zoom levels

The script generates patterns on-the-fly during rendering, but the `patterns/z13/`
directory contains the native-resolution source PNGs. Other zoom levels are
generated automatically by `render_full.py`.

### Render tiles

```bash
python3 render_full.py
```

This produces `output/richfield_raster_v2.mbtiles` and converts it to
`output/richfield_raster_v2.pmtiles`.

### View the result

```bash
# Serve the PMTiles
pmtiles serve output/ --port 8765

# Start the CORS proxy for ArcGIS comparison (optional)
cd viewer && node proxy.js &

# Open the comparison viewer
# (use any static file server, e.g., npx serve)
npx serve viewer/ --port 8766
```

Then open http://localhost:8766/compare3.html

## Size Optimization Ideas

The ~1 GB output for one quad is large. Potential reductions:

| Change | Estimated savings |
|--------|-------------------|
| Max zoom z15 instead of z16 | ~650 MB (z16 alone) |
| WebP instead of PNG | 30–50% smaller |
| 512px tiles instead of 1024px | ~75% smaller |
| All three combined | ~50–80 MB total |

For the full state (~30 quads), raster at current settings would be ~30 GB.
Vector PMTiles for the same area would be ~500 MB but requires client-side
pattern fill rendering (deck.gl FillStyleExtension or similar).

## License

Source data from the Utah Geological Survey (UGS). Pattern images derived from
FGDC geologic map symbolization standards.

#!/usr/bin/env python3
"""
Render full geologic map raster tiles with:
- Unit polygons (fill + pattern)
- Contact lines
- Fault lines (with dash patterns)
All at ArcGIS-matching widths and styles.
"""
import mapnik
import sqlite3
import os
import math
import json
import time

TILE_SIZE = 1024
HI_DPI = TILE_SIZE / 256  # 2x: all pixel values (widths, dashes) must be multiplied by this
MIN_ZOOM = 8
MAX_ZOOM = 16
REF_ZOOM = 13  # ArcGIS reference scale zoom

# Richfield 30x60 quad bounds (approximate, in EPSG:4326)
BOUNDS_LON = (-113.0, -111.5)
BOUNDS_LAT = (38.5, 39.0)

# Web Mercator projection
MERC_SRS = '+proj=merc +a=6378137 +b=6378137 +lat_ts=0 +lon_0=0 +x_0=0 +y_0=0 +k=1 +units=m +nadgrids=@null +wktext +no_defs +type=crs'
WGS84_SRS = '+proj=longlat +datum=WGS84 +no_defs'

def lon_to_x(lon, zoom):
    return int((lon + 180) / 360 * (1 << zoom))

def lat_to_y(lat, zoom):
    lat_rad = math.radians(lat)
    return int((1 - math.log(math.tan(lat_rad) + 1/math.cos(lat_rad)) / math.pi) / 2 * (1 << zoom))

def tile_bounds_mercator(x, y, z):
    """Get tile bounds in Web Mercator (EPSG:3857)"""
    n = 1 << z
    # Tile bounds in lon/lat
    lon1 = x / n * 360 - 180
    lon2 = (x + 1) / n * 360 - 180
    lat1 = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + 1) / n))))
    lat2 = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    # Convert to mercator
    def to_merc(lon, lat):
        x = lon * 20037508.342789244 / 180
        y = math.log(math.tan((90 + lat) * math.pi / 360)) / (math.pi / 180)
        y = y * 20037508.342789244 / 180
        return x, y
    x1, y1 = to_merc(lon1, lat1)
    x2, y2 = to_merc(lon2, lat2)
    return mapnik.Box2d(x1, y1, x2, y2)


# ArcGIS line width (pts) at reference scale.
# Mapnik stroke-width is in pixels; at 256px tiles these pts map well.
# Scale factor for line widths: at reference zoom 13, use native width.
# At other zooms, scale by 2^(zoom - REF_ZOOM) to keep constant geographic width.

# Line style definitions from ArcGIS renderer_lines.json
# Format: (TYPE, SUBTYPE, MODIFIER) -> (width_pts, style, color_rgba)
LINE_STYLES = {
    # Contacts
    ('contact', '', 'well located'):         (0.05, 'solid', [0,0,0,255]),
    ('contact', '', 'approximately located'): (0.05, 'dashdot', [0,0,0,255]),
    # Faults
    ('fault', 'normal', 'well located'):               (0.8, 'solid', [0,0,0,255]),
    ('fault', 'normal', 'approximately located'):       (0.8, 'dashdot', [0,0,0,255]),
    ('fault', 'normal', 'concealed'):                  (0.8, 'dash', [0,0,0,255]),
    ('fault', 'normal', 'queried well located'):       (0.8, 'solid', [0,0,0,255]),
    ('fault', 'normal', 'queried approximately located'): (0.8, 'dashdot', [0,0,0,255]),
    ('fault', 'thrust', 'well located'):               (0.8, 'solid', [0,0,0,255]),
    ('fault', 'thrust', 'approximately located'):       (0.8, 'dashdot', [0,0,0,255]),
    ('fault', 'thrust', 'concealed'):                  (0.8, 'dash', [0,0,0,255]),
    ('fault', 'attenuation', 'well located'):          (0.8, 'solid', [0,0,0,255]),
    ('fault', 'dextral', 'well located'):              (0.8, 'solid', [0,0,0,255]),
    ('fault', 'dextral', 'approximately located'):      (0.8, 'dashdot', [0,0,0,255]),
    ('fault', 'dextral', 'concealed'):                 (0.8, 'dash', [0,0,0,255]),
    ('fault', 'sinistral', 'well located'):            (0.8, 'solid', [0,0,0,255]),
    ('fault', 'unknown', 'well located'):              (0.8, 'solid', [0,0,0,255]),
    ('fault', 'unknown', 'approximately located'):      (0.8, 'dashdot', [0,0,0,255]),
    ('fault', 'unknown', 'concealed'):                 (0.8, 'dash', [0,0,0,255]),
    ('fault', '', 'geophysical'):                      (0.8, 'dashdotdot', [0,0,0,255]),
    # Detachment
    ('detachment', '', 'well located'):  (0.5, 'solid', [0,0,0,255]),
    ('detachment', '', 'inferred'):      (0.5, 'dashdot', [0,0,0,255]),
    # Caldera margin
    ('caldera margin', '', 'well located'):           (1.0, 'solid', [0,0,0,255]),
    ('caldera margin', '', 'approximately located'):   (1.0, 'dashdot', [0,0,0,255]),
    ('caldera margin', '', 'concealed'):              (1.0, 'dash', [0,0,0,255]),
    # Headscarp
    ('headscarp', '', ''):  (0.5, 'solid', [0,0,0,255]),
    # Lineament
    ('lineament', '', ''):  (0.6, 'dashdot', [0,0,0,255]),
    # Shorelines
    ('shoreline', 'Bonneville', 'well located'):   (0.5, 'solid', [0,161,199,255]),
    ('shoreline', 'Bonneville', 'inferred'):        (0.5, 'dashdot', [0,161,199,255]),
    ('shoreline', 'Bonneville', 'concealed'):       (0.5, 'dash', [0,161,199,255]),
    ('shoreline', 'Provo', 'well located'):        (0.5, 'solid', [0,161,199,255]),
    ('shoreline', 'Provo', 'inferred'):             (0.5, 'dashdot', [0,161,199,255]),
    ('shoreline', 'Provo', 'queried inferred'):     (0.5, 'dashdot', [0,161,199,255]),
    ('shoreline', 'Provo', 'concealed'):            (0.5, 'dash', [0,161,199,255]),
    # Water / map boundary
    ('water boundary', '', ''):  (0.05, 'solid', [0,0,0,255]),
    ('map boundary', '', ''):    (0.3, 'solid', [0,0,0,255]),
}

# Folds from renderer_folds.json
FOLD_STYLES = {
    'concealed':    (0.8, 'dashdot', [240,3,127,255]),
    'well located': (0.8, 'solid', [240,3,127,255]),
}

def build_pattern_mapping(geojson_path, pattern_dir):
    """Build mapping from GeoJSON sym values to pattern filenames dynamically."""
    import re as _re
    with open(geojson_path) as f:
        gj = json.load(f)

    pattern_files = set(
        fn.replace('.png', '') for fn in os.listdir(pattern_dir)
        if fn.endswith('.png') and '_marks' not in fn and fn != '_none.png'
    )

    # Collect unique (sym, _fill) pairs
    sym_fills = {}
    for feat in gj['features']:
        sym = feat['properties'].get('sym', '')
        fill = feat['properties'].get('_fill', '')
        if sym and sym not in sym_fills:
            sym_fills[sym] = fill

    def sym_to_filename(sym):
        s = sym.replace('/', '_').replace(' ', '_').replace('(', '').replace(')', '').replace(',', '_')
        return _re.sub(r'_+', '_', s).strip('_')

    # Only include syms that have a matching pattern file
    mapping = {}
    for sym, fill in sym_fills.items():
        fn = sym_to_filename(sym)
        if fn in pattern_files:
            mapping[sym] = (fill, fn)

    return mapping

# Resolve paths relative to this script's directory
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(SCRIPT_DIR, 'data')
PATTERN_DIR_BASE = os.path.join(SCRIPT_DIR, 'patterns')
OUTPUT_DIR = os.path.join(SCRIPT_DIR, 'output')

GEOJSON_PATH = os.path.join(DATA_DIR, 'units_style.geojson')
PATTERN_UNITS = build_pattern_mapping(GEOJSON_PATH, os.path.join(PATTERN_DIR_BASE, f'z{REF_ZOOM}'))


def generate_mapnik_xml(zoom):
    """Generate Mapnik XML style for a specific zoom level."""
    # For HI_DPI tiles, patterns need proportional scaling: offset = log2(HI_DPI)
    pattern_zoom = zoom + int(math.log2(HI_DPI))
    pattern_dir = os.path.join(PATTERN_DIR_BASE, f'z{pattern_zoom}') + '/'

    # Line width scale factor (includes HI_DPI multiplier for 512px tiles)
    line_scale = 2 ** (zoom - REF_ZOOM) * HI_DPI

    # ArcGIS esriSLS dash templates — measured from actual ArcGIS export.
    # At z14/1024px: 0.8pt fault renders ~11px dots with ~10px gaps.
    # Multipliers are relative to the rendered line width.
    def dash_for(width_px, style):
        """Generate dash-array string proportional to the rendered line width."""
        if style == 'dash':
            template = [1.7, 1.5]          # square-ish dots
        elif style == 'dashdot':
            template = [3.5, 1.5, 1.0, 1.5]  # long dash, gap, dot, gap
        elif style == 'dashdotdot':
            template = [3.5, 1.5, 1.0, 1.5, 1.0, 1.5]
        else:
            return ''
        scaled = [max(0.5, m * width_px) for m in template]
        return ','.join(f'{v:.1f}' for v in scaled)

    xml = f'''<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE Map[]>
<Map srs="{MERC_SRS}" background-color="#f5f3f0">

  <FileSource name="patterns">{pattern_dir}</FileSource>

  <!-- ============ UNIT FILLS ============ -->
  <Style name="units" filter-mode="first">
'''
    # Pattern units — sym contains special chars (/, spaces, parens)
    # so we need to quote them properly in Mapnik filters
    for sym, (fill, filename) in PATTERN_UNITS.items():
        # Mapnik filter string values use single quotes; escape any internal quotes
        safe_sym = sym.replace("'", "\\'")
        xml += f'''
    <Rule>
      <Filter>[sym] = '{safe_sym}'</Filter>
      <PolygonSymbolizer fill="{fill}" />
      <PolygonPatternSymbolizer base="patterns" file="{filename}.png" alignment="global" />
    </Rule>
'''
    # Catch-all for non-patterned units
    xml += '''
    <Rule>
      <ElseFilter/>
      <PolygonSymbolizer fill="[_fill]" />
    </Rule>
  </Style>

  <!-- ============ CONTACTS ============ -->
  <Style name="contacts" filter-mode="first">
'''
    # Contact: 0.05pt hairline
    w_contact = max(0.05, 0.05 * line_scale)
    xml += f'''
    <Rule>
      <Filter>[m] = 'well located'</Filter>
      <LineSymbolizer stroke="rgb(0,0,0)" stroke-width="{w_contact:.2f}" />
    </Rule>
    <Rule>
      <Filter>[m] = 'approximately located'</Filter>
      <LineSymbolizer stroke="rgb(0,0,0)" stroke-width="{w_contact:.2f}" stroke-dasharray="{dash_for(w_contact, 'dashdot')}" />
    </Rule>
  </Style>

  <!-- ============ FAULTS ============ -->
  <Style name="faults" filter-mode="first">
'''
    # Faults: 0.8pt
    w_fault = max(0.5, 0.8 * line_scale)
    xml += f'''
    <Rule>
      <Filter>[t] = 'fault' and ([m] = 'well located' or [m] = 'queried well located')</Filter>
      <LineSymbolizer stroke="rgb(0,0,0)" stroke-width="{w_fault:.2f}" />
    </Rule>
    <Rule>
      <Filter>[t] = 'fault' and ([m] = 'approximately located' or [m] = 'queried approximately located')</Filter>
      <LineSymbolizer stroke="rgb(0,0,0)" stroke-width="{w_fault:.2f}" stroke-dasharray="{dash_for(w_fault, 'dashdot')}" />
    </Rule>
    <Rule>
      <Filter>[t] = 'fault' and [m] = 'concealed'</Filter>
      <LineSymbolizer stroke="rgb(0,0,0)" stroke-width="{w_fault:.2f}" stroke-dasharray="{dash_for(w_fault, 'dash')}" />
    </Rule>
    <Rule>
      <Filter>[t] = 'fault' and [m] = 'geophysical'</Filter>
      <LineSymbolizer stroke="rgb(0,0,0)" stroke-width="{w_fault:.2f}" stroke-dasharray="{dash_for(w_fault, 'dashdotdot')}" />
    </Rule>
'''
    # Detachment: 0.5pt
    w_det = max(0.3, 0.5 * line_scale)
    xml += f'''
    <Rule>
      <Filter>[t] = 'detachment' and [m] = 'well located'</Filter>
      <LineSymbolizer stroke="rgb(0,0,0)" stroke-width="{w_det:.2f}" />
    </Rule>
    <Rule>
      <Filter>[t] = 'detachment' and [m] = 'inferred'</Filter>
      <LineSymbolizer stroke="rgb(0,0,0)" stroke-width="{w_det:.2f}" stroke-dasharray="{dash_for(w_det, 'dashdot')}" />
    </Rule>
'''
    # Caldera margin: 1.0pt
    w_cal = max(0.5, 1.0 * line_scale)
    xml += f'''
    <Rule>
      <Filter>[t] = 'caldera margin' and [m] = 'well located'</Filter>
      <LineSymbolizer stroke="rgb(0,0,0)" stroke-width="{w_cal:.2f}" />
    </Rule>
    <Rule>
      <Filter>[t] = 'caldera margin' and [m] = 'approximately located'</Filter>
      <LineSymbolizer stroke="rgb(0,0,0)" stroke-width="{w_cal:.2f}" stroke-dasharray="{dash_for(w_cal, 'dashdot')}" />
    </Rule>
    <Rule>
      <Filter>[t] = 'caldera margin' and [m] = 'concealed'</Filter>
      <LineSymbolizer stroke="rgb(0,0,0)" stroke-width="{w_cal:.2f}" stroke-dasharray="{dash_for(w_cal, 'dash')}" />
    </Rule>
'''
    # Headscarp: 0.5pt
    xml += f'''
    <Rule>
      <Filter>[t] = 'headscarp'</Filter>
      <LineSymbolizer stroke="rgb(0,0,0)" stroke-width="{w_det:.2f}" />
    </Rule>
'''
    # Lineament: 0.6pt
    w_lin = max(0.3, 0.6 * line_scale)
    xml += f'''
    <Rule>
      <Filter>[t] = 'lineament'</Filter>
      <LineSymbolizer stroke="rgb(0,0,0)" stroke-width="{w_lin:.2f}" stroke-dasharray="{dash_for(w_lin, 'dashdot')}" />
    </Rule>
'''
    # Shorelines: 0.5pt cyan
    w_shore = max(0.3, 0.5 * line_scale)
    xml += f'''
    <Rule>
      <Filter>[t] = 'shoreline' and ([m] = 'well located')</Filter>
      <LineSymbolizer stroke="rgb(0,161,199)" stroke-width="{w_shore:.2f}" />
    </Rule>
    <Rule>
      <Filter>[t] = 'shoreline' and ([m] = 'inferred' or [m] = 'queried inferred')</Filter>
      <LineSymbolizer stroke="rgb(0,161,199)" stroke-width="{w_shore:.2f}" stroke-dasharray="{dash_for(w_shore, 'dashdot')}" />
    </Rule>
    <Rule>
      <Filter>[t] = 'shoreline' and [m] = 'concealed'</Filter>
      <LineSymbolizer stroke="rgb(0,161,199)" stroke-width="{w_shore:.2f}" stroke-dasharray="{dash_for(w_shore, 'dash')}" />
    </Rule>
'''
    # Water boundary (very thin)
    xml += f'''
    <Rule>
      <Filter>[t] = 'water boundary'</Filter>
      <LineSymbolizer stroke="rgb(0,0,0)" stroke-width="0.1" />
    </Rule>
'''
    # Map boundary
    w_map = max(0.2, 0.3 * line_scale)
    xml += f'''
    <Rule>
      <Filter>[t] = 'map boundary'</Filter>
      <LineSymbolizer stroke="rgb(0,0,0)" stroke-width="{w_map:.2f}" />
    </Rule>
  </Style>

  <!-- ============ FOLDS ============ -->
  <Style name="folds">
'''
    w_fold = max(0.5, 0.8 * line_scale)
    xml += f'''
    <Rule>
      <Filter>[MODIFIER] = 'well located'</Filter>
      <LineSymbolizer stroke="rgb(240,3,127)" stroke-width="{w_fold:.2f}" />
    </Rule>
    <Rule>
      <Filter>[MODIFIER] = 'concealed'</Filter>
      <LineSymbolizer stroke="rgb(240,3,127)" stroke-width="{w_fold:.2f}" stroke-dasharray="{dash_for(w_fold, 'dashdot')}" />
    </Rule>
  </Style>

  <!-- ============ DATA LAYERS ============ -->
  <Layer name="units" srs="{WGS84_SRS}">
    <StyleName>units</StyleName>
    <Datasource>
      <Parameter name="type">geojson</Parameter>
      <Parameter name="file">{os.path.join(DATA_DIR, 'units_style.geojson')}</Parameter>
    </Datasource>
  </Layer>

  <Layer name="contacts" srs="{WGS84_SRS}">
    <StyleName>contacts</StyleName>
    <Datasource>
      <Parameter name="type">geojson</Parameter>
      <Parameter name="file">{os.path.join(DATA_DIR, 'contacts_style.geojson')}</Parameter>
    </Datasource>
  </Layer>

  <Layer name="faults" srs="{WGS84_SRS}">
    <StyleName>faults</StyleName>
    <Datasource>
      <Parameter name="type">geojson</Parameter>
      <Parameter name="file">{os.path.join(DATA_DIR, 'faults_style.geojson')}</Parameter>
    </Datasource>
  </Layer>

  <Layer name="folds" srs="{WGS84_SRS}">
    <StyleName>folds</StyleName>
    <Datasource>
      <Parameter name="type">geojson</Parameter>
      <Parameter name="file">{os.path.join(DATA_DIR, 'richfield_folds.geojson')}</Parameter>
    </Datasource>
  </Layer>

</Map>'''
    return xml


def render_tiles():
    """Render all tiles for z8-14 into MBTiles."""
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    mbtiles_path = os.path.join(OUTPUT_DIR, 'richfield_raster_v2.mbtiles')
    if os.path.exists(mbtiles_path):
        os.remove(mbtiles_path)
    # Also clean up stale journal/wal files
    for ext in ['-journal', '-wal', '-shm']:
        p = mbtiles_path + ext
        if os.path.exists(p):
            os.remove(p)

    conn = sqlite3.connect(mbtiles_path)
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('PRAGMA synchronous=OFF')
    c = conn.cursor()
    c.execute('CREATE TABLE tiles (zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB)')
    c.execute('CREATE TABLE metadata (name TEXT, value TEXT)')
    c.execute("INSERT INTO metadata VALUES ('name','richfield_raster')")
    c.execute("INSERT INTO metadata VALUES ('format','png')")
    c.execute("INSERT INTO metadata VALUES ('type','overlay')")
    c.execute("INSERT INTO metadata VALUES ('minzoom',?)", (MIN_ZOOM,))
    c.execute("INSERT INTO metadata VALUES ('maxzoom',?)", (MAX_ZOOM,))

    total_tiles = 0
    start = time.time()

    for zoom in range(MIN_ZOOM, MAX_ZOOM + 1):
        # Generate and save style XML
        xml = generate_mapnik_xml(zoom)
        style_path = os.path.join(OUTPUT_DIR, f'geologic_map_full_z{zoom}.xml')
        with open(style_path, 'w') as f:
            f.write(xml)

        # Create Mapnik map
        m = mapnik.Map(TILE_SIZE, TILE_SIZE)
        mapnik.load_map(m, style_path)

        # Calculate tile range
        x_min = lon_to_x(BOUNDS_LON[0], zoom)
        x_max = lon_to_x(BOUNDS_LON[1], zoom)
        y_min = lat_to_y(BOUNDS_LAT[1], zoom)  # Note: y is inverted
        y_max = lat_to_y(BOUNDS_LAT[0], zoom)

        zoom_tiles = 0
        for x in range(x_min, x_max + 1):
            for y in range(y_min, y_max + 1):
                bbox = tile_bounds_mercator(x, y, zoom)
                m.zoom_to_box(bbox)

                im = mapnik.Image(TILE_SIZE, TILE_SIZE)
                mapnik.render(m, im)

                # Convert to PNG bytes
                png_data = im.tostring('png256')

                # MBTiles uses TMS y-coordinate (flipped)
                tms_y = (1 << zoom) - 1 - y
                c.execute('INSERT INTO tiles VALUES (?,?,?,?)', (zoom, x, tms_y, png_data))
                zoom_tiles += 1

        conn.commit()
        total_tiles += zoom_tiles
        elapsed = time.time() - start
        print(f'  z{zoom}: {zoom_tiles} tiles ({elapsed:.1f}s)')

    c.execute('CREATE UNIQUE INDEX idx_tiles ON tiles (zoom_level, tile_column, tile_row)')
    conn.commit()
    conn.close()

    elapsed = time.time() - start
    print(f'\nTotal: {total_tiles} tiles in {elapsed:.1f}s')
    print(f'Output: {mbtiles_path}')
    return mbtiles_path


if __name__ == '__main__':
    print('Rendering full geologic map tiles (units + contacts + faults + folds)...')
    mbtiles_path = render_tiles()

    # Convert to PMTiles
    pmtiles_path = mbtiles_path.replace('.mbtiles', '.pmtiles')
    print(f'\nConverting to PMTiles...')
    os.system(f'pmtiles convert {mbtiles_path} {pmtiles_path}')

    size_mb = os.path.getsize(pmtiles_path) / (1024*1024)
    print(f'Output: {pmtiles_path} ({size_mb:.1f} MB)')

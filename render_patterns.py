#!/usr/bin/env python3
"""
Render ONLY the 29 patterned geologic units as raster tiles.
Solid-fill units, contacts, faults, folds are handled by vector tiles.
Output: transparent PNGs with just pattern fills (fill color + pattern overlay).
"""
import mapnik
import sqlite3
import os
import math
import json
import time

TILE_SIZE = 1024
HI_DPI = TILE_SIZE / 256
MIN_ZOOM = 8
MAX_ZOOM = 15
REF_ZOOM = 13

BOUNDS_LON = (-113.0, -111.5)
BOUNDS_LAT = (38.5, 39.0)

MERC_SRS = '+proj=merc +a=6378137 +b=6378137 +lat_ts=0 +lon_0=0 +x_0=0 +y_0=0 +k=1 +units=m +nadgrids=@null +wktext +no_defs +type=crs'
WGS84_SRS = '+proj=longlat +datum=WGS84 +no_defs'

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(SCRIPT_DIR, 'data')
PATTERN_DIR_BASE = os.path.join(SCRIPT_DIR, 'patterns')
OUTPUT_DIR = os.path.join(SCRIPT_DIR, 'output', 'raster')

GEOJSON_PATH = os.path.join(DATA_DIR, 'units_style.geojson')


def lon_to_x(lon, zoom):
    return int((lon + 180) / 360 * (1 << zoom))

def lat_to_y(lat, zoom):
    lat_rad = math.radians(lat)
    return int((1 - math.log(math.tan(lat_rad) + 1/math.cos(lat_rad)) / math.pi) / 2 * (1 << zoom))

def tile_bounds_mercator(x, y, z):
    n = 1 << z
    lon1 = x / n * 360 - 180
    lon2 = (x + 1) / n * 360 - 180
    lat1 = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + 1) / n))))
    lat2 = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    def to_merc(lon, lat):
        mx = lon * 20037508.342789244 / 180
        my = math.log(math.tan((90 + lat) * math.pi / 360)) / (math.pi / 180)
        my = my * 20037508.342789244 / 180
        return mx, my
    x1, y1 = to_merc(lon1, lat1)
    x2, y2 = to_merc(lon2, lat2)
    return mapnik.Box2d(x1, y1, x2, y2)


def build_pattern_mapping(geojson_path, pattern_dir):
    import re as _re
    with open(geojson_path) as f:
        gj = json.load(f)
    pattern_files = set(
        fn.replace('.png', '') for fn in os.listdir(pattern_dir)
        if fn.endswith('.png') and '_marks' not in fn and fn != '_none.png'
    )
    sym_fills = {}
    for feat in gj['features']:
        sym = feat['properties'].get('sym', '')
        fill = feat['properties'].get('_fill', '')
        if sym and sym not in sym_fills:
            sym_fills[sym] = fill
    def sym_to_filename(sym):
        s = sym.replace('/', '_').replace(' ', '_').replace('(', '').replace(')', '').replace(',', '_')
        return _re.sub(r'_+', '_', s).strip('_')
    mapping = {}
    for sym, fill in sym_fills.items():
        fn = sym_to_filename(sym)
        if fn in pattern_files:
            mapping[sym] = (fill, fn)
    return mapping


PATTERN_UNITS = build_pattern_mapping(GEOJSON_PATH, f'{PATTERN_DIR_BASE}/z{REF_ZOOM}/')
print(f'Patterned units: {len(PATTERN_UNITS)}')


def generate_mapnik_xml(zoom):
    """Generate Mapnik XML that ONLY renders patterned units on transparent background."""
    pattern_zoom = zoom + int(math.log2(HI_DPI))
    pattern_dir = os.path.join(PATTERN_DIR_BASE, f'z{pattern_zoom}') + '/'

    # Transparent background — no background-color attribute
    xml = f'''<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE Map[]>
<Map srs="{MERC_SRS}">

  <FileSource name="patterns">{pattern_dir}</FileSource>

  <Style name="patterns_only" filter-mode="first">
'''
    for sym, (fill, filename) in PATTERN_UNITS.items():
        safe_sym = sym.replace("'", "\\'")
        xml += f'''
    <Rule>
      <Filter>[sym] = '{safe_sym}'</Filter>
      <PolygonSymbolizer fill="{fill}" />
      <PolygonPatternSymbolizer base="patterns" file="{filename}.png" alignment="global" />
    </Rule>
'''
    # No else filter — non-patterned units are simply not rendered (transparent)
    xml += '''
  </Style>

  <Layer name="units" srs="''' + WGS84_SRS + '''">
    <StyleName>patterns_only</StyleName>
    <Datasource>
      <Parameter name="type">geojson</Parameter>
      <Parameter name="file">{os.path.join(DATA_DIR, 'units_style.geojson')}</Parameter>
    </Datasource>
  </Layer>

</Map>'''
    return xml


def render_tiles():
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    mbtiles_path = os.path.join(OUTPUT_DIR, 'richfield_patterns.mbtiles')
    if os.path.exists(mbtiles_path):
        os.remove(mbtiles_path)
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
    c.execute("INSERT INTO metadata VALUES ('name','richfield_patterns')")
    c.execute("INSERT INTO metadata VALUES ('format','png')")
    c.execute("INSERT INTO metadata VALUES ('type','overlay')")
    c.execute("INSERT INTO metadata VALUES ('minzoom',?)", (MIN_ZOOM,))
    c.execute("INSERT INTO metadata VALUES ('maxzoom',?)", (MAX_ZOOM,))

    # Blank tile detection: png256 of a fully transparent 1024px image is very small

    total_tiles = 0
    skipped = 0
    start = time.time()

    for zoom in range(MIN_ZOOM, MAX_ZOOM + 1):
        xml = generate_mapnik_xml(zoom)
        style_path = os.path.join(OUTPUT_DIR, f'patterns_z{zoom}.xml')
        with open(style_path, 'w') as f:
            f.write(xml)

        m = mapnik.Map(TILE_SIZE, TILE_SIZE)
        mapnik.load_map(m, style_path)

        x_min = lon_to_x(BOUNDS_LON[0], zoom)
        x_max = lon_to_x(BOUNDS_LON[1], zoom)
        y_min = lat_to_y(BOUNDS_LAT[1], zoom)
        y_max = lat_to_y(BOUNDS_LAT[0], zoom)

        zoom_tiles = 0
        zoom_skipped = 0
        for x in range(x_min, x_max + 1):
            for y in range(y_min, y_max + 1):
                bbox = tile_bounds_mercator(x, y, zoom)
                m.zoom_to_box(bbox)

                im = mapnik.Image(TILE_SIZE, TILE_SIZE)
                mapnik.render(m, im)

                png_data = im.tostring('png256')

                # Skip fully transparent tiles (saves ~80% of space)
                if len(png_data) < 1000:  # tiny PNG = fully transparent
                    zoom_skipped += 1
                    continue

                tms_y = (1 << zoom) - 1 - y
                c.execute('INSERT INTO tiles VALUES (?,?,?,?)', (zoom, x, tms_y, png_data))
                zoom_tiles += 1

        conn.commit()
        total_tiles += zoom_tiles
        skipped += zoom_skipped
        elapsed = time.time() - start
        print(f'  z{zoom}: {zoom_tiles} tiles rendered, {zoom_skipped} blank skipped ({elapsed:.1f}s)')

    c.execute('CREATE UNIQUE INDEX idx_tiles ON tiles (zoom_level, tile_column, tile_row)')
    conn.commit()
    conn.close()

    elapsed = time.time() - start
    print(f'\nTotal: {total_tiles} tiles in {elapsed:.1f}s (skipped {skipped} blank)')
    print(f'Output: {mbtiles_path}')
    return mbtiles_path


if __name__ == '__main__':
    print('Rendering pattern-only tiles (transparent background, patterned units only)...')
    mbtiles_path = render_tiles()

    pmtiles_path = mbtiles_path.replace('.mbtiles', '.pmtiles')
    print(f'\nConverting to PMTiles...')
    os.system(f'pmtiles convert {mbtiles_path} {pmtiles_path}')

    size_mb = os.path.getsize(pmtiles_path) / (1024*1024)
    print(f'Output: {pmtiles_path} ({size_mb:.1f} MB)')

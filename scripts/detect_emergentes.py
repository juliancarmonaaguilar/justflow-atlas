#!/usr/bin/env python3
"""Detecta zonas emergentes (alto flujo y en crecimiento) para el Atlas Just Flow.

Fuentes:
  - OpenStreetMap (Overpass API, gratis): oficinas, coworkings, universidades, hospitales,
    centros comerciales, estaciones de transporte y gimnasios. Se agrupan por densidad.
  - DENUE de INEGI (opcional, requiere DENUE_TOKEN): establecimientos con su fecha de alta,
    para medir cuántos negocios abrieron en el último año alrededor de cada zona.
  - history.json: foto semanal de la densidad por zona, para medir crecimiento entre corridas.

Salida: emergentes.json (lo lee index.html). Solo usa la librería estándar de Python.
"""
import json, math, os, sys, time, datetime, urllib.request, urllib.parse, urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'emergentes.json')
HIST = os.path.join(ROOT, 'history.json')
OVERPASS = os.environ.get('OVERPASS_URL', 'https://overpass-api.de/api/interpreter')
DENUE_TOKEN = os.environ.get('DENUE_TOKEN', '').strip()
TM_KEY = os.environ.get('TICKETMASTER_KEY', '').strip()

# (sur, oeste, norte, este)
CITIES = {
    'puebla': [18.9344, -98.357, 19.1029, -98.1206],
    'cdmx': [19.1804, -99.3231, 19.5606, -99.0429],
    'queretaro': [20.4635, -100.5229, 20.7719, -100.2571],
    'monterrey': [25.5452, -100.4795, 25.8094, -100.1668],
    'morelia': [19.6124, -101.2609, 19.8234, -101.0999],
    'guadalajara': [20.5242, -103.4986, 20.7848, -103.222],
}
CELL_M = 500          # tamaño de celda de la cuadrícula
MIN_SEP_KM = 1.6      # separación mínima entre zonas elegidas
TOP_N = 6             # zonas por ciudad
MIN_SCORE = 12        # puntaje mínimo (suavizado) para considerarse zona de alto flujo
GROW_MIN_PCT = 25     # % de aumento para marcar "en crecimiento"
GROW_MIN_SCORE = 8

# tipo -> (etiqueta, peso)
KINDS = {
    'university': ('Educación', 5), 'college': ('Educación', 3),
    'hospital': ('Salud', 4), 'coworking': ('Oficinas', 2), 'office': ('Oficinas', 1),
    'mall': ('Comercial', 4), 'station': ('Transporte', 3), 'fitness': ('Deporte y bienestar', 1),
}
LABEL = {'Educación': 'Universidad o zona educativa', 'Salud': 'Zona hospitalaria', 'Oficinas': 'Oficinas o corporativo',
         'Comercial': 'Zona comercial', 'Transporte': 'Nodo de transporte', 'Deporte y bienestar': 'Zona de alto flujo'}


def classify(tags):
    a, s, o, l = tags.get('amenity'), tags.get('shop'), tags.get('office'), tags.get('leisure')
    if a == 'university': return 'university'
    if a == 'college': return 'college'
    if a == 'hospital': return 'hospital'
    if a == 'coworking_space' or o == 'coworking': return 'coworking'
    if o or tags.get('building') == 'office': return 'office'
    if s in ('mall', 'department_store'): return 'mall'
    if tags.get('railway') == 'station' or tags.get('public_transport') == 'station' or a == 'bus_station': return 'station'
    if l == 'fitness_centre': return 'fitness'
    return None


def overpass_query(bbox):
    b = ','.join(str(x) for x in bbox)
    parts = ['nwr["office"](%s);' % b, 'nwr["building"="office"](%s);' % b,
             'nwr["amenity"~"^(university|college|hospital|coworking_space|bus_station)$"](%s);' % b,
             'nwr["shop"~"^(mall|department_store)$"](%s);' % b, 'nwr["leisure"="fitness_centre"](%s);' % b,
             'nwr["railway"="station"](%s);' % b, 'nwr["public_transport"="station"](%s);' % b]
    return '[out:json][timeout:180];(' + ''.join(parts) + ');out center tags;'


def http(url, data=None, tries=4, timeout=240):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, data=data, headers={'User-Agent': 'JustFlowAtlas/1.0 (zonas emergentes)'})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (429, 502, 503, 504): time.sleep(20 * (i + 1)); continue
            raise
        except Exception as e:
            last = e; time.sleep(10 * (i + 1))
    raise last


def fetch_elements(bbox):
    raw = http(OVERPASS, data=urllib.parse.urlencode({'data': overpass_query(bbox)}).encode())
    out = []
    for el in json.loads(raw).get('elements', []):
        t = el.get('tags') or {}
        k = classify(t)
        if not k: continue
        if el['type'] == 'node': la, lo = el.get('lat'), el.get('lon')
        else:
            c = el.get('center') or {}; la, lo = c.get('lat'), c.get('lon')
        if la is None or lo is None: continue
        out.append({'k': k, 'lat': la, 'lng': lo, 'name': t.get('name') or t.get('brand') or ''})
    return out


def km(a, b, c, d):
    return math.hypot((c - a) * 110.57, (d - b) * 111.32 * math.cos(math.radians(a)))


def analyze(elements, bbox):
    """Devuelve celdas con puntaje suavizado y las mejores zonas."""
    la0 = (bbox[0] + bbox[2]) / 2
    dy = CELL_M / 1000 / 110.57
    dx = CELL_M / 1000 / (111.32 * math.cos(math.radians(la0)))
    raw = {}
    for e in elements:
        key = (int((e['lat'] - bbox[0]) / dy), int((e['lng'] - bbox[1]) / dx))
        lab, w = KINDS[e['k']]
        c = raw.setdefault(key, {'w': 0.0, 'by': {}, 'els': []})
        c['w'] += w; c['by'][lab] = c['by'].get(lab, 0) + w; c['els'].append(e)
    smooth = {}
    for (i, j) in list(raw):
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                k = (i + di, j + dj)
                if k in smooth: continue
                s, by, els = 0.0, {}, []
                for ei in (-1, 0, 1):
                    for ej in (-1, 0, 1):
                        c = raw.get((k[0] + ei, k[1] + ej))
                        if not c: continue
                        wt = 1.0 if (ei == 0 and ej == 0) else 0.5
                        s += c['w'] * wt
                        for lab, v in c['by'].items(): by[lab] = by.get(lab, 0) + v * wt
                        els += c['els']
                smooth[k] = {'s': s, 'by': by, 'els': els}
    grid = {'%d_%d' % k: round(v['s'], 1) for k, v in smooth.items() if v['s'] >= 2}
    picked = []
    for k, v in sorted(smooth.items(), key=lambda kv: -kv[1]['s']):
        if v['s'] < MIN_SCORE or len(picked) >= TOP_N: break
        els = v['els']
        la = sum(e['lat'] for e in els) / len(els); lo = sum(e['lng'] for e in els) / len(els)
        if any(km(la, lo, p['lat'], p['lng']) < MIN_SEP_KM for p in picked): continue
        dom = max(v['by'].items(), key=lambda kv: kv[1])[0]
        named = [e for e in els if e['name'] and KINDS[e['k']][0] == dom]
        named.sort(key=lambda e: -KINDS[e['k']][1])
        name = named[0]['name'] if named else None
        rad = max(400, min(1500, int(max(km(la, lo, e['lat'], e['lng']) for e in els) * 1000 * 0.8)))
        picked.append({'cell': '%d_%d' % k, 'lat': round(la, 5), 'lng': round(lo, 5), 'r': rad, 'score': round(v['s'], 1),
                       'dom': dom, 'name': name, 'count': len(els),
                       'mix': {a: int(b) for a, b in sorted(v['by'].items(), key=lambda kv: -kv[1])[:3] if b >= 1}})
    return grid, picked


def denue_growth(lat, lng, radius=1000):
    """Fracción de establecimientos dados de alta en los últimos 12 meses (DENUE). None si no se pudo."""
    if not DENUE_TOKEN: return None
    url = 'https://www.inegi.org.mx/app/api/denue/v1/consulta/Buscar/todos/%s,%s/%d/%s' % (lat, lng, radius, DENUE_TOKEN)
    try:
        rows = json.loads(http(url, timeout=60))
    except Exception as e:
        print('  DENUE falló:', e, file=sys.stderr); return None
    if not isinstance(rows, list) or len(rows) < 30: return None
    lim = datetime.date.today().replace(day=1) - datetime.timedelta(days=365)
    new = 0
    for r in rows:
        f = str(r.get('Fecha_Alta') or r.get('fecha_alta') or '')[:7]
        try:
            y, m = int(f[:4]), int(f[5:7])
            if datetime.date(y, m, 1) >= lim: new += 1
        except Exception: pass
    return {'total': len(rows), 'nuevos12m': new, 'pct': round(100 * new / len(rows), 1)}


def events_near(lat, lng, radius_km=2, days=45):
    """Próximos eventos cerca de la zona (Ticketmaster Discovery API, opcional). [] si no hay llave o falla."""
    if not TM_KEY: return []
    now = datetime.datetime.utcnow().replace(microsecond=0)
    q = urllib.parse.urlencode({'apikey': TM_KEY, 'latlong': '%s,%s' % (lat, lng), 'radius': radius_km, 'unit': 'km', 'countryCode': 'MX',
                                'startDateTime': now.isoformat() + 'Z', 'endDateTime': (now + datetime.timedelta(days=days)).isoformat() + 'Z',
                                'size': 8, 'sort': 'date,asc', 'locale': '*'})
    try:
        data = json.loads(http('https://app.ticketmaster.com/discovery/v2/events.json?' + q, timeout=60))
    except Exception as e:
        print('  Ticketmaster falló:', e, file=sys.stderr); return []
    out = []
    for ev in (data.get('_embedded') or {}).get('events', []):
        try:
            venues = (ev.get('_embedded') or {}).get('venues') or [{}]
            out.append({'name': ev.get('name', '')[:90], 'date': (ev.get('dates') or {}).get('start', {}).get('localDate', ''),
                        'venue': venues[0].get('name', ''), 'url': ev.get('url', '')})
        except Exception: pass
    time.sleep(0.4)
    return out[:5]


def main():
    today = datetime.date.today().isoformat()
    try: hist = json.load(open(HIST, encoding='utf-8'))
    except Exception: hist = {}
    result, ok = {}, 0
    for cid, bbox in CITIES.items():
        print('Ciudad', cid, flush=True)
        try:
            els = fetch_elements(bbox)
        except Exception as e:
            print('  Overpass falló:', e, file=sys.stderr)
            result[cid] = None; continue
        grid, zones = analyze(els, bbox)
        snaps = hist.setdefault(cid, [])
        prev = next((s for s in reversed(snaps) if (datetime.date.fromisoformat(today) - datetime.date.fromisoformat(s['date'])).days >= 21), None)
        out = []
        for z in zones:
            g = None
            if prev:
                before = prev['grid'].get(z['cell'], 0)
                g = round(100 * (z['score'] - before) / max(before, GROW_MIN_SCORE), 0)
            dn = denue_growth(z['lat'], z['lng'])
            evs = events_near(z['lat'], z['lng'])
            growing = (g is not None and g >= GROW_MIN_PCT and z['score'] >= GROW_MIN_SCORE) or (dn is not None and dn['pct'] >= 20)
            why = []
            if g is not None: why.append('densidad %+d%% vs hace %d días' % (g, (datetime.date.fromisoformat(today) - datetime.date.fromisoformat(prev['date'])).days))
            if dn: why.append('%d%% de los negocios abrieron en el último año (DENUE, %d registros)' % (round(dn['pct']), dn['total']))
            mix = ', '.join('%s %d' % (a, b) for a, b in z['mix'].items())
            out.append({'id': '%s-%s' % (cid, z['cell']), 'name': z['name'] or ('Zona de ' + LABEL[z['dom']].lower()), 'type': LABEL[z['dom']],
                        'lat': z['lat'], 'lng': z['lng'], 'r': z['r'], 'score': z['score'], 'growing': bool(growing),
                        'growthPct': g, 'denue': dn, 'events': evs, 'note': ('Detectada con OpenStreetMap: %d lugares (%s).' % (z['count'], mix)) + (' ' + '; '.join(why) + '.' if why else '')})
        result[cid] = out; ok += 1
        snaps.append({'date': today, 'grid': grid})
        hist[cid] = snaps[-12:]
        time.sleep(15)
    if ok == 0:
        print('Ninguna ciudad se pudo analizar; no se actualiza nada.', file=sys.stderr); sys.exit(1)
    try: old = json.load(open(OUT, encoding='utf-8'))
    except Exception: old = {'cities': {}}
    for cid, v in result.items():
        if v is None: result[cid] = old.get('cities', {}).get(cid, [])
    json.dump({'generated': today, 'sources': ['OpenStreetMap'] + (['DENUE INEGI'] if DENUE_TOKEN else []) + (['Ticketmaster'] if TM_KEY else []), 'cities': result}, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    json.dump(hist, open(HIST, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
    print('Listo:', {k: len(v) for k, v in result.items()})


if __name__ == '__main__':
    main()

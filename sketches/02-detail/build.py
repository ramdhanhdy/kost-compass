"""Fill the Detail kost mockup with every published kost: photos, facilities, rules, surroundings and value.

Run: python sketches/02-detail/build.py   (needs the warehouse and the saved pages)
"""
from __future__ import annotations

import glob
import json
import re
import statistics
import urllib.request
from collections import defaultdict
from math import asin, cos, radians, sin, sqrt
from pathlib import Path

from kost_compass.ingest.connectors.unpackers import sites as S
from kost_compass.ingest.redact import redact
from kost_compass.warehouse import connect_warehouse

HERE = Path(__file__).parent
ROOT = HERE.parents[1]
RAW = ROOT / 'var/private/realdata/raw'
RATINGS = ROOT / 'var/private/ratings/google-maps-2026-12-27.json'
ELECTRICITY = 250_000
HOSTS = {'rukita': 'Rukita', 'infokost': 'Infokost', 'cove': 'Cove', 'pinhome': 'Pinhome', 'sewakost': 'SewaKost', 'mamikos': 'Mamikos'}

# key -> (label, icon). Order is the order on screen.
ROOM = {'ac': ('AC', 'snowflake'), 'bath': ('Kamar mandi dalam', 'bath'), 'hot': ('Air panas', 'shower-head'), 'bed': ('Kasur', 'bed-double'),
        'window': ('Jendela', 'app-window'), 'wardrobe': ('Lemari', 'door-closed'), 'desk': ('Meja', 'lamp-desk'), 'tv': ('TV', 'tv'),
        'fridge': ('Kulkas', 'refrigerator'), 'balcony': ('Balkon', 'sun')}
SHARED = {'wifi': ('Wifi', 'wifi'), 'kitchen': ('Dapur', 'cooking-pot'), 'laundry': ('Laundry', 'washing-machine'), 'cleaning': ('Dibersihkan', 'sparkles'),
          'moto': ('Parkir motor', 'bike'), 'car': ('Parkir mobil', 'car'), 'cctv': ('CCTV', 'cctv'), 'guard': ('Satpam', 'shield-check'),
          'fridge2': ('Kulkas bersama', 'refrigerator'), 'living': ('Ruang bersama', 'sofa'), 'drying': ('Tempat jemur', 'shirt'),
          'lift': ('Lift', 'arrow-up-down'), 'pool': ('Kolam renang', 'waves')}
CORE_ROOM = ('ac', 'bath', 'hot', 'bed', 'wardrobe', 'desk')
CORE_SHARED = ('wifi', 'kitchen', 'laundry', 'cleaning', 'moto', 'cctv')

ATTR_ROOM = {'AIR_CONDITIONER': 'ac', 'PRIVATE_BATHROOM': 'bath', 'WATER_HEATER': 'hot', 'WARDROBE': 'wardrobe', 'TABLE': 'desk',
             'TELEVISION': 'tv', 'REFRIGERATOR': 'fridge', 'BALCONY': 'balcony', 'WINDOW_OUTSIDE': 'window', 'WINDOW_INSIDE': 'window'}
ATTR_SHARED = {'WIFI': 'wifi', 'KITCHEN_ROOM': 'kitchen', 'STOVE': 'kitchen', 'SERVICE_LAUNDRY': 'laundry', 'SERVICE_CLEANING': 'cleaning',
               'PARKING_MOTORBIKE': 'moto', 'PARKING_CAR': 'car', 'CCTV': 'cctv', 'SECURITY_STAFF': 'guard', 'REFRIGERATOR': 'fridge2',
               'LIVING_ROOM': 'living', 'SOFA': 'living', 'SUN_DRYING_ROOM': 'drying', 'LIFT': 'lift', 'FACILITY_POOL': 'pool'}
NO = re.compile(r'(tidak|tdk|tanpa|\bno\b|belum|non|bukan)[\s\w]{0,14}$', re.I)
WORDS_ROOM = {'ac': r'\bac\b(?!tiv)', 'bath': r'(?:kamar|km\.?) mandi (?:di )?dalam(?!: tidak)', 'hot': r'air panas|water heater|pemanas air',
              'bed': r'\bkasur|spring ?bed|\bbed\b|tempat tidur', 'window': r'jendela', 'wardrobe': r'\blemari(?! dapur)', 'desk': r'\bmeja\b(?! makan)',
              'tv': r'\btv\b|televisi', 'balcony': r'\bbalkon'}
WORDS_SHARED = {'wifi': r'wi-?fi|internet', 'kitchen': r'\bdapur|kitchen|kompor', 'laundry': r'mesin cuci|free laundry|laundry(?! koin)',
                'cleaning': r'cleaning|pembantu|dibersihkan', 'moto': r'parkir(?:an)? (?:sepeda )?motor|motor parkir|lahan parkir', 'car': r'parkir(?:an)? mobil',
                'cctv': r'cctv', 'guard': r'satpam|security|sekuriti|penjaga', 'fridge2': r'\bkulkas', 'living': r'ruang (?:tamu|santai|bersama)|lounge',
                'drying': r'jemur', 'lift': r'\blift\b', 'pool': r'kolam renang'}


def km(a, b):
    x = sin(radians(b[0] - a[0]) / 2) ** 2 + cos(radians(a[0])) * cos(radians(b[0])) * sin(radians(b[1] - a[1]) / 2) ** 2
    return 12_742 * asin(sqrt(x))


def tidy(text):
    text = redact(S.clean_text(text) or '').text.replace('\n', ' ')
    return re.sub(r'(\d),?\s*kg\s*/\s*', r'\1 kg/', re.sub(r'Rp\.?\s*(\d)', r'Rp\1', re.sub(r'\s*/\s*', '/', text)), flags=re.I).strip(' .')


def said(pattern, text):
    """The first place a word is stated and not denied."""
    return next((m for m in re.finditer(pattern, text, re.I) if not NO.search(text[max(0, text.rfind('\n', 0, m.start())):m.start()])), None)


def from_attrs(items, table):
    found, rules = {}, {}
    for item in items or ():
        key, name = item.get('attrId'), item.get('name') or item.get('attrName') or ''
        note = tidy(item.get('displayString'))
        if not item.get('valueBool'):
            continue
        if re.search(r'_BED_|SINGLE_BED', key or ''):
            size = re.search(r'\d+x\d+', name)
            found['bed'] = f"Kasur {name.split(' Bed')[0].lower().replace('full size', 'full')}{' ' + size[0].replace('x', '\u00a0×\u00a0') if size else ''}"
        elif key in table:
            slot, extra = table[key], ''
            if key.startswith('WINDOW'):
                found[slot] = 'Jendela ke luar' if key.endswith('OUTSIDE') else found.get(slot, 'Jendela ke dalam')
                continue
            if slot in ('laundry', 'cleaning') and re.match(r'\d', note):
                extra = re.sub(r'^(\d+)\s*(?:x|kali)\s*/?\s*(?:se)?', r'\1x/', re.sub(r'^(\d+)\s*kg\s*/?\s*', r'\1 kg/', note, flags=re.I), flags=re.I).lower().replace('kg/', 'kg/')
                extra = re.sub(r'/$', '', extra.replace('/month', '/bulan').replace('/week', '/minggu'))
                extra = extra if len(extra) < 16 else ''
            if slot in ('moto', 'car') and re.search('bayar', note, re.I):
                extra = 'berbayar'
            found[slot] = extra or found.get(slot, '')
        elif key in RULES:
            if (rule := short_rule(RULES[key], note)) is not None:
                rules[RULES[key]] = rule
    return found, rules


RULES = {'24_HOUR_ACCESS': 'open', 'GUEST_ALLOWED': 'guest', 'GUEST_STAYOVER_ALLOWED': 'stay', 'MARRIED_COUPLE': 'couple',
         'CHILDREN_ALLOWED': 'child', 'CAN_CARRY_PETS': 'pet', 'NO_SMOKING': 'nosmoke'}


def short_rule(rule, note):
    """The same rule in the same words on every site. None when it says nothing."""
    hour, fee = re.search(r'(?:jam|sampai|pukul)\s*(\d{1,2})', note, re.I), re.search(r'(?:Rp|IDR)\s*([\d.]+)', note, re.I)
    if rule == 'guest':
        parts = [f'Sampai pukul {int(hour[1]) + (12 if int(hour[1]) < 12 else 0)}.00'] if hour else []
        if re.search(r'lawan jenis', note, re.I):
            parts.append('lawan jenis tidak boleh masuk kamar')
        elif re.search(r'tidak diperbolehkan[^.]*kamar', note, re.I):
            parts.append('tidak boleh masuk kamar')
        text = ', '.join(parts)
        return text[0].upper() + text[1:] if text else None
    if rule == 'stay':
        days = re.search(r'(\d+) hari', note)
        amount = int(re.sub(r'\D', '', fee[1])) if fee else 0
        amount *= 1000 if 0 < amount < 1000 else 1
        cost = f'Rp{amount:,}/malam'.replace(',', '.') if amount else ''
        text = f'Gratis sampai {days[1]} hari, lalu {cost}' if days and cost else f'Maksimal {days[1]} hari' if days else cost
        who = 'Hanya sesama jenis atau keluarga kandung' if re.search('sesama jenis|sejenis', note, re.I) else 'Hanya keluarga' if re.search('hanya[^.]*keluarga', note, re.I) else ''
        return '. '.join(x for x in (text, who) if x) or None
    if rule == 'child':
        return 'Mulai umur 4 tahun' + (', bayar tambahan' if re.search(r'bayar|biaya', note, re.I) else '') if re.search(r'minimal 4|^4 tahun|4 tahun ke atas|>\s*4', note, re.I) else ''
    if rule == 'couple':
        return 'Bawa surat nikah' if 'surat nikah' in note.lower() else ''
    if rule == 'pet':
        return 'Hanya kucing' if 'kucing' in note.lower() else ''
    if rule == 'open' and hour:
        return None
    return ''


def rules_from_text(text):
    """SewaKost, Pinhome and Cove state rules in words."""
    out = {}
    if re.search(r'(?<!tidak )ada jam malam|jam malam\s*[:=]?\s*\d|(?:pagar|gerbang|pintu)[^\n]{0,20}(?:ditutup|dikunci|tutup)', text, re.I):
        hour = re.search(r'jam malam[^\n]{0,12}?(\d{1,2})(?:[.:]\d\d)?', text, re.I)
        out['curfew'] = f'Pukul {int(hour[1])}.00' if hour and 0 < int(hour[1]) <= 24 else ''
    elif re.search(r'(?:akses|bebas|buka|free)[^\n]{0,10}24 ?jam|tidak ada jam malam|bebas jam malam|no curfew', text, re.I):
        out['open'] = ''
    if re.search(r'tidak (?:untuk|menerima|boleh)[^\n]{0,12}(?:pasutri|suami)|(?:pasutri|suami istri)[^\n]{0,6}(?:tidak|dilarang)', text, re.I):
        out['nocouple'] = ''
    elif said(r'pasutri|suami.?istri', text):
        out['couple'] = ''
    if re.search(r'(?:tidak|dilarang|no)\s[^\n]{0,24}(?:hewan|pets?\b|peliharaan)', text, re.I):
        out['nopet'] = ''
    if re.search(r'(?:tidak|dilarang|no)\s[^\n]{0,16}(?:rokok|smoking)', text, re.I):
        out['nosmoke'] = ''
    if re.search(r'tidak boleh (?:bawa|membawa) anak', text, re.I):
        out['nochild'] = ''
    if re.search(r'lawan jenis[^\n]{0,24}(?:dilarang|tidak)|(?:dilarang|tidak)[^\n]{0,30}lawan jenis|cowok tunggu di ?luar', text, re.I):
        out['guest'] = 'Lawan jenis tidak boleh masuk kamar'
    return out


def big(url):
    base = url.partition('?')[0]
    if 'images.rukita.co' in url:
        return base + '?tr=w-1000'
    return url


def pages():
    """Photos, facilities and rules per page, straight from each site's own data."""
    rooms, houses = {}, {}
    for side in glob.glob(str(RAW / '*' / '*.json')):
        meta = json.loads(Path(side).read_text(encoding='utf-8'))
        if not isinstance(meta, dict):
            continue
        source, url = meta.get('source'), meta.get('url')
        file = Path(side[:-4] + 'html')
        if not url or not file.exists():
            continue
        page = file.read_text(encoding='utf-8', errors='replace')
        try:
            if source == 'rukita':
                data = S._flight_object(page, '{"assetDetail"')
                asset = data['assetDetail']
                shared, rules = from_attrs(asset['assetAttributes'], ATTR_SHARED)
                houses[url] = {'photos': shots(asset['medias']), 'shared': shared, 'rules': rules}
                for v in data['assetVariantAvailability']['list']:
                    rooms[url, v['name']] = {'photos': shots(v['medias']), 'room': from_attrs(v.get('attributes'), ATTR_ROOM)[0], 'm2': v.get('sizeMeter')}
            elif source == 'infokost':
                data = S._flight_object(page, '{"asset":{"id"')
                shared, rules = from_attrs(data['assetAttributes'], ATTR_SHARED)
                houses[url] = {'photos': shots(data['assetDisplay']['assetMedias']), 'shared': shared, 'rules': rules}
                rooms[url, data['variant']['name']] = {'photos': shots(data['variantDisplay']['medias']),
                                                       'room': from_attrs(data['variantAttributes'], ATTR_ROOM)[0], 'm2': data['variant'].get('areaSizeMeter')}
            elif source == 'cove':
                item = S._script(page, '__NEXT_DATA__')['props']['pageProps']['listing']
                own, house = item['media'], item['property'].get('media') or item['property']['building'].get('media') or []
                rooms[url, None] = {'photos': [{'u': m['large'] or m['medium']} for m in own]}
                houses[url] = {'photos': [{'u': m['large'] or m['medium']} for m in house]}
            elif source == 'pinhome':
                own = dict.fromkeys(re.findall(r'https://img\.pinhome\.id/unsafe/rs:fit:720:480/plain/pinhome-production/secondary-listing/[\w-]+\.\w+', page))
                rooms[url, None] = {'photos': [{'u': u.replace('rs:fit:720:480', 'rs:fit:1000:750')} for u in own]}
            elif source == 'sewakost':
                own = dict.fromkeys(re.findall(r'https://[^"\'\s]+/listings/[^"\'\s)]+?_large\.webp', page))
                folder = next(iter(own), '').rpartition('/')[0]
                rooms[url, None] = {'photos': [{'u': u} for u in own if u.startswith(folder + '/')]}
        except (S.SchemaDrift, KeyError, TypeError, StopIteration):
            continue
    return rooms, houses


def shots(medias):
    return [{'u': big(m['url']), **({'l': m['label']} if m.get('label') and not m['label'].startswith('360') else {})}
            for m in medias or () if m['type'] == 'IMAGE' and m['url']]


SQL = """
SELECT o.*, o.listing->>'text' AS text FROM marts.fct_active_offers o WHERE billing_period = 'month'
  AND canonical_property_id IN (SELECT canonical_property_id FROM marts.fct_active_offers WHERE lat IS NOT NULL)
ORDER BY canonical_property_id, ordinary_rent_idr, offer_id
"""


def load():
    with connect_warehouse(None) as conn:
        cursor = conn.execute(SQL)
        names = [c.name for c in cursor.description]
        return [dict(zip(names, row)) for row in cursor.fetchall()]


def area_of(text, m2):
    if m2 and float(m2) > 3:
        return f"{float(m2):g}\u00a0m²".replace('.', ',')
    size = re.search(r'(?:luas|ukuran)[^\n]{0,14}?(\d(?:[.,]\d+)?)\s*(?:m)?\s*[x×]\s*(\d(?:[.,]\d+)?)(?!\d|\s*cm)|(?<![\d.,])(\d(?:[.,]\d+)?)\s*(?:m\s*)?[x×]\s*(\d(?:[.,]\d+)?)\s*m(?:eter)?\b', text, re.I)
    if size and '0' not in size.groups():
        a, b = (size[1], size[2]) if size[1] else (size[3], size[4])
        return f"{a.replace('.', ',')}\u00a0×\u00a0{b.replace('.', ',')}\u00a0m"
    return None


def main():
    listed = {b['id']: b for b in json.loads((ROOT / 'app/public/listings.json').read_text(encoding='utf-8'))['buildings']}
    ratings = json.loads(RATINGS.read_text(encoding='utf-8'))
    room_pages, house_pages = pages()
    houses = {}
    for o in load():
        pid, text, url, source = o['canonical_property_id'], o['text'] or '', o['canonical_url'], o['source_id']
        if pid not in listed:
            continue
        page = room_pages.get((url, o['room_variant_label'])) or room_pages.get((url, None)) or {}
        home = house_pages.get(url) or {}
        base = listed[pid]
        h = houses.setdefault(pid, {'id': pid, 'name': base['name'], 'area': base.get('area'), 'city': base.get('city'), 'lat': base['lat'], 'lon': base['lon'],
                                    'photos': [], 'shared': {}, 'rules': {}, 'rooms': []})
        if o['nearest_minimarket_m'] is not None and 'near' not in h:
            h['near'] = [[icon, label, round(float(m))] for icon, label, m in (
                ('train-front', o['nearest_rail_stop_name'], o['nearest_rail_distance_m']), ('bus', o['nearest_brt_stop_name'] and f"Halte {o['nearest_brt_stop_name']}", o['nearest_brt_distance_m']),
                ('store', 'Minimarket', o['nearest_minimarket_m']), ('washing-machine', 'Laundry', o['nearest_laundry_m']),
                ('cross', 'Klinik atau rumah sakit', o['nearest_healthcare_m']), ('shopping-bag', o['nearest_mall_name'] or 'Mall', o['nearest_mall_m'])) if label and m is not None]
        structured = 'room' in page
        room = dict(page.get('room') or {})
        shared, rules = dict(home.get('shared') or {}), dict(home.get('rules') or {})
        if not structured:
            room = {k: '' for k, p in WORDS_ROOM.items() if said(p, text)}
            shared = {k: '' for k, p in WORDS_SHARED.items() if said(p, text)}
            if 'window' in room:
                w = re.search(r'jendela[^\n]{0,14}(luar|dalam)', text, re.I)
                room['window'] = f'Jendela ke {w[1].lower()}' if w else 'Jendela'
            rules = rules_from_text(text)
        if o['has_private_bathroom'] is False:
            room.pop('bath', None)
        elif o['has_private_bathroom']:
            room.setdefault('bath', '')
        h['shared'] = shared | h['shared']
        h['rules'] = rules | h['rules']
        have = {p['u'] for p in h['photos']}
        h['photos'] += [p for p in home.get('photos', []) if p['u'] not in have]
        rent, elec = int(o['ordinary_rent_idr']), {'included': True, 'separate': False}.get(o['electricity_treatment'])
        deposit = int(o['deposit_idr']) if o['deposit_idr'] else None
        share = re.search(r'deposit sebesar (\d+)% dari biaya sewa bulanan', text, re.I)
        if share:
            deposit = round(rent * int(share[1]) / 100)
        h['rooms'].append({'name': o['room_variant_label'], 'gender': o['gender_policy'], 'rent': rent, 'elec': elec, 'cost': rent + (0 if elec else ELECTRICITY),
                           'state': o['advertised_availability'], 'size': area_of(text, page.get('m2')), 'has': room, 'photos': page.get('photos') or
                           ([{'u': o['photo_url']}] if o['photo_url'] else []), 'deposit': deposit, 'min': o['min_commitment_months'],
                           'token': bool(re.search(r'\btoken\b', text, re.I)), 'url': url, 'host': HOSTS[source]})
    kosts = list(houses.values())
    for h in kosts:  # the first photos lead; no picture twice
        h['shared'].pop('fridge2', None) if all('fridge' in r['has'] for r in h['rooms']) else None
        if h['rules'].keys() & {'curfew'}:
            h['rules'].pop('open', None)
        google = ratings.get(h['id'])
        if google and google['rating']:
            h['google'] = {'r': google['rating'], 'n': google['google']}
    value(kosts)
    similar(kosts)
    for h in kosts:
        for r in h['rooms']:
            r['photos'] = r['photos'][:8]
            for key in [k for k, v in r.items() if v in (None, [], {})]:
                del r[key]
        h['photos'] = h['photos'][:10]
    icons = {name: icon(name) for name in sorted({i for _, i in (*ROOM.values(), *SHARED.values())} | {n[0] for h in kosts for n in h.get('near', ())} | {
        'arrow-left', 'heart', 'share-2', 'x', 'check', 'copy', 'external-link', 'star', 'moon', 'key-round', 'users', 'baby', 'paw-print', 'cigarette-off',
        'cigarette', 'user-round-check', 'chevron-down', 'chevron-left', 'chevron-right', 'house', 'maximize-2', 'images', 'bed-single'})}
    places = json.loads((ROOT / 'app/public/listings.json').read_text(encoding='utf-8'))['places']
    data = {'kosts': kosts, 'room': ROOM, 'shared': SHARED, 'icons': icons, 'goal': next(p for p in places if p['name'] == 'SCBD')}
    page = (HERE / 'src.html').read_text(encoding='utf-8')
    (HERE / 'index.html').write_text(page.replace('__DATA__', json.dumps(data, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')), encoding='utf-8', newline='\n')
    report(kosts)


def value(kosts):
    """Nilai kost per room: price 40, room 20, shared 20, Google rating 20. A part without data is left out."""
    def kind(r):
        return 'bath' in r['has'], 'ac' in r['has']
    for h in kosts:
        for r in h['rooms']:
            parts = {}
            peers = []
            for o in kosts:
                if o is not h and km((h['lat'], h['lon']), (o['lat'], o['lon'])) <= 2.5:
                    same = [x['cost'] for x in o['rooms'] if kind(x) == kind(r)]
                    if same:
                        peers.append(min(same))
            if len(peers) >= 5:
                mid = statistics.median(peers)
                gap = (r['cost'] - mid) / mid
                score = 60 if gap < -0.4 else min(100, 60 - 160 * gap) if gap <= 0 else max(0, 60 - 120 * gap)
                parts['price'] = [round(score), round(gap * 100), round(mid / 1e4) * 10_000, len(peers)]
            if r['has']:
                n = sum(k in r['has'] for k in CORE_ROOM)
                parts['room'] = [round(100 * n / len(CORE_ROOM)), n, len(CORE_ROOM)]
            if h['shared']:
                n = sum(k in h['shared'] for k in CORE_SHARED)
                parts['shared'] = [round(100 * n / len(CORE_SHARED)), n, len(CORE_SHARED)]
            if 'google' in h:
                steady = 0.7 * h['google']['r'] + 0.3 * 4.5  # the number of reviews is unknown, so lean on the usual rating
                parts['google'] = [round(max(0, min(100, (steady - 3) / 2 * 100)))]
            if parts and 'price' not in parts:
                parts['price'] = [60]  # nothing to compare with yet: neither a plus nor a minus
            weight = {'price': 40, 'room': 20, 'shared': 20, 'google': 20}
            if len(parts) >= 2:
                total = sum(weight[k] * v[0] for k, v in parts.items()) / sum(weight[k] for k in parts)
                low = 'google' in h and h['google']['r'] < 3
                r['value'] = {'v': round(min(total, 50) if low else total), 'p': parts}


def similar(kosts):
    for h in kosts:
        mine = min(h['rooms'], key=lambda r: (r['state'] == 'full', r['cost']))
        near = []
        for o in kosts:
            if o is h:
                continue
            free = [r for r in o['rooms'] if r['state'] != 'full' and (r['gender'] == mine['gender'] or 'campur' in (r['gender'], mine['gender']) or not r['gender'])
                    and abs(r['cost'] - mine['cost']) <= 0.3 * mine['cost']]
            away = km((h['lat'], h['lon']), (o['lat'], o['lon']))
            if free and away <= 4:
                near.append((away, o['id']))
        h['similar'] = [[i, round(a, 1)] for a, i in sorted(near)[:3]]


def icon(name):
    store = HERE / 'icons.json'
    kept = json.loads(store.read_text(encoding='utf-8')) if store.exists() else {}
    if name not in kept:
        with urllib.request.urlopen(f'https://unpkg.com/lucide-static@0.545.0/icons/{name}.svg', timeout=30) as reply:  # Lucide, ISC licence
            kept[name] = re.sub(r'\s+', ' ', re.search(r'<svg[^>]*>(.*)</svg>', reply.read().decode(), re.S)[1]).strip()
        store.write_text(json.dumps(kept, indent=1, sort_keys=True), encoding='utf-8', newline='\n')
    return kept[name]


def report(kosts):
    best = {h['id']: max((r['value']['v'] for r in h['rooms'] if 'value' in r), default=None) for h in kosts}
    got = sorted(v for v in best.values() if v is not None)
    print('kosts', len(kosts), 'rooms', sum(len(h['rooms']) for h in kosts), 'with value', len(got), 'quartiles', statistics.quantiles(got, n=4), 'min/max', got[0], got[-1])
    print('photos per kost, median', statistics.median(len(h['photos']) + len(h['rooms'][0].get('photos', ())) for h in kosts))
    count = defaultdict(int)
    for h in kosts:
        for k in (*h['shared'], *(f'rule:{x}' for x in h['rules']), *{k for r in h['rooms'] for k in r.get('has', ())}):
            count[k] += 1
    print(dict(count))


if __name__ == '__main__':
    main()

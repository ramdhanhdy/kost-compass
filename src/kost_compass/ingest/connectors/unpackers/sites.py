"""Read each listing site's own embedded data into one shape for the warehouse.

``extracted_json`` is ``{"building": {...}, "rooms": [{...}], "discovery_context": ...}``.
Every value is the site's token as text or null; dbt staging parses amounts and coordinates.
``details`` holds photos, facilities and rules as the Detail page shows them.
Only the listing the page is about is read: these pages also embed prices and pins of
neighbouring listings, so nothing here searches the page for "a price" or "a latitude".
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Callable, Iterable
from typing import Any
from urllib.parse import urlsplit

from ...connector import SchemaDrift
from ...details import pictures, room_size, ticked, worded
from ...redact import redact
from ...streets import AREAS, house_number, street_keys

BUILDING_KEYS = ('key', 'title', 'area_raw', 'gender_raw', 'lat_token', 'lon_token', 'photo_url', 'house_number', 'changed_on', 'subarea_raw')
ROOM_KEYS = ('key', 'label', 'url', 'price_raw', 'promo_raw', 'period_raw', 'min_months_raw',
             'availability_raw', 'gender_raw', 'text')

_SHARED_PHOTO = re.compile(r'<meta\b(?=[^>]*\bproperty="og:image")[^>]*\bcontent="([^"]+)"', re.I)
_PHOTO = re.compile(r'https://[^\s"<>]+\.(?:jpe?g|png|webp)(?:\?[^\s"<>]*)?', re.I)
_FLIGHT = re.compile(r'self\.__next_f\.push\(\[(1,".*?")\]\)</script>', re.S)
_HIDDEN = re.compile(r'<(script|style|svg|noscript|template)\b.*?</\1>|<!--.*?-->', re.S | re.I)
_BREAK = re.compile(r'<(?:br|/p|/div|/li|/h\d|/tr|/dd|/dt)\b[^>]*>', re.I)
_TAG = re.compile(r'<[^>]+>')


def clean_text(value: Any) -> str | None:
    """Visible text of an HTML fragment or string, one block per line."""
    if value is None:
        return None
    text = _TAG.sub(' ', _BREAK.sub('\n', _HIDDEN.sub(' ', str(value))))
    lines = (re.sub(r'[^\S\n]+', ' ', line).strip() for line in html.unescape(text).splitlines())
    return '\n'.join(line for line in lines if line) or None


def shared_photo(page: str) -> str | None:
    """The picture the site itself puts on a shared link."""
    found = _SHARED_PHOTO.search(page)
    link = html.unescape(found[1]) if found else ''
    return link if _PHOTO.fullmatch(link) else None


def _token(value: Any) -> str | None:
    return None if value is None or isinstance(value, bool) else str(value).strip() or None


def _text(parts: Iterable[Any]) -> str:
    lines = [text for part in parts if (text := clean_text(part))]
    return redact('\n'.join(dict.fromkeys(lines))).text


def _building(**values: Any) -> dict[str, Any]:
    result = {name: _token(values.get(name)) for name in BUILDING_KEYS}
    if result['title']:  # "Kos Bu Contoh" is the business name
        named = redact(html.unescape(result['title']), keep_names=True).text
        result['title'] = re.sub(r'\s*\[TELEPON\]\s*', ' ', named).strip(' -') or None
    return result


def _room(**values: Any) -> dict[str, str | None]:
    return {name: _token(values.get(name)) for name in ROOM_KEYS}


def _add_details(building: dict[str, Any], room: dict[str, Any], photos: list[str]) -> None:
    """One ad, one room, and only prose to read the facilities from."""
    has, shared, rules = worded(room['text'] or '')
    building['details'] = {'shared': shared, 'rules': rules, 'photos': []}
    room['details'] = {'has': has, 'size': room_size(room['text'] or ''), 'photos': [{'u': link} for link in dict.fromkeys(photos)]}


def _slug(url: str) -> str:
    return urlsplit(url).path.rstrip('/').rsplit('/', 1)[-1]


def _script(page: str, script_id: str) -> Any:
    match = re.search(rf'<script[^>]*\bid="{script_id}"[^>]*>(.*?)</script>', page, re.S)
    if match is None:
        raise SchemaDrift(f'missing {script_id}')
    return json.loads(match[1])


def _linked_data(page: str) -> list[dict[str, Any]]:
    return [json.loads(block) for block in re.findall(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S)]


def _flight_object(page: str, start: str) -> dict[str, Any]:
    """One object out of the Next.js App Router stream, with its long texts put back in place."""
    stream = ''.join(json.loads(f'[{m[1]}]')[1] for m in _FLIGHT.finditer(page))
    at = stream.find(start)
    if at < 0:
        raise SchemaDrift(f'missing {start}')
    data = json.JSONDecoder().raw_decode(stream, at)[0]
    raw = stream.encode('utf-8')

    def resolve(node: Any) -> Any:
        if isinstance(node, dict):
            return {key: resolve(value) for key, value in node.items()}
        if isinstance(node, list):
            return [resolve(value) for value in node]
        if isinstance(node, str) and re.fullmatch(r'\$[0-9a-f]+', node):  # "$50" points at "50:T<bytes>,"
            chunk = re.search(rf'(?<![0-9a-f]){node[1:]}:T([0-9a-f]+),'.encode(), raw)
            return raw[chunk.end():chunk.end() + int(chunk[1], 16)].decode('utf-8', 'replace') if chunk else None
        return node

    return resolve(data)


def _attributes(items: Iterable[dict[str, Any]]) -> list[str]:
    """What the site ticks as present. An unticked box is not a statement, except billing."""
    lines = []
    for item in items:
        name, note = item.get('name') or item.get('attrName'), clean_text(item.get('displayString'))
        if item.get('attrId') in ('ELECTRICITY_INCLUDED', 'WATER_INCLUDED'):
            what = 'listrik' if item['attrId'].startswith('ELEC') else 'air'
            if item.get('valueBool'):
                lines.append(f'Termasuk {what}')
            elif note:
                lines.append(f'{what.capitalize()} {note.lower()}, tidak termasuk {what}')
        elif item.get('valueBool') and name:
            lines.append(f'{name}: {note}' if note else name)
    return lines


def rukita(page: str, url: str) -> dict[str, Any]:
    data = _flight_object(page, '{"assetDetail"')
    asset = data['assetDetail']
    where, pin = asset.get('location') or {}, asset.get('coordinate') or {}
    shared = [*_attributes(asset.get('assetAttributes') or ()), asset.get('depositInfoText'),
              asset.get('aboutHtml'), asset.get('rulesHtml')]
    rooms = []
    for item in data['assetVariantAvailability']['list']:
        price, sale = item.get('normalPrice') or None, item.get('salePrice') or None
        start = item.get('availableFromDate')
        rooms.append(_room(
            key=item['id'], label=item['name'], url=url, price_raw=price, period_raw='month',
            promo_raw=sale if price and sale and sale < price else None,
            availability_raw='available' if item.get('isAvailable') or start else 'full',
            gender_raw=item.get('gender'),
            text=_text([asset['name'], item['name'], f'Tersedia mulai {start}' if start else None,
                        *_attributes(item.get('attributes') or ()), *shared])) | {'details': {
                            'has': ticked(item.get('attributes'))[0], 'photos': pictures(item.get('medias')),
                            'size': room_size('', item.get('sizeMeter'))}})
    facts, rules = ticked(asset.get('assetAttributes'), shared=True)
    return {'building': _building(
        key=asset['slug'], title=re.sub(r'\s*\(available\b[^)]*\)', '', asset['name'], flags=re.I), gender_raw=asset.get('gender'),
        area_raw=where.get('districtName'), lat_token=pin.get('latitude'), lon_token=pin.get('longitude')) | {
            'details': {'shared': facts, 'rules': rules, 'photos': pictures(asset.get('medias'))}}, 'rooms': rooms}


def infokost(page: str, url: str) -> dict[str, Any]:
    data = _flight_object(page, '{"asset":{"id"')
    asset, room = data['asset'], data['variant']
    pin = asset.get('coordinate') or {}
    facts, rules = ticked(data.get('assetAttributes'), shared=True)
    return {'building': _building(
        key=asset['id'], title=asset['name'], area_raw=(data.get('locDisplay') or {}).get('districtName'),
        lat_token=pin.get('latitude'), lon_token=pin.get('longitude')) | {'details': {
            'shared': facts, 'rules': rules, 'photos': pictures((data.get('assetDisplay') or {}).get('assetMedias'))}}, 'rooms': [_room(
            key=room['id'], label=room['name'], url=url, price_raw=room.get('price') or None,
            period_raw='month', availability_raw=data.get('availability'), gender_raw=room.get('gender'),
            text=_text([asset['name'], room['name'], *_attributes(data.get('variantAttributes') or ()),
                        *_attributes(data.get('assetAttributes') or ()), asset.get('description'),
                        room.get('description')])) | {'details': {
                            'has': ticked(data.get('variantAttributes'))[0], 'size': room_size('', room.get('areaSizeMeter')),
                            'photos': pictures((data.get('variantDisplay') or {}).get('medias'))}}]}


_COVE_FACTS = (('ac', 'AC'), ('water_heater', 'Pemanas air'), ('wardrobe', 'Lemari'), ('desk', 'Meja'),
               ('mini_fridge', 'Kulkas kecil'), ('wifi', 'Wifi'), ('kitchen', 'Dapur'),
               ('laundry', 'Laundry'), ('coin_laundry', 'Laundry koin'), ('moto_parking', 'Parkir motor'),
               ('car_parking', 'Parkir mobil'))


def cove(page: str, url: str) -> dict[str, Any]:
    listing = _script(page, '__NEXT_DATA__')['props']['pageProps']['listing']
    owner = listing['property']
    building, meta = owner['building'], listing.get('homes_meta') or {}

    def named(value: Any) -> Any:
        return (value.get('id') or value.get('en')) if isinstance(value, dict) else value

    terms = sorted((listing.get('prices') or {}).get('monthly') or (), key=lambda t: t['length_of_stay'])
    shortest = terms[0] if terms else {}
    price, promo = shortest.get('base_price'), shortest.get('price')
    baths = meta.get('bathroom') or []
    bath = {'private': 'Kamar mandi dalam', 'shared': 'Kamar mandi luar'}.get(baths[0]) if len(baths) == 1 else None
    tags = [tag['slug'] for tag in owner.get('tags') or ()]
    free = listing.get('available_now_monthly')
    facts = [label for key, label in _COVE_FACTS if True in (meta.get(key), owner.get(key), building.get(key))]
    home = _building(
        key=building['id'], title=named(building['name']), area_raw=named(building['area']['name']),
        lat_token=building.get('lat'), lon_token=building.get('lng'))
    room = _room(
        key=listing['id'], label=named(listing['name']), url=url, price_raw=price, period_raw='month',
        promo_raw=promo if price and promo and promo < price else None,
        min_months_raw=owner.get('min_monthly_stay'),
        availability_raw=None if free is None else 'available' if free > 0 else 'full',
        gender_raw=next((t for t in tags if t in ('female-exclusive', 'male-exclusive')), None),
        text=_text([named(building['name']), named(listing['name']), bath, *facts,
                    named(listing.get('description')), named(building.get('description'))]))

    def shots(medias: Any) -> list[str]:
        return [link for m in medias or () if (link := m.get('large') or m.get('medium'))]

    _add_details(home, room, shots(listing.get('media')))
    home['details']['photos'] = [{'u': link} for link in shots(owner.get('media') or building.get('media'))]
    return {'building': home, 'rooms': [room]}


_PIN = re.compile(r'"latitude":"([^"]*)","longitude":"([^"]*)"')
_PINHOME_PHOTO = re.compile(r'https://img\.pinhome\.id/unsafe/rs:fit:720:480/plain/pinhome-production/secondary-listing/[\w-]+\.\w+')
_PIN_GENDER = re.compile(r'\b(?:khusus|kost?|kos)\s+(pria|putra|laki|wanita|putri|perempuan|campur)', re.I)


_SALES_TALK = re.compile(
    r'(?<=\s)(?:kost?|kosan|kontrakan|petakan|kamar|tipe|type|(?:non\s+)?ac|full|lokasi|letak|strategis|dekat|khusus|only|disewa(?:kan)?|terima|menyewakan|'
    r'murah|murmer|lengkap|rapi|nyaman|aman|bersih|bebas|siap|standar[dt]?|singg?[el]{2}|single|deluxe|reguler|medium|studio|exclusive|eks?k?lusif|exlusive|daerah|area|unit|satu|luas|'
    r'fasilitas|harga|bisa|pet|di|dengan|tersedia|promo|lantai|campur|putr[ai]|karyawan|pria|wanita|include|free|jakarta|jaksel|jakpus|brand|bulanan|ukuran|'
    r'\d+[.,]\d+|\d+x\d+|\[\w+\])(?![\w])|[(,]', re.I)


def _street_name(address: str) -> str | None:
    street = re.match(r'(?:jl|jln|jalan)\b\.?\s*([a-z][a-z .]*?)(?=\s*(?:,|\d|\b(?:no|nomor|rt|rw|gg|gang|blok|kav)\b|$))', address, re.I)
    return street and f'Kost Jalan {street[1].strip().title()}'


def _pinhome_name(name: str, address: str) -> tuple[str, str | None]:
    """The kost and its room type. The site glues both, and often the address, into one title."""
    if address and name.lower().endswith(' di ' + address.lower()):
        name = name[:-len(address) - 4]
    name = re.sub(r'\s+di\s+(?:Jl|Jln|Jalan|Gg|Gang)\b.*$', '', name, flags=re.I)
    name = re.sub(r'\b(kost?)(?:\s+kost?)+\b', r'\1', name, flags=re.I)
    words, low = name.split(), name.lower().split()
    for size in range(len(words) // 2, 1, -1):
        for at in range(len(words) - 2 * size + 1):
            again = next((i for i in range(at + size, len(words) - size + 1) if low[i:i + size] == low[at:at + size]), None)
            if again is not None:
                del words[again:again + size], low[again:again + size]
    name = re.sub(r'\b(?!kura\b)([a-z]\w{2,}) \1\b', r'\1', ' '.join(words), flags=re.I)  # "Kost Khadijah Khadijah"; Kura Kura is a word
    kind = re.search(r'\b(?:tipe|type)\s+(?!(?:tipe|type|kamar|kost?)\b)\w{1,9}', name, re.I)
    name = re.sub(r'^kost (?:tipe|type) \w{1,3} (?=kost )', '', name, flags=re.I)  # "Kost Tipe 1 Kost Zakky"
    for sold in _SALES_TALK.finditer(name):  # "Kost Rumah Nini Tipe B Cilandak Barat Lokasi Strategis" is Kost Rumah Nini
        short = re.sub(r'\s+dan$', '', name[:sold.start()].strip(' ,.-(/'), flags=re.I)
        if _own_name(short) and short.lower().removeprefix('kost ').split() not in AREAS:
            return re.sub(r'(?:\s+no\.?|[\s.,&/-]+)$', '', short, flags=re.I), kind and kind[0]
    name = re.sub(r'(?:\s+no\.?|[\s.,&/-]+)$', '', re.sub(r'https?://\S+', '', name).strip(), flags=re.I)  # "Kost Ibu Fariha No"
    return name if _own_name(name) else _street_name(address) or name, kind and kind[0]  # "Disewakan Kost" is not a name


def pinhome(page: str, url: str) -> dict[str, Any]:
    unit = _script(page, '__UNIT_DETAIL__')
    district = (unit.get('location') or {}).get('district') or {}
    pin = _PIN.search(page)
    lat, lon = (part.strip('() ') for part in pin.groups()) if pin else (None, None)  # "(-6.26", "106.79)"
    warnings = []
    # An ad without its own pin gets the centre of its district.
    if pin and district.get('coordinate', '').strip('()').split(',') == [lat, lon]:
        lat = lon = None
        warnings.append('pin_is_district_centre')
    body = _HIDDEN.sub('', page)
    price = re.search(r'data-testid="price-range"[^>]*>(.*?)</h2>(.*?)<h1', body, re.S)
    minimum = re.search(r'Minimum sewa\s+(\d+)\s+bulan', price[2]) if price else None
    summary = re.search(r'data-testid="price-range".*?</h1>.*?(<ul.*?</ul>)', body, re.S)
    specs = re.search(r'Spesifikasi (?:&amp;|&) Fasilitas</h2>(.*?)</section>', body, re.S)
    about = re.search(r'>\s*Deskripsi [^<]*</h2>(.*?)</section>', body, re.S)
    text = _text([unit['name'], minimum and minimum[0], summary and summary[1],
                  specs and specs[1], about and about[1]])
    said = re.findall(r'>\s*Kost (Putri|Putra|Campur)\s*<', body[:price.start()]) if price else []
    gender = _PIN_GENDER.search(text)
    # "Campur" is what the form starts with; the owner's "khusus putri" is the better source.
    policy = said[-1] if said and (said[-1] != 'Campur' or gender is None) else gender and gender[1]
    ad = next((block for block in _linked_data(page) if block.get('@type') == 'RealEstateListing'), {})
    address = ' '.join((((ad.get('offers') or {}).get('itemOffered') or {}).get('address') or {}).get('streetAddress', '').split())
    title, label = _pinhome_name(unit['name'], address)
    left = re.findall(r'>\s*((?:Sisa|Tersedia) \d+ Kamar|Kamar Penuh)\b', body[:price.start()]) if price else []  # after it come the neighbours
    building = _building(key=unit['slug'], title=title, area_raw=district.get('title'), lat_token=lat, lon_token=lon,
                         house_number=house_number(address), changed_on=ad.get('datePosted'),
                         subarea_raw=((unit.get('location') or {}).get('subDistrict') or {}).get('title'))
    building['streets'] = street_keys(address)
    room = _room(
        key=unit['id'], label=label, url=url, price_raw=unit.get('price') or None, availability_raw=left[-1] if left else None,
        period_raw=(unit.get('rentPeriod') or '').rpartition('.')[2] or None,
        min_months_raw=minimum and minimum[1], gender_raw=policy, text=text)
    if re.search(r'sewa langsung \d+ kamar', text, re.I):
        room['price_raw'] = None  # the price is for the whole house
    room['bath_raw'] = 'yes' if re.search(r'>\s*Kamar Mandi Dalam\s*<', summary[1] if summary else '') else None
    _add_details(building, room, _PINHOME_PHOTO.findall(page))  # this size is used for the ad itself, not for its neighbours
    return {'building': building, 'rooms': [room], 'warnings': warnings}


_SEWA_FIELD = re.compile(r'id="df_field_(\w+)"(.*?)<!-- field output tpl end -->', re.S)
_SEWA_PHOTO = re.compile(r'https://[^"\'\s]+/listings/[^"\'\s)]+?_large\.webp')
_SEWA_NUMBERED = (182_848, '2024-11-01')  # ad numbers rise with time: a lower one was placed in this month or before
_SEWA_SKIP = frozenset({'telepon', 'nomorhp', 'whatsapp', 'address', 'price', 'aircon', 'free_wifi',
                        'kamar_mandi_dalam', 'nama_kost'})


def _own_name(name: str | None) -> str | None:
    """What the kost is called. The headline is often only "Kost murah"; so, sometimes, is this field."""
    plain = re.sub(r'\b(?:kos|kost|kosan|indekost?|putr[ai]|pria|wanita|campur|khusus|baru|bersih|nyaman|murah|disewakan|kamar|di|jakarta|selatan|pusat|barat|timur|utara|none|strategis|karyawan|karyawati|pasutri|terima|untuk|kontrakan|petakan|tipe|type|rumah(?:an)?|lengkap|dekat|dan)\b|[\W_]',
                   '', name or '', flags=re.I)
    return name if len(plain) >= 2 else None


def _short_stay(price: str, about: str) -> str | None:
    """The price box has no period. An owner who lists several may have put the weekly or daily one in it."""
    amount = re.search(r'\d{1,3}(?:\.\d{3})+', price)
    if amount is None:
        return None
    spelled = re.escape(amount[0]) + r'(?![\d.]*\d)'
    if amount[0].endswith('.000'):
        spelled += '|' + re.escape(amount[0][:-4]) + r'\s?(?:rb|ribu)\b'  # "harian 100rb"
    said = re.search(rf'(harian|mingguan)\s*:?\s*(?:rp\.?)?\s*(?:{spelled})', about, re.I)
    return {'harian': 'hari', 'mingguan': 'minggu'}[said[1].lower()] if said and re.search('bulan|bln', about, re.I) else None


def _without_extra_zero(price: str, about: str) -> str:
    """"Rp 17.000.000" in the box of an ad that says "Rp1.700.000 / bulan"."""
    amount = re.search(r'\d{1,3}(?:\.\d{3})+', price)
    tenth = amount and int(amount[0].replace('.', '')) / 10
    for said in re.findall(r'(\d{1,3}(?:\.\d{3})+)\s*(?:/|per)\s*(?:bulan|bln)', about, re.I):
        if tenth == int(said.replace('.', '')) >= 1_000_000:  # smaller sums are parking or laundry
            return f'Rp {said}'
    return price


def sewakost(page: str, url: str) -> dict[str, Any]:
    price = re.search(r'id="df_field_price">(.*?)</div>', page, re.S)
    title = re.search(r'<h1[^>]*>(.*?)</h1>', page, re.S)
    if price is None or title is None:
        raise SchemaDrift('missing price box or title')
    fields = {}
    for name, block in _SEWA_FIELD.findall(page):
        value = re.search(r'class="value">(.*)</div>', block, re.S)
        if name != 'price' and value and (text := clean_text(value[1])):
            fields[name] = text
    about = re.search(r'id="df_field_additional_information".*?class="value">(.*?)</div>', page, re.S)
    if about:
        fields['additional_information'] = clean_text(about[1]) or ''
    pin = re.search(r"latLng: '([^',]+),([^']+)'", page)
    amount = clean_text(price[1])
    bath = {'Ya': 'Kamar mandi dalam', 'Tidak': 'Kamar mandi luar'}.get(fields.get('kamar_mandi_dalam', ''))
    listing_id = re.search(r'-(\d+)$', _slug(url))
    key = listing_id[1] if listing_id else _slug(url)
    name = clean_text(title[1])
    building = _building(
        key=key, title=_own_name(fields.get('nama_kost')) or name, area_raw=fields.get('lokasi_level2') or fields.get('lokasi_level1'),
        lat_token=pin and pin[1], lon_token=pin and pin[2], house_number=house_number(fields.get('address')),
        subarea_raw=fields.get('lokasi_level3'))
    building['streets'] = street_keys(fields.get('address'))
    room = _room(
        key=key, url=url, price_raw=_without_extra_zero(amount, fields.get('additional_information', '')) if amount and re.search(r'\d', amount) else None,
        period_raw=_short_stay(amount or '', fields.get('additional_information', '')),
        gender_raw=fields.get('jenis'),
        text=_text([name, bath, *(v for k, v in fields.items() if k not in _SEWA_SKIP)]))
    room['bath_raw'] = 'yes' if fields.get('kamar_mandi_dalam') == 'Ya' else None
    photos = _SEWA_PHOTO.findall(page)
    folder = photos[0].rpartition('/')[0] + '/' if photos else ''  # every ad keeps its photos in its own folder
    _add_details(building, room, [link for link in photos if link.startswith(folder)])
    placed = re.search(r'/listings/(\d\d)-(\d{4})/', folder)  # the page shows no date, but the folder is named after the month
    if placed:
        building['changed_on'] = f'{placed[2]}-{placed[1]}-01'
    elif key.isdigit() and int(key) < _SEWA_NUMBERED[0]:
        building['changed_on'] = _SEWA_NUMBERED[1]
    return {'building': building, 'rooms': [room]}


def mamikos(page: str, url: str) -> dict[str, Any]:
    """Visible text of the rendered page: the site serves plain requests a browser check."""
    text = clean_text(page) or ''
    head = re.search(r'^(?P<title>.+)\nKos (?P<gender>Campur|Putra|Putri)\n(?:\u00b7\n)?(?P<area>[^\n]+)', text, re.M)
    box = re.search(r'\nLaporkan\n(.*?)\nEstimasi pembayaran(.*?)(?:\nHome|\Z)', text, re.S)
    if head is None or box is None:
        raise SchemaDrift('missing title or price box')
    amounts = re.findall(r'Rp[\d.]+', box[1])
    first_month = '(Bulan pertama)' in box[1] and len(amounts) > 1
    left = re.search(r'^Tersisa \d+ kamar', text, re.M)
    state = ('full' if 'Daftar Tunggu' in box[2] else
             'available' if left or 'Ajukan Sewa' in box[2] else None)
    title = head['title']
    building = re.split(r'\s+Tipe\s+', title)[0]
    label = title[len(building):].strip() or None
    about = re.search(r'\nCerita pemilik tentang kos ini\n(.*?)\n(?:Selengkapnya|Ketentuan pengajuan sewa)', text, re.S)
    home = _building(key=f"{building}, {head['area']}".lower(), title=building, area_raw=head['area'].removeprefix('Kecamatan '))
    room = _room(
        key=_slug(url), label=label, url=url, price_raw=amounts[0] if amounts else None,
        promo_raw=amounts[1] if first_month else None,
        period_raw='month' if first_month or '/bulan' in box[1] else None,
        availability_raw=state, gender_raw=head['gender'],
        text=_text([title, left and left[0], 'Promo bulan pertama' if first_month else None, about and about[1]]))
    room['bath_raw'] = None
    _add_details(home, room, [])
    return {'building': home, 'rooms': [room]}


READERS: dict[str, Callable[[str, str], dict[str, Any]]] = {
    'mamikos': mamikos, 'rukita': rukita, 'cove': cove,
    'pinhome': pinhome, 'infokost': infokost, 'sewakost': sewakost,
}

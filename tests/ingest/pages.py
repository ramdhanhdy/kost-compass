"""Invented listing pages in the shape each site really serves."""

import json


def flight(data):
    """Next.js App Router: JSON split over script pushes, long text kept apart as ``$50``."""
    about = 'Kost tenang. Hubungi 0812-3456-7890.'
    packed = json.dumps(data, separators=(',', ':'))
    stream = f'7:{packed}\n50:T{len(about.encode()):x},{about}'
    half = len(stream) // 2
    return '<html>' + ''.join(f'<script>self.__next_f.push([1,{json.dumps(part)}])</script>'
                              for part in (stream[:half], stream[half:])) + '</html>'


def attribute(key, name, present=True, note=''):
    return {'attrId': key, 'name': name, 'valueBool': present, 'displayString': note}


def rukita(price=5_500_000):
    def room(number, name, price, sale, free, start=''):
        return {'id': number, 'name': name, 'gender': '0_BOTH', 'normalPrice': price, 'salePrice': sale,
                'isAvailable': free, 'availableFromDate': start,
                'attributes': [attribute('PRIVATE_BATHROOM', 'Kamar Mandi Dalam'),
                               attribute('ELECTRICITY_INCLUDED', 'Listrik', False, 'Token')]}
    return flight({
        'assetDetail': {'id': 1, 'slug': 'rumah-contoh', 'name': 'Rumah Contoh', 'gender': '0_BOTH',
                        'location': {'districtName': 'Cilandak'}, 'aboutHtml': '$50', 'rulesHtml': '',
                        'coordinate': {'latitude': '-6.29', 'longitude': '106.80'},
                        'depositInfoText': 'Deposit sebesar 50% dari biaya sewa bulanan',
                        'assetAttributes': [attribute('WIFI', 'Wifi'), attribute(
                            'CHILDREN_ALLOWED', 'Anak-anak Diperbolehkan', note='Minimal 4 tahun')]},
        'nearbyAssetsData': {'list': [{'normalPrice': 1_600_000, 'coordinate': {'latitude': '-6.1', 'longitude': '106.7'}}]},
        'assetVariantAvailability': {'list': [
            room(11, 'King A', price, price, True), room(12, 'King B', 4_850_000, 4_500_000, False),
            room(13, 'King C', 5_000_000, 5_000_000, False, '2027-01-02')]}})


def infokost(number=70, building=7, name='Rumah Contoh'):
    return flight({
        'asset': {'id': building, 'name': name, 'coordinate': {'latitude': '-6.29', 'longitude': '106.80'}},
        'variant': {'id': number, 'name': 'King A', 'price': 5_500_000, 'gender': '0_BOTH'},
        'availability': 'NOT_AVAILABLE', 'locDisplay': {'districtName': 'Cilandak'},
        'variantAttributes': [], 'assetAttributes': [attribute('WATER_INCLUDED', 'Air')]})


def cove():
    listing = {
        'id': 21, 'name': {'id': 'Kamar Standard'}, 'description': {'id': 'Nyaman.'}, 'available_now_monthly': 0,
        'prices': {'monthly': [{'length_of_stay': 3, 'base_price': 2_000_000, 'price': 2_000_000},
                               {'length_of_stay': 1, 'base_price': 2_000_000, 'price': 1_600_000}]},
        'homes_meta': {'bathroom': ['shared'], 'ac': True},
        'property': {'min_monthly_stay': 1, 'wifi': True, 'tags': [{'slug': 'female-exclusive'}],
                     'building': {'id': 5, 'name': {'id': 'Cove Contoh'}, 'lat': -6.30, 'lng': 106.81,
                                  'area': {'name': {'id': 'Cilandak'}}}}}
    data = {'props': {'pageProps': {'listing': listing, 'similarListings': [{'prices': {'monthly': []}}]}}}
    return f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>'


def pinhome(lat='(-6.2851', lon='106.8112)', *, key=31, name='Kost Contoh di Jl. Mawar No. 5', price=1_850_000, address='',
            posted='2026-12-01', state='', kind='', about='KHUSUS PRIA', more=''):
    ad = {'@type': 'RealEstateListing', 'datePosted': posted, 'offers': {'itemOffered': {'address': {'streetAddress': address}}}}
    unit = {'id': key, 'slug': 'kost-contoh' if key == 31 else f'kost-contoh-{key}', 'name': name, 'price': price,
            'rentPeriod': 'rent_period_type.monthly',
            'location': {'district': {'title': 'Cilandak', 'coordinate': '(-6.2845,106.8001)'}}}
    return (f'<script type="application/ld+json">{json.dumps(ad)}</script><nav>Tentang Kami Karir</nav><b>{state}</b><b>{kind}</b><h2 data-testid="price-range">Rp 1,85 Juta/Bulan</h2>'
            '<span>Minimum sewa 1 bulan</span><h1>Kost Contoh</h1><ul><li>Kamar Mandi Dalam</li></ul>'
            f'<h2>Deskripsi Kost Contoh</h2><p>{about}</p><p>{more}</p><p>MIN KOS 3 BLN.</p></section>'
            f'<script id="__UNIT_DETAIL__">{json.dumps(unit)}</script>'
            f'<script>{{"latitude":"{lat}","longitude":"{lon}"}}</script>')


def sewakost(price='mulai Rp 1.500.000', pin='-6.2901,106.8003', address='Jl. Contoh', about='Dekat halte'):
    def field(name, value):
        return f'<div id="df_field_{name}"><div class="value">{value}</div></div><!-- field output tpl end -->'
    return (f'<h1>Kos Bu Contoh</h1><span id="df_field_price">{price}</div>' + field('telepon', '081234567890')
            + field('jenis', 'Kost Putri') + field('kamar_mandi_dalam', 'Tidak') + field('lokasi_level2', 'Cilandak')
            + field('address', address) + field('additional_information', about)
            + f"<script>latLng: '{pin}'</script>")


def mamikos(offer='Diskon 105rb\nRp950.000\nRp845.500\n(Bulan pertama)', action='Ajukan Sewa'):
    return ('Kost Contoh Tipe A Cilandak Jakarta Selatan\n\nKos Putra\n\u00b7\n\nCilandak\n\nTersisa 3 kamar\n'
            'Cerita pemilik tentang kos ini\nDekat halte.\nSelengkapnya\nLaporkan\n'
            f'{offer}\nEstimasi pembayaran\nTanya Pemilik\n{action}\nHomeKost Jakarta')


PAGES = {'rukita': rukita(), 'infokost': infokost(), 'cove': cove(), 'pinhome': pinhome(),
         'sewakost': sewakost(), 'mamikos': mamikos()}
URLS = {'rukita': 'https://www.rukita.co/place/rumah-contoh', 'infokost': 'https://infokost.id/listings/king-a-70',
        'cove': 'https://cove.id/listings/21-kamar', 'pinhome': 'https://www.pinhome.id/kost/kamar/kost-contoh',
        'sewakost': 'https://www.sewakost.com/kost/jakarta/jakarta-selatan/kos-contoh-201949/',
        'mamikos': 'https://mamikos.com/room/kost-contoh-tipe-a'}

"""Give a street in an ad and the same street in OpenStreetMap one spelling.

"Jl. Tebet Timur Dalam IXE No. 8" and "Jalan Tebet Timur Dalam IX E" both become "tebettimurdalam 9 e".
"""

from __future__ import annotations

import re

_ROMAN = {'i': 1, 'ii': 2, 'iii': 3, 'iv': 4, 'v': 5, 'vi': 6, 'vii': 7, 'viii': 8, 'ix': 9, 'x': 10}
_ROMAN |= {'x' + key: 10 + value for key, value in list(_ROMAN.items())} | {'xx' + key: 20 + value for key, value in list(_ROMAN.items())[:9]}
_SAME = {'jln': 'jalan', 'jl': 'jalan', 'jlan': 'jalan', 'gg': 'gang', 'haji': 'h', 'hj': 'h', 'hajjah': 'h', 'hajah': 'h', 'mesjid': 'masjid',
         'komp': 'komplek', 'kompleks': 'komplek', 'komplex': 'komplek', 'kiyai': 'kyai', 'kiai': 'kyai', 'doktor': 'dr', 'dokter': 'dr',
         'musholla': 'mushola', 'musola': 'mushola', 'ry': 'raya', 'nomor': 'no', 'nomer': 'no', 'nmr': 'no', 'pd': 'pondok', 'kby': 'kebayoran'}
_STOP = frozenset({'no', 'rt', 'rw', 'kel', 'kelurahan', 'kec', 'kecamatan', 'blok', 'kav', 'kavling', 'belakang', 'depan', 'dekat', 'deket', 'patokan',
                   'sebrang', 'seberang', 'samping', 'sebelah', 'lokasi', 'kota'})
_KIND = frozenset({'jalan', 'gang', 'komplek'})
AREAS = sorted((name.split() for name in (
    'jakarta', 'jakarta selatan', 'jaksel', 'jak sel', 'dki jakarta', 'dki', 'tebet', 'tebet timur', 'tebet barat', 'menteng dalam', 'kebon baru', 'bukit duri', 'manggarai',
    'manggarai selatan', 'setiabudi', 'guntur', 'karet', 'karet kuningan', 'karet semanggi', 'kuningan', 'kuningan timur', 'kuningan barat', 'menteng atas',
    'pasar manggis', 'mampang prapatan', 'mampang', 'bangka', 'pela mampang', 'tegal parang', 'pasar minggu', 'ps minggu', 'jatipadang', 'jati padang', 'kebagusan',
    'pejaten', 'pejaten barat', 'pejaten timur', 'ragunan', 'cilandak timur', 'kebayoran lama', 'kebayoran lama selatan', 'kebayoran lama utara', 'cipulir', 'grogol selatan',
    'grogol utara', 'pondok pinang', 'cilandak', 'cilandak barat', 'cipete selatan', 'gandaria selatan', 'lebak bulus', 'pondok labu', 'kebayoran baru', 'cipete utara',
    'gandaria utara', 'gunung', 'kramat pela', 'melawai', 'petogogan', 'pulo', 'rawa barat', 'selong', 'senayan', 'pancoran', 'cikoko', 'duren tiga', 'kalibata',
    'pengadegan', 'rawajati', 'jagakarsa', 'ciganjur', 'cipedak', 'lenteng agung', 'srengseng sawah', 'tanjung barat', 'pesanggrahan', 'bintaro', 'petukangan selatan',
    'petukangan utara', 'ulujami', 'radio dalam', 'kemang', 'fatmawati',
    'jakarta pusat', 'jakpus', 'jak pus', 'gambir', 'cideng', 'duri pulo', 'kebon kelapa', 'petojo', 'petojo selatan', 'petojo utara', 'tanah abang', 'bendungan hilir',
    'benhil', 'gelora', 'kampung bali', 'karet tengsin', 'kebon kacang', 'kebon melati', 'petamburan', 'menteng', 'cikini', 'gondangdia', 'kebon sirih', 'pegangsaan',
    'senen', 'bungur', 'kenari', 'kramat', 'kwitang', 'paseban', 'salemba', 'johar baru', 'galur', 'kampung rawa', 'tanah tinggi', 'cempaka putih', 'cempaka putih barat',
    'cempaka putih timur', 'rawasari', 'kemayoran', 'cempaka baru', 'gunung sahari', 'gunung sahari selatan', 'gunung sahari utara', 'harapan mulya', 'kebon kosong',
    'serdang', 'sumur batu', 'utan panjang', 'sawah besar', 'karang anyar', 'kartini', 'mangga dua selatan', 'mangga besar', 'pasar baru',
    'jakarta timur', 'jaktim', 'jak tim', 'cakung', 'cakung barat', 'cakung timur', 'jatinegara', 'penggilingan', 'pulo gebang', 'pulogebang', 'rawa terate',
    'ujung menteng', 'cipayung', 'bambu apus', 'ceger', 'cilangkap', 'lubang buaya', 'munjul', 'pondok ranggon', 'ciracas', 'cibubur', 'kelapa dua wetan', 'rambutan',
    'susukan', 'duren sawit', 'klender', 'malaka jaya', 'malaka sari', 'pondok bambu', 'pondok kelapa', 'pondok kopi', 'bali mester', 'bidara cina', 'cipinang',
    'cipinang besar selatan', 'cipinang besar utara', 'cipinang cempedak', 'cipinang muara', 'cipinang melayu', 'kampung melayu', 'rawa bunga', 'kramat jati',
    'bale kambang', 'balekambang', 'batu ampar', 'cawang', 'cililitan', 'makasar', 'halim', 'halim perdana kusuma', 'kebon pala', 'pinang ranti', 'matraman',
    'kayu manis', 'kebon manggis', 'palmeriam', 'pisangan baru', 'pisangan timur', 'utan kayu', 'utan kayu selatan', 'utan kayu utara', 'pasar rebo', 'cijantung',
    'gedong', 'kalisari', 'pekayon', 'pulo gadung', 'pulogadung', 'jatinegara kaum', 'kayu putih', 'rawamangun',
    'jakarta barat', 'jakbar', 'jak bar', 'cengkareng', 'cengkareng barat', 'cengkareng timur', 'duri kosambi', 'kapuk', 'kedaung kali angke', 'rawa buaya',
    'grogol petamburan', 'grogol', 'jelambar', 'jelambar baru', 'tanjung duren', 'tanjung duren selatan', 'tanjung duren utara', 'tomang', 'wijaya kusuma', 'kalideres',
    'kamal', 'pegadungan', 'semanan', 'tegal alur', 'kebon jeruk', 'duri kepa', 'kedoya', 'kedoya selatan', 'kedoya utara', 'kelapa dua', 'sukabumi selatan',
    'sukabumi utara', 'kembangan', 'kembangan selatan', 'kembangan utara', 'joglo', 'meruya', 'meruya selatan', 'meruya utara', 'srengseng', 'puri indah', 'palmerah',
    'jati pulo', 'kemanggisan', 'kota bambu', 'kota bambu selatan', 'kota bambu utara', 'slipi', 'taman sari', 'tamansari', 'glodok', 'keagungan', 'krukut', 'maphar',
    'pinangsia', 'tangki', 'tambora', 'angke', 'duri selatan', 'duri utara', 'jembatan besi', 'jembatan lima', 'kalianyar', 'krendang', 'pekojan', 'roa malaka',
    'tanah sereal',
    'jakarta utara', 'jakut', 'jak ut', 'cilincing', 'kalibaru', 'marunda', 'rorotan', 'semper', 'semper barat', 'semper timur', 'sukapura', 'kelapa gading',
    'kelapa gading barat', 'kelapa gading timur', 'pegangsaan dua', 'koja', 'lagoa', 'rawa badak', 'rawa badak selatan', 'rawa badak utara', 'tugu selatan', 'tugu utara',
    'pademangan', 'pademangan barat', 'pademangan timur', 'ancol', 'penjaringan', 'kamal muara', 'kapuk muara', 'pejagalan', 'pluit', 'pantai indah kapuk', 'pik',
    'tanjung priok', 'tanjung priuk', 'priok', 'kebon bawang', 'papanggo', 'sungai bambu', 'sunter', 'sunter agung', 'sunter jaya', 'warakas')), key=len, reverse=True)


def _words(text: str) -> list[str]:
    """Lower case words with one spelling; numerals become digits and a glued letter stands alone."""
    text = re.sub(r'\([^)]*\)', ' , ', text.lower())
    text = re.sub(r'(?<=\w)-(?=\w)', ' ', text)
    text = re.sub(r'\bk\.?\s*h\.?\s+(?=[a-z]{3})', 'kh ', text)
    text = re.sub(r'\b(jl|jln|jalan|gg)(?=[a-z]{4,})(?!an\b)', r'\1 ', text)
    found: list[str] = []
    for word in re.findall(r"[a-z]+|\d+|[,;:–/-]", text.replace("'", '')):
        word = _SAME.get(word, word)
        if word == 'h' and found[-1:] == ['kyai']:
            found[-1] = 'kh'
            continue
        numbered = bool(found) and found[-1].isdigit()
        if word in _ROMAN and not (numbered and len(word) == 1):
            word = str(_ROMAN[word])
        elif (glued := re.fullmatch(r'([ivx]+)([a-z])', word)) and glued[1] in _ROMAN and found and not numbered:
            found.append(str(_ROMAN[glued[1]]))
            word = glued[2]
        found.append(word)
    return found


def _key(words: list[str]) -> str:
    """Letters lose their spaces: "Setia Budi" is "Setiabudi". Numbers keep them: 1 1 is not 11."""
    words = words[1:] + ['raya'] if words[:1] == ['raya'] else words
    return re.sub(r'(?<=[a-z]) (?=[a-z])', '', ' '.join(words))


def _untitled(words: list[str]) -> list[str]:
    return words[1:] if len(words) > 1 and words[0] in ('h', 'kh') else words


def map_keys(name: str) -> set[str]:
    """Every spelling an ad may use for a street in OpenStreetMap."""
    words = [word for word in _words(name) if word.isalnum()]
    words = words[1:] if words[:1] == ['jalan'] else words
    return {key for key in (_key(words), _key(_untitled(words))) if len(key) > 2}


def _shorter(words: list[str]) -> list[list[str]]:
    """The same words, then without the districts written behind the street."""
    found = [words]
    while area := next((a for a in AREAS if len(a) < len(words) and words[-len(a):] == a), None):
        words = words[:-len(area)]
        found.append(words)
    return found


def _chunks(address: str) -> list[tuple[str, list[str]]]:
    chunks: list[tuple[str, list[str]]] = [('', [])]
    skipping = False
    for word in _words(address):
        if word in _KIND:
            chunks.append((word, []))
            skipping = False
        elif not word.isalnum() or word in _STOP:
            if chunks[-1][1]:
                chunks.append(('', []))
            skipping = word in _STOP
        elif not skipping:
            chunks[-1][1].append(word)
    return [(kind, words) for kind, words in chunks if words]


def _spellings(words: list[str]) -> list[list[str]]:
    """The street as written, then without what an owner puts behind it: districts, a house number, "Raya"."""
    found = _shorter(words)
    for written in list(found):
        for at, word in enumerate(written[:-1]):
            if word == 'raya' and at and written[at + 1].isdigit():
                found.append(written[:at + 1])
            elif word.isdigit() and at and re.fullmatch(r'[a-z] \d+', ' '.join(written[at + 1:])):
                found.append(written[:at + 1])
    found += [_untitled(written) for written in found]
    return found + [written[:-1] if written[-1] == 'raya' else [*written, 'raya'] for written in found if not written[-1].isdigit()]


def _keys(spellings: list[list[str]]) -> list[str]:
    return [key for key in dict.fromkeys(_key(words) for words in spellings if words) if len(key) > 2 and not key[0].isdigit()]


def house_number(address: str | None) -> str | None:
    """One house is often advertised several times."""
    found = re.search(r'\b(?:no|nomor|nomer)\b[.\s:]*(\d+)(?:\s?([a-z])\b)?', address or '', re.I)
    if found is None:  # "Jl. Otista Raya 82 A"
        found = re.search(r'\braya\s+(\d+)(?!\s?-)(?:\s?([a-z])\b)?', address or '', re.I)
    if found is None:  # "Jalan Industri Raya 9-11"
        ends = re.search(r'[a-z]\s+(\d+)\s?-\s?\d+\s*$', address or '', re.I)
        return ends and ends[1]
    return found[1] + (found[2] or '').upper()


def street_keys(address: str | None) -> dict[str, list[str]]:
    """Where an address says the kost is, best reading first.

    ``exact`` names the street itself. ``wide`` is the street its alley leaves from. ``hint`` is an alley or an estate
    without its street: too common a name to say a pin is wrong, enough to say it is right.
    """
    chunks = _chunks(address or '')
    named = {kind: words for kind, words in reversed(chunks)}
    street = named.get('jalan') or (named.get('') if chunks and chunks[0][0] == '' else None)
    loose = street if 'jalan' not in named else None
    if loose and (any(words in AREAS for words in _shorter(loose)) or not re.search(r'\d', ' '.join(loose) + (house_number(address) or ''))):
        street = None  # "Cikoko Pancoran" is a place, not Jalan Cikoko
        loose = None if any(words in AREAS for words in _shorter(loose)) else loose
    else:
        loose = None
    alley, estate = named.get('gang'), named.get('komplek')
    main = _keys(_spellings(street)) if street else []
    found = {'exact': main, 'wide': [], 'hint': _keys(_spellings(estate)) if estate else []}
    if loose:
        found['hint'] += _keys(_spellings(loose))
    if chunks and chunks[0][0] == '' and named.get('jalan'):
        found['hint'] += _keys(_spellings(chunks[0][1]))
    if alley:
        found['wide'] = main
        ways = [['gang', *alley]] + ([alley] if alley[0].isdigit() else [])
        found['exact'] = _keys([words + way for way in ways for words in _spellings(street or [])] if street else [])
        found['hint'] += _keys([['gang', *words] for words in _shorter(alley)] + _shorter(alley))
    return {name: keys for name, keys in found.items() if keys}

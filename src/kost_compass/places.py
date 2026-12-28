"""What visitors wrote about a kost on Google Maps, found through search services.

Every answer is stored whole before it is read: a paid search is never bought twice, and a better
reader can go over the old answers again. Reviews only add up. A search returns about five per place,
and later ones bring others.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from .evidence.providers.base import Failure
from .evidence.providers.http import post_json
from .ingest.redact import redact
from .ingest.streets import AREAS, house_number, street_keys
from .value import distance_km

USER_AGENT = 'KostCompass/0.2 (kost comparison; low volume)'
ASK_AGAIN_DAYS = {'parallel': 30, 'exa': 180}  # Exa costs about USD 0.007 a search
PARALLEL_USD = 0.005  # its dearest search. It reports 0 while free credit lasts, which would never reach a spending cap
LONGEST_WAIT = 3700  # seconds
PATIENCE = 12  # waits per search; without an account Parallel's limit varies
MODEL = 'jev-1.14.0'
COMPLAINTS = {
    'water': 'Does the reviewer complain about the water supply ("air" is Indonesian for water): weak, off, dirty, smelly, or no hot water?',
    'wifi': 'Does the reviewer complain about the wifi or internet?',
    'ac': 'Does the reviewer complain about the air conditioner (AC)? Water ("air") is not the air conditioner.',
    'power': 'Does the reviewer complain about the electricity ("listrik"): outages, tripping, or its cost?',
    'noise': 'Does the reviewer complain about noise?',
    'dirty': 'Does the reviewer complain about dirt, pests such as cockroaches or rats, damp, or a bad smell in the building? "Jalan tikus" is a shortcut road, not a pest, and a stain on the reviewer\'s own things is not dirt in the building.',
    'leak': 'Does the reviewer complain about a leaking roof or pipe, a clogged drain or toilet, or flooding?',
    'deposit': 'Does the reviewer complain about getting the deposit or other money back?',
    'fees': 'Does the reviewer complain about extra charges or a price that went up?',
    'repair': 'Does the reviewer say that something broken was not fixed, or that the owner or staff ignored their complaint? Asking for a phone number is not a complaint.',
    'safety': 'Does the reviewer complain about theft, or about strangers or staff entering without permission?',
    'differs': 'Does the reviewer say the room or building is smaller or worse than its photos or its ad?',
}
READER = f'{MODEL} {hashlib.sha256(json.dumps(COMPLAINTS).encode()).hexdigest()[:8]}'  # other questions are another reader
Search = Callable[[str, str], tuple[dict[str, Any], float]]
_SESSION = uuid4().hex


class SlowDown(OSError):
    """The service refused for now without saying how long."""

    retry_after = 900.0


def search(provider: str, query: str) -> tuple[dict[str, Any], float]:
    """The service's own answer and what it cost in USD."""
    if provider == 'exa':
        answer, _ = post_json('https://api.exa.ai/search', timeout=60, headers={'x-api-key': os.environ['EXA_API_KEY'], 'User-Agent': USER_AGENT}, body={
            'query': query, 'numResults': 10, 'type': 'auto', 'includeDomains': ['exa.ai'], 'contents': {'text': {'maxCharacters': 6000}}})
        return answer, float((answer.get('costDollars') or {}).get('total') or 0)
    headers = {'Accept': 'application/json, text/event-stream', 'User-Agent': USER_AGENT}
    if key := os.environ.get('PARALLEL_API_KEY'):  # an account may ask far more often
        headers['Authorization'] = f'Bearer {key}'
    answer, _ = post_json('https://search.parallel.ai/mcp', timeout=60, headers=headers, body={
        'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
        'params': {'name': 'web_search', 'arguments': {'objective': query, 'search_queries': [query], 'session_id': _SESSION}}})
    result = answer.get('result') or {}
    if result.get('isError') or not result.get('content'):
        problem = str(answer.get('error') or result)
        raise (SlowDown if 'rate limit' in problem.lower() else OSError)(f'parallel: {problem[:200]}')
    usage = (result.get('_meta') or {}).get('parallel/usage') or ()
    cost = sum(float(item.get('cost_usd') or 0) for item in usage)
    return json.loads(result['content'][0]['text']), max(cost, PARALLEL_USD) if key else cost


_REVIEW = re.compile(r'Review \((\d) out of 5, (\d{4}-\d\d-\d\d)\): (.*?)(?=\nReview \(|\n\n<script|\n\n\.\.\.\n\n|\Z)', re.S)


def _first(pattern: str, text: str) -> str | None:
    found = re.search(pattern, text)
    return found[1].strip() if found else None


def read_answer(provider: str, answer: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The places in a stored answer. No network."""
    places = []
    for hit in answer.get('results') or ():
        text = hit.get('text') or '\n'.join(hit.get('excerpts') or ())
        if provider == 'exa':
            key = _first(r'exa\.ai/library/place/(\w+)', hit['url'])
            line, at, as_of = r'\*\*{}:\*\* ([^\n]+)', r'\*\*Coordinates:\*\* (-?[\d.]+), (-?[\d.]+)', (hit.get('publishedDate') or '')[:10]
        else:
            key = _first(r'google\.com/maps/place\?q=place_id:([\w-]+)', hit['url'])
            line, at, as_of = r'(?m)^{}: ([^\n]+)', r'Coordinates: (-?[\d.]+), (-?[\d.]+)', _first(r'Data as of: ([\d-]+)', text)
        point = re.search(at, text)
        if not (key and point and as_of):
            continue
        rating = re.search(r'([\d.]+) out of 5(?: from ([\d,]+) reviews?)?', _first(line.format('Rating'), text) or '')
        places.append({
            'place_key': f'{provider}:{key}', 'name': hit['title'], 'as_of': as_of, 'lat': float(point[1]), 'lon': float(point[2]),
            'rating': float(rating[1]) if rating else None, 'reviews': int(rating[2].replace(',', '')) if rating and rating[2] else None,
            'address': _first(line.format('Address'), text), 'category': _first(line.format('Categor(?:y|ies)'), text),
            'texts': [(int(stars), day, redact(said.strip()).text) for stars, day, said in _REVIEW.findall(text) if said.strip()]})
    return places


_PLACE = """
INSERT INTO raw.google_places (place_key, as_of, name, rating, reviews, address, category, lat, lon)
VALUES (%(place_key)s, %(as_of)s, %(name)s, %(rating)s, %(reviews)s, %(address)s, %(category)s, %(lat)s, %(lon)s)
ON CONFLICT (place_key, as_of) DO UPDATE SET name = EXCLUDED.name, rating = EXCLUDED.rating, reviews = EXCLUDED.reviews,
    address = EXCLUDED.address, category = EXCLUDED.category, lat = EXCLUDED.lat, lon = EXCLUDED.lon
"""


def load_places(conn: Any, places: Iterable[Mapping[str, Any]]) -> set[str]:
    """Returns the keys of the reviews in these places."""
    keys = set()
    for place in places:
        conn.execute(_PLACE, {key: value for key, value in place.items() if key != 'texts'})
        for stars, day, text in place['texts']:
            # An excerpt may be cut off, so its start identifies the review.
            digest = hashlib.sha256(f"{place['place_key']}\0{day}\0{stars}\0{text[:80]}".encode()).hexdigest()[:24]
            conn.execute('INSERT INTO raw.google_reviews (review_key, place_key, stars, written_on, review_text) VALUES (%s, %s, %s, %s, %s) '
                         'ON CONFLICT (review_key) DO UPDATE SET review_text = EXCLUDED.review_text '
                         'WHERE LENGTH(EXCLUDED.review_text) > LENGTH(google_reviews.review_text)', (digest, place['place_key'], stars, day, text))
            keys.add(digest)
    return keys


def store_answer(conn: Any, provider: str, query: str, ad_url: str, answer: Mapping[str, Any], cost: float, asked_at: datetime) -> list[dict[str, Any]]:
    conn.execute('INSERT INTO raw.place_searches (provider, query, asked_at, ad_url, answer, cost_usd) VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING',
                 (provider, query, asked_at, ad_url, json.dumps(answer, ensure_ascii=False), cost))
    conn.commit()  # kept even when reading it fails
    places = read_answer(provider, answer)
    load_places(conn, places)
    conn.commit()
    return places


_COMMON = frozenset((
    'kos kost kosan kostan kontrakan indekost putri putra pria wanita khusus karyawan karyawati campur muslimah residence house home rumah living coliving '
    'exclusive eksklusif ekslusif dan di the by near no type tipe jl jalan raya timur barat utara tengah dalam blok google maps ibu bu pak bapak h haji hj '
    'mitra reddoorz syariah murah nyaman baru').split()) | {word for area in AREAS for word in area}
_LODGING = re.compile(r'kos|lodg|hostel|hotel|inn|home|housing|hous|residen|rent|apartment|condo|bed|motel|boarding|dorm|villa', re.I)


def _words(name: str) -> frozenset[str]:
    return frozenset(re.sub(r'[^a-z0-9]+', ' ', name.lower()).split())


def is_same(kost: Mapping[str, Any], place: Mapping[str, Any]) -> bool:
    """Whether the place is this kost. In doubt no: a wrong rating harms a business and misleads the reader."""
    metres = distance_km(kost, place) * 1000
    named, found = _words(kost['name']), _words(place['name'])
    if kost.get('known_as') and _words(kost['known_as']) == found:
        return metres <= kost['known_m'] + 150
    if not _LODGING.search(f"{place['name']} {place['category'] or ''}"):
        return False
    own, theirs = named - _COMMON, found - _COMMON
    if kost.get('known_as') and own & theirs and abs(metres - kost['known_m']) <= 5:  # the same pin under another spelling
        return True
    numbers, other = {w for w in own if w.isdigit()}, {w for w in theirs if w.isdigit()}
    if not other <= numbers | set(re.findall(r'\d+', kost.get('house_number') or '')) or numbers and other and numbers != other:
        return False  # "Kost Karbela 42" is not the Karbela at number 5
    # "Kost Samali" on Jalan Haji Samali is any kost in that street.
    at, theirs_at = kost.get('house_number'), house_number(place['address'])
    if at and theirs_at and at != theirs_at:
        return False
    if any(not word.isdigit() for word in own - _words((place['address'] or '').partition(',')[0])) and own <= found and theirs <= own | numbers | other:
        return metres <= 250
    street = set(street_keys(place['address']).get('exact', ())) & set(kost.get('streets') or ())
    return bool(street and at and at == theirs_at and metres <= 150 and own & theirs)


_KOSTS = """
WITH chosen AS (  -- by a person: only such a match may vouch for another one
    SELECT DISTINCT ON (m.canonical_property_id) m.canonical_property_id, g.name, m.metres
    FROM intermediate.int_places__matched AS m
    JOIN raw.google_places AS g USING (place_key)
    WHERE m.matched_by = 'person'
    ORDER BY m.canonical_property_id, g.as_of DESC, g.place_key
)
SELECT o.canonical_property_id AS id, MIN(o.canonical_url) AS ad_url, (ARRAY_AGG(o.building_title ORDER BY o.ordinary_rent_idr, o.offer_id))[1] AS name,
       MAX(o.kecamatan_name) AS area, MAX(o.city_name) AS city,
       (ARRAY_AGG(o.lat ORDER BY o.ordinary_rent_idr, o.offer_id))[1] AS lat, (ARRAY_AGG(o.lon ORDER BY o.ordinary_rent_idr, o.offer_id))[1] AS lon,
       MAX(r.house_number) AS house_number, (ARRAY_AGG(r.streets -> 'exact' ORDER BY r.streets -> 'exact' IS NULL))[1] AS streets,
       MAX(c.name) AS known_as, MAX(c.metres) AS known_m,
       BOOL_OR(k.google_name IS NOT NULL OR EXISTS (SELECT 1 FROM raw.place_matches AS x WHERE x.ad_url = o.canonical_url)) AS matched
FROM marts.fct_active_offers AS o
JOIN staging.int_rooms__latest_per_source AS r USING (source_id, source_room_key)
LEFT JOIN chosen AS c USING (canonical_property_id)
LEFT JOIN marts.fct_kost_ratings AS k USING (canonical_property_id)
WHERE o.lat IS NOT NULL
GROUP BY 1 ORDER BY BOOL_OR(k.rating IS NOT NULL) DESC, 1
"""


def _rows(conn: Any, sql: str, values: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    cursor = conn.execute(sql, values)
    names = [column.name for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def match(conn: Any, kost: Mapping[str, Any], places: Iterable[Mapping[str, Any]]) -> int:
    same = [place for place in places if is_same(kost, place)]
    names = {_words(place['name']) for place in same}
    if len(names) > 1 and not kost.get('known_as'):  # two different places fit: a person has to choose
        return 0
    for place in same:
        conn.execute('INSERT INTO raw.place_matches (ad_url, place_key, metres, pin_lat, pin_lon, matched_by) VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING',
                     (kost['ad_url'], place['place_key'], round(distance_km(kost, place) * 1000), kost['lat'], kost['lon'], 'rule'))
    conn.commit()
    return len(same)


def reread_answers(conn: Any) -> dict[str, int]:
    """Read and match every stored answer again after the reader or the rule changes. Nothing is asked or paid."""
    kosts = {kost['ad_url']: kost for kost in _rows(conn, _KOSTS)}
    answers = conn.execute('SELECT provider, ad_url, answer FROM raw.place_searches ORDER BY asked_at').fetchall()
    conn.execute("DELETE FROM raw.place_matches WHERE matched_by = 'rule'")
    conn.execute("UPDATE raw.google_reviews SET review_text = ''")  # the reader's new text replaces the old one, longer or not
    matched, keys = 0, set()
    for provider, ad_url, answer in answers:
        places = read_answer(provider, answer)
        keys |= load_places(conn, places)
        if ad_url in kosts:
            matched += match(conn, kosts[ad_url], places) > 0
    conn.execute('DELETE FROM raw.google_reviews WHERE NOT review_key = ANY(%s)', (list(keys),))
    conn.commit()
    return {'answers': len(answers), 'matched': matched}


def _asked(conn: Any, provider: str) -> set[str]:
    return {url for url, in conn.execute("SELECT ad_url FROM raw.place_searches WHERE provider = %s AND asked_at > now() - %s * interval '1 day'",
                                         (provider, ASK_AGAIN_DAYS[provider])).fetchall()}


def find_places(conn: Any, *, max_usd: float = 0.5, limit: int | None = None, ask: Search = search,
                say: Callable[[Any], None] = print, sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """Look up every published kost that was not asked about lately: free first, then Exa for those still without a match.

    Kosts already found come first, because theirs are the reviews that can be used.
    """
    kosts = _rows(conn, _KOSTS)
    done: dict[str, Any] = {'kosts': len(kosts), 'usd': 0.0}
    found = {kost['id'] for kost in kosts if kost['matched']}
    for provider in ('parallel', 'exa'):
        asked = _asked(conn, provider)
        todo = [k for k in kosts if k['ad_url'] not in asked and (provider == 'parallel' or k['id'] not in found)][:limit]
        if provider == 'exa' and ask is search and not os.environ.get('EXA_API_KEY'):
            todo = []
        done[provider] = 0
        conn.commit()  # a long wait must not hold locks

        def one(kost: Mapping[str, Any]) -> tuple[str, dict[str, Any], float] | str:
            name = kost['known_as'] or (kost['name'] if 'kos' in kost['name'].lower() else f"Kost {kost['name']}")
            query = f"review {name} {kost['area']} {kost['city']}" + (' google maps' if provider == 'parallel' else '')
            for _ in range(PATIENCE):
                try:
                    return query, *ask(provider, query)
                except (Failure, OSError, ValueError) as error:
                    problem, pause = str(error), getattr(error, 'retry_after', None)
                    if not pause or pause > LONGEST_WAIT:
                        break
                    say(f'{provider} asks to wait {round(pause / 60)} minutes')
                    sleep(pause + 5)
            return problem

        for start in range(0, len(todo), 2):  # what is answered is stored before the next two are asked
            if done['usd'] >= max_usd and (provider == 'exa' or done['usd'] > 0):
                done['stopped'] = f'USD {max_usd} reached'
                break
            part = todo[start:start + 2]
            with ThreadPoolExecutor(2) as pool:
                answers = list(pool.map(one, part))
            for kost, answer in zip(part, answers):
                if isinstance(answer, str):
                    done['failed'] = done.get('failed', 0) + 1
                    say(f"{provider}: {kost['name']}: {answer}")
                    continue
                query, body, cost = answer
                done['usd'] += cost
                done[provider] += 1
                if match(conn, kost, store_answer(conn, provider, query, kost['ad_url'], body, cost, datetime.now(timezone.utc))):
                    found.add(kost['id'])
            if all(isinstance(answer, str) for answer in answers):
                done['stopped'] = f'{provider} keeps failing'
                break
    return done | {'usd': round(done['usd'], 3), 'matched': len(found)}


def ask_model(text: str) -> dict[str, float]:
    """The probability of each complaint in one review."""
    answer, _ = post_json('https://api.typesafe.ai/v1/systemone', timeout=40, headers={'Authorization': f"Bearer {os.environ['TYPESAFE_API_KEY']}"}, body={
        'model': MODEL, 'state': {'text': text}, 'questions': {key: {'type': 'noul', 'instructions': question} for key, question in COMPLAINTS.items()}})
    return {key: float(answer['answers'][key]['noul']) for key in COMPLAINTS}


def read_reviews(conn: Any, *, ask: Callable[[str], dict[str, float]] = ask_model, say: Callable[[Any], None] = print) -> dict[str, int]:
    """Have the model read each review of a matched kost once."""
    queue = conn.execute(
        'SELECT DISTINCT r.review_key, r.review_text FROM raw.google_reviews AS r JOIN raw.place_matches AS m USING (place_key) '
        'WHERE NOT EXISTS (SELECT 1 FROM raw.review_findings AS f WHERE f.review_key = r.review_key AND f.reader = %s) ORDER BY 1', (READER,)).fetchall()
    done = {'reviews': 0, 'failed': 0}

    def one(row: tuple[str, str]) -> tuple[str, dict[str, float] | str]:
        for attempt in range(3):
            try:
                return row[0], ask(row[1])
            except Failure as error:
                problem = str(error)
        return row[0], problem

    for start in range(0, len(queue), 24):
        with ThreadPoolExecutor(6) as pool:
            answers = list(pool.map(one, queue[start:start + 24]))
        for key, answer in answers:
            if isinstance(answer, str):
                done['failed'] += 1
                say(f'review {key}: {answer}')
                continue
            done['reviews'] += 1
            for topic, probability in answer.items():
                conn.execute('INSERT INTO raw.review_findings (review_key, topic, reader, probability) VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING',
                             (key, topic, READER, probability))
        conn.commit()
        if all(isinstance(answer, str) for _, answer in answers):
            break
    return done

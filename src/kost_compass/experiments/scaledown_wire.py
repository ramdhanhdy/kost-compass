"""ScaleDown transport, written from docs.scaledown.ai as read on 26 December 2026.

Extract and Summarize use ``POST /v1/chat/completions`` and return a JSON string in
the message content. Classify uses ``POST /v1/scaledown``, one internal call per
question. The key goes in ``x-api-key``. The reference states no input size limit,
request quota or retention period.
"""

from __future__ import annotations

from kost_compass.contracts import (CLASSIFICATION_LABELS, ClaimField, ClassificationField, Task,
                                    TaskRequest, canonical_json, parse_json)
from kost_compass.evidence.providers import Reply, Wire, prompts

HOST = 'https://api.scaledown.ai'
WIRE_VERSION = 'sd-1'
SUMMARY_MAX_TOKENS = 300

# Property names are part of the model's search criteria, so they are readable words.
ENTITIES: dict[ClaimField, tuple[str, str]] = {
    ClaimField.RENT_ORDINARY: ('harga sewa normal', 'Kutip harga sewa normal beserta periodenya, termasuk kata "mulai" bila ada. Bukan harga promo, deposit, atau biaya lain.'),
    ClaimField.RENT_PROMO: ('harga promo', 'Kutip harga sewa promo atau diskon beserta masa berlakunya.'),
    ClaimField.PROMO_MONTHS: ('durasi promo', 'Kutip berapa bulan harga promo berlaku.'),
    ClaimField.BILLING_INTERVAL: ('periode pembayaran', 'Kutip ketentuan bayar di muka atau sewa yang dibayar sekaligus untuk beberapa bulan atau setahun.'),
    ClaimField.MINIMUM_COMMITMENT: ('minimal sewa', 'Kutip lama sewa minimum.'),
    ClaimField.DEPOSIT: ('uang jaminan', 'Kutip deposit atau uang jaminan beserta jumlahnya, termasuk pernyataan tanpa deposit.'),
    ClaimField.DEPOSIT_REFUNDABLE: ('pengembalian deposit', 'Kutip pernyataan apakah deposit dikembalikan atau tidak.'),
    ClaimField.ELECTRICITY_BILLING: ('ketentuan listrik', 'Kutip pernyataan apakah listrik termasuk sewa, dibayar sendiri, atau gratis sampai batas tertentu.'),
    ClaimField.ELECTRICITY_AMOUNT: ('biaya listrik', 'Kutip nominal rupiah untuk listrik.'),
    ClaimField.ELECTRICITY_CAP_KWH: ('batas listrik gratis', 'Kutip batas kWh listrik yang termasuk sewa.'),
    ClaimField.WATER_BILLING: ('ketentuan air', 'Kutip pernyataan apakah air termasuk sewa atau dibayar sendiri.'),
    ClaimField.INTERNET_AMOUNT: ('biaya internet', 'Kutip nominal rupiah untuk wifi atau internet.'),
    ClaimField.PARKING_AMOUNT: ('biaya parkir', 'Kutip nominal rupiah untuk parkir.'),
    ClaimField.SETUP_FEE: ('biaya admin', 'Kutip biaya administrasi yang dibayar sekali.'),
    ClaimField.OTHER_MONTHLY: ('iuran bulanan lain', 'Kutip iuran bulanan lain seperti kebersihan atau keamanan.'),
    ClaimField.FACILITY: ('letak kamar mandi', 'Kutip pernyataan kamar mandi dalam atau luar, beserta tipe kamarnya bila disebut.'),
    ClaimField.AVAILABILITY: ('ketersediaan kamar', 'Kutip pernyataan kamar kosong, tersedia, atau penuh.'),
    ClaimField.ACCESS_RESTRICTION: ('daftar tunggu', 'Kutip pernyataan tentang waiting list atau daftar tunggu.'),
    ClaimField.TRAVEL_MARKETING: ('klaim jarak', 'Kutip klaim jarak atau waktu tempuh ke suatu tempat.'),
}
FIELD_OF = {name: field for field, (name, _) in ENTITIES.items()}

_DIFFERS = 'Tidak disebut, tidak jelas, atau berbeda menurut tipe kamar atau waktu.'
CRITERIA: dict[ClassificationField, dict[str, str]] = {
    ClassificationField.ELECTRICITY: {
        'included': 'Listrik termasuk sewa tanpa batas pemakaian.',
        'separate': 'Listrik dibayar terpisah, misalnya token sendiri atau belum termasuk.',
        'capped': 'Listrik termasuk hanya sampai batas tertentu, misalnya 100 kWh.',
        'conflicting': 'Teks menyatakan termasuk dan juga dibayar sendiri untuk kamar dan waktu yang sama.',
        'unknown': _DIFFERS,
    },
    ClassificationField.BATHROOM: {
        'private': 'Kamar mandi dalam (KM dalam), pribadi.',
        'shared': 'Kamar mandi luar (KM luar) atau bersama.',
        'conflicting': 'Teks menyatakan kamar mandi dalam dan juga luar untuk kamar yang sama.',
        'unknown': _DIFFERS,
    },
    ClassificationField.AVAILABILITY: {
        'available': 'Teks menyatakan masih ada kamar kosong atau tersedia.',
        'full': 'Teks menyatakan kamar penuh; daftar tunggu bukan kamar tersedia.',
        'conflicting': 'Teks menyatakan kosong dan juga penuh untuk kamar yang sama.',
        'unknown': _DIFFERS,
    },
    ClassificationField.PRICE_KIND: {
        'ordinary': 'Ada harga sewa pasti dan tidak ada promo.',
        'promo': 'Hanya harga promo atau diskon yang disebut.',
        'both': 'Harga promo dan harga normal sama-sama disebut.',
        'conflicting': 'Dua harga normal berbeda untuk kamar dan periode yang sama.',
        'unknown': 'Tidak ada harga, hanya harga "mulai dari", atau angkanya tidak jelas.',
    },
    ClassificationField.STATEMENT_CONFLICT: {
        'consistent': 'Ada fakta tentang harga, biaya, atau kamar, dan tidak ada yang bertentangan.',
        'conflicting': 'Ada dua pernyataan yang bertentangan untuk kamar dan waktu yang sama.',
        'unknown': 'Teks tidak menyatakan fakta tentang harga, biaya, atau kamar.',
    },
}
assert all(set(CRITERIA[q]) == set(CLASSIFICATION_LABELS[q]) for q in ClassificationField)


def _headers(api_key: str) -> dict[str, str]:
    return {'x-api-key': api_key, 'User-Agent': 'KostCompass/0.1'}


def _content(payload: dict, model: str) -> tuple[dict, dict]:
    if payload['model'] != model:
        raise ValueError('reply names another model')
    return parse_json(payload['choices'][0]['message']['content']), payload['usage']


def _extract_body(request: TaskRequest) -> dict:
    return {
        'model': 'extract-1', 'context_chars': 0,
        'messages': [{'role': 'system', 'content': f'{prompts.UNTRUSTED} {prompts.EXTRACT_FOCUS}'},
                     {'role': 'user', 'content': request.text.text}],
        'response_format': {'type': 'json_schema', 'json_schema': {'name': 'kost', 'schema': {
            'type': 'object',
            'properties': {ENTITIES[f][0]: {'type': 'string', 'description': ENTITIES[f][1]}
                           for f in request.fields}}}},
    }


def _extract_reply(task: Task, payload: dict) -> Reply:
    content, usage = _content(payload, 'extract-1')
    return Reply(claims=[{'field': FIELD_OF.get(e['type'], e['type']), 'quote': e['text'], 'start': e['start'],
                          'end': e['end'], 'confidence': e['confidence']} for e in content['entities']],
                 input_tokens=usage['prompt_tokens'], output_tokens=usage['completion_tokens'])


def _classify_body(request: TaskRequest) -> dict:
    return {'model': 'classify-1', 'state': {'text': request.text.text}, 'questions': {
        q.value: {'type': 'choice', 'instructions': f'{prompts.QUESTIONS[q]} {prompts.UNTRUSTED}',
                  'criteria': CRITERIA[q]} for q in request.questions}}


def _classify_reply(task: Task, payload: dict) -> Reply:
    if payload['model'] != 'classify-1' or any(a['type'] != 'choice' for a in payload['answers'].values()):
        raise ValueError('unexpected model or answer type')
    return Reply(answers={q: {'label': a['choice'], 'confidence': a['confidence'],
                              'probabilities': a['probabilities']} for q, a in payload['answers'].items()},
                 input_tokens=payload['usage']['input_tokens'], output_tokens=payload['usage']['output_tokens'])


def _summary_body(request: TaskRequest) -> dict:
    # Claim IDs stay here: code, not the model, links a summary to its evidence.
    facts = [{k: v for k, v in fact.items() if k != 'claim_id'} for fact in prompts.facts(request)]
    return {'model': 'summarize-1', 'max_tokens': SUMMARY_MAX_TOKENS,
            'messages': [{'role': 'system', 'content': f'Tulis dalam bahasa Indonesia. {prompts.SUMMARY}'},
                         {'role': 'user', 'content': canonical_json(facts)}]}


def _summary_reply(task: Task, payload: dict) -> Reply:
    content, usage = _content(payload, 'summarize-1')
    if content['finish_reason'] != 'stop':
        raise ValueError('summary was cut off')
    return Reply(summary={'text': content['summary']}, input_tokens=usage['prompt_tokens'],
                 output_tokens=usage['completion_tokens'])


_TASKS = {
    Task.EXTRACT: ('/v1/chat/completions', 'extract-1', _extract_body, _extract_reply,
                   {ENTITIES[f][0]: [f.value, ENTITIES[f][1]] for f in ENTITIES}),
    Task.CLASSIFY: ('/v1/scaledown', 'classify-1', _classify_body, _classify_reply,
                    {q.value: criteria for q, criteria in CRITERIA.items()}),
    Task.SUMMARIZE: ('/v1/chat/completions', 'summarize-1', _summary_body, _summary_reply,
                     {'max_tokens': SUMMARY_MAX_TOKENS, 'language': 'id'}),
}


def wire(task: Task) -> Wire:
    """The transport of one task. Each task has its own path and pinned model."""
    path, model, body, reply, schema = _TASKS[task]
    url = HOST + path

    def encode(request: TaskRequest, api_key: str) -> tuple[str, dict[str, str], dict]:
        if request.task != task:
            raise ValueError(f'this wire is for {task}')
        return url, _headers(api_key), body(request)

    return Wire(endpoint=url, version=WIRE_VERSION, schema=schema, encode=encode, decode=reply, model=model)

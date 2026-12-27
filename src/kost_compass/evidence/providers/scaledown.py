"""ScaleDown provider adapter and verified HTTP wire transport."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from kost_compass.contracts import (
    CLASSIFICATION_LABELS, ClaimField, ClassificationField, ErrorCategory, ProviderInfo, Task,
    TaskRequest, canonical_json, parse_json, text_digest,
)

from . import prompts
from .base import Failure
from .model import RemoteProvider, Reply
from .prompts import PROMPT_VERSION, all_wording

HOST = 'https://api.scaledown.ai'
WIRE_VERSION = 'sd-1'
SUMMARY_MAX_TOKENS = 300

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


@dataclass(frozen=True, slots=True, kw_only=True)
class Wire:
    """Transport specification for a ScaleDown endpoint."""

    endpoint: str
    version: str
    schema: dict
    encode: Callable[[TaskRequest, str], tuple[str, dict[str, str], object]]
    decode: Callable[[Task, object], Reply]
    model: str | None = None
    model_version: str | None = None


def _headers(api_key: str) -> dict[str, str]:
    return {'x-api-key': api_key, 'User-Agent': 'KostCompass/0.2'}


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


def scaledown_wire(task: Task, *, host: str = HOST) -> Wire:
    """Build the default ScaleDown transport wire for a task."""
    path, model, body, reply, schema = _TASKS[task]
    url = host.rstrip('/') + path

    def encode(request: TaskRequest, api_key: str) -> tuple[str, dict[str, str], dict]:
        if request.task != task:
            raise ValueError(f'this wire is for {task}')
        return url, _headers(api_key), body(request)

    return Wire(endpoint=url, version=WIRE_VERSION, schema=schema, encode=encode, decode=reply, model=model)


class ScaleDownProvider(RemoteProvider):
    def __init__(self, wire: Wire, *, api_key: str | None = None, **options):
        super().__init__(**options)
        self.wire = wire
        self._api_key = api_key

    @classmethod
    def for_task(cls, task: Task, *, api_key: str | None = None, host: str = HOST,
                 **options) -> 'ScaleDownProvider':
        return cls(scaledown_wire(task, host=host), api_key=api_key, **options)

    def info(self, task: Task) -> ProviderInfo:
        wire = self.wire
        return ProviderInfo(
            provider='scaledown', model=wire.model, model_version=wire.model_version,
            endpoint=wire.endpoint, prompt_version=f'{PROMPT_VERSION}+{wire.version}',
            prompt_digest=text_digest(canonical_json(all_wording())),
            schema_digest=text_digest(canonical_json(wire.schema)),
            settings={'threshold': self.threshold})

    def _call(self, request: TaskRequest, info: ProviderInfo) -> tuple[Reply, str | None]:
        if not self._api_key:
            raise Failure(ErrorCategory.UNAUTHORIZED, 'no ScaleDown API key was given')
        url, headers, body = self.wire.encode(request, self._api_key)
        payload, raw_ref = self._post(request, url, headers, body)
        try:
            return self.wire.decode(request.task, payload), raw_ref
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            raise Failure(ErrorCategory.MALFORMED_OUTPUT, 'reply does not have the expected shape',
                          raw_artifact_ref=raw_ref) from None

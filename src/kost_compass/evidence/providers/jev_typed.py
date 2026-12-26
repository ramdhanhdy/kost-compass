"""Jev adapter over the typed interface of ``kost_compass.jev``.

Only the pinned free model and endpoint; three questions; no paid fallback.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from kost_compass import jev
from kost_compass.contracts import (ErrorCategory, ProviderInfo, Task, TaskRequest, Usage,
                                    canonical_json, text_digest)

from .base import Failure
from .model import RemoteProvider, Reply, unsupported_task
from .normalize import LABEL_ALIASES


class JevProvider(RemoteProvider):
    def __init__(self, *, api_key: str | None = None, **options):
        super().__init__(**options)
        self._api_key = api_key

    def info(self, task: Task) -> ProviderInfo:
        digest = text_digest(canonical_json(jev.room_questions()))
        return ProviderInfo(
            provider='jev', model=jev.MODEL, model_version=None, endpoint=jev.ENDPOINT,
            prompt_version='jev-room-questions', prompt_digest=digest, schema_digest=digest,
            settings={'threshold': self.threshold})

    def _call(self, request: TaskRequest, info: ProviderInfo) -> tuple[Reply, str | None]:
        questions = jev.room_questions()
        if request.task != Task.CLASSIFY or not set(request.questions) <= set(questions):
            raise unsupported_task(request.task, 'Jev')
        headers = {'User-Agent': 'KostCompass/0.1'}
        if self._api_key:
            headers['Authorization'] = f'Bearer {self._api_key}'
        payload, raw_ref = self._post(request, jev.ENDPOINT, headers, {
            'model': jev.MODEL, 'state': canonical_json({'room_text': request.text.text}),
            'questions': questions})
        try:
            decisions = jev.validate_response(payload, questions, self.threshold)
        except (ValueError, TypeError) as error:
            message = str(error)
            if 'typed choice' in message:
                category = ErrorCategory.UNKNOWN_LABEL
            elif 'probabilit' in message.lower():
                category = ErrorCategory.INVALID_CONFIDENCE
            else:
                category = ErrorCategory.MALFORMED_OUTPUT
            raise Failure(category, message, raw_artifact_ref=raw_ref) from None
        answers = {
            question: {
                'label': decisions[question].label,
                'confidence': decisions[question].confidence,
                'probabilities': {LABEL_ALIASES.get(k, k): v
                                  for k, v in decisions[question].probabilities.items()},
            }
            for question in request.questions
        }
        usage = payload.get('usage') if isinstance(payload.get('usage'), dict) else {}
        self._reported_cost = usage.get('cost', payload.get('cost'))
        return Reply(answers=answers, input_tokens=usage.get('input_tokens'),
                     output_tokens=usage.get('output_tokens')), raw_ref

    def _usage(self, reply: Reply) -> Usage:
        """Jev reports its own cost."""
        usage = super()._usage(reply)
        try:
            cost = Decimal(str(self._reported_cost))  # str: a float keeps its written digits
        except (InvalidOperation, TypeError, ValueError):
            return usage
        if not cost.is_finite() or cost < 0:
            return usage
        return Usage(input_tokens=usage.input_tokens, output_tokens=usage.output_tokens,
                     cost=cost, currency='USD', cost_basis='provider_reported')

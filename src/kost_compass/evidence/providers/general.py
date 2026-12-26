"""One pinned general model behind a chat-completions endpoint.

The caller names the endpoint and model; there is no default and no fallback.
"""

from __future__ import annotations

from kost_compass.contracts import (CLASSIFICATION_LABELS, ContractError, ErrorCategory,
                                    ProviderInfo, Task, TaskRequest, canonical_json, parse_json,
                                    text_digest)

from . import prompts
from .base import Failure
from .model import RemoteProvider, Reply

_SHAPES = {
    Task.EXTRACT: {'claims': [{'field': '<one of fields>', 'quote': '<exact substring of text>'}]},
    Task.CLASSIFY: {'answers': {'<question>': {'label': '<allowed label>'}}},
    Task.SUMMARIZE: {'summary': {'text': '<Indonesian note>', 'claim_ids': ['<claim_id>']}},
}


class GeneralModelProvider(RemoteProvider):
    def __init__(self, *, endpoint: str, model: str, api_key: str | None = None,
                 max_tokens: int = 1024, temperature: float = 0.0, **options):
        super().__init__(**options)
        self.endpoint = endpoint
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature
        self._api_key = api_key

    def info(self, task: Task) -> ProviderInfo:
        return ProviderInfo(
            provider='general', model=self.model, model_version=None, endpoint=self.endpoint,
            prompt_version=prompts.PROMPT_VERSION,
            prompt_digest=text_digest(canonical_json(prompts.all_wording())),
            schema_digest=text_digest(canonical_json(_SHAPES)),
            settings={'temperature': self.temperature, 'max_tokens': self.max_tokens,
                      'threshold': self.threshold})

    def _call(self, request: TaskRequest, info: ProviderInfo) -> tuple[Reply, str | None]:
        if request.task == Task.EXTRACT:
            data = {'text': request.text.text, 'fields': list(request.fields)}
        elif request.task == Task.CLASSIFY:
            data = {'text': request.text.text, 'questions': {
                q: {'ask': prompts.QUESTIONS[q], 'labels': list(CLASSIFICATION_LABELS[q])}
                for q in request.questions}}
        else:
            data = {'facts': prompts.facts(request)}
        system = (f'{prompts.UNTRUSTED} {prompts.instruction(request.task)} '
                  f'Reply with JSON only, shaped as {canonical_json(_SHAPES[request.task])}')
        headers = {'User-Agent': 'KostCompass/0.1'}
        if self._api_key:
            headers['Authorization'] = f'Bearer {self._api_key}'
        payload, raw_ref = self._post(request, self.endpoint, headers, {
            'model': self.model, 'temperature': self.temperature, 'max_tokens': self.max_tokens,
            'messages': [{'role': 'system', 'content': system},
                         {'role': 'user', 'content': canonical_json(data)}]})
        try:
            if payload['model'] != self.model:
                raise Failure(ErrorCategory.MALFORMED_OUTPUT,
                              'reply came from a different model than the pinned one',
                              raw_artifact_ref=raw_ref)
            content = parse_json(payload['choices'][0]['message']['content'])
            key = next(iter(_SHAPES[request.task]))
            if set(content) != {key}:
                raise ValueError('unexpected keys')
            usage = payload.get('usage') or {}
            return Reply(**{key: content[key]}, input_tokens=usage.get('prompt_tokens'),
                         output_tokens=usage.get('completion_tokens')), raw_ref
        except (ContractError, KeyError, IndexError, TypeError, ValueError, AttributeError):
            raise Failure(ErrorCategory.MALFORMED_OUTPUT, 'reply does not have the expected shape',
                          raw_artifact_ref=raw_ref) from None

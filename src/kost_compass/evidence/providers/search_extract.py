"""Exa and Parallel structured extract/classify remote providers."""

from __future__ import annotations

from kost_compass.contracts import (
    CLASSIFICATION_LABELS, ContractError, ErrorCategory, ProviderInfo, Task, TaskRequest,
    canonical_json, parse_json, text_digest,
)

from . import prompts
from .base import Failure
from .model import RemoteProvider, Reply, unsupported_task

EXA_DEFAULT_ENDPOINT = 'https://api.exa.ai/extract'
EXA_WIRE_VERSION = 'exa-1'

PARALLEL_DEFAULT_ENDPOINT = 'https://api.parallel.ai/v1/tasks/runs'
PARALLEL_WIRE_VERSION = 'parallel-1'

_TASK_SCHEMAS: dict[Task, dict] = {
    Task.EXTRACT: {
        'type': 'object',
        'properties': {
            'claims': {
                'type': 'array',
                'items': {
                    'type': 'object',
                    'properties': {
                        'field': {'type': 'string'},
                        'quote': {'type': 'string'},
                        'start': {'type': 'integer'},
                        'end': {'type': 'integer'},
                        'value': {},
                        'confidence': {'type': 'number'},
                    },
                    'required': ['field', 'quote'],
                },
            },
        },
        'required': ['claims'],
    },
    Task.CLASSIFY: {
        'type': 'object',
        'properties': {
            'answers': {
                'type': 'object',
                'additionalProperties': {
                    'type': 'object',
                    'properties': {
                        'label': {'type': 'string'},
                        'confidence': {'type': 'number'},
                        'probabilities': {'type': 'object'},
                    },
                    'required': ['label'],
                },
            },
        },
        'required': ['answers'],
    },
}


def _tokens_from_usage(usage: object) -> tuple[int | None, int | None]:
    if not isinstance(usage, dict):
        return None, None
    in_tok = usage.get('input_tokens', usage.get('prompt_tokens'))
    out_tok = usage.get('output_tokens', usage.get('completion_tokens'))
    return in_tok, out_tok


def _decode_json_if_str(value: object) -> object:
    if isinstance(value, str):
        return parse_json(value)
    return value


def _build_task_input(request: TaskRequest) -> tuple[str, dict]:
    if request.task == Task.EXTRACT:
        instructions = f'{prompts.UNTRUSTED} {prompts.EXTRACT_FOCUS}'
        data = {'text': request.text.text, 'fields': [f.value for f in request.fields]}
        return instructions, data
    if request.task == Task.CLASSIFY:
        instructions = f'{prompts.UNTRUSTED} {prompts.instruction(Task.CLASSIFY)}'
        data = {
            'text': request.text.text,
            'questions': {
                q.value: {'ask': prompts.QUESTIONS[q], 'labels': list(CLASSIFICATION_LABELS[q])}
                for q in request.questions
            },
        }
        return instructions, data
    raise ValueError(f'unsupported task {request.task}')


class ExaExtractProvider(RemoteProvider):
    """Exa structured extraction and classification adapter conforming to ``Provider``."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        endpoint: str = EXA_DEFAULT_ENDPOINT,
        model: str = 'exa-extract-1',
        model_version: str | None = None,
        **options,
    ):
        super().__init__(**options)
        self._api_key = api_key
        self.endpoint = endpoint
        self.model = model
        self.model_version = model_version

    def info(self, task: Task) -> ProviderInfo:
        schema = _TASK_SCHEMAS.get(task, {'unsupported': str(task)})
        return ProviderInfo(
            provider='exa',
            model=self.model,
            model_version=self.model_version,
            endpoint=self.endpoint,
            prompt_version=f'{prompts.PROMPT_VERSION}+{EXA_WIRE_VERSION}',
            prompt_digest=text_digest(canonical_json(prompts.all_wording())),
            schema_digest=text_digest(canonical_json(schema)),
            settings={'threshold': self.threshold},
        )

    def _call(self, request: TaskRequest, info: ProviderInfo) -> tuple[Reply, str | None]:
        if request.task not in (Task.EXTRACT, Task.CLASSIFY):
            raise unsupported_task(request.task, 'exa')
        if not self._api_key:
            raise Failure(ErrorCategory.UNAUTHORIZED, 'no Exa API key was given')
        instructions, task_input = _build_task_input(request)
        headers = {
            'x-api-key': self._api_key,
            'Content-Type': 'application/json',
            'User-Agent': 'KostCompass/0.2',
        }
        body = {
            'model': self.model,
            'task': request.task.value,
            'instructions': instructions,
            'input': task_input,
            'schema': _TASK_SCHEMAS[request.task],
        }
        payload, raw_ref = self._post(request, self.endpoint, headers, body)
        try:
            return self._decode(request.task, payload), raw_ref
        except (ContractError, KeyError, IndexError, TypeError, ValueError, AttributeError):
            raise Failure(
                ErrorCategory.MALFORMED_OUTPUT,
                'Exa reply does not have the expected shape',
                raw_artifact_ref=raw_ref,
            ) from None

    @staticmethod
    def _decode(task: Task, payload: object) -> Reply:
        if not isinstance(payload, dict):
            raise ValueError('payload must be an object')
        in_tok, out_tok = _tokens_from_usage(payload.get('usage'))
        content: object = payload
        if 'results' in payload:
            results = payload['results']
            if not isinstance(results, list) or not results or not isinstance(results[0], dict):
                raise ValueError('results must be a non-empty list of objects')
            first = results[0]
            if 'extract' in first:
                content = _decode_json_if_str(first['extract'])
            elif 'summary' in first:
                content = _decode_json_if_str(first['summary'])
            else:
                raise ValueError('Exa result entry missing extract/summary')
        if not isinstance(content, dict):
            raise ValueError('decoded Exa content must be an object')
        if task == Task.EXTRACT:
            if 'claims' not in content:
                raise ValueError('missing claims')
            return Reply(claims=content['claims'], input_tokens=in_tok, output_tokens=out_tok)
        if 'answers' not in content:
            raise ValueError('missing answers')
        return Reply(answers=content['answers'], input_tokens=in_tok, output_tokens=out_tok)


class ParallelExtractProvider(RemoteProvider):
    """Parallel structured extraction and classification adapter conforming to ``Provider``."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        endpoint: str = PARALLEL_DEFAULT_ENDPOINT,
        model: str = 'parallel-core-1',
        model_version: str | None = None,
        **options,
    ):
        super().__init__(**options)
        self._api_key = api_key
        self.endpoint = endpoint
        self.model = model
        self.model_version = model_version

    def info(self, task: Task) -> ProviderInfo:
        schema = _TASK_SCHEMAS.get(task, {'unsupported': str(task)})
        return ProviderInfo(
            provider='parallel',
            model=self.model,
            model_version=self.model_version,
            endpoint=self.endpoint,
            prompt_version=f'{prompts.PROMPT_VERSION}+{PARALLEL_WIRE_VERSION}',
            prompt_digest=text_digest(canonical_json(prompts.all_wording())),
            schema_digest=text_digest(canonical_json(schema)),
            settings={'threshold': self.threshold},
        )

    def _call(self, request: TaskRequest, info: ProviderInfo) -> tuple[Reply, str | None]:
        if request.task not in (Task.EXTRACT, Task.CLASSIFY):
            raise unsupported_task(request.task, 'parallel')
        if not self._api_key:
            raise Failure(ErrorCategory.UNAUTHORIZED, 'no Parallel API key was given')
        instructions, task_input = _build_task_input(request)
        headers = {
            'x-api-key': self._api_key,
            'Content-Type': 'application/json',
            'User-Agent': 'KostCompass/0.2',
        }
        body = {
            'processor': self.model,
            'input': task_input,
            'task_spec': {
                'task': request.task.value,
                'instructions': instructions,
                'output_schema': {
                    'type': 'json',
                    'json_schema': _TASK_SCHEMAS[request.task],
                },
            },
        }
        payload, raw_ref = self._post(request, self.endpoint, headers, body)
        try:
            return self._decode(request.task, payload), raw_ref
        except (ContractError, KeyError, IndexError, TypeError, ValueError, AttributeError):
            raise Failure(
                ErrorCategory.MALFORMED_OUTPUT,
                'Parallel reply does not have the expected shape',
                raw_artifact_ref=raw_ref,
            ) from None

    @staticmethod
    def _decode(task: Task, payload: object) -> Reply:
        if not isinstance(payload, dict):
            raise ValueError('payload must be an object')
        in_tok, out_tok = _tokens_from_usage(payload.get('usage'))
        content: object = payload
        if 'output' in payload:
            output = payload['output']
            if not isinstance(output, dict) or 'content' not in output:
                raise ValueError('Parallel output missing content')
            content = _decode_json_if_str(output['content'])
        if not isinstance(content, dict):
            raise ValueError('decoded Parallel content must be an object')
        if task == Task.EXTRACT:
            if 'claims' not in content:
                raise ValueError('missing claims')
            return Reply(claims=content['claims'], input_tokens=in_tok, output_tokens=out_tok)
        if 'answers' not in content:
            raise ValueError('missing answers')
        return Reply(answers=content['answers'], input_tokens=in_tok, output_tokens=out_tok)


__all__ = [
    'EXA_DEFAULT_ENDPOINT',
    'PARALLEL_DEFAULT_ENDPOINT',
    'ExaExtractProvider',
    'ParallelExtractProvider',
]

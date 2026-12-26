"""ScaleDown adapter.

Host, paths, authentication and body schemas have not been verified against the
provider's API reference, so none are built in: the caller passes a ``Wire``
written from the reference it has checked. Everything that does not depend on
the transport (retry classes, span alignment, amount checks, labels, usage) is
here.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from kost_compass.contracts import (ErrorCategory, ProviderInfo, Task, TaskRequest,
                                    canonical_json, text_digest)

from .base import Failure
from .model import RemoteProvider, Reply
from .prompts import PROMPT_VERSION, all_wording


@dataclass(frozen=True, slots=True, kw_only=True)
class Wire:
    """The verified transport.

    ``encode(request, api_key)`` returns ``(url, headers, body)``. Take the
    task wording from ``providers.prompts``. ``decode(task, payload)`` returns a
    ``Reply``; it may raise KeyError, TypeError or ValueError on a bad payload.
    ``schema`` describes the request and reply shape and is part of the replay
    key, so change it, or ``version``, when either function changes.
    """

    endpoint: str
    version: str
    schema: dict
    encode: Callable[[TaskRequest, str], tuple[str, dict[str, str], object]]
    decode: Callable[[Task, object], Reply]
    model: str | None = None
    model_version: str | None = None


class ScaleDownProvider(RemoteProvider):
    def __init__(self, wire: Wire, *, api_key: str | None = None, **options):
        super().__init__(**options)
        self.wire = wire
        self._api_key = api_key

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

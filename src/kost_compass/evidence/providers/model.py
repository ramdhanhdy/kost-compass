"""Shared part of the remote adapters: call, then validate against the text."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from kost_compass.contracts import (ErrorCategory, ProviderInfo, Summary, Task, TaskRequest,
                                    Usage, WorkState, replay_key)

from .base import Answer, BaseProvider, Failure
from .http import Send, post_json
from .normalize import model_claims, model_classifications

# save_raw(request, reply_text) -> reference to the privately stored reply
SaveRaw = Callable[[TaskRequest, str], str]


@dataclass(frozen=True, slots=True, kw_only=True)
class Reply:
    """A provider reply in neutral form. Only the field for the task is read.

    ``claims``: ``[{field, quote, start?, end?, value?, confidence?}]``
    ``answers``: ``{question: {label, confidence?, probabilities?}}``
    ``summary``: ``{text, claim_ids?}``
    """

    claims: object = None
    answers: object = None
    summary: object = None
    input_tokens: int | None = None
    output_tokens: int | None = None


class RemoteProvider(BaseProvider):
    """Subclasses give ``info`` and ``_call``.

    Prices are USD per million tokens. Cost stays unknown without a price or a
    reported token count; nothing is estimated.
    """

    def __init__(self, *, input_price: Decimal | None = None, output_price: Decimal | None = None,
                 threshold: float = 0.9, timeout: float = 60, send: Send | None = None,
                 save_raw: SaveRaw | None = None):
        self.input_price = input_price
        self.output_price = output_price
        self.threshold = threshold
        self.timeout = timeout
        self._send = send
        self._save_raw = save_raw

    def _post(self, request: TaskRequest, url: str, headers: dict[str, str],
              body: object) -> tuple[object, str | None]:
        payload, raw = post_json(url, headers=headers, body=body, timeout=self.timeout,
                                 send=self._send)
        return payload, self._save_raw(request, raw) if self._save_raw else None

    def _call(self, request: TaskRequest, info: ProviderInfo) -> tuple[Reply, str | None]:
        raise NotImplementedError

    def _usage(self, reply: Reply) -> Usage:
        tokens = [(reply.input_tokens, self.input_price), (reply.output_tokens, self.output_price)]
        for count, _ in tokens:
            if count is not None and (type(count) is not int or count < 0):
                raise Failure(ErrorCategory.MALFORMED_OUTPUT, 'token counts must be nonnegative integers')
        priced = [(count, price) for count, price in tokens if price is not None]
        cost = None
        if priced and all(count is not None for count, _ in priced):
            cost = sum(count * price for count, price in priced) / Decimal(1_000_000)
        return Usage(input_tokens=reply.input_tokens, output_tokens=reply.output_tokens, cost=cost,
                     currency=None if cost is None else 'USD',
                     cost_basis=None if cost is None else 'price_snapshot')

    def _answer(self, request: TaskRequest) -> Answer:
        info = self.info(request.task)
        reply, raw_ref = self._call(request, info)
        usage = self._usage(reply)
        try:
            if request.task == Task.EXTRACT:
                payload = {'claims': model_claims(request, reply.claims, replay_key(request, info))}
            elif request.task == Task.CLASSIFY:
                payload = {'classifications': model_classifications(request, reply.answers,
                                                                    self.threshold)}
            else:
                payload = {'summary': _summary(request, reply.summary)}
        except Failure as failure:
            # The call happened: keep what it cost and where the reply is.
            failure.usage, failure.raw_artifact_ref = usage, raw_ref
            raise
        return Answer(usage=usage, raw_artifact_ref=raw_ref, **payload)


def _summary(request: TaskRequest, summary: object) -> Summary:
    if not isinstance(summary, dict):
        raise Failure(ErrorCategory.MALFORMED_OUTPUT, 'summary must be an object')
    text = summary.get('text')
    ids = summary.get('claim_ids') or [c.claim_id for c in request.claims]
    if (not isinstance(text, str) or not text.strip() or not isinstance(ids, (list, tuple))
            or not all(isinstance(i, str) and i for i in ids)):
        raise Failure(ErrorCategory.MALFORMED_OUTPUT, 'summary needs text and claim IDs')
    return Summary(text=text, claim_ids=tuple(ids), from_template=False)


def unsupported_task(task: Task, provider: str) -> Failure:
    return Failure(ErrorCategory.INTERNAL, f'{provider} does not support {task}',
                   state=WorkState.TERMINAL)

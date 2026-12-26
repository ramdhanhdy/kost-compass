"""One HTTP POST, with every failure turned into a typed ``Failure``."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace

from kost_compass.contracts import ContractError, ErrorCategory, WorkState, parse_json

from .base import NOT_REPORTED, Failure

# send(url, headers=..., json=..., timeout=...) -> object with status_code, headers, text
Send = Callable[..., object]


def _send(url: str, **kwargs):
    import requests

    # A redirect could carry the credential to another host.
    return requests.post(url, allow_redirects=False, **kwargs)


def _retry_after(headers: Mapping[str, str]) -> float | None:
    value = headers.get('Retry-After') or headers.get('retry-after')
    return float(value) if value and value.strip().isdigit() else None


def post_json(url: str, *, headers: dict[str, str], body: object, timeout: float,
              send: Send | None = None) -> tuple[object, str]:
    """The decoded JSON reply and its raw text."""
    import requests

    try:
        response = (send or _send)(url, headers=headers, json=body, timeout=timeout)
    except (requests.Timeout, TimeoutError):
        # The provider may have done, and billed, the work.
        raise Failure(ErrorCategory.TIMEOUT, 'request timed out', usage=_uncertain()) from None
    except (requests.ConnectionError, ConnectionError):
        raise Failure(ErrorCategory.UNAVAILABLE, 'could not reach the provider') from None
    except requests.RequestException:
        raise Failure(ErrorCategory.UNAVAILABLE, 'request failed', state=WorkState.TERMINAL) from None
    status = response.status_code
    if not 200 <= status < 300:
        raise _status_failure(status, response.headers)
    try:
        return parse_json(response.text), response.text
    except ContractError:
        raise Failure(ErrorCategory.MALFORMED_OUTPUT, 'reply is not valid JSON',
                      http_status=status) from None


def _uncertain():
    return replace(NOT_REPORTED, billing_uncertain=True)


def _status_failure(status: int, headers: Mapping[str, str]) -> Failure:
    state = None
    if status in (401, 403):
        category, message = ErrorCategory.UNAUTHORIZED, 'the provider refused the credential; check the API key'
    elif status == 402:
        category, message = ErrorCategory.COST_LIMIT, 'the provider reports a billing or quota limit'
    elif status == 429:
        category, message = ErrorCategory.RATE_LIMITED, 'the provider is throttling requests'
    elif status == 408:
        category, message = ErrorCategory.TIMEOUT, 'the provider timed out'
    else:
        category, message = ErrorCategory.UNAVAILABLE, f'the provider answered HTTP {status}'
        if status < 500:
            state = WorkState.TERMINAL
    # After a timeout or server error the work may have been done, and billed.
    usage = _uncertain() if status == 408 or status >= 500 else None
    return Failure(category, message, state=state, http_status=status,
                   retry_after=_retry_after(headers), usage=usage)

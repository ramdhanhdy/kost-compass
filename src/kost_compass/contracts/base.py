"""Shared records, validation and JSON boundary.

Every record validates itself when it is constructed, whether from Python values
or from decoded JSON, and reports every bad field at once with its path.
Money is a nonnegative ``int`` of rupiah. ``None`` always means unknown, never zero.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import MISSING, dataclass, fields
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from functools import lru_cache
import hashlib
import json
import math
import re
from types import NoneType, UnionType
from typing import Annotated, Any, Self, Union, get_args, get_origin, get_type_hints

CONTRACT_VERSION = '1.0'

__all__ = [
    'CONTRACT_VERSION', 'ContractError', 'FieldError', 'ReplayMissError', 'StaleVersionError',
    'Count', 'Cost', 'Digest', 'Idr', 'OfficeDays', 'Positive', 'Probability', 'Scalar', 'Record',
    'canonical_json', 'file_digest', 'format_idr', 'parse_json', 'text_digest',
]


# --- Errors ---------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class FieldError:
    """One problem. ``code`` is stable; ``message`` is English developer text."""

    path: str
    code: str
    message: str


class ContractError(ValueError):
    """Invalid boundary data. ``errors`` holds one entry per bad field."""

    def __init__(self, errors: Sequence[FieldError]):
        self.errors = tuple(errors)
        super().__init__('; '.join(f'{e.path or "$"}: {e.message}' for e in self.errors))

    def under(self, prefix: str) -> list[FieldError]:
        return [FieldError(_join(prefix, e.path), e.code, e.message) for e in self.errors]


class StaleVersionError(RuntimeError):
    """A write named a version that is no longer current (HTTP 409)."""


class ReplayMissError(LookupError):
    """An offline replay has no stored result for the key. Never fall back to the network."""


# --- Validation engine ----------------------------------------------------

@dataclass(frozen=True, slots=True)
class _Range:
    low: int | None = None
    high: int | None = None


@dataclass(frozen=True, slots=True)
class _Pattern:
    regex: str
    hint: str


@dataclass(frozen=True, slots=True)
class _NonEmpty:
    pass


@dataclass(frozen=True, slots=True)
class _Scalar:
    pass


Idr = Annotated[int, _Range(0)]
Count = Annotated[int, _Range(0)]
Positive = Annotated[int, _Range(1)]
OfficeDays = Annotated[int, _Range(0, 31)]
Probability = Annotated[float, _Range(0, 1)]
Cost = Annotated[Decimal, _Range(0)]
Digest = Annotated[str, _Pattern(r'sha256:[0-9a-f]{64}', 'must be "sha256:" and 64 lowercase hex digits')]
Scalar = Annotated[object, _Scalar()]  # str, bool, int or finite float

_ISO_DATE = re.compile(r'\d{4}-\d{2}-\d{2}')
_SURROGATE = re.compile('[\ud800-\udfff]')


def _join(prefix: str, path: str) -> str:
    if not prefix or not path:
        return prefix or path
    return prefix + path if path.startswith('[') else f'{prefix}.{path}'


@lru_cache(maxsize=None)
def _hints(cls: type) -> dict[str, Any]:
    return get_type_hints(cls, include_extras=True)


def _constraint_error(rule: object, value: Any) -> tuple[str, str] | None:
    if isinstance(rule, _Range):
        if rule.low is not None and value < rule.low:
            return 'out_of_range', f'must be at least {rule.low}'
        if rule.high is not None and value > rule.high:
            return 'out_of_range', f'must be at most {rule.high}'
    elif isinstance(rule, _Pattern):
        if not re.fullmatch(rule.regex, value):
            return 'invalid_format', rule.hint
    elif isinstance(rule, _NonEmpty):
        if not value:
            return 'empty', 'must contain at least one item'
    elif isinstance(rule, _Scalar):
        if type(value) is float and not math.isfinite(value):
            return 'not_finite', 'must be finite'
        if type(value) not in (str, bool, int, float):
            return 'invalid_type', 'must be a string, boolean or number'
    return None


def _convert(hint: Any, value: Any, path: str, errors: list[FieldError]) -> Any:
    """Check ``value`` against ``hint``; accepts the Python form or its JSON form."""

    def fail(code: str, message: str) -> None:
        errors.append(FieldError(path, code, message))

    origin = get_origin(hint)
    if origin is Annotated:
        base, *rules = get_args(hint)
        before = len(errors)
        value = _convert(base, value, path, errors)
        if len(errors) == before:
            for rule in rules:
                problem = _constraint_error(rule, value)
                if problem:
                    fail(*problem)
                    break
        return value
    if origin in (Union, UnionType):
        if value is None:
            return None
        inner = next(arg for arg in get_args(hint) if arg is not NoneType)
        return _convert(inner, value, path, errors)
    if hint is object:
        return value
    if value is None:
        return fail('required', 'must not be null')
    if origin is tuple:
        if not isinstance(value, (list, tuple)):
            return fail('invalid_type', 'must be an array')
        item = get_args(hint)[0]
        return tuple(_convert(item, entry, f'{path}[{i}]', errors) for i, entry in enumerate(value))
    if origin is dict:
        if not isinstance(value, Mapping):
            return fail('invalid_type', 'must be an object')
        item = get_args(hint)[1]
        result = {}
        for key, entry in value.items():
            if not isinstance(key, str):
                fail('invalid_type', 'keys must be strings')
                continue
            result[key] = _convert(item, entry, f'{path}.{key}', errors)
        return result
    if issubclass(hint, Record):
        if isinstance(value, hint):
            return value
        if not isinstance(value, Mapping):
            return fail('invalid_type', 'must be an object')
        try:
            return hint.from_dict(value)
        except ContractError as error:
            errors.extend(error.under(path))
            return None
    if issubclass(hint, StrEnum):
        try:
            return hint(value)
        except ValueError:
            return fail('unknown_value', 'must be one of: ' + ', '.join(hint))
    if hint is bool:
        return value if type(value) is bool else fail('invalid_type', 'must be true or false')
    if hint is int:
        return value if type(value) is int else fail('invalid_type', 'must be an integer')
    if hint is float:
        if type(value) not in (int, float):
            return fail('invalid_type', 'must be a number')
        return float(value) if math.isfinite(value) else fail('not_finite', 'must be finite')
    if hint is str:
        if not isinstance(value, str):
            return fail('invalid_type', 'must be a string')
        if _SURROGATE.search(value):
            return fail('invalid_text', 'contains a character that UTF-8 cannot store')
        return value if value.strip() else fail('blank', 'must not be blank')
    if hint is Decimal:
        if not isinstance(value, (str, Decimal)):
            return fail('invalid_type', 'must be a decimal string')
        try:
            number = Decimal(value)
        except InvalidOperation:
            return fail('invalid_format', 'must be a decimal string')
        return number if number.is_finite() else fail('not_finite', 'must be finite')
    if hint is datetime:
        if isinstance(value, str):
            try:
                value = datetime.fromisoformat(value)
            except ValueError:
                return fail('invalid_format', 'must be an ISO 8601 timestamp with an offset')
        if not isinstance(value, datetime):
            return fail('invalid_type', 'must be an ISO 8601 timestamp with an offset')
        if value.utcoffset() is None:
            return fail('missing_offset', 'must include a UTC offset')
        try:
            return value.astimezone(timezone.utc)
        except OverflowError:
            return fail('out_of_range', 'is outside the supported years')
    if hint is date:
        if type(value) is date:
            return value
        if isinstance(value, str) and _ISO_DATE.fullmatch(value):
            try:
                return date.fromisoformat(value)
            except ValueError:
                pass
        return fail('invalid_format', 'must be a date as YYYY-MM-DD')
    raise TypeError(f'Unsupported contract type at {path}: {hint!r}')


def _plain(value: Any) -> Any:
    if isinstance(value, Record):
        return value.to_dict()
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, tuple):
        return [_plain(item) for item in value]
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    return value


class Record:
    """Base of every contract record. Change one with ``dataclasses.replace``."""

    __slots__ = ()

    def __post_init__(self) -> None:
        errors: list[FieldError] = []
        for name, hint in _hints(type(self)).items():
            object.__setattr__(self, name, _convert(hint, getattr(self, name), name, errors))
        if not errors:
            errors.extend(self._check())
        if errors:
            raise ContractError(errors)

    def _check(self) -> Iterator[FieldError]:
        """Yield cross-field problems. Runs only when each field is valid alone."""
        return iter(())

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        if not isinstance(data, Mapping):
            raise ContractError([FieldError('', 'invalid_type', 'must be an object')])
        known = {f.name: f for f in fields(cls)}  # type: ignore[arg-type]
        errors = [FieldError(str(key), 'unknown_field', 'is not a field of this record')
                  for key in data if key not in known]
        errors += [FieldError(name, 'required', 'is required') for name, f in known.items()
                   if name not in data and f.default is MISSING and f.default_factory is MISSING]
        if errors:
            hints = _hints(cls)
            for name in known:
                if name in data:
                    _convert(hints[name], data[name], name, errors)
            raise ContractError(errors)
        return cls(**data)

    def to_dict(self) -> dict[str, Any]:
        return {f.name: _plain(getattr(self, f.name)) for f in fields(self)}  # type: ignore[arg-type]

    @classmethod
    def from_json(cls, text: str) -> Self:
        return cls.from_dict(parse_json(text))

    def to_json(self) -> str:
        """Canonical JSON: sorted keys, compact, UTF-8 text."""
        return canonical_json(self.to_dict())


# --- JSON, digests, money text --------------------------------------------

def _reject_constant(token: str) -> None:
    raise ContractError([FieldError('', 'not_finite', f'{token} is not allowed')])


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ContractError([FieldError(key, 'duplicate_key', 'appears twice in one object')])
        result[key] = value
    return result


def parse_json(text: str) -> Any:
    """Strict JSON: no NaN or Infinity, no repeated keys."""
    try:
        return json.loads(text, parse_constant=_reject_constant, object_pairs_hook=_unique_keys)
    except json.JSONDecodeError as error:
        raise ContractError([FieldError('', 'invalid_json',
                                        f'invalid JSON at line {error.lineno} column {error.colno}')]) from None
    except ContractError:
        raise
    except (ValueError, RecursionError):  # an integer with thousands of digits, or endless nesting
        raise ContractError([FieldError('', 'invalid_json', 'number or nesting is too large')]) from None


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def text_digest(text: str) -> str:
    """Digest of the exact text, as UTF-8. Offsets in a text span refer to this text."""
    return 'sha256:' + hashlib.sha256(text.encode('utf-8')).hexdigest()


def file_digest(data: bytes) -> str:
    """Digest of a UTF-8 text file with CRLF read as LF, so Git checkouts agree across systems."""
    return 'sha256:' + hashlib.sha256(data.replace(b'\r\n', b'\n')).hexdigest()


def format_idr(amount: int) -> str:
    """Rp360.000"""
    return 'Rp' + f'{amount:,}'.replace(',', '.')


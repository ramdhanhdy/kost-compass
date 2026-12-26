"""Remove contacts, credentials, names and exact addresses before text leaves the machine.

Redact first, then compute evidence offsets: spans refer to the redacted text.
The rules are pattern based. They are not a guarantee: a bare personal name without an
honorific or contact cue is only removed when the caller passes it in ``names``.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from ..contracts import RedactedText, text_digest

_I = re.IGNORECASE

# Order matters: a link or credential may contain digits that look like a phone number.
_URL_SECRET = re.compile(r'(?<=://)[^\s/@:]+:[^\s/@]+(?=@)')
_QUERY_SECRET = re.compile(
    r'(?<=[?&])(?:access_token|api_?key|token|key|secret|password|sig)=[^&\s#]+', _I)
_MAP_LINK = re.compile(
    r'(?:https?://)?(?:maps\.app\.goo\.gl|goo\.gl/maps|maps\.google\.[a-z.]+|'
    r'(?:www\.)?google\.[a-z.]+/maps)[^\s,]*', _I)
_CONTACT_LINK = re.compile(
    r'(?<![\w.])(?:https?://)?(?:www\.)?(?:wa\.me|api\.whatsapp\.com|chat\.whatsapp\.com|t\.me|line\.me|'
    r'instagram\.com|facebook\.com|fb\.me|tiktok\.com|linktr\.ee)/[^\s,]+', _I)
_KNOWN_KEY = re.compile(
    r'\b(?:sk-[A-Za-z0-9_\-]{8,}|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{20,}|'
    r'eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+)')
_BEARER = re.compile(r'\b(?<=Bearer )[A-Za-z0-9._~+/=\-]{8,}')
# "Listrik token sendiri" is a billing fact: a value is only taken after ":" or "=".
_LABELLED_SECRET = re.compile(
    r'(?<![A-Za-z0-9])(?P<label>(?:[A-Za-z0-9]+[_-])*(?:password|passwd|pwd|kata[ _-]?sandi|sandi|'
    r'api[_ -]?key|secret|pin|otp)(?:[ \t]+wi-?fi)?[ \t]*[:=][ \t]*)(?P<value>[^\s,;\[\]]+)', _I)
_LABELLED_TOKEN = re.compile(
    r'(?<![A-Za-z0-9])(?P<label>(?:[A-Za-z0-9]+[_-])*token[ \t]*[:=][ \t]*)'
    r'(?P<value>(?=[^\s,;]*\d)[^\s,;\[\]]{6,})', _I)
_EMAIL = re.compile(r'[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+')
# Indonesian numbers: +62 / 62 8.. / 0.., digits optionally split by up to two separators.
_PHONE = re.compile(
    # The lookahead skips a thousands group inside a price such as 2.050.000.000.
    r'(?<!\d)(?!(?<=\d[.,])\d{3}(?!\d))(?<!Rp)(?<!Rp )(?:'
    r'\+[ \t]?62(?:[ \t.\-()]{0,2}\d){8,13}'
    r'|62[ \t.\-]?8(?:[ \t.\-()]{0,2}\d){8,11}'
    r'|\(?0[ \t.\-()]{0,2}[2-9](?:[ \t.\-()]{0,2}\d){7,11}'
    r')(?!\d)', _I)
_HANDLE_LABEL = re.compile(
    r'(?<![A-Za-z])(?P<label>(?:ig|insta(?:gram)?|telegram|tele|line|wechat|tiktok|fb|facebook|twitter|'
    r'wa|whatsapp|skype)(?:[ \t]+id)?[ \t]*[:=][ \t]*@?)(?P<value>[A-Za-z0-9_][A-Za-z0-9_.\-]{2,})', _I)
_AT_HANDLE = re.compile(r'(?<![\w@.])@[A-Za-z0-9_](?:[A-Za-z0-9_.]*[A-Za-z0-9_]){1,}')

_NOT_UNIT = (r'(?![.,]?\d)(?![ \t]*(?:jt|juta|rb|ribu|k\b|m\b|menit|mnt|meter|km|bln|bulan|'
             r'hari|jam|tahun|thn|kamar|orang))')
_STREET = re.compile(
    r'(?<![A-Za-z])(?:jalan|jln?\.?|gang|gg\.?)(?![A-Za-z])'
    r"(?:[ \t]*[A-Za-z][A-Za-z'.]*){1,6}?"
    r'(?:[ \t]*(?:,[ \t]*)?(?:no(?:mor)?\b\.?|#)[ \t]*\d+[A-Za-z]?(?:[/\-]\d+)?'
    r'|[ \t]+\d{1,4}[A-Za-z]?\b' + _NOT_UNIT + r')', _I)
_BLOCK = re.compile(r'\bblok[ \t]+[A-Za-z]{1,3}\d{0,3}[ \t]*,?[ \t]*(?:no(?:mor)?\.?[ \t]*)?\d+[A-Za-z]?\b', _I)
_RT_RW = re.compile(r'\bRT[ \t.]*\d{1,3}(?:[ \t]*[/,\-]?[ \t]*RW[ \t.]*\d{1,3}|[ \t]*/[ \t]*\d{1,3})', _I)
_POSTCODE = re.compile(r'(?P<label>\bkode[ \t]*pos[ \t]*[:=]?[ \t]*)(?P<value>\d{5})\b', _I)
_COORDINATES = re.compile(r'(?<![\d.])-?\d{1,2}\.\d{4,}[ \t]*,[ \t]*-?\d{2,3}\.\d{4,}')

_NOT_A_NAME = (r'(?!(?:kos|kost|kosan|kota|rumah|tangga|pemilik|penjaga|pengelola|admin|yang|di|ke|dan|'
               r'atau|untuk|saja|via|lewat|wa|whatsapp|chat|kami|langsung|owner)\b)')
_HONORIFIC = r'(?:bapak|pak|bpk\.?|ibu|bu|mbak|mba|mas|kak|bang|tante|om|mr\.?|mrs\.?|ms\.?)'
# Capitalised after an honorific.
_NAME = re.compile(
    r'\b(?P<label>(?i:' + _HONORIFIC + r')[ \t]+)(?P<value>(?!(?i:' + _NOT_A_NAME[3:-3] + r')\b)'
    r"[A-Z][a-z'\-]+(?:[ \t]+(?!(?:Kos|Kost)\b)[A-Z][a-z'\-]+){0,2})")
# Any casing after a contact cue.
_CUED_NAME = re.compile(
    r'\b(?P<label>(?:hubungi|hub\.?|kontak|contact|cp|call|chat|tanya(?:kan)?[ \t]+ke|a\.n\.|atas[ \t]+nama|'
    r'nama[ \t]+pemilik[ \t]*[:=]?|pemilik[ \t]*[:=])[ \t]*:?[ \t]+'
    r'(?:' + _HONORIFIC + r'[ \t]+)?)' + _NOT_A_NAME + r'(?!' + _HONORIFIC + r'\b)'
    r"(?P<value>[A-Za-z][a-z'\-]{2,})", _I)


@dataclass(frozen=True, slots=True)
class Redaction:
    text: str
    counts: dict[str, int]

    @property
    def changed(self) -> bool:
        return bool(self.counts)


_RULES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ('credential', '[KREDENSIAL]', _URL_SECRET),
    ('credential', '[KREDENSIAL]', _QUERY_SECRET),
    ('address', '[ALAMAT]', _MAP_LINK),
    ('handle', '[AKUN]', _CONTACT_LINK),
    ('credential', '[KREDENSIAL]', _KNOWN_KEY),
    ('credential', '[KREDENSIAL]', _BEARER),
    ('credential', '[KREDENSIAL]', _LABELLED_SECRET),
    ('credential', '[KREDENSIAL]', _LABELLED_TOKEN),
    ('email', '[EMAIL]', _EMAIL),
    ('address', '[ALAMAT]', _COORDINATES),
    ('phone', '[TELEPON]', _PHONE),
    ('handle', '[AKUN]', _HANDLE_LABEL),
    ('handle', '[AKUN]', _AT_HANDLE),
    ('address', '[ALAMAT]', _STREET),
    ('address', '[ALAMAT]', _BLOCK),
    ('address', '[ALAMAT]', _RT_RW),
    ('address', '[ALAMAT]', _POSTCODE),
)
_NAME_RULES = (('name', '[NAMA]', _CUED_NAME), ('name', '[NAMA]', _NAME))


def redact(text: str, *, names: Sequence[str] = (), keep_names: bool = False) -> Redaction:
    """Replace private spans with placeholders. Redacting the result again changes nothing.

    ``names`` are removed wherever they appear. ``keep_names`` leaves honorific names in
    place, for labels where the name is the business ("Kos Bu Contoh").
    """
    counts: dict[str, int] = {}
    rules = _RULES if keep_names else _RULES + _NAME_RULES
    extra = [n.strip() for n in names if n.strip()]
    if extra:
        pattern = re.compile(r'(?<!\w)(?:' + '|'.join(map(re.escape, sorted(extra, key=len, reverse=True)))
                             + r')(?!\w)', _I)
        rules += (('name', '[NAMA]', pattern),)
    for kind, placeholder, pattern in rules:
        keeps_label = 'value' in pattern.groupindex
        replacement = (lambda m: m['label'] + placeholder) if keeps_label else placeholder
        text, found = pattern.subn(replacement, text)
        if found:
            counts[kind] = counts.get(kind, 0) + found
    return Redaction(text, counts)


def redacted_text(raw: str, *, text_id: str, observation_id: str, language: str = 'id',
                  names: Sequence[str] = ()) -> RedactedText:
    """The only way raw listing text should become a record that may be quoted or sent."""
    clean = redact(raw, names=names).text
    return RedactedText(text_id=text_id, observation_id=observation_id, language=language,
                        text=clean, sha256=text_digest(clean))

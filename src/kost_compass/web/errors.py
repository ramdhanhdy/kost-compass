"""Stable error codes, field paths and Indonesian messages."""

from __future__ import annotations

from collections.abc import Iterable

from ..contracts import FieldError

_FIELD_MESSAGES = {
    'invalid_number': 'Harus berupa angka bulat tanpa pecahan',
    'invalid_type': 'Jenis nilai tidak sesuai',
    'invalid_value': 'Nilai tidak diterima',
    'unknown_value': 'Pilihan tidak dikenal',
    'out_of_range': 'Di luar rentang yang diizinkan',
    'required': 'Wajib diisi',
    'unknown_field': 'Kolom tidak dikenal',
    'duplicate_id': 'ID dipakai lebih dari sekali',
    'identity_conflict': 'Tidak cocok dengan data yang sudah tersimpan',
    'mixed_data_kinds': 'Data simulasi dan data asli tidak boleh dicampur',
    'private_data': 'Berisi data pribadi yang harus disamarkan dulu',
    'too_large': 'Berkas terlalu besar',
    'too_many_rows': 'Baris terlalu banyak',
    'invalid_encoding': 'Berkas harus teks UTF-8',
    'invalid_csv': 'Format CSV rusak',
    'invalid_json': 'Format JSON rusak',
    'ambiguous_assumption': 'Perkiraan cocok dengan lebih dari satu biaya',
    'immutable_observation': 'Pengamatan lama tidak boleh diubah',
}
MESSAGES = {
    'invalid_request': 'Permintaan tidak valid. Periksa isian yang ditandai.',
    'not_found': 'Data tidak ditemukan.',
    'stale_version': 'Data sudah berubah. Muat ulang lalu coba lagi.',
    'too_large': 'Ukuran kiriman melebihi batas.',
    'unauthorized': 'Token lokal tidak ada atau salah.',
    'local_only': 'Impor dan tinjauan dimatikan di server ini.',
    'method_not_allowed': 'Metode tidak didukung.',
}


class ApiError(Exception):
    def __init__(self, status: int, code: str, fields: Iterable[FieldError] = ()):
        super().__init__(code)
        self.status, self.code, self.fields = status, code, tuple(fields)


def field_views(errors: Iterable[FieldError]) -> list[dict[str, str]]:
    return [{'path': e.path, 'code': e.code, 'message': _FIELD_MESSAGES.get(e.code, 'Isian tidak valid')}
            for e in errors]


def body(code: str, fields: Iterable[FieldError] = ()) -> dict:
    return {'error': {'code': code, 'message': MESSAGES[code], 'fields': field_views(fields)}}

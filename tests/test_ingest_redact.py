"""Every contact, name, address and secret below is invented."""

import unittest

from kost_compass.contracts import text_digest
from kost_compass.ingest import redact, redacted_text

# text, private fragments that must be gone, fragments that must survive
CASES = (
    ('Hubungi 0812-3456-7890 ya', ['3456'], ['ya']),
    ('WA +62 812 3456 7890.', ['812', '7890'], []),
    ('chat WA081234567890,0813-1111-2222', ['081234567890', '1111'], ['chat']),
    ('wa.me/6281234567890 atau 6281234567890', ['6281234567890'], []),
    ('Telp (021) 720-1234, Listrik token sendiri', ['720-1234'], ['Listrik token sendiri']),
    ('IG: kos_contoh.id telegram @pemilikcontoh', ['kos_contoh', 'pemilikcontoh'], []),
    ('email sewa.contoh@example.com', ['sewa.contoh', 'example.com'], ['email']),
    ('Password wifi: rahasia123, air termasuk', ['rahasia123'], ['air termasuk']),
    ('SCALEDOWN_API_KEY=abc123def456', ['abc123def456'], []),
    ('kunci sk-contoh1234567890', ['sk-contoh'], []),
    ('Hubungi Bu Sari atau pak Budi', ['Sari'], ['Hubungi']),
    ('hubungi pak budi sore', ['budi'], ['sore']),
    ('Alamat Jl. Melati Raya No. 12B, RT 03/RW 05', ['Melati', '12B', '03', '05'], ['Alamat']),
    ('Jalan Kenanga 7, 1,8 jt/bln', ['Kenanga'], ['1,8 jt/bln']),
    ('Peta https://maps.app.goo.gl/abcDEF titik -6.23744, 106.79863', ['abcDEF', '106.79863'], []),
)

# Price and terms text that must come through unchanged.
UNCHANGED = (
    'Sewa Rp1,8 juta per bulan. Parkir dan air Rp100 ribu per bulan. Listrik bayar sendiri.',
    'Bulan pertama 1,9 jt, selanjutnya 2,3 jt/bln. Deposit 700 ribu bisa kembali.',
    '1.800.000 per bulan, 1800rb/bulan, 18 juta/tahun, Rp 2500000 - 3000000',
    'Listrik token sendiri. Dekat MRT, 5 menit. Dekat Jalan Sudirman 5 menit.',
    'Akses 05.00-23.00, mulai 01-02-2027. Ibu kos ramah, dekat Ibu Kota.',
)


class RedactionTests(unittest.TestCase):
    def test_private_fragments_are_removed_and_the_rest_kept(self):
        for text, gone, kept in CASES:
            with self.subTest(text=text):
                clean = redact(text).text
                for fragment in gone:
                    self.assertNotIn(fragment, clean)
                for fragment in kept:
                    self.assertIn(fragment, clean)
                self.assertEqual(redact(clean).text, clean)

    def test_prices_dates_and_billing_words_are_untouched(self):
        for text in UNCHANGED:
            with self.subTest(text=text):
                self.assertEqual(redact(text).text, text)

    def test_listed_names_and_business_labels(self):
        self.assertNotIn('Wulandari', redact('Kamar milik Wulandari', names=['wulandari']).text)
        self.assertEqual(redact('Kos Bu Sari', keep_names=True).text, 'Kos Bu Sari')

    def test_digest_covers_the_redacted_text(self):
        record = redacted_text('WA 081234567890', text_id='t', observation_id='o')
        self.assertNotIn('0812', record.text)
        self.assertEqual(record.sha256, text_digest(record.text))


if __name__ == '__main__':
    unittest.main()

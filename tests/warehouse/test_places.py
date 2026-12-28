"""Reading stored search answers, and deciding whether a place is the kost. Invented places only."""

import os
import unittest
from unittest.mock import patch

from kost_compass.places import PARALLEL_USD, SlowDown, is_same, read_answer, search

TEXT = ('Kost Mawar\n\nName: Kost Mawar\nCategory: Boarding house\nAddress: Jl. Kenanga No.5, RT.1/RW.2, Tebet\nPhone: +62 812-0000-0000\n'
        'Rating: 4.5 out of 5 from 1,022 reviews\nCoordinates: -6.2300, 106.8500\nData as of: 2026-11-04\n\n'
        'Review (2 out of 5, 2026-05-01): Air sering mati.\nPemilik 081234567890.\nReview (5 out of 5, 2026-04-01): Nyaman')


def parallel(text):
    return read_answer('parallel', {'results': [{'url': 'https://www.google.com/maps/place?q=place_id:abc-1', 'title': 'Kost Mawar', 'excerpts': [text]},
                                                {'url': 'https://contoh.id/kost', 'title': 'Iklan', 'excerpts': ['Rating: 5']}]})


def place(name='Kost Mawar', metres=0, address='Jl. Kenanga No.5, Tebet', category='Boarding house'):
    return {'name': name, 'category': category, 'address': address, 'lat': -6.23 + metres / 111_195, 'lon': 106.85}


def kost(name='Kost Mawar', **more):
    return {'name': name, 'lat': -6.23, 'lon': 106.85, 'house_number': None, 'streets': None, 'known_as': None, 'known_m': None} | more


class AnswerTests(unittest.TestCase):
    def test_a_place_with_its_reviews(self):
        found, = parallel(TEXT)
        self.assertEqual((found['place_key'], found['rating'], found['reviews'], found['as_of']), ('parallel:abc-1', 4.5, 1022, '2026-11-04'))
        self.assertEqual([review[:2] for review in found['texts']], [(2, '2026-05-01'), (5, '2026-04-01')])
        self.assertNotIn('0812', str(found))

    def test_page_code_after_a_cut_is_not_part_of_the_review(self):
        found, = parallel(TEXT + '\n\n...\n\nIndonesia","telephone":"x"}</script>')
        self.assertEqual(found['texts'][-1][2], 'Nyaman')

    def test_exa_places_carry_no_reviews(self):
        text = '- **Address:** Jl. A No.1\n- **Coordinates:** -6.2, 106.8\n- **Categories:** Hostel\n- **Rating:** 4.1 out of 5 from 1 review\n'
        found, = read_answer('exa', {'results': [{'url': 'https://exa.ai/library/place/x1', 'title': 'Kost A', 'publishedDate': '2026-12-01T00:00:00Z', 'text': text},
                                                 {'url': 'https://exa.ai/library/places?ids=x1', 'title': 'review', 'text': text}]})
        self.assertEqual((found['rating'], found['reviews'], found['category'], found['texts']), (4.1, 1, 'Hostel', []))


class SameTests(unittest.TestCase):
    def test_the_same_distinctive_name_close_by(self):
        self.assertTrue(is_same(kost(), place(metres=200)))
        self.assertFalse(is_same(kost(), place(metres=400)))
        self.assertFalse(is_same(kost(), place('Kost Melati')))
        self.assertFalse(is_same(kost(), place('Warung Mawar', category='Restaurant')))

    def test_numbers_must_agree(self):
        self.assertFalse(is_same(kost('Kost Mawar 6'), place('Kost Mawar 10')))
        self.assertFalse(is_same(kost(house_number='5'), place('Kost Mawar 42', address=None)))
        self.assertFalse(is_same(kost(house_number='27'), place()))

    def test_a_kost_named_after_its_street_is_not_enough(self):
        self.assertFalse(is_same(kost('Kost Kenanga'), place('Kost Kenanga')))

    def test_a_name_with_only_common_words_matches_nothing(self):
        self.assertFalse(is_same(kost('Kost Putri Tebet'), place('Kost Putri Tebet')))

    def test_a_person_said_so(self):
        known = {'known_as': 'Kost Lain', 'known_m': 300}
        self.assertTrue(is_same(kost(**known), place('Kost Lain', metres=310)))
        self.assertTrue(is_same(kost(**known), place('Mawar Kost Tebet Dekat MRT', metres=300)))
        self.assertFalse(is_same(kost(**known), place('Kost Lain', metres=900)))


class SearchTests(unittest.TestCase):
    def setUp(self):
        clean = patch.dict('os.environ')
        clean.start()
        self.addCleanup(clean.stop)
        os.environ.pop('PARALLEL_API_KEY', None)

    def answer(self, reply):
        with patch('kost_compass.places.post_json', return_value=(reply, '')):
            return search('parallel', 'review Kost Mawar')

    def test_a_refusal_without_a_time_still_says_to_wait(self):
        with self.assertRaises(SlowDown):
            self.answer({'error': {'code': -32000, 'message': "You've hit the free-tier rate limit"}})

    def test_the_cost_of_a_search_with_a_key_is_counted(self):
        content = [{'text': '{"results": []}'}]
        self.assertEqual(self.answer({'result': {'content': content, '_meta': {'parallel/usage': [{'name': 's', 'count': 1, 'cost_usd': 0.001}]}}}), ({'results': []}, 0.001))
        self.assertEqual(self.answer({'result': {'content': content}})[1], 0)

    def test_free_credit_still_counts_toward_the_spending_cap(self):
        content = [{'text': '{"results": []}'}]
        with patch.dict('os.environ', {'PARALLEL_API_KEY': 'k'}):
            for told in (0.0, 0.02):
                reply = {'result': {'content': content, '_meta': {'parallel/usage': [{'name': 's', 'count': 1, 'cost_usd': told}]}}}
                self.assertEqual(self.answer(reply)[1], max(told, PARALLEL_USD))


if __name__ == '__main__':
    unittest.main()

"""Nilai kost: the approved weights and the two rules on top of them."""

import unittest

from kost_compass.value import leaning_rating, price_score, room_value

ALL_ROOM = dict.fromkeys(('ac', 'bath', 'hot', 'bed', 'wardrobe', 'desk'), '')
ALL_SHARED = dict.fromkeys(('wifi', 'kitchen', 'laundry', 'cleaning', 'moto', 'cctv'), '')


def home(rent=2_000_000, has=ALL_ROOM, shared=ALL_SHARED, lat=-6.24, **more):
    return {'lat': lat, 'lon': 106.8, 'shared': shared, 'rooms': [{'rent': rent, 'electricity': True, 'has': has}], **more}


def value(one, others=()):
    return room_value(one, one['rooms'][0], [one, *others])


class ValueTests(unittest.TestCase):
    def test_a_fair_price_scores_sixty_and_far_below_is_no_plus(self):
        self.assertEqual([round(price_score(gap)) for gap in (0, -0.25, -0.325, -0.4, -0.6, 0.5)], [60, 100, 80, 60, 60, 0])

    def test_the_four_parts_and_their_weights(self):
        found = value(home(rating=5.0), [home() for _ in range(5)])
        self.assertEqual((found['price'], found['room']['have'], found['shared']['score']), ({'score': 60, 'gap': 0, 'peers': 5}, 6, 100))
        self.assertEqual(found['total'], round(0.4 * 60 + 20 + 20 + 0.2 * found['rating']['score']))

    def test_without_enough_peers_the_price_is_neutral_and_hidden(self):
        found = value(home(), [home() for _ in range(4)])
        self.assertNotIn('price', found)
        self.assertEqual(found['total'], 80)

    def test_only_the_same_kind_of_room_nearby_is_a_peer(self):
        self.assertNotIn('price', value(home(), [home(has={'ac': ''}) for _ in range(6)] + [home(lat=-6.4) for _ in range(6)]))

    def test_too_few_close_peers_widens_the_search(self):
        self.assertEqual(value(home(), [home() for _ in range(4)] + [home(lat=-6.27)])['price']['peers'], 5)
        self.assertEqual(value(home(), [home() for _ in range(5)] + [home(lat=-6.27)])['price']['peers'], 5)

    def test_a_low_rating_from_several_people_caps_the_value(self):
        def total(**more):
            return value(home(**more), [home(4_000_000) for _ in range(5)])['total']
        self.assertEqual(total(rating=2.9, reviews=3), 50)
        self.assertGreater(total(rating=3.0, reviews=3), 50)
        self.assertGreater(total(rating=1.0, reviews=2), 50)  # one or two people are not enough to condemn it

    def test_many_reviews_outweigh_a_perfect_score_from_one_person(self):
        self.assertGreater(leaning_rating(4.7, 80), leaning_rating(5.0, 1))
        self.assertLess(leaning_rating(3.8, 80), leaning_rating(3.8, 2))
        self.assertEqual(leaning_rating(5.0, None), leaning_rating(5.0, 1))

    def test_an_ad_that_says_nothing_has_no_value(self):
        self.assertIsNone(value(home(has={}, shared={})))

    def test_too_few_facilities_named_is_no_value_even_with_a_rating(self):
        others = [home(has={'ac': ''}) for _ in range(5)]
        self.assertIsNone(value(home(has={'ac': '', 'tv': ''}, shared={'wifi': '', 'moto': ''}, rating=4.8, reviews=40), others))
        self.assertIsNotNone(value(home(has={'ac': ''}, shared={'wifi': '', 'moto': '', 'cctv': ''}), others))


if __name__ == '__main__':
    unittest.main()

"""Pin the typed Jev interface as it behaved before Release A. No test makes a network call."""

import dataclasses
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import requests

from kost_compass import jev

RECORDED = Path(__file__).parent / 'fixtures' / 'jev-choice-response.json'


def recorded() -> dict:
    return json.loads(RECORDED.read_text(encoding='utf-8'))


def validate(response, threshold=0.9):
    return jev.validate_response(response, jev.room_questions(), threshold)


class QuestionTests(unittest.TestCase):
    def test_question_ids_and_options(self):
        self.assertEqual(
            {key: (value['type'], sorted(value['criteria']))
             for key, value in jev.room_questions().items()},
            {'availability': ('choice', ['available', 'full', 'unknown']),
             'electricity': ('choice', ['excluded', 'included', 'unknown']),
             'bathroom': ('choice', ['private', 'shared', 'unknown'])})


class ValidationTests(unittest.TestCase):
    def test_review_threshold_defaults_to_point_nine_and_is_inclusive(self):
        for confidence, review in [(0.9, False), (0.899999, True)]:
            response = recorded()
            response['answers']['availability']['confidence'] = confidence
            with self.subTest(confidence=confidence):
                decision = jev.validate_response(response, jev.room_questions())['availability']
                self.assertEqual(decision.review_required, review)

    def test_conflicting_label_requires_review_at_full_confidence(self):
        questions = {'q': {'criteria': {'yes': '', 'conflicting': ''}}}
        response = {'model': jev.MODEL, 'answers': {'q': {
            'type': 'choice', 'choice': 'conflicting', 'confidence': 1,
            'probabilities': {'yes': 0, 'conflicting': 1}}}}
        self.assertTrue(jev.validate_response(response, questions)['q'].review_required)

    def test_rejects_invalid_threshold(self):
        for threshold in [-0.01, 1.01, True, None, '0.9', float('nan'), float('inf')]:
            with self.subTest(threshold=threshold), self.assertRaisesRegex(ValueError, 'threshold'):
                validate(recorded(), threshold)

    def test_rejects_wrong_response_shapes(self):
        answer = recorded()['answers']['availability']
        cases = {
            'not an object': [recorded()],
            'none': None,
            'no answers': {'model': jev.MODEL},
            'answers list': {'model': jev.MODEL, 'answers': []},
        }
        for name, replacement in [('extra question', {'extra': answer}),
                                  ('answer not object', {'availability': 'available'}),
                                  ('wrong type', {'availability': {**answer, 'type': 'text'}}),
                                  ('no confidence', {'availability': {
                                      key: value for key, value in answer.items() if key != 'confidence'}}),
                                  ('extra option', {'availability': {
                                      **answer, 'probabilities': {**answer['probabilities'], 'maybe': 0}}})]:
            cases[name] = recorded()
            cases[name]['answers'].update(replacement)
        for name, response in cases.items():
            with self.subTest(name), self.assertRaises(ValueError):
                validate(response)

    def test_rejects_out_of_range_numbers(self):
        for field, value in [('confidence', -0.01), ('confidence', 1.01),
                             ('confidence', float('inf')), ('confidence', '1')]:
            response = recorded()
            response['answers']['availability'][field] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate(response)

    def test_probability_sum_tolerance(self):
        for full, accepted in [(0.02, True), (0.04, False)]:
            response = recorded()
            response['answers']['availability']['probabilities'] = {
                'available': 0.97, 'unknown': 0.03, 'full': full}
            with self.subTest(full=full):
                if accepted:
                    self.assertEqual(validate(response)['availability'].label, 'available')
                else:
                    with self.assertRaisesRegex(ValueError, 'sum to one'):
                        validate(response)

    def test_decisions_are_immutable(self):
        with self.assertRaises(dataclasses.FrozenInstanceError):
            validate(recorded())['availability'].label = 'full'


class EvaluateTests(unittest.TestCase):
    def test_sends_bearer_key_and_keeps_the_caller_flags_unchanged(self):
        reply = Mock()
        reply.json.return_value = recorded()
        flags = {'room_text': 'stale', 'budget_status': 'unknown'}
        with patch('requests.post', return_value=reply) as post:
            jev.evaluate('Kamar contoh', flags, api_key='invented-test-key')
        self.assertEqual(post.call_args.kwargs['headers']['Authorization'], 'Bearer invented-test-key')
        self.assertEqual(json.loads(post.call_args.kwargs['json']['state']),
                         {'room_text': 'Kamar contoh', 'budget_status': 'unknown'})
        self.assertEqual(flags, {'room_text': 'stale', 'budget_status': 'unknown'})

    def test_http_error_propagates_without_retry(self):
        reply = Mock()
        reply.raise_for_status.side_effect = requests.HTTPError('429 invented')
        with patch('requests.post', return_value=reply) as post, self.assertRaises(requests.HTTPError):
            jev.evaluate('Kamar contoh')
        post.assert_called_once()
        reply.json.assert_not_called()

    def test_timeout_propagates_without_retry(self):
        with patch('requests.post', side_effect=requests.Timeout) as post, self.assertRaises(requests.Timeout):
            jev.evaluate('Kamar contoh')
        post.assert_called_once()

    def test_applies_the_caller_threshold(self):
        reply = Mock()
        reply.json.return_value = recorded()
        with patch('requests.post', return_value=reply):
            _, decisions = jev.evaluate('Kamar contoh', threshold=0.99)
        self.assertTrue(decisions['availability'].review_required)
        self.assertFalse(decisions['electricity'].review_required)


if __name__ == '__main__':
    unittest.main()

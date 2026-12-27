"""What each source policy allows."""

import unittest
from dataclasses import replace
from datetime import date, datetime, timezone

from kost_compass.contracts import AcquisitionMode, ClaimField, PublicationScope
from kost_compass.ingest import (
    check_acquisition, check_external_processing, check_fields, check_publication, check_retention, default_policies,
)
from kost_compass.refresh import FETCHED_SOURCES

NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)


class PolicyTests(unittest.TestCase):
    def test_every_collected_source_has_a_policy(self):
        for source_id in FETCHED_SOURCES:
            self.assertTrue(check_acquisition(default_policies()[source_id], AcquisitionMode.AUTOMATED_FETCH, now=NOW))

    def test_only_actions_without_a_basis_are_denied(self):
        own = default_policies()['user-observation']
        self.assertTrue(check_acquisition(own, AcquisitionMode.LOCAL_IMPORT, now=NOW))
        self.assertTrue(check_retention(own, now=NOW))
        self.assertFalse(check_acquisition(own, AcquisitionMode.AUTOMATED_FETCH, now=NOW))
        self.assertFalse(check_external_processing(own, now=NOW))
        self.assertFalse(check_publication(own, PublicationScope.AGGREGATE_ONLY, now=NOW))
        facts = replace(own, publication_scope=PublicationScope.NORMALIZED_FACTS)
        self.assertTrue(check_publication(facts, PublicationScope.AGGREGATE_ONLY, now=NOW))
        self.assertFalse(check_publication(facts, PublicationScope.REDACTED_TEXT, now=NOW))
        narrow = replace(own, allowed_fields=(ClaimField.RENT_ORDINARY,))
        self.assertFalse(check_fields(narrow, [ClaimField.DEPOSIT]))
        expired = replace(own, review_by=date(2026, 12, 25))
        self.assertEqual(check_retention(expired, now=NOW).code, 'review_expired')


if __name__ == '__main__':
    unittest.main()

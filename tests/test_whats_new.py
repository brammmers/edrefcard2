"""The public "What's new" page: days of milestones and controller news."""
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'www'))
import whats_new  # noqa: E402


class EntriesTests(unittest.TestCase):
    def test_days_newest_first_with_cards_and_aliases_sorted_and_unique(self):
        news = [{'date': '2026-12-05', 'kind': 'card', 'name': 'VIRPIL VPC VMAX Prime Throttle'},
                {'date': '2026-12-05 23:08:11', 'kind': 'alias', 'name': 'VPC-ALPHA-Prime-Left'},
                {'date': '2026-12-05', 'kind': 'alias', 'name': 'VPC-ALPHA-Prime-Left'},
                {'date': '2026-12-03', 'kind': 'card', 'name': 'MOZA MTP Throttle'},
                {'date': '2026-12-03', 'kind': 'card', 'name': 'MOZA AB9 Base'},
                {'date': 'not a date', 'kind': 'card', 'name': 'Ignored'}]
        days = whats_new.entries(news, lambda s: s.upper(), alias_name=lambda k: k.replace('-', ' '))
        dates = [d['date'] for d in days]
        self.assertEqual(dates, sorted(dates, reverse=True))
        dec5 = next(d for d in days if d['date'] == date(2026, 12, 5))
        self.assertEqual(dec5['cards'], ['VIRPIL VPC VMAX Prime Throttle'])
        self.assertEqual(dec5['aliases'], ['VPC ALPHA Prime Left'])
        dec3 = next(d for d in days if d['date'] == date(2026, 12, 3))
        self.assertEqual(dec3['cards'], ['MOZA AB9 Base', 'MOZA MTP Throttle'])
        self.assertNotIn('Ignored', [n for d in days for n in d['cards']])

    def test_milestones_are_translated_and_dated(self):
        days = whats_new.entries([], lambda s: 'T:' + s)
        texts = [t for d in days for t in d['milestones']]
        self.assertEqual(len(texts), len(whats_new.MILESTONES))
        self.assertTrue(all(t.startswith('T:') for t in texts))
        for iso, _text in whats_new.MILESTONES:
            date.fromisoformat(iso)


if __name__ == '__main__':
    unittest.main()

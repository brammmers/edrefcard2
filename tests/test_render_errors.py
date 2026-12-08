"""Cards that fail to draw are recorded and reported once a day (scripts/render_errors.py)."""
import datetime
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import database
from scripts import render_errors as re_

AT_7 = datetime.datetime(2026, 12, 9, 7, 20, tzinfo=datetime.UTC)


class FakeNotifier:
    def __init__(self, ok=True):
        self.ok, self.sent = ok, []

    def send_notification(self, title, message, success=True, fields=None):
        self.sent.append((title, message))
        return self.ok


class RenderErrorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='edrefcard-render-errors-')
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(setattr, database, 'DB_PATH', database.DB_PATH)
        backup = types.ModuleType('admin.backup')
        backup.init_backup_tables = lambda conn: None
        with patch.dict(sys.modules, {'admin.backup': backup}):
            database.init_db(Path(self.temp.name) / 'test.db')

    def send(self, notifier, now=AT_7):
        return re_.send_daily_digest(now=now, notifier=notifier, web_root='https://edrefcard.info/')

    def test_one_digest_groups_the_same_bug_and_is_not_sent_twice(self):
        for run_id, width in (('aaa', -15), ('bbb', -3), ('ccc', -15), ('ddd', -15)):
            re_.record(run_id, ValueError(f'width must be positive, not {width}'))
        re_.record('aaa', ValueError('width must be positive, not -15'))  # same card again
        re_.record('eee', KeyError('Joy_99'))
        notifier = FakeNotifier()
        text = self.send(notifier)
        self.assertEqual(len(notifier.sent), 1)
        self.assertIn('5 cards failed', notifier.sent[0][0])
        self.assertIn('**4 cards**: `ValueError: width must be positive, not N`', text)
        self.assertIn('[aaa](https://edrefcard.info/binds/aaa)', text)
        self.assertIn('and 1 more', text)
        self.assertIn('**1 card**: `KeyError', text)
        self.assertIsNone(self.send(notifier))  # nothing new
        self.assertEqual(len(notifier.sent), 1)

    def test_only_at_the_digest_hour(self):
        re_.record('aaa', ValueError('boom'))
        notifier = FakeNotifier()
        self.assertIsNone(self.send(notifier, now=AT_7.replace(hour=8)))
        self.assertEqual(notifier.sent, [])

    def test_a_failed_send_keeps_the_errors_for_the_next_day(self):
        re_.record('aaa', ValueError('boom'))
        self.assertIsNone(self.send(FakeNotifier(ok=False)))
        self.assertIsNotNone(self.send(FakeNotifier()))

    def test_a_card_drawn_again_without_error_is_forgotten(self):
        re_.record('aaa', ValueError('boom'))
        re_.clear('aaa')
        notifier = FakeNotifier()
        self.assertIsNone(self.send(notifier))
        self.assertEqual(notifier.sent, [])

    def test_a_long_digest_fits_in_one_discord_message(self):
        for i in range(300):
            re_.record(f'card{i}', ValueError(f'error kind {chr(65 + i % 26)}{"x" * (i % 7)} {i}'))
        text = self.send(FakeNotifier())
        self.assertLessEqual(len(text), 4096)


if __name__ == '__main__':
    unittest.main()

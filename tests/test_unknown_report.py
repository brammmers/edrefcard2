"""Unknown controllers compared with the supported ones by usage (scripts/unknown_report.py)."""
import collections
import datetime
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import database
from scripts import unknown_report as ur

MONDAY_8 = datetime.datetime(2026, 12, 14, 8, 30, tzinfo=datetime.UTC)

# Same commands on the same inputs: what a new USB ID of the same hardware looks like.
STICK = {'FireGroupNext': 'Joy_1', 'PrimaryFire': 'Joy_2', 'SecondaryFire': 'Joy_3',
         'CycleNextTarget': 'Joy_4', 'RollAxisRaw': 'Joy_XAxis', 'PitchAxisRaw': 'Joy_YAxis'}
# Same inputs, other commands: another button numbering.
OTHER = {'Supercruise': 'Joy_1', 'LandingGearToggle': 'Joy_2', 'ShipSpotLightToggle': 'Joy_3',
         'HyperSuperCombination': 'Joy_4', 'YawAxisRaw': 'Joy_XAxis', 'ThrottleAxis': 'Joy_YAxis'}


def binds(device, commands, preset='Custom'):
    rows = ''.join(f'<{cmd}><Primary Device="{device}" Key="{key}" /></{cmd}>'
                   for cmd, key in commands.items())
    return f'<?xml version="1.0"?><Root PresetName="{preset}" MajorVersion="4">{rows}</Root>'


class FakeNotifier:
    def __init__(self):
        self.sent = []

    def send_notification(self, title, message, success=True, fields=None):
        self.sent.append((title, message))
        return True


class CompareTests(unittest.TestCase):
    def profile(self, commands):
        prof = collections.defaultdict(collections.Counter)
        for cmd, key in commands.items():
            prof[key][cmd] += 1
        return prof, collections.Counter(commands.values())

    def test_same_bindings_score_one_and_other_numbering_scores_zero(self):
        pu, uu = self.profile(STICK)
        pk, _ = self.profile(STICK)
        self.assertEqual(ur.compare(pu, uu, pk),
                         {'score': 1.0, 'buttons': 1.0, 'other': 1.0, 'unmatched': 0.0})
        po, _ = self.profile(OTHER)
        self.assertEqual(ur.compare(pu, uu, po)['unmatched'], 1.0)

    def test_buttons_and_axes_are_scored_apart(self):
        pu, uu = self.profile(STICK)
        mixed = dict(OTHER)
        mixed.update({'RollAxisRaw': 'Joy_XAxis', 'PitchAxisRaw': 'Joy_YAxis'})
        del mixed['YawAxisRaw'], mixed['ThrottleAxis']
        pk, _ = self.profile(mixed)
        match = ur.compare(pu, uu, pk)
        self.assertEqual((match['buttons'], match['other']), (0.0, 1.0))

    def test_confidence(self):
        strong = {'score': 0.69, 'buttons': 0.65, 'other': 0.89, 'unmatched': 0.05}
        self.assertEqual(ur.confidence(strong, 38), 'strong')
        self.assertEqual(ur.confidence(strong, 2), 'possible')          # too few cards
        # 33448194 on 2026-12-13: another button numbering, must not look certain
        rejected = {'score': 0.635, 'buttons': 0.599, 'other': 0.845, 'unmatched': 0.01}
        self.assertEqual(ur.confidence(rejected, 165), 'possible')
        self.assertIsNone(ur.confidence({**strong, 'score': 0.4}, 38))
        self.assertIsNone(ur.confidence(None, 38))
        # 334401F7 on 2026-12-28: a single axis proves nothing
        self.assertIsNone(ur.confidence({'score': 0.9, 'buttons': None, 'other': 0.9, 'unmatched': 0.0}, 8, 1))

    def test_groups_follow_the_report(self):
        def entry(name, level=None, first_seen='2026-12-01 10:00:00'):
            return {'device_id': name, 'first_seen': first_seen, 'match': {'confidence': level}}
        devices = [entry('OLD'), entry('NEW', first_seen='2026-12-26 10:00:00'),
                   entry('MAYBE', 'possible'), entry('SURE', 'strong')]
        report = {'generated_at': '2026-12-28T08:30:13+00:00'}
        self.assertEqual(ur.new_since(report), '2026-12-21 08:30:13')
        self.assertEqual(ur.new_since({**report, 'previous_at': '2026-12-20T08:00:00+00:00'}),
                         '2026-12-20 08:00:00')
        self.assertIsNone(ur.new_since({}))
        groups = ur.grouped(devices, ur.new_since(report))
        self.assertEqual([[e['device_id'] for e in g] for g in groups],
                         [['SURE'], ['MAYBE'], ['NEW'], ['OLD']])


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='edrefcard-unknown-report-')
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(setattr, database, 'DB_PATH', database.DB_PATH)
        backup = types.ModuleType('admin.backup')
        backup.init_backup_tables = lambda conn: None
        with patch.dict(sys.modules, {'admin.backup': backup}):
            database.init_db(Path(self.temp.name) / 'test.db')
        self.configs = Path(self.temp.name) / 'configs'
        n = 0
        # 044FB106 = T.Flight Stick X (legacy card), 044FB109 = same hardware, new ID,
        # 044FB200 = another numbering, 00790006 = generic board.
        for device, commands, count in (('044FB106', STICK, 6), ('044FB109', STICK, 4),
                                        ('044FB200', OTHER, 4), ('00790006', STICK, 4)):
            for _ in range(count):
                n += 1
                run_id = f'card{n:03d}'
                path = self.configs / run_id[:2] / f'{run_id}.binds'
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(binds(device, commands), 'utf-8')
                with database.get_db() as conn:
                    conn.execute('INSERT INTO configurations (id) VALUES (?)', (run_id,))
                    conn.execute('INSERT INTO config_devices (config_id, device_key) VALUES (?, ?)',
                                 (run_id, f'{device}::0'))
                if device != '044FB106':
                    database.record_unknown_device(device, run_id)

    def test_compute_proposes_the_same_manufacturer_only(self):
        data = ur.compute(self.configs)
        by_id = {e['device_id']: e for e in data['devices']}
        same = by_id['044FB109']['match']
        self.assertEqual((same['confidence'], same['kind'], same['target'], same['known_id']),
                         ('strong', 'legacy', 'TFlightStickX', '044FB106'))
        self.assertEqual(by_id['044FB109']['vendor'], 'Thrustmaster')
        self.assertIsNone(by_id['044FB200']['match']['confidence'])
        # same bindings, but a generic board is never proposed as an alias
        self.assertIsNone(by_id['00790006']['match'])
        self.assertEqual(by_id['00790006']['note'], 'generic board')
        self.assertEqual(data['devices'][0]['device_id'], '044FB109')   # likely matches first

    def test_summary_lists_likely_aliases_and_new_ids(self):
        data = ur.compute(self.configs)
        text = ur.summary(data, 'https://edrefcard.info/', since='2000-01-01 00:00:00')
        self.assertIn('3 unknown IDs pending', text)
        self.assertIn('`044FB109` Thrustmaster, 4 cards: **TFlightStickX** (like 044FB106)', text)
        self.assertIn('New since the last report', text)
        self.assertIn('[card', text)        # link to the last config of a new ID
        self.assertIn('https://edrefcard.info/admin/controllers#unknown-devices', text)

    def test_weekly_run(self):
        notifier = FakeNotifier()
        tuesday = MONDAY_8 + datetime.timedelta(days=1)
        # first start: the report is computed for the admin page, nothing is sent
        self.assertIsNone(ur.run_weekly(self.configs, tuesday, notifier, 'https://x/'))
        self.assertIsNotNone(ur.load(self.configs))
        self.assertEqual(notifier.sent, [])
        # another hour with a report on disk: nothing at all
        before = ur.load(self.configs)['generated_at']
        self.assertIsNone(ur.run_weekly(self.configs, tuesday, notifier, 'https://x/'))
        self.assertEqual(ur.load(self.configs)['generated_at'], before)
        # Monday 08:xx: computed and sent, once
        week_old = (MONDAY_8 - datetime.timedelta(days=7)).isoformat()
        ur.write({**ur.load(self.configs), 'generated_at': week_old}, self.configs)
        text = ur.run_weekly(self.configs, MONDAY_8, notifier, 'https://x/')
        self.assertIn('TFlightStickX', text)
        self.assertEqual(ur.load(self.configs)['previous_at'], week_old)
        self.assertEqual(notifier.sent[0][0], 'Unknown controllers: weekly report')
        report = ur.load(self.configs)
        report['generated_at'] = MONDAY_8.isoformat()
        ur.write(report, self.configs)
        self.assertIsNone(ur.run_weekly(self.configs, MONDAY_8, notifier, 'https://x/'))
        self.assertEqual(len(notifier.sent), 1)


if __name__ == '__main__':
    unittest.main()

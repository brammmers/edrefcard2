"""Popular commands a card leaves unbound (scripts/command_popularity.py)."""
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import command_popularity as cp
from scripts import database


def binds(*bound, unbound=()):
    """A minimal .binds file: commands bound to the keyboard, others empty."""
    rows = [f'<{name}><Primary Device="Keyboard" Key="Key_A" />'
            f'<Secondary Device="{{NoDevice}}" Key="" /></{name}>' for name in bound]
    rows += [f'<{name}><Primary Device="{{NoDevice}}" Key="" />'
             f'<Secondary Device="{{NoDevice}}" Key="" /></{name}>' for name in unbound]
    return '<Root PresetName="Custom">' + ''.join(rows) + '</Root>'


def shares(cards=1000, **values):
    return {'cards': cards, 'shares': values}


class BoundControlsTests(unittest.TestCase):
    def test_a_command_is_bound_by_its_primary_secondary_or_axis_binding(self):
        xml = ('<Root><UseBoostJuice><Primary Device="{NoDevice}" Key="" />'
               '<Secondary Device="231D0200" Key="Joy_3" /></UseBoostJuice>'
               '<PitchAxisRaw><Binding Device="231D0200" Key="Joy_YAxis" /></PitchAxisRaw>'
               '<LandingGearToggle><Primary Device="{NoDevice}" Key="" /></LandingGearToggle></Root>')
        self.assertEqual(cp.bound_controls(xml), {'UseBoostJuice', 'PitchAxisRaw'})

    def test_unknown_elements_and_broken_files_are_ignored(self):
        self.assertEqual(cp.bound_controls('<Root><NotACommand><Primary Device="Keyboard" '
                                           'Key="Key_A" /></NotACommand></Root>'), set())
        self.assertEqual(cp.bound_controls('<Root><unclosed>'), set())


class ComputeTests(unittest.TestCase):
    def test_shares_count_each_card_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for i, xml in enumerate([binds('UseBoostJuice', 'LandingGearToggle'),
                                     binds('UseBoostJuice'),
                                     '<Root/>']):  # no binding at all: not counted
                path = Path(tmp) / f'{i}.binds'
                path.write_text(xml, 'utf-8')
                paths.append(path)
            paths.append(Path(tmp) / 'missing.binds')
            data = cp.compute(paths)
            self.assertEqual(data['cards'], 2)
            self.assertEqual(data['shares']['UseBoostJuice'], 1.0)
            self.assertEqual(data['shares']['LandingGearToggle'], 0.5)
            self.assertEqual(data['shares']['PrimaryFire'], 0)

            cp.write(data, tmp)
            self.assertEqual(cp.load(tmp)['cards'], 2)


class MissingPopularTests(unittest.TestCase):
    GROUPS = ['Ship', 'SRV', 'Camera']

    def test_lists_popular_unbound_commands_most_bound_first(self):
        data = shares(UseBoostJuice=0.99, LandingGearToggle=0.8, PrimaryFire=0.99)
        result = cp.missing_popular(binds('PrimaryFire'), self.GROUPS, data)
        self.assertEqual(result, [('Ship', [('UseBoostJuice', 0.99), ('LandingGearToggle', 0.8)])])

    def test_rare_commands_stay_out(self):
        data = shares(UseBoostJuice=0.99, LandingGearToggle=0.79)
        result = cp.missing_popular(binds('PrimaryFire'), self.GROUPS, data)
        self.assertEqual(result, [('Ship', [('UseBoostJuice', 0.99)])])

    def test_only_the_groups_shown_on_the_card(self):
        data = shares(UseBoostJuice=0.99)
        self.assertEqual(cp.missing_popular(binds('PrimaryFire'), ['SRV'], data), [])

    def test_camera_group_is_never_listed(self):
        camera = next(name for name, c in cp.controls.items() if c['Group'] == 'Camera')
        data = shares(**{camera: 0.99})
        self.assertEqual(cp.missing_popular(binds('PrimaryFire'), self.GROUPS, data), [])

    def test_nothing_without_enough_cards_or_bindings(self):
        data = shares(cards=cp.MIN_CARDS - 1, UseBoostJuice=0.99)
        self.assertEqual(cp.missing_popular(binds('PrimaryFire'), self.GROUPS, data), [])
        self.assertEqual(cp.missing_popular(binds('PrimaryFire'), self.GROUPS, None), [])
        self.assertEqual(cp.missing_popular('<Root/>', self.GROUPS, shares(UseBoostJuice=0.99)), [])


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='edrefcard-popularity-tests-')
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(setattr, database, 'DB_PATH', database.DB_PATH)
        self.configs = Path(self.temp.name)
        # The backup module imports the web app; stub only its unrelated table setup.
        backup = types.ModuleType('admin.backup')
        backup.init_backup_tables = lambda conn: None
        with patch.dict(sys.modules, {'admin.backup': backup}):
            database.init_db(self.configs / 'test.db')

    def card(self, card_id, xml, public=True):
        database.create_configuration(card_id, is_public=public)
        (self.configs / card_id[:2]).mkdir(exist_ok=True)
        (self.configs / card_id[:2] / f'{card_id}.binds').write_text(xml, 'utf-8')

    def test_refresh_reads_the_public_cards_only(self):
        self.card('pub1', binds('UseBoostJuice'))
        self.card('pub2', binds('UseBoostJuice', 'LandingGearToggle'))
        self.card('priv', binds('LandingGearToggle'), public=False)
        data = cp.refresh(self.configs)
        self.assertEqual(data['cards'], 2)
        self.assertEqual(data['shares']['LandingGearToggle'], 0.5)
        self.assertEqual(cp.load(self.configs)['cards'], 2)

    def test_refresh_if_stale_computes_a_missing_or_old_file_only(self):
        self.card('pub1', binds('UseBoostJuice'))
        self.assertTrue(cp.refresh_if_stale(self.configs))  # no file yet
        path = self.configs / cp.FILENAME
        now = path.stat().st_mtime
        self.assertFalse(cp.refresh_if_stale(self.configs, now=now + cp.MAX_AGE - 60))
        self.assertTrue(cp.refresh_if_stale(self.configs, now=now + cp.MAX_AGE + 60))

    def test_a_failed_refresh_keeps_the_previous_file(self):
        self.card('pub1', binds('UseBoostJuice'))
        cp.refresh(self.configs)
        path = self.configs / cp.FILENAME
        before = path.read_text('utf-8')
        old = path.stat().st_mtime - cp.MAX_AGE - 60
        os.utime(path, (old, old))
        with patch.object(cp, 'compute', side_effect=RuntimeError('disk')),                 self.assertLogs(cp.logger, 'ERROR'):
            self.assertFalse(cp.refresh_if_stale(self.configs))
        self.assertEqual(path.read_text('utf-8'), before)


if __name__ == '__main__':
    unittest.main()

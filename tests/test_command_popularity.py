"""Popular commands a card leaves unbound (scripts/command_popularity.py)."""
import tempfile
import unittest
from pathlib import Path

from scripts import command_popularity as cp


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


if __name__ == '__main__':
    unittest.main()

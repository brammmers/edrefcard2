"""VIRPIL MongoosT-50CM3 throttle with the December 2026 IDs in 32-button mode:
each DeviceIndex is one part of the split templates (32B0, 32B1, 32B2)."""
import unittest

from scripts import parser
from scripts.models import Errors

PART = 'VPC-MongoosT-50CM3-Throttle-32B'


def binds(*slots):
    """slots: (control, device, index, key)"""
    rows = [f'<{c}><Primary Device="{d}" DeviceIndex="{i}" Key="{k}" /></{c}>'
            for c, d, i, k in slots]
    return '<Root>' + ''.join(rows) + '</Root>'


def devices(xml):
    _physical, _modifiers, found = parser.parseBindings(
        'cm3-test', xml, list(parser.ALL_DISPLAY_GROUPS), Errors())
    return set(found)


class Cm3SplitTest(unittest.TestCase):
    def test_the_index_with_the_axes_is_the_second_part(self):
        # CMDR Mudd's card (custom-4-2-3sdu): axes on index 1, buttons on 0
        found = devices(binds(
            ('LandingGearToggle', '33448194', 0, 'Joy_30'),
            ('ThrottleAxis', '33448194', 1, 'Joy_RXAxis'),
            ('Supercruise', '33448194', 1, 'Joy_32'),
        ))
        self.assertEqual(found, {PART + '0::0', PART + '1::0'})

    def test_axes_on_the_first_index_swap_the_parts(self):
        found = devices(binds(
            ('ThrottleAxis', '33440194', 0, 'Joy_RXAxis'),
            ('Supercruise', '33440194', 1, 'Joy_5'),
            ('GalaxyMapOpen', '33440194', 2, 'Joy_3'),
        ))
        self.assertEqual(found, {PART + '1::0', PART + '0::0', PART + '2::0'})
        split = parser._cm3SplitDevices(parser.etree.fromstring(binds(
            ('ThrottleAxis', '33440194', 0, 'Joy_RXAxis'),
            ('Supercruise', '33440194', 1, 'Joy_5'),
            ('GalaxyMapOpen', '33440194', 2, 'Joy_3'),
        ).encode()))
        self.assertEqual(split['33440194'], {'0': PART + '1', '1': PART + '0', '2': PART + '2'})

    def test_one_index_is_the_standard_card(self):
        found = devices(binds(
            ('ThrottleAxis', '33448194', 0, 'Joy_RXAxis'),
            ('Supercruise', '33448194', 0, 'Joy_64'),
        ))
        self.assertEqual(found, {'33448194::0'})

    def test_other_controllers_are_untouched(self):
        found = devices(binds(
            ('ThrottleAxis', '33448197', 0, 'Joy_RXAxis'),
            ('Supercruise', '334401F8', 1, 'Joy_5'),
        ))
        self.assertEqual(found, {'33448197::0', '334401F8::1'})


if __name__ == '__main__':
    unittest.main()

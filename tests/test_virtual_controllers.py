"""VKB S-TECS in "virtual controllers" mode: the split devices are merged back
onto DeviceIndex 0 with the physical button numbers."""
import unittest

from scripts import parser
from scripts.models import Errors


def binds(*slots):
    """slots: (control, device, index, key[, modifier (device, index, key)])"""
    rows = []
    for control, device, index, key, *mod in slots:
        inner = ''
        if mod:
            md, mi, mk = mod[0]
            inner = f'<Modifier Device="{md}" DeviceIndex="{mi}" Key="{mk}" />'
        rows.append(f'<{control}><Primary Device="{device}" DeviceIndex="{index}" Key="{key}">{inner}</Primary></{control}>')
    return '<Root>' + ''.join(rows) + '</Root>'


def parse(xml):
    physical, modifiers, devices = parser.parseBindings('vc-test', xml, list(parser.ALL_DISPLAY_GROUPS), Errors())
    return physical, modifiers, devices


class VirtualControllerTest(unittest.TestCase):
    def test_second_controller_continues_the_numbering(self):
        physical, _m, devices = parse(binds(
            ('ThrottleAxis', '231D012D', 0, 'Joy_XAxis'),
            ('ToggleFlightAssist', '231D012D', 0, 'Joy_10'),
            ('ShipSpotLightToggle', '231D012D', 1, 'Joy_3'),    # A1 = 35
            ('NightVisionToggle', '231D012D', 2, 'Joy_1'),      # 65
        ))
        self.assertEqual(set(devices), {'231D012D::0'})
        keys = {k for k in physical if k.startswith('231D012D')}
        self.assertEqual(keys, {'231D012D::0::Joy_XAxis', '231D012D::0::Joy_10',
                                '231D012D::0::Joy_35', '231D012D::0::Joy_65'})

    def test_first_controller_is_the_one_with_the_axes(self):
        physical, _m, devices = parse(binds(
            ('UseBoostJuice', '231D012E', 0, 'Joy_5'),          # leftover, kept
            ('ThrottleAxis', '231D012E', 1, 'Joy_XAxis'),
            ('YawAxisRaw', '231D012E', 1, 'Joy_ZAxis'),
            ('ToggleFlightAssist', '231D012E', 1, 'Joy_10'),
            ('LandingGearToggle', '231D012E', 2, 'Joy_7'),      # VC2 -> 39
        ))
        self.assertEqual(set(devices), {'231D012E::0'})
        keys = {k for k in physical if k.startswith('231D012E')}
        self.assertEqual(keys, {'231D012E::0::Joy_5', '231D012E::0::Joy_XAxis', '231D012E::0::Joy_ZAxis',
                                '231D012E::0::Joy_10', '231D012E::0::Joy_39'})

    def test_modifiers_follow_the_same_numbering(self):
        physical, modifiers, _d = parse(binds(
            ('ThrottleAxis', '231D012C', 0, 'Joy_XAxis'),
            ('FocusCommsPanel', '231D012C', 1, 'Joy_6', ('231D012C', 1, 'Joy_2')),
        ))
        self.assertIn('231D012C::0::Joy_34', modifiers)
        self.assertNotIn('231D012C::1::Joy_2', modifiers)
        self.assertIn('231D012C::0::Joy_38', physical)

    def test_single_device_and_other_hardware_untouched(self):
        physical, _m, devices = parse(binds(
            ('ToggleFlightAssist', '231D012D', 0, 'Joy_45'),
            ('ThrottleAxis', '231D0200', 1, 'Joy_XAxis'),
            ('LandingGearToggle', '231D0200', 1, 'Joy_3'),
        ))
        self.assertIn('231D012D::0::Joy_45', physical)
        self.assertIn('231D0200::1::Joy_3', physical)
        self.assertIn('231D0200::1', devices)

    def test_same_controller_under_another_index_folds_back(self):
        # vkbsetup-4-2-6egq: index 2 is the second virtual controller again
        # (a later session); 64 + 30 would pass the Standard's button 66.
        from lxml import etree
        tree = etree.fromstring(binds(
            ('ThrottleAxis', '231D012D', 0, 'Joy_XAxis'),
            ('FocusCommsPanel_Buggy', '231D012D', 1, 'Joy_1'),
            ('FocusCommsPanel', '231D012D', 2, 'Joy_1'),
            ('ToggleCargoScoop', '231D012D', 2, 'Joy_30'),
            ('ShipSpotLightToggle', '231D012E', 0, 'Joy_XAxis'),
            ('NightVisionToggle', '231D012E', 2, 'Joy_2'),       # a real third controller
        ).encode())
        parser._mergeVirtualControllers(tree, {'231D012D': 66, '231D012E': 81})
        got = {(p.getparent().tag, p.get('DeviceIndex'), p.get('Key')) for p in tree.iter('Primary')}
        self.assertIn(('FocusCommsPanel_Buggy', '0', 'Joy_33'), got)
        self.assertIn(('FocusCommsPanel', '0', 'Joy_33'), got)
        self.assertIn(('ToggleCargoScoop', '0', 'Joy_62'), got)
        self.assertIn(('NightVisionToggle', '0', 'Joy_66'), got)

    def test_numbers_above_32_on_a_controller_are_already_physical(self):
        physical, _m, _d = parse(binds(
            ('ThrottleAxis', '231D012D', 0, 'Joy_XAxis'),
            ('ToggleCargoScoop', '231D012D', 0, 'Joy_53'),
            ('Supercruise', '231D012D', 1, 'Joy_15'),
        ))
        self.assertIn('231D012D::0::Joy_53', physical)
        self.assertIn('231D012D::0::Joy_47', physical)


if __name__ == '__main__':
    unittest.main()

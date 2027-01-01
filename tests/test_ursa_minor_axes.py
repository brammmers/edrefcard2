"""The URSA MINOR Fighter cards show the axes the stick really has (WINCTRL's drawing):
X left/right, Y up/down, Z twist, RX and RY on the mini-stick."""
import unittest

from scripts import bindingsData

LEFT, RIGHT = '4098BC29', '4098BC2A'


class UrsaMinorAxesTests(unittest.TestCase):
    def test_each_axis_is_in_the_box_of_its_glyph(self):
        # order of the boxes under the glyphs, left to right
        right = sorted(('Joy_XAxis', 'Joy_YAxis', 'Joy_ZAxis'), key=lambda k: bindingsData.hotasDetails[RIGHT][k]['x'])
        self.assertEqual(right, ['Joy_XAxis', 'Joy_YAxis', 'Joy_ZAxis'])    # left/right, up/down, twist
        left = sorted(('Joy_XAxis', 'Joy_YAxis', 'Joy_ZAxis'), key=lambda k: bindingsData.hotasDetails[LEFT][k]['x'])
        self.assertEqual(left, ['Joy_ZAxis', 'Joy_YAxis', 'Joy_XAxis'])     # twist, up/down, left/right

    def test_every_axis_has_its_own_box(self):
        for device in (LEFT, RIGHT):
            boxes = bindingsData.hotasDetails[device]
            places = [(boxes[k]['x'], boxes[k]['y']) for k in boxes if k.startswith('Joy_')]
            self.assertEqual(len(places), len(set(places)), device)
            for axis in ('X', 'Y', 'Z', 'RX', 'RY', 'RZ', 'U'):
                self.assertIn(f'Joy_{axis}Axis', boxes)


if __name__ == '__main__':
    unittest.main()

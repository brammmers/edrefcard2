"""Boxes the artwork leaves out (bindingsData.extraBoxes): drawn only when they are used, on a blank spot."""
from pathlib import Path
import unittest

from scripts import bindingsData, renderer

RES = Path(renderer.__file__).resolve().parents[1] / 'res'


def keys(*specs):
    return {f'{d}::{i}::{k}': {'Device': d, 'DeviceIndex': i, 'Key': k, 'Binds': {}} for d, i, k in specs}


class ExtraBoxTests(unittest.TestCase):
    def shown(self, bound, devices=('T16000MFCS', 'T16000MTHROTTLE'), index=0):
        return [box.get('title') for box in renderer._boundExtraBoxes(bound, devices, index)]

    def test_only_the_cards_that_bind_them(self):
        self.assertEqual(self.shown(keys(('T16000MTHROTTLE', '0', 'Joy_ZAxis'))), [])
        self.assertEqual(self.shown(keys(('T16000MTHROTTLE', '0', 'Joy_VAxis'))), ['Rudder pedals'])
        self.assertEqual(self.shown(keys(('T16000MTHROTTLE', 1, 'Joy_VAxis'))), [])       # another card
        self.assertEqual(self.shown(keys(('T16000MFCS', '0', 'Joy_VAxis'))), [])          # the stick
        self.assertEqual(self.shown(keys(('T16000MTHROTTLE', '0', 'Joy_VAxis')), ('T16000M',)), [])

    def test_every_input_has_a_place_inside_its_frame(self):
        for device, boxes in bindingsData.extraBoxes.items():
            for box in boxes:
                for key, _symbol in box['rows']:
                    detail = bindingsData.hotasDetails[device][key]
                    self.assertGreaterEqual(detail['x'], box['x'] + 60)
                    self.assertLess(detail['x'] + detail['width'], box['x'] + box['width'])
                    self.assertLessEqual(detail['y'] + 56, box['y'] + 16 + 56 * len(box['rows']))

    def test_the_frames_cover_a_blank_part_of_the_artwork(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest('Pillow required')
        templates = {device: info['Template'] for info in bindingsData.supportedDevices.values()
                     for device in info['HandledDevices']}
        for device, boxes in bindingsData.extraBoxes.items():
            with Image.open(RES / f'{templates[device]}.jpg') as image:
                for box in boxes:
                    top = box['y'] - (60 if box.get('title') else 8)
                    area = image.convert('L').crop((box['x'] - 8, top, box['x'] + box['width'] + 8,
                                                    box['y'] + 24 + 56 * len(box['rows'])))
                    self.assertGreater(area.getextrema()[0], 235, device)


if __name__ == '__main__':
    unittest.main()

"""Hooks of the shared engine for a site built on this one (screfcard).

Each one is off by default: EDRefCard draws and translates exactly as before.
"""
import inspect
import tempfile
import unittest
from pathlib import Path

import i18n
import web
from scripts import renderer


def _key(device, index, key, binds):
    return {'Device': device, 'DeviceIndex': str(index), 'Key': key, 'Binds': binds}


def _control(name, group, order):
    return {'Name': name, 'Group': group, 'Order': order, 'Type': 'Digital'}


class DefaultsTests(unittest.TestCase):
    def test_every_hook_is_off(self):
        self.assertEqual(renderer.TEMPLATE_OVERRIDES, [])
        # Off in the engine itself; EDRefCard's app.py names its game (tests/test_site_identity.py),
        # and the module may already have been set by a test that imported the app.
        self.assertIn('\nCARD_GAME_LABEL = None\n', inspect.getsource(renderer))
        self.assertIsNone(renderer.LEGEND_GROUPS)
        self.assertIsNone(renderer.LEGEND_CATEGORIES)
        self.assertEqual(i18n.OVERLAYS, [])


class GameOnCardTests(unittest.TestCase):
    def test_address_line(self):
        saved = renderer.CARD_GAME_LABEL
        try:
            renderer.CARD_GAME_LABEL = None
            self.assertEqual(renderer.cardUrlLine('https://x/binds/a'), 'https://x/binds/a')
            renderer.CARD_GAME_LABEL = 'Elite: Dangerous'
            self.assertEqual(renderer.cardUrlLine('https://x/binds/a'),
                             'Elite: Dangerous · https://x/binds/a')
            # A template whose baked title already names that game: the address alone.
            self.assertEqual(renderer.cardUrlLine('https://x/binds/a', baked_title=True),
                             'https://x/binds/a')
            # Another game (screfcard rewrites those titles without Elite's name): named.
            renderer.CARD_GAME_LABEL = 'Star Citizen'
            self.assertEqual(renderer.cardUrlLine('https://x/binds/a', baked_title=True),
                             'Star Citizen · https://x/binds/a')
        finally:
            renderer.CARD_GAME_LABEL = saved

    def test_every_kind_of_card_writes_it(self):
        for function in (renderer.writeUrlToDrawing, renderer.createKeyboardLayoutImage,
                         renderer.createDataDrivenImage):
            self.assertIn('cardUrlLine(', inspect.getsource(function), function.__name__)
        self.assertNotIn('body=config.refcardURL()', inspect.getsource(renderer))


class TemplateOverrideTests(unittest.TestCase):
    def test_every_card_drawn_on_a_template_asks_the_overrides(self):
        for function in (renderer.createKeyboardImage, renderer.createKeyboardLayoutImage,
                         renderer.createHOTASImage):
            self.assertIn('_template_override(', inspect.getsource(function), function.__name__)

    def test_folder_then_function(self):
        saved = list(renderer.TEMPLATE_OVERRIDES)
        try:
            with tempfile.TemporaryDirectory() as folder:
                (Path(folder) / 'a.jpg').write_bytes(b'x')
                renderer.TEMPLATE_OVERRIDES[:] = [folder]
                self.assertEqual(renderer._template_override('a.jpg'), str(Path(folder) / 'a.jpg'))
                self.assertIsNone(renderer._template_override('b.jpg'))
            renderer.TEMPLATE_OVERRIDES[:] = [lambda name: '/x/' + name if name == 'a.jpg' else None]
            self.assertEqual(renderer._template_override('a.jpg'), '/x/a.jpg')
            self.assertIsNone(renderer._template_override('b.jpg'))
        finally:
            renderer.TEMPLATE_OVERRIDES[:] = saved

    def test_a_broken_override_keeps_the_original(self):
        def broken(name):
            raise ValueError('boom')
        saved = list(renderer.TEMPLATE_OVERRIDES)
        try:
            renderer.TEMPLATE_OVERRIDES[:] = [broken]
            self.assertIsNone(renderer._template_override('a.jpg'))
        finally:
            renderer.TEMPLATE_OVERRIDES[:] = saved


class LegendTests(unittest.TestCase):
    def test_visual_keyboard_reads_the_lists(self):
        source = inspect.getsource(renderer._writeKeyboardLayout)
        self.assertIn('LEGEND_GROUPS', source)
        self.assertIn('LEGEND_CATEGORIES', source)


class InputLabelTests(unittest.TestCase):
    def test_labels(self):
        self.assertEqual(renderer.inputLabel('Joy_5'), 'Button 5')
        self.assertEqual(renderer.inputLabel('Joy_RZAxis'), 'Z rotation')
        self.assertEqual(renderer.inputLabel('Joy_UAxis'), 'Slider 1')
        self.assertEqual(renderer.inputLabel('Joy_POV1Up'), 'Hat 1 up')
        self.assertEqual(renderer.inputLabel('Neg_Joy_XAxis'), 'X axis -')
        self.assertEqual(renderer.inputLabel('Text_Mouse wheel up'), 'Mouse wheel up')
        self.assertEqual(renderer.inputLabel('Key_A'), 'A')


class DeviceListTests(unittest.TestCase):
    def setUp(self):
        boost = _control('Afterburner', 'Flight', 2)
        fire = _control('Fire group 1', 'Weapons', 1)
        self.keys = {
            '1234BEAD::0::Joy_5': _key('1234BEAD', 0, 'Joy_5', {'Unmodified': {'Controls': {'a': boost}}}),
            '1234BEAD::0::Joy_7': _key('1234BEAD', 0, 'Joy_7', {'Unmodified': {'Controls': {'a': boost}}}),
            '1234BEAD::1::Joy_1': _key('1234BEAD', 1, 'Joy_1', {'Unmodified': {'Controls': {'f': fire}}}),
        }

    def test_one_line_per_input_of_an_action(self):
        entries = renderer.deviceListEntries(self.keys, {}, '1234BEAD', '0', ['Flight', 'Weapons'])
        self.assertEqual([text for text, *_ in entries],
                         ['Flight', 'Button 5', 'Afterburner', 'Button 7', 'Afterburner'])

    def test_each_instance_has_its_own_card(self):
        entries = renderer.deviceListEntries(self.keys, {}, '1234BEAD', '1', ['Flight', 'Weapons'])
        self.assertEqual([text for text, *_ in entries], ['Weapons', 'Button 1', 'Fire group 1'])

    def test_groups_left_out_are_not_listed(self):
        self.assertEqual(renderer.deviceListEntries(self.keys, {}, '1234BEAD', '1', ['Flight']), [])

    def test_a_short_list_is_cut_below_its_last_line(self):
        from PIL import Image, ImageDraw
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'card.jpg'
            img = Image.new('RGB', (3840, 2160), 'white')
            ImageDraw.Draw(img).rectangle((30, 40, 900, 900), fill='black')
            img.save(path)
            renderer._cropToContent(path)
            width, height = Image.open(path).size
            self.assertEqual(width, 3840)
            self.assertAlmostEqual(height, 980, delta=4)   # JPEG blurs the edge by a pixel

    def test_a_full_card_keeps_its_size(self):
        from PIL import Image, ImageDraw
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'card.jpg'
            img = Image.new('RGB', (3840, 2160), 'white')
            ImageDraw.Draw(img).rectangle((30, 40, 900, 2150), fill='black')
            img.save(path)
            renderer._cropToContent(path)
            self.assertEqual(Image.open(path).size, (3840, 2160))


class OverlayTests(unittest.TestCase):
    def test_an_overlay_wins_and_keeps_the_rest(self):
        main = i18n._catalog('fr').gettext('Contact')
        saved = list(i18n.OVERLAYS)
        try:
            with tempfile.TemporaryDirectory() as folder:
                Path(folder, 'fr.po').write_text(
                    'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n\n'
                    'msgid "Weapons"\nmsgstr "Armement"\n', encoding='utf-8')
                Path(folder, 'en.po').write_text(
                    'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n\n'
                    'msgid "Weapons"\nmsgstr "Guns"\n', encoding='utf-8')
                i18n.OVERLAYS[:] = [folder]
                i18n._catalog.cache_clear()
                self.assertEqual(i18n._catalog('fr').gettext('Weapons'), 'Armement')
                self.assertEqual(i18n._catalog('fr').gettext('Contact'), main)
                self.assertEqual(i18n._catalog('en').gettext('Weapons'), 'Guns')
        finally:
            i18n.OVERLAYS[:] = saved
            i18n._catalog.cache_clear()


class EmptyFileTests(unittest.TestCase):
    def test_a_visual_keyboard_alone_is_not_an_empty_file(self):
        source = inspect.getsource(web.generate)
        condition = source[:source.index('does not have any bindings')].rsplit('if ', 1)[1]
        self.assertIn('not keyboard_layout_image', condition)


if __name__ == '__main__':
    unittest.main()

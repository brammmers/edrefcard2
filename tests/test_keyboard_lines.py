"""Every bound key keeps its line on the text keyboard card, and labels carry no stray space."""
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest import mock

from scripts import renderer
from scripts.controlsData import controls
from scripts.models import Config, Errors
from scripts.parser import parseBindings

LABELS = Path(renderer.__file__).parent / 'card_labels'


class Anything:
    """Stands for an image, a drawing or a font."""
    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def draw(self, image):
        pass

    def save(self, filename):
        pass


class KeyboardLinesTests(unittest.TestCase):
    def lines(self, body, groups):
        keys, modifiers, _devices = parseBindings('probe', f'<Root PresetName="x">{body}</Root>', groups, Errors())
        written = []
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(Config, '_configs_path', Path(folder)), \
                mock.patch.multiple(renderer, Image=Anything, Drawing=Anything, Color=Anything,
                                    writeUrlToDrawing=mock.DEFAULT, getFontPath=mock.DEFAULT,
                                    _init_styles=mock.DEFAULT, _keyboardFonts=lambda size: (None, None),
                                    _fitKeyboardFontSize=lambda *a: 40,
                                    writeEntries=lambda c, i, entries, *a, **k: written.extend(entries)):
            created = []
            renderer.appendKeyboardImage(created, keys, modifiers, groups, 'probe', True)
        rows, row = [], []
        for text, is_title, _surround, new_line in written:
            if is_title:
                continue
            row.append(text)
            if new_line:
                rows.append(tuple(row))
                row = []
        return rows

    def test_a_command_on_two_keys_shows_both(self):
        rows = self.lines('<LandingGearToggle><Primary Device="Keyboard" Key="Key_L"/>'
                          '<Secondary Device="Keyboard" Key="Key_K"/></LandingGearToggle>', ['Ship'])
        self.assertEqual(sorted(row[0] for row in rows), ['K', 'L'])

    def test_a_key_with_and_without_modifier_shows_both(self):
        rows = self.lines('<LandingGearToggle><Primary Device="Keyboard" Key="Key_L"/>'
                          '<Secondary Device="Keyboard" Key="Key_L"><Modifier Device="Keyboard" '
                          'Key="Key_LeftShift"/></Secondary></LandingGearToggle>', ['Ship'])
        self.assertEqual(sorted(len(row) for row in rows), [2, 3])

    def test_the_same_key_for_two_commands_of_one_label_is_written_once(self):
        name = 'Same label'
        with mock.patch.dict(controls, {key: {**controls['LandingGearToggle'], 'Name': name}
                                        for key in ('ProbeA', 'ProbeB')}):
            rows = self.lines(''.join(f'<{c}><Primary Device="Keyboard" Key="Key_J"/></{c}>'
                                      for c in ('ProbeA', 'ProbeB')), ['Ship'])
        self.assertEqual(rows, [('J', name)])


class LabelTests(unittest.TestCase):
    def test_no_label_starts_or_ends_with_a_space(self):
        self.assertEqual([c['Name'] for c in controls.values() if c['Name'] != ' '.join(c['Name'].split())], [])
        for path in LABELS.glob('*.json'):
            def strings(node):
                if isinstance(node, dict):
                    for key, value in node.items():
                        yield key
                        yield from strings(value)
                elif isinstance(node, str):
                    yield node
            labels = json.loads(path.read_text(encoding='utf-8'))
            bad = [s for s in strings(labels) if s in {c['Name'] + ' ' for c in controls.values()}
                   or s.startswith('FSS') and s != s.strip()]
            self.assertEqual(bad, [], path.name)

    def test_a_label_ending_with_a_space_never_measures_an_empty_line(self):
        measured, drawn = [], []

        def metrics(image, text, multiline=False):
            measured.append(text)
            return SimpleNamespace(text_width=10, text_height=10, ascender=8)
        context = SimpleNamespace(get_font_metrics=metrics, text=lambda x, y, body: drawn.append(body))
        renderer._writeCenteredWrapableText(context, None, 0, 0, 100, 60, 'FSS Pitch ')
        renderer._writeCenteredWrapableText(context, None, 0, 0, 100, 60, ' ')
        self.assertNotIn('', measured)
        self.assertEqual(drawn, ['FSS', 'Pitch'])


if __name__ == '__main__':
    unittest.main()

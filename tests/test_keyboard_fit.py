"""The text keyboard card shrinks its font until every column fits (issue #42)."""
import unittest
from types import SimpleNamespace
from unittest import mock

from scripts import renderer


class FakeContext:
    """Measures text as 0.6 x font size per character, like a real font roughly."""

    def __init__(self):
        self.drawn = []

    def push(self):
        pass

    def pop(self):
        pass

    def text(self, x, y, body):
        self.drawn.append(body)

    def rectangle(self, **kwargs):
        self.drawn.append('box')

    def get_font_metrics(self, img, text, multiline=False):
        size = self.font_size
        return SimpleNamespace(text_width=len(text) * size * 0.6,
                               text_height=size * 1.2, ascender=size)


def fake_font(path, antialias=True, size=0):
    return SimpleNamespace(path=path, size=size)


def entries(count):
    result = [('Ship', True, False, True)]
    for i in range(count):
        result.append(('Left Ctrl', False, True, False))
        result.append((f'K{i}', False, True, False))
        result.append((f'Some control name {i}', False, False, True))
    return result


@mock.patch.object(renderer, 'Font', fake_font)
@mock.patch.object(renderer, 'Color', lambda name: name)
class KeyboardFitTests(unittest.TestCase):
    def measure(self, items, size, scale=1.0):
        state = renderer._keyboardScreenState(scale)
        (font, title) = renderer._keyboardFonts(size)
        context = FakeContext()
        for text, is_title, surround, new_line in items:
            renderer.writeText(context, None, text, state, title if is_title else font,
                               surround, new_line, draw=False)
        return state['rightEdge'], context.drawn

    def test_few_keys_keep_the_requested_size(self):
        self.assertEqual(renderer._fitKeyboardFontSize(FakeContext(), None, entries(20), 40), 40)

    def test_many_keys_shrink_until_the_columns_fit(self):
        items = entries(200)
        self.assertGreater(self.measure(items, 24)[0], renderer.CARD_WIDTH)
        size = renderer._fitKeyboardFontSize(FakeContext(), None, items, 24)
        self.assertLess(size, 24)
        self.assertGreaterEqual(size, renderer.KEYBOARD_MIN_FONT_SIZE)
        edge = self.measure(items, size, size / 24)[0]
        self.assertLessEqual(edge, renderer.CARD_WIDTH - renderer.KEYBOARD_RIGHT_MARGIN)

    def test_spacing_shrinks_with_the_font(self):
        # Without shrinking the gaps, 300 lines would not fit even at the
        # minimum size; with them, they fit above it.
        items = entries(300)
        self.assertGreater(self.measure(items, renderer.KEYBOARD_MIN_FONT_SIZE)[0],
                           renderer.CARD_WIDTH)
        size = renderer._fitKeyboardFontSize(FakeContext(), None, items, 24)
        self.assertGreater(size, renderer.KEYBOARD_MIN_FONT_SIZE)

    def test_a_card_that_fits_keeps_the_original_spacing(self):
        state = renderer._keyboardScreenState()
        font = SimpleNamespace(path='f', size=40)
        renderer.writeText(FakeContext(), None, 'Boost', state, font, False, True, draw=False)
        # 5 chars x 24 px = 120, rounded up as before: int((120 + 72) / 48) * 48
        self.assertEqual(state['maxWidth'], 192)
        self.assertEqual(state['currentY'], 320 + int(40 * 1.2 + 32))

    def test_never_below_the_minimum_size(self):
        size = renderer._fitKeyboardFontSize(FakeContext(), None, entries(5000), 24)
        self.assertEqual(size, renderer.KEYBOARD_MIN_FONT_SIZE)

    def placed(self, items, size=40):
        """{text: (x, y)} of each entry written by writeEntries."""
        positions = {}

        class Recording(FakeContext):
            def text(self, x, y, body):
                positions[body] = (x, y)

        (font, title) = renderer._keyboardFonts(size)
        renderer.writeEntries(Recording(), None, items, renderer._keyboardScreenState(), font, title)
        return positions

    @staticmethod
    def column(title, lines, other, more):
        """A group title, then lines of one text each, then a second group."""
        items = [(title, True, False, True)]
        items += [(f'{title} line {i}', False, False, True) for i in range(lines)]
        items.append((other, True, False, True))
        items += [(f'{other} line {i}', False, False, True) for i in range(more)]
        return items

    def test_a_group_title_never_stays_alone_at_the_bottom_of_a_column(self):
        # At 40 px a title takes 128 px and a line 80 px from y = 320: after
        # 19 lines the second title would still fit (2096 + 128 <= 2160),
        # its first line no longer would.
        at = self.placed(self.column('Flight', 19, 'Power', 2))
        self.assertGreater(at['Power'][0], at['Flight'][0])
        self.assertEqual(at['Power'][1], at['Flight'][1])
        self.assertEqual(at['Power line 0'][0], at['Power'][0])

    def test_a_group_title_with_room_for_its_first_line_stays(self):
        at = self.placed(self.column('Flight', 18, 'Power', 2))
        self.assertEqual(at['Power'][0], at['Flight'][0])
        self.assertEqual(at['Power line 0'][0], at['Flight'][0])

    def test_measuring_draws_nothing(self):
        self.assertEqual(self.measure(entries(10), 24)[1], [])


if __name__ == '__main__':
    unittest.main()

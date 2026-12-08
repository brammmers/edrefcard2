"""A narrow key with many bindings or modifiers must not break the keyboard card.

Wand refuses rectangles of zero or negative size; the whole card used to fail
with "width must be positive, not -15" (vkb-4-2-epe5 and four older cards)."""
import unittest
from types import SimpleNamespace
from unittest import mock

from scripts import renderer


class FakeContext:
    def __init__(self):
        self.boxes = []

    def rectangle(self, left, top, width, height, radius=0):
        self.boxes.append((width, height))

    def text(self, x, y, body):
        pass

    def get_font_metrics(self, img, text, multiline=False):
        return SimpleNamespace(text_width=len(text) * 6, text_height=12, ascender=10)


def band(strips):
    return {'Label': 'Fire group', 'Color': 'Red', 'StripColors': ['Blue'] * strips, 'Hold': False}


class FaceBandTests(unittest.TestCase):
    def draw(self, bands, width=75, height=60):
        context = FakeContext()
        with mock.patch.object(renderer, 'Color', lambda name: name), \
                mock.patch.object(renderer, '_contrastColor', lambda color: 'Black'):
            renderer._drawFaceBands(context, None, bands, 0, width, 0, height)
        return context.boxes

    def test_modifier_strips_never_overflow_a_narrow_key(self):
        boxes = self.draw({'k::Ship::Keyboard::0::Mod': band(3)})
        self.assertTrue(all(w > 0 and h > 0 for w, h in boxes), boxes)
        self.assertLessEqual(sum(w for w, _ in boxes), 75)

    def test_many_bindings_on_a_short_key_keep_a_positive_height(self):
        bands = {f'k{i}::Ship::Unmodified': band(0) for i in range(40)}
        boxes = self.draw(bands, height=60)
        self.assertTrue(all(w > 0 and h > 0 for w, h in boxes), boxes)

    def test_wide_keys_keep_the_usual_strip_width(self):
        boxes = self.draw({'k::Ship::Keyboard::0::Mod': band(2)}, width=200)
        self.assertEqual([w for w, _ in boxes], [30, 30, 140])


class KeyboardOnlyCardTests(unittest.TestCase):
    def test_the_visual_keyboard_shows_without_any_controller_card(self):
        """stecs-alt-1-4-2-n2n0: only the keyboard was drawn and the page showed nothing."""
        import re
        from pathlib import Path
        template = (Path(renderer.__file__).resolve().parents[1] / 'templates' / 'refcard.html'
                    ).read_text('utf-8')
        opening = template.index("{% if keyboard_layout_image %}\n        <img")
        blocks = [m for m in re.finditer(r'{% if created_images or data_driven_images[^%]*%}', template)
                  if m.start() < opening]
        self.assertIn('keyboard_layout_image', blocks[-1].group(0))


if __name__ == '__main__':
    unittest.main()

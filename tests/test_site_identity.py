"""EDRefCard names its game on the cards and has its own favicon.
Run without web dependencies: python -m unittest discover -s tests -v."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WWW = ROOT / 'www'


class GameOnCardsTests(unittest.TestCase):
    def test_the_site_names_elite_dangerous_on_its_cards(self):
        app = (WWW / 'app.py').read_text(encoding='utf-8')
        self.assertRegex(app, r"\.CARD_GAME_LABEL = 'Elite: Dangerous'")

    def test_template_cards_do_not_name_it_twice(self):
        renderer = (WWW / 'scripts/renderer.py').read_text(encoding='utf-8')
        self.assertIn("TEMPLATE_TITLE_GAME = 'Elite: Dangerous'", renderer)
        # keyboard, legacy controller and visual keyboard cards draw on a titled template
        self.assertEqual(renderer.count('writeUrlToDrawing(config, context, public, source, baked_title=True)'), 2)
        self.assertIn('cardUrlLine(config.refcardURL(), baked_title=True)', renderer)

    def test_the_render_cache_follows_the_game_label(self):
        web = (WWW / 'web.py').read_text(encoding='utf-8')
        body = web[web.index('def _render_signature'):web.index('def _load_render_cache')]
        self.assertIn('CARD_GAME_LABEL', body)


class FaviconTests(unittest.TestCase):
    def test_favicon_is_a_real_icon(self):
        data = (WWW / 'favicon.ico').read_bytes()
        self.assertGreater(len(data), 1000)
        self.assertEqual(data[:4], b'\x00\x00\x01\x00')   # ICO header
        self.assertTrue((WWW / 'static/images/ed-mark-180.png').is_file())
        web = (WWW / 'web.py').read_text(encoding='utf-8')
        self.assertIn("@web_bp.route('/apple-touch-icon.png')", web)

    def test_every_page_head_declares_the_icons(self):
        for path in ('templates/base.html', 'templates/maintenance.html',
                     'admin/templates/admin/admin_base.html', 'admin/templates/admin/login.html',
                     'admin/templates/admin/mapping_editor.html'):
            head = (WWW / path).read_text(encoding='utf-8').split('</head>')[0]
            with self.subTest(path=path):
                self.assertIn('rel="icon" href="/favicon.ico"', head)
                self.assertIn('rel="apple-touch-icon" href="/apple-touch-icon.png"', head)


if __name__ == '__main__':
    unittest.main()

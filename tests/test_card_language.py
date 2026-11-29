"""Language of the card images: labels, storage per language, choice of the visitor."""
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask, g

import i18n
from scripts import card_language
from scripts.bindingsData import keymap
from scripts.controlsData import controls
from scripts.models import CardLanguageConfig, Config

WWW = Path(i18n.__file__).parent
ON = {'I18N_LANGUAGES': 'en,de,fr'}
LANGS = ('de', 'fr')


def table(lang):
    return json.loads((card_language.LABELS_DIR / f'{lang}.json').read_text('utf-8'))


class LabelTableTests(unittest.TestCase):
    def test_both_languages_are_available(self):
        self.assertEqual(card_language.available(), ['en', 'de', 'fr'])

    def test_every_command_label_and_group_is_translated(self):
        names = {c['Name'] for c in controls.values()}
        groups = {c['Group'] for c in controls.values()} | {'General', 'Modifier'}
        for lang in LANGS:
            data = table(lang)
            with self.subTest(lang=lang):
                self.assertEqual(sorted(names - set(data['labels'])), [])
                self.assertEqual(sorted(groups - set(data['groups'])), [])
                self.assertTrue(all(v.strip() for v in data['labels'].values()))

    def test_key_names_and_fixed_words_are_translated(self):
        worded = {v for v in keymap.values() if isinstance(v, str) and re.search('[a-z]{2}', v)
                  and not v.startswith('Num ')}
        fixed = {'Modifier %s', 'Modifier-%s', 'Legend', 'Modified', 'Hold', 'No keycaps for: '}
        for lang in LANGS:
            data = table(lang)
            with self.subTest(lang=lang):
                self.assertEqual(sorted(worded - set(data['keys'])), [])
                self.assertEqual(sorted(fixed - set(data['fixed'])), [])
                self.assertIn('%s', data['fixed']['Modifier %s'])

    def test_labels_stay_short(self):
        # Measured on 245 real configurations (docs, lot 2): German and French
        # labels fit the boxes at this length. A much longer label shrinks a
        # whole box, or can make it impossible to draw.
        for lang in LANGS:
            for english, translated in table(lang)['labels'].items():
                with self.subTest(lang=lang, label=english):
                    self.assertLessEqual(len(translated), len(english) + 12)

    def test_no_dashes_in_card_text(self):
        for lang in LANGS:
            text = (card_language.LABELS_DIR / f'{lang}.json').read_text('utf-8')
            self.assertNotIn('—', text)
            self.assertNotIn('–', text)


class CardLanguageTests(unittest.TestCase):
    def test_english_by_default_and_outside_the_block(self):
        control = controls['LandingGearToggle']
        self.assertEqual(card_language.label(control), 'Landing Gear')
        with card_language.use('de'):
            self.assertEqual(card_language.label(control), 'Fahrwerk')
            self.assertEqual(card_language.modifier(3), 'Modifikator 3')
            self.assertEqual(card_language.group('Ship'), 'Schiff')
            self.assertEqual(card_language.key('Left Alt'), 'Alt links')
        self.assertEqual(card_language.label(control), 'Landing Gear')

    def test_unknown_language_and_unknown_text_stay_english(self):
        with card_language.use('xx'):
            self.assertEqual(card_language.current(), 'en')
        with card_language.use('fr'):
            self.assertEqual(card_language.key('F7'), 'F7')
            self.assertEqual(card_language.label({'Name': 'SomeNewControl'}), 'SomeNewControl')

    def test_internal_names_are_never_changed(self):
        before = {k: (c['Name'], c['Group']) for k, c in controls.items()}
        with card_language.use('fr'):
            for control in controls.values():
                card_language.label(control)
        self.assertEqual({k: (c['Name'], c['Group']) for k, c in controls.items()}, before)

    def test_renderer_draws_no_raw_control_name(self):
        # every text drawn on a card goes through card_language; the only raw
        # names left are the internal key and the English site notices
        source = (WWW / 'scripts' / 'renderer.py').read_text('utf-8')
        raw = re.findall(r".*control(?:\.get\('Name'|\['Name'\]).*", source)
        self.assertEqual(len(raw), 3, raw)
        self.assertNotIn("'Modifier %s' %", source)


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.previous = Config._configs_path
        Config.setConfigsPath(self.temp.name)
        self.folder = Path(self.temp.name).resolve() / 'cu'
        (self.folder / 'de').mkdir(parents=True)
        for name in ('custom-4-2.binds', 'custom-4-2-x56.jpg', 'custom-4-2-abc.binds',
                     'custom-4-2-abc-x56.jpg'):
            (self.folder / name).write_text('x')
        for name in ('custom-4-2-x56.jpg', 'custom-4-2-render.json', 'custom-4-2-A4.pdf',
                     'custom-4-2-abc-x56.jpg'):
            (self.folder / 'de' / name).write_text('x')

    def tearDown(self):
        Config._configs_path = self.previous
        self.temp.cleanup()

    def test_english_is_the_config_itself(self):
        config = Config('custom-4-2')
        self.assertIs(config.forCardLanguage('en'), config)
        self.assertIs(config.forCardLanguage(None), config)

    def test_language_images_live_in_a_subfolder_with_the_same_source(self):
        german = Config('custom-4-2').forCardLanguage('de')
        self.assertIsInstance(german, CardLanguageConfig)
        self.assertEqual(german.pathWithNameAndSuffix('x56', '.jpg'), self.folder / 'de' / 'custom-4-2-x56.jpg')
        self.assertEqual(german.pathWithSuffix('.binds'), self.folder / 'custom-4-2.binds')
        self.assertTrue(german.exists())
        with patch.object(Config, 'webRoot', staticmethod(lambda: 'https://edrefcard.info/')):
            self.assertEqual(german.refcardURL(), 'https://edrefcard.info/binds/custom-4-2?card=de')

    def test_owned_files_skip_a_longer_sibling_id(self):
        german = Config('custom-4-2').forCardLanguage('de')
        self.assertEqual(sorted(p.name for p in german.ownedFiles()),
                         ['custom-4-2-A4.pdf', 'custom-4-2-render.json', 'custom-4-2-x56.jpg'])

    def test_all_owned_files_include_every_language(self):
        files = Config('custom-4-2').allOwnedFiles()
        self.assertEqual(sorted(str(p.relative_to(self.folder)).replace(os.sep, '/') for p in files),
                         ['custom-4-2-x56.jpg', 'custom-4-2.binds', 'de/custom-4-2-A4.pdf',
                          'de/custom-4-2-render.json', 'de/custom-4-2-x56.jpg'])

    def test_only_two_letter_codes(self):
        with self.assertRaises(ValueError):
            CardLanguageConfig('custom-4-2', '../x')


class ChoiceTests(unittest.TestCase):
    def make_app(self):
        app = Flask(__name__)
        i18n.register(app)

        @app.route('/binds/<run_id>')
        def card(run_id):
            return i18n.choose_card_language()
        return app

    def test_off_means_english_only(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('I18N_LANGUAGES', None)
            client = self.make_app().test_client()
            self.assertEqual(client.get('/binds/x?card=de').get_data(as_text=True), 'en')

    def test_parameter_then_cookie_then_english(self):
        with patch.dict(os.environ, ON):
            client = self.make_app().test_client()
            response = client.get('/binds/x?card=de')
            self.assertEqual(response.get_data(as_text=True), 'de')
            self.assertIn('card_lang=de', response.headers.get('Set-Cookie', ''))
            self.assertEqual(client.get('/binds/x').get_data(as_text=True), 'de')
            self.assertEqual(client.get('/binds/x?card=en').get_data(as_text=True), 'en')
            self.assertEqual(client.get('/binds/x').get_data(as_text=True), 'en')

    def test_browser_language_is_not_used(self):
        # many players read the site in German but play in English
        with patch.dict(os.environ, ON):
            client = self.make_app().test_client()
            body = client.get('/binds/x', headers={'Accept-Language': 'de'}).get_data(as_text=True)
            self.assertEqual(body, 'en')

    def test_unknown_value_is_ignored(self):
        with patch.dict(os.environ, ON):
            client = self.make_app().test_client()
            response = client.get('/binds/x?card=zz')
            self.assertEqual(response.get_data(as_text=True), 'en')
            self.assertNotIn('card_lang', response.headers.get('Set-Cookie', ''))

    def test_card_url_replaces_only_the_card_parameter(self):
        app = Flask(__name__)
        with app.test_request_context('/binds/x?lang=fr&card=de'):
            self.assertEqual(i18n.card_lang_url('fr'), '/binds/x?lang=fr&card=fr')

    def test_canonical_address_drops_the_card_parameter(self):
        app = Flask(__name__)
        with app.test_request_context('/binds/x?card=de&lang=fr'):
            g.lang = 'fr'
            self.assertEqual(i18n.indexed_url('fr'), 'http://localhost/binds/x?lang=fr')
            self.assertEqual(i18n.indexed_url('en'), 'http://localhost/binds/x')


if __name__ == '__main__':
    unittest.main()

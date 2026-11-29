"""Language of the public pages: off by default, then ?lang=, cookie, browser, English."""
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from babel.messages.pofile import read_po
from flask import Blueprint, Flask, render_template

import i18n

WWW = Path(i18n.__file__).parent
ON = {'I18N_LANGUAGES': 'en,de,fr'}


def make_app():
    app = Flask(__name__, template_folder=str(WWW / 'templates'))
    i18n.register(app)
    web = Blueprint('web', __name__)
    contact = Blueprint('contact', __name__)
    admin = Blueprint('admin', __name__, url_prefix='/admin')
    for name in ('index', 'list_configs', 'list_devices', 'stats', 'privacy', 'serve_css'):
        web.add_url_rule(f'/{name}', name, lambda: '')
    web.add_url_rule('/static/<path:filename>', 'serve_static', lambda filename: '')
    contact.add_url_rule('/contact', 'contact_form', lambda: '')

    @web.route('/page')
    def page():
        return render_template('error.html', error_message='x', version='9.9')

    @web.route('/lang')
    def lang():
        return i18n.current()

    @admin.route('/lang')
    def admin_lang():
        return i18n.current()

    app.register_blueprint(web)
    app.register_blueprint(contact)
    app.register_blueprint(admin)
    return app


class LanguageChoiceTests(unittest.TestCase):
    def setUp(self):
        os.environ.pop('I18N_LANGUAGES', None)

    def test_off_by_default_everything_stays_english(self):
        client = make_app().test_client()
        response = client.get('/page?lang=de', headers={'Accept-Language': 'de'})
        html = response.get_data(as_text=True)
        self.assertIn('<html lang="en">', html)
        self.assertNotIn('lang-switch', html)
        self.assertNotIn('hreflang', html)
        self.assertNotIn('Set-Cookie', response.headers)
        self.assertNotIn('Accept-Language', response.headers.get('Vary', ''))

    def test_offered_languages_ignore_unknown_and_duplicates(self):
        with patch.dict(os.environ, {'I18N_LANGUAGES': 'fr, DE ,xx,en,fr'}):
            self.assertEqual(i18n.offered(), ['en', 'fr', 'de'])

    def test_browser_language_with_region_and_weights(self):
        with patch.dict(os.environ, ON):
            client = make_app().test_client()
            cases = {
                'de-AT,de;q=0.9,en;q=0.5': 'de',
                'fr-CA': 'fr',
                'es-ES,fr;q=0.3,en;q=0.2': 'fr',
                'es-ES,es;q=0.9': 'en',
                '': 'en',
            }
            for header, expected in cases.items():
                with self.subTest(header=header):
                    response = client.get('/lang', headers={'Accept-Language': header})
                    self.assertEqual(response.get_data(as_text=True), expected)

    def test_parameter_wins_and_is_remembered(self):
        with patch.dict(os.environ, ON):
            client = make_app().test_client()
            response = client.get('/lang?lang=fr', headers={'Accept-Language': 'de'})
            self.assertEqual(response.get_data(as_text=True), 'fr')
            cookie = response.headers['Set-Cookie']
            self.assertIn('lang=fr', cookie)
            self.assertIn('SameSite=Lax', cookie)
            # The cookie now beats the browser language, with no parameter.
            response = client.get('/lang', headers={'Accept-Language': 'de'})
            self.assertEqual(response.get_data(as_text=True), 'fr')
            self.assertNotIn('Set-Cookie', response.headers)

    def test_unknown_parameter_or_cookie_is_ignored(self):
        with patch.dict(os.environ, ON):
            client = make_app().test_client()
            client.set_cookie('lang', 'xx')
            response = client.get('/lang?lang=es', headers={'Accept-Language': 'de'})
            self.assertEqual(response.get_data(as_text=True), 'de')
            self.assertNotIn('Set-Cookie', response.headers)

    def test_admin_stays_english(self):
        with patch.dict(os.environ, ON):
            client = make_app().test_client()
            response = client.get('/admin/lang?lang=de', headers={'Accept-Language': 'fr'})
            self.assertEqual(response.get_data(as_text=True), 'en')
            self.assertNotIn('Set-Cookie', response.headers)


class PageTests(unittest.TestCase):
    def test_translated_page_has_lang_switch_hreflang_and_vary(self):
        with patch.dict(os.environ, ON):
            client = make_app().test_client()
            response = client.get('/page?x=1', headers={'Accept-Language': 'de'})
            html = response.get_data(as_text=True)
            self.assertIn('<html lang="de">', html)
            self.assertIn('Startseite', html)
            self.assertIn('<span lang="de" aria-current="true">Deutsch</span>', html)
            self.assertIn('href="/page?x=1&amp;lang=fr" lang="fr"', html)
            self.assertIn('hreflang="fr" href="http://localhost/page?x=1&amp;lang=fr"', html)
            self.assertIn('hreflang="x-default" href="http://localhost/page?x=1"', html)
            self.assertIn('href="/contact?subject=translation">Übersetzungsfehler melden</a>', html)
            # German content served on the bare address declares the German URL
            self.assertIn('<link rel="canonical" href="http://localhost/page?x=1&amp;lang=de">', html)
            english = client.get('/page?lang=en').get_data(as_text=True)
            self.assertNotIn('subject=translation', english)
            vary = response.headers.get('Vary', '')
            self.assertIn('Accept-Language', vary)
            self.assertIn('Cookie', vary)

    def test_english_is_indexed_without_the_lang_parameter(self):
        # / and /?lang=en serve the same page: only the bare address is indexed
        with patch.dict(os.environ, ON):
            client = make_app().test_client()
            for url in ('/page?x=1', '/page?x=1&lang=en'):
                with self.subTest(url=url):
                    html = client.get(url).get_data(as_text=True)
                    self.assertIn('<link rel="canonical" href="http://localhost/page?x=1">', html)
                    self.assertIn('hreflang="en" href="http://localhost/page?x=1"', html)
                    self.assertNotIn('hreflang="en" href="http://localhost/page?x=1&amp;lang=en"', html)
                    # the switcher still links to ?lang=en, which overrides a cookie
                    self.assertNotIn('rel="canonical" href="http://localhost/page?x=1&amp;lang=en"', html)

    def test_variables_inside_a_translated_sentence_are_escaped(self):
        with patch.dict(os.environ, ON):
            app = make_app()
            with app.test_request_context('/?lang=fr'):
                app.preprocess_request()
                html = app.jinja_env.from_string(
                    "{{ _('Version %(version)s', version=v) }}").render(v='<b>')
            self.assertEqual(html, 'Version &lt;b&gt;')


class FormatTests(unittest.TestCase):
    def test_numbers_and_dates_follow_the_language(self):
        import datetime
        day = datetime.date(2026, 11, 29)
        expected = {'en': ('50,717', '29 Nov 2026'),
                    'de': ('50.717', '29. Nov. 2026'),
                    'fr': ('50\u202f717', '29 nov. 2026')}
        app = Flask(__name__)
        for lang, (number, date) in expected.items():
            with app.test_request_context(), self.subTest(lang=lang):
                from flask import g
                g.lang = lang
                self.assertEqual(i18n.format_number(50717), number)
                self.assertEqual(i18n.format_date(day), date)
                self.assertEqual(i18n.format_number(None), '')
                self.assertEqual(i18n.format_date(None), '')


class CatalogTests(unittest.TestCase):
    def test_every_text_is_translated(self):
        template = WWW / 'translations' / 'messages.pot'
        with template.open('rb') as fh:
            expected = {m.id for m in read_po(fh) if m.id}
        self.assertTrue(expected)
        for lang in ('de', 'fr'):
            with (WWW / 'translations' / lang / 'LC_MESSAGES' / 'messages.po').open('rb') as fh:
                catalog = read_po(fh, locale=lang)
            translated = {m.id for m in catalog if m.id and m.string and not m.fuzzy}
            with self.subTest(lang=lang):
                self.assertEqual(expected - translated, set(), 'untranslated texts')

    def test_no_dash_typography_in_translations(self):
        for lang in ('de', 'fr'):
            text = (WWW / 'translations' / lang / 'LC_MESSAGES' / 'messages.po').read_text('utf-8')
            self.assertNotIn('—', text, lang)
            self.assertNotIn('–', text, lang)


if __name__ == '__main__':
    unittest.main()

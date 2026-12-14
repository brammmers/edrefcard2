"""Umami audience measurement: off by default, on with UMAMI_*, never on the admin pages."""
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Blueprint, Flask, render_template, render_template_string

import analytics
import i18n

TEMPLATES = Path(__file__).resolve().parents[1] / 'www' / 'templates'
ON = {
    'UMAMI_SCRIPT_URL': 'https://analytics.example.test/script.js',
    'UMAMI_WEBSITE_ID': '00000000-0000-4000-8000-000000000000',
    'UMAMI_DOMAINS': 'cards.example.test, www.cards.example.test',
}
OFF_KEYS = tuple(ON)


def make_app():
    app = Flask(__name__, template_folder=str(TEMPLATES))
    app.secret_key = 'test-secret-not-a-real-secret'
    web = Blueprint('web', __name__)
    for rule, name in (('/', 'index'), ('/ed.css', 'serve_css')):
        web.add_url_rule(rule, name, lambda: '')
    web.add_url_rule('/privacy', 'privacy', lambda: render_template('privacy.html'))
    app.register_blueprint(web)
    contact = Blueprint('contact', __name__)
    contact.add_url_rule('/contact', 'contact_form', lambda: '')
    app.register_blueprint(contact)
    admin = Blueprint('admin', __name__, url_prefix='/admin')
    admin.add_url_rule('/', 'home', lambda: render_template_string('{% extends "base.html" %}'))
    app.register_blueprint(admin)
    app.add_url_rule('/page', 'page', lambda: render_template_string(
        '{% extends "base.html" %}{% block content %}{% from "_umami.html" import umami_track with context %}'
        '{{ umami_track("card-generated", {"cards": 2}) }}{% endblock %}'))
    app.context_processor(lambda: {'version': 'test'})
    i18n.register(app)
    analytics.register(app)
    return app


class UmamiTests(unittest.TestCase):
    def client(self, env):
        patcher = patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        for key in OFF_KEYS:
            if key not in env:
                os.environ.pop(key, None)
        return make_app().test_client()

    def test_off_by_default(self):
        html = self.client({}).get('/page').get_data(as_text=True)
        self.assertNotIn('data-website-id', html)
        self.assertNotIn('umami', html)
        self.assertIsNone(analytics.csp_origin())

    def test_every_variable_is_required(self):
        for missing in OFF_KEYS:
            with self.subTest(missing=missing):
                env = {k: v for k, v in ON.items() if k != missing}
                self.assertNotIn('data-website-id', self.client(env).get('/page').get_data(as_text=True))

    def test_plain_http_script_is_refused(self):
        env = dict(ON, UMAMI_SCRIPT_URL='http://analytics.example.test/script.js')
        self.assertNotIn('data-website-id', self.client(env).get('/page').get_data(as_text=True))

    def test_on_the_tag_names_the_production_hosts_only(self):
        html = self.client(ON).get('/page').get_data(as_text=True)
        self.assertIn('<script defer src="https://analytics.example.test/script.js" '
                      'data-website-id="00000000-0000-4000-8000-000000000000" '
                      'data-domains="cards.example.test,www.cards.example.test" data-performance="true">', html)
        self.assertIn('window.umami.track("card-generated", {"cards": 2})', html)
        self.assertEqual(analytics.csp_origin(), 'https://analytics.example.test')

    def test_never_on_the_admin_pages(self):
        html = self.client(ON).get('/admin/').get_data(as_text=True)
        self.assertNotIn('data-website-id', html)

    def test_privacy_policy_follows_the_setting(self):
        self.assertIn('No tracking:', self.client({}).get('/privacy').get_data(as_text=True))
        on = self.client(ON).get('/privacy').get_data(as_text=True)
        self.assertIn('Audience measurement:', on)
        self.assertNotIn('No tracking:', on)


class CspTests(unittest.TestCase):
    def test_app_allows_the_tracker_only_when_on(self):
        import app as site
        with patch.dict(os.environ, ON):
            on = site.app.test_client().get('/robots.txt').headers['Content-Security-Policy']
        for key in OFF_KEYS:
            os.environ.pop(key, None)
        off = site.app.test_client().get('/robots.txt').headers['Content-Security-Policy']
        self.assertIn("script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com "
                      "https://analytics.example.test;", on)
        self.assertIn("connect-src 'self' https://analytics.example.test;", on)
        self.assertNotIn('analytics.example.test', off)
        self.assertNotIn('connect-src', off)


if __name__ == '__main__':
    unittest.main()

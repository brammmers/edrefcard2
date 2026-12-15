"""Card page notices: stored in English, shown in the visitor's language."""
import re
import unittest
from pathlib import Path

from flask import Flask, g

import i18n
import notices

WWW = Path(i18n.__file__).parent

# The notices exactly as web.py and scripts/mapping_runtime.py store them.
UNKNOWN = ('<h1>Unknown controller detected</h1>You have a device that is not supported at this '
           'time. Please report it with the link below (your card reference "abc123" is filled in '
           'for you) and we will attempt to add support for it.')
# Older wording of the coverage notice, still in stored configurations.
COVERAGE = ('<p data-controller-coverage="3344&lt;X"><strong>Incomplete controller card:</strong> '
            '3344&lt;X has bound inputs not covered by its template: Joy_55, Joy_59. These commands '
            'are missing from the card. Please report this configuration reference.</p>')
# Current wordings, built by notices.coverage_notice (called by web.py).
GAP = notices.coverage_notice('3344<X', 'Panel <3>', ['Joy_55', 'Joy_59', 'Joy_POV1Up', 'Joy_XAxis'])
EXTRA = notices.coverage_notice('334401F8', 'VIRPIL ACE Rudder Pedals',
                                ['Joy_1', 'Joy_2', 'Joy_3', 'Joy_4', 'Joy_5', 'Joy_6', 'Joy_11', 'Joy_16',
                                 'Joy_POV1Up', 'Joy_POV1Down', 'Joy_POV1Left', 'Joy_POV1Right',
                                 'Joy_RZAxis', 'Joy_XAxis', 'Joy_YAxis'], extra=True)
WARTHOG = ('<h2>Virtual Warthog device detected</h2>This bindings file refers to a combined virtual '
           'Warthog device, commonly created by Thrustmaster TARGET. This does not establish which '
           'software is currently running. If controls are missing, check the virtual-device mapping '
           'and the in-game bindings.')
SYSTEM = '<h1>System Error</h1><p>disk &amp; full</p>'
UNEXPECTED = ('<h1>Unexpected System Error</h1><p>An unexpected error occurred while processing your '
              'request. Please try again later.</p>')
NO_BINDINGS = '<h1>The file supplied does not have any bindings for a supported controller or keyboard.</h1>'
SOURCE = ('<strong>Source file missing.</strong><br>The `.binds` file for this configuration is '
          'missing from the server. Showing archived images if available.')
ALL = [UNKNOWN, COVERAGE, GAP, EXTRA, WARTHOG, SYSTEM, UNEXPECTED, NO_BINDINGS, SOURCE]


def in_language(lang, text):
    app = Flask(__name__)
    with app.test_request_context():
        g.lang = lang
        return str(notices.localize(text))


class NoticeTests(unittest.TestCase):
    def test_every_known_notice_is_recognised(self):
        for text in ALL:
            with self.subTest(text=text[:40]):
                self.assertTrue(any(p.search(text) for p, _build in notices._COMPILED))

    def test_english_is_shown_unchanged(self):
        for text in ALL:
            self.assertEqual(in_language('en', text), text)

    def test_french_translation_keeps_values_escaped(self):
        html = in_language('fr', UNKNOWN + COVERAGE)
        self.assertIn('Contrôleur inconnu détecté', html)
        self.assertIn('abc123', html)
        self.assertIn('Carte de contrôleur incomplète', html)
        self.assertIn('data-controller-coverage="3344&lt;X"', html)
        self.assertIn('3344&lt;X a des entrées', html)
        self.assertIn('Joy_55, Joy_59', html)
        self.assertNotIn('Unknown controller detected', html)
        self.assertNotIn('<X', html)

    def test_german_system_error_keeps_its_escaped_detail(self):
        html = in_language('de', SYSTEM)
        self.assertEqual(html, '<h1>Systemfehler</h1><p>disk &amp; full</p>')

    def test_unknown_wording_is_left_alone(self):
        text = '<p>An older notice nobody translated.</p>'
        self.assertEqual(in_language('fr', text), text)

    def test_coverage_paragraphs_still_removable_by_web_py(self):
        # web.py drops coverage paragraphs from stored notices with this regex
        # before recomputing them: the stored English must keep that shape.
        stored = 'before' + COVERAGE + GAP + EXTRA + 'after'
        cleaned = re.sub(r'<p data-controller-coverage="[^"]*"[^>]*>.*?</p>', '', stored, flags=re.DOTALL)
        self.assertEqual(cleaned, 'beforeafter')
        self.assertIn(r'''r'<p data-controller-coverage="[^"]*"[^>]*>.*?</p>', '',''',
                      (WWW / 'web.py').read_text('utf-8'))


class CoverageTests(unittest.TestCase):
    def test_inputs_are_summed_up_for_a_reader(self):
        self.assertEqual(
            notices.describe_inputs(['Joy_1', 'Joy_2', 'Joy_3', 'Joy_4', 'Joy_5', 'Joy_6', 'Joy_11',
                                     'Joy_16', 'Joy_POV1Up', 'Joy_POV1Down', 'Joy_POV1Left',
                                     'Joy_POV1Right', 'Joy_RZAxis', 'Joy_XAxis', 'Joy_YAxis']),
            'buttons 1-6, 11, 16; hat 1; axes X, Y, RZ')
        self.assertEqual(notices.describe_inputs(['Joy_7', 'Joy_8', 'Joy_POV2Left', 'Joy_UAxis']),
                         'buttons 7, 8; hat 2 (left); axis U')

    def test_english_names_the_controller_and_reads_the_inputs(self):
        self.assertIn('<strong>Bindings not drawn:</strong> your file binds inputs that the VIRPIL ACE '
                      'Rudder Pedals does not have (buttons 1-6, 11, 16; hat 1; axes X, Y, RZ).', EXTRA)
        self.assertIn('nothing to report', EXTRA)
        self.assertNotIn('report it', EXTRA)
        self.assertIn('<strong>Some controls are not on this card yet:</strong> Panel &lt;3&gt;: '
                      'your file binds inputs this card has no place for yet (buttons 55, 59; hat 1 '
                      '(up); axis X).', GAP)
        self.assertNotIn('<3>', GAP)

    def test_french_rebuilds_the_input_summary(self):
        html = in_language('fr', EXTRA + GAP)
        self.assertIn('Liaisons non dessinées', html)
        self.assertIn('boutons 1-6, 11, 16\u00a0; chapeau 1\u00a0; axes X, Y, RZ', html)
        self.assertIn('VIRPIL ACE Rudder Pedals', html)
        self.assertIn('Panel &lt;3&gt;', html)
        self.assertIn('chapeau 1 (haut)', html)
        self.assertIn('data-coverage-kind="extra"', html)
        self.assertNotIn('<3>', html)

    def test_quiet_style_only_for_a_box_of_extra_notes(self):
        css = (WWW / 'ed.css').read_text('utf-8')
        self.assertIn('.alert-warning:not(:has(> :not([data-coverage-kind="extra"])))', css)


class ProducerWordingTests(unittest.TestCase):
    """A change of wording in the producers must be mirrored in notices.py."""

    def test_web_py_still_produces_the_known_wordings(self):
        source = (WWW / 'web.py').read_text('utf-8')
        for fragment in (
            "<h1>Unknown controller detected</h1>You have a device that is not supported at this time. "
            "Please report it with the link below (your card reference \"{run_id}\" is filled in for you) "
            "and we will attempt to add support for it.",
            "warning = coverage_notice(dev_id, m.get('title') or dev_id, miss,",
            "extra=bool(m.get('inputs_complete')))",
            "<h1>System Error</h1><p>{escape(str(e))}</p>",
            "'<h1>Unexpected System Error</h1><p>An unexpected error occurred while processing your request. Please try again later.</p>'",
            "'<h1>The file supplied does not have any bindings for a supported controller or keyboard.</h1>'",
            '"<strong>Source file missing.</strong><br>The `.binds` file for this configuration is missing from the server. Showing archived images if available."',
        ):
            with self.subTest(fragment=fragment[:50]):
                self.assertIn(fragment, source)

    def test_mapping_runtime_still_produces_the_warthog_wording(self):
        source = (WWW / 'scripts' / 'mapping_runtime.py').read_text('utf-8')
        joined = ''.join(re.findall(r"'([^']*)'", source.split('def mapping_software_warning', 1)[1]))
        self.assertIn(WARTHOG, joined)


if __name__ == '__main__':
    unittest.main()

"""Card page notices in the visitor's language.

The notices of a card (unknown controller, incomplete card, virtual Warthog,
generation errors) are built in English and stored that way, in the render
cache and in the configurations table. Translating them when they are built
would let the first visitor fix the language for everyone, so they stay
English where they are stored and are translated here, at display time, by
recognising the English text. A notice this module does not know (an older
wording, a new one not added here yet) is shown unchanged.

The English producers live in web.py (unknown controller, incomplete card,
errors) and scripts/mapping_runtime.py (virtual Warthog): a change of wording
there must be mirrored in the patterns below, or the notice stays in English
(test_notices.py checks the current wordings).
"""
import html
import re

from markupsafe import Markup

import i18n
from i18n import gettext


def _unknown_controller(m):
    return (Markup('<h1>%s</h1>') % gettext('Unknown controller detected')
            + Markup(gettext(
                'You have a device that is not supported at this time. Please report it with the '
                'link below (your card reference "%(ref)s" is filled in for you) and we will '
                'attempt to add support for it.')) % {'ref': html.unescape(m['ref'])})


def _incomplete_card(m):
    return (Markup('<p data-controller-coverage="%s"><strong>%s</strong> ')
            % (html.unescape(m['attr']), gettext('Incomplete controller card:'))
            + Markup(gettext(
                '%(device)s has bound inputs not covered by its template: %(inputs)s. These '
                'commands are missing from the card. Please report this configuration reference.'))
            % {'device': html.unescape(m['device']), 'inputs': html.unescape(m['inputs'])}
            + Markup('</p>'))


def _virtual_warthog(m):
    return (Markup('<h2>%s</h2>') % gettext('Virtual Warthog device detected')
            + gettext('This bindings file refers to a combined virtual Warthog device, commonly '
                      'created by Thrustmaster TARGET. This does not establish which software is '
                      'currently running. If controls are missing, check the virtual-device '
                      'mapping and the in-game bindings.'))


def _system_error(m):
    return (Markup('<h1>%s</h1><p>%s</p>')
            % (gettext('System Error'), html.unescape(m['detail'])))


def _unexpected_error(m):
    return (Markup('<h1>%s</h1><p>%s</p>')
            % (gettext('Unexpected System Error'),
               gettext('An unexpected error occurred while processing your request. '
                       'Please try again later.')))


def _no_bindings(m):
    return Markup('<h1>%s</h1>') % gettext(
        'The file supplied does not have any bindings for a supported controller or keyboard.')


def _source_missing(m):
    return (Markup('<strong>%s</strong><br>%s')
            % (gettext('Source file missing.'),
               gettext('The .binds file for this configuration is missing from the server. '
                       'Showing archived images if available.')))


# (English as stored, with named groups for the values) -> builder
PATTERNS = [
    (r'<h1>Unknown controller detected</h1>You have a device that is not supported at this '
     r'time\. Please report it with the link below \(your card reference "(?P<ref>[^"<]*)" is '
     r'filled in for you\) and we will attempt to add support for it\.', _unknown_controller),
    (r'<p data-controller-coverage="(?P<attr>[^"]*)"><strong>Incomplete controller card:</strong> '
     r'(?P<device>[^<]*?) has bound inputs not covered by its template: (?P<inputs>[^<]*?)\. '
     r'These commands are missing from the card\. Please report this configuration '
     r'reference\.</p>', _incomplete_card),
    (r'<h2>Virtual Warthog device detected</h2>This bindings file refers to a combined virtual '
     r'Warthog device, commonly created by Thrustmaster TARGET\. This does not establish which '
     r'software is currently running\. If controls are missing, check the virtual-device mapping '
     r'and the in-game bindings\.', _virtual_warthog),
    (r'<h1>System Error</h1><p>(?P<detail>[^<]*)</p>', _system_error),
    (r'<h1>Unexpected System Error</h1><p>An unexpected error occurred while processing your '
     r'request\. Please try again later\.</p>', _unexpected_error),
    (r'<h1>The file supplied does not have any bindings for a supported controller or '
     r'keyboard\.</h1>', _no_bindings),
    (r'<strong>Source file missing\.</strong><br>The `\.binds` file for this configuration is '
     r'missing from the server\. Showing archived images if available\.', _source_missing),
]
_COMPILED = [(re.compile(pattern), build) for pattern, build in PATTERNS]


def localize(stored) -> Markup:
    """The stored notice HTML, translated when its wording is known."""
    text = str(stored or '')
    if not text or i18n.current() == i18n.DEFAULT:
        return Markup(text)
    for pattern, build in _COMPILED:
        text = pattern.sub(lambda m, build=build: str(build(m)), text)
    return Markup(text)

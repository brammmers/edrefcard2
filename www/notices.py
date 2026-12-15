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


def N_(message):
    """Marks a text for pybabel without translating it (it is translated on display)."""
    return message


# Words of an input summary ("buttons 1-6, 11; hat 1; axes X, RZ"), English as stored.
_WORDS = {
    'button': N_('button %(list)s'), 'buttons': N_('buttons %(list)s'),
    'hat': N_('hat %(n)s'), 'hat_dirs': N_('hat %(n)s (%(dirs)s)'),
    'up': N_('up'), 'right': N_('right'), 'down': N_('down'), 'left': N_('left'),
    'axis': N_('axis %(list)s'), 'axes': N_('axes %(list)s'),
    'sep': N_('; '),   # between two kinds of input (French puts a space before it)
}
_DIRECTIONS = ('up', 'right', 'down', 'left')
_AXIS_ORDER = ('X', 'Y', 'Z', 'RX', 'RY', 'RZ', 'U', 'V')


def _ranges(numbers):
    """[1, 2, 3, 4, 11, 16] -> '1-4, 11, 16'."""
    out, start = [], None
    for i, n in enumerate(numbers):
        if start is None:
            start = n
        if i + 1 < len(numbers) and numbers[i + 1] == n + 1:
            continue
        out.append(str(start) if n - start < 2 else f'{start}-{n}')
        if 0 < n - start < 2:
            out[-1:] = [str(start), str(n)]
        start = None
    return ', '.join(out)


def describe_inputs(keys, translate=False):
    """A short reading of controller input codes (Joy_5, Joy_POV1Up, Joy_RZAxis...):
    'buttons 1-6, 11; hat 1; axes X, RZ'. In English unless translate is set
    (display time, in the visitor's language)."""
    word = (lambda k: gettext(_WORDS[k])) if translate else (lambda k: _WORDS[k])
    buttons, hats, axes, other = set(), {}, set(), []
    for key in keys:
        bare = re.sub(r'^(Neg_|Pos_)', '', key)
        rest = bare[4:] if bare.startswith('Joy_') else None
        hat = re.fullmatch(r'POV(\d+)(Up|Down|Left|Right)', rest or '')
        if rest is None:
            other.append(key)
        elif rest.isdigit():
            buttons.add(int(rest))
        elif hat:
            hats.setdefault(int(hat.group(1)), set()).add(hat.group(2).lower())
        elif rest.endswith('Axis'):
            axes.add(rest[:-4])
        else:
            other.append(rest)
    parts = []
    if buttons:
        parts.append(word('button' if len(buttons) == 1 else 'buttons') % {'list': _ranges(sorted(buttons))})
    for n, dirs in sorted(hats.items()):
        if len(dirs) == 4:
            parts.append(word('hat') % {'n': n})
        else:
            parts.append(word('hat_dirs') % {'n': n, 'dirs': ', '.join(word(d) for d in _DIRECTIONS if d in dirs)})
    if axes:
        ordered = sorted(axes, key=lambda a: (_AXIS_ORDER.index(a) if a in _AXIS_ORDER else 99, a))
        parts.append(word('axis' if len(axes) == 1 else 'axes') % {'list': ', '.join(ordered)})
    return word('sep').join(parts + other)


# Card coverage of a controller drawn from a photo mapping, English as stored (web.py).
# 'gap': the card has no place yet for controls the player bound; 'extra': the mapping
# draws every input of the hardware (inputs_complete), so the bound inputs it lacks do
# not exist on it (a preset loaded in the game, often).
_COVERAGE_GAP = N_('%(device)s: your file binds %(inputs)s, which this card has no place for yet. '
                   'Tell us with the link at the bottom of the page so we can add them.')
_COVERAGE_EXTRA = N_('your file binds %(inputs)s on the %(device)s, but this controller has no such '
                     'controls. These bindings usually come from a preset loaded in the game: there '
                     'is nothing to report.')
_COVERAGE_TITLE = {'gap': N_('Some controls are not on this card yet:'),
                   'extra': N_('Bindings not drawn:')}


def coverage_notice(device_id, device_name, keys, extra=False):
    """The stored (English) notice of a photo card that does not draw every bound input."""
    kind = 'extra' if extra else 'gap'
    codes = ' '.join(sorted(keys))
    text = (_COVERAGE_EXTRA if extra else _COVERAGE_GAP) % {
        'device': html.escape(device_name), 'inputs': html.escape(describe_inputs(keys))}
    return (f'<p data-controller-coverage="{html.escape(device_id, quote=True)}" '
            f'data-coverage-kind="{kind}" data-inputs="{html.escape(codes, quote=True)}" '
            f'data-device-name="{html.escape(device_name, quote=True)}">'
            f'<strong>{_COVERAGE_TITLE[kind]}</strong> {text}</p>')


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


def _coverage(m):
    kind = m['kind']
    keys = html.unescape(m['inputs']).split()
    wording = _COVERAGE_EXTRA if kind == 'extra' else _COVERAGE_GAP
    text = gettext(wording) % {
        'device': html.unescape(m['name']), 'inputs': describe_inputs(keys, translate=True)}
    return (Markup('<p data-controller-coverage="%s" data-coverage-kind="%s" data-inputs="%s" '
                   'data-device-name="%s"><strong>%s</strong> ')
            % (html.unescape(m['attr']), kind, ' '.join(keys), html.unescape(m['name']),
               gettext(_COVERAGE_TITLE[kind]))
            + text + Markup('</p>'))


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
    (r'<p data-controller-coverage="(?P<attr>[^"]*)" data-coverage-kind="(?P<kind>gap|extra)" '
     r'data-inputs="(?P<inputs>[^"]*)" data-device-name="(?P<name>[^"]*)"><strong>[^<]*</strong> '
     r'[^<]*</p>', _coverage),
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

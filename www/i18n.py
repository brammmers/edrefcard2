"""Language of the public pages, chosen per request.

Off unless I18N_LANGUAGES lists more than one language (for example
"en,de,fr"): the site then stays in English, with no language switch, no
cookie and no hreflang links. This lets the code reach production before
every page is translated.

When on, the first of these that names an offered language wins:

1. ?lang=xx in the address (the switch and the hreflang links use it); it is
   also remembered in the `lang` cookie;
2. the `lang` cookie;
3. the browser's Accept-Language header (de-AT counts as de);
4. English.

The admin, the mapper editor and the API stay in English whatever the visitor
chose. Card images are not translated here.

Translations live in translations/<lang>/LC_MESSAGES/messages.po and are read
at startup (no compiled .mo file). To refresh them after changing a text:

    cd www
    pybabel extract -F babel.cfg -o translations/messages.pot --no-location --omit-header .
    pybabel update -i translations/messages.pot -d translations --no-fuzzy-matching
"""
import os
from functools import cache
from io import BytesIO
from pathlib import Path
from urllib.parse import urlencode

from babel.dates import format_skeleton
from babel.messages.mofile import write_mo
from babel.messages.pofile import read_po
from babel.numbers import format_decimal
from babel.support import NullTranslations, Translations
from flask import Flask, g, has_request_context, request

DEFAULT = 'en'
COOKIE = 'lang'
COOKIE_MAX_AGE = 365 * 24 * 3600
TRANSLATIONS_DIR = Path(__file__).parent / 'translations'
# Each language written in itself: a visitor looks for their own language's name.
NAMES = {'en': 'English', 'de': 'Deutsch', 'fr': 'Français', 'es': 'Español'}
# Blueprints that stay in English.
ENGLISH_ONLY = {'admin', 'api'}
# Dates and numbers: British English keeps the site's "29 Nov 2026".
FORMAT_LOCALES = {'en': 'en_GB'}


def offered() -> list[str]:
    """Languages offered, English first; just ['en'] while the feature is off."""
    codes = [c.strip().lower() for c in os.environ.get('I18N_LANGUAGES', '').split(',')]
    codes = [c for c in dict.fromkeys(codes) if c in NAMES and c != DEFAULT]
    return [DEFAULT] + codes


def enabled() -> bool:
    return len(offered()) > 1


# Folders of <lang>.po files read over the main catalogue, for a site built on
# this one (screfcard: sc/translations). An entry there wins, English included.
OVERLAYS: list[Path] = []


@cache
def _catalog(lang: str) -> NullTranslations:
    po = TRANSLATIONS_DIR / lang / 'LC_MESSAGES' / 'messages.po'
    catalog = None
    if lang != DEFAULT and po.is_file():
        with po.open('rb') as fh:
            catalog = read_po(fh, locale=lang)
    for folder in OVERLAYS:
        extra = Path(folder) / f'{lang}.po'
        if not extra.is_file():
            continue
        with extra.open('rb') as fh:
            overlay = read_po(fh, locale=lang)
        if catalog is None:
            catalog = overlay
            continue
        for message in overlay:
            if message.id and message.string:
                catalog.delete(message.id)  # setting an existing id keeps its old string
                catalog[message.id] = message
    if catalog is None:
        return NullTranslations()
    buffer = BytesIO()
    write_mo(buffer, catalog)
    buffer.seek(0)
    return Translations(buffer)


def current() -> str:
    """Language of the page being rendered (English outside a request)."""
    if has_request_context():
        return g.get('lang', DEFAULT)
    return DEFAULT


def gettext(message: str) -> str:
    """Raw translation, for Jinja (which fills in the variables itself)."""
    return _catalog(current()).gettext(message)


def ngettext(singular: str, plural: str, n: int) -> str:
    return _catalog(current()).ngettext(singular, plural, n)


def _(message: str, **variables) -> str:
    """Translation for Python code: _('Hello %(name)s', name=x)."""
    text = gettext(message)
    return text % variables if variables else text


def format_number(value) -> str:
    """50,717 / 50.717 / 50 717 depending on the language."""
    if value is None or value == '':
        return ''
    return format_decimal(value, locale=FORMAT_LOCALES.get(current(), current()))


def format_date(value) -> str:
    """29 Nov 2026 / 29. Nov. 2026 / 29 nov. 2026 depending on the language."""
    if not value:
        return ''
    return format_skeleton('yMMMd', value, locale=FORMAT_LOCALES.get(current(), current()))


def _choose() -> tuple[str, bool]:
    """(language, came from ?lang=)."""
    languages = offered()
    if len(languages) < 2 or request.blueprint in ENGLISH_ONLY:
        return DEFAULT, False
    asked = (request.args.get('lang') or '').lower()
    if asked in languages:
        return asked, True
    remembered = (request.cookies.get(COOKIE) or '').lower()
    if remembered in languages:
        return remembered, False
    return request.accept_languages.best_match(languages) or DEFAULT, False


def lang_url(code: str | None, external: bool = False) -> str:
    """This page's address in another language (None: without ?lang=)."""
    args = [(k, v) for k, v in request.args.items(multi=True) if k != 'lang']
    if code:
        args.append(('lang', code))
    url = request.path + ('?' + urlencode(args) if args else '')
    return request.host_url.rstrip('/') + url if external else url


def indexed_url(code: str) -> str:
    """The address search engines should index for this page in a language.

    English is the default, so its address has no ?lang= (the switcher still
    links to ?lang=en, which overrides a cookie, but declares / as canonical):
    without this, / and /?lang=en would be two indexed copies of one page.
    """
    args = [(k, v) for k, v in request.args.items(multi=True) if k not in ('lang', 'card')]
    if code != DEFAULT:
        args.append(('lang', code))
    # ?card= (language of the card images) is a display choice, never indexed
    return request.host_url.rstrip('/') + request.path + ('?' + urlencode(args) if args else '')


# ---- language of the card images ---------------------------------------------
# A choice of its own (many players read the site in their language but play
# in English): ?card=de, then the card_lang cookie, then English. The browser
# language is never used for it.
CARD_COOKIE = 'card_lang'


def card_languages() -> list[str]:
    """Languages a card can be shown in: English, plus the site languages
    that have card labels (scripts/card_labels/)."""
    from scripts import card_language
    site = offered()
    return [c for c in card_language.available() if c == DEFAULT or c in site]


def choose_card_language() -> str:
    """The card language for this request; remembers an explicit choice."""
    languages = card_languages()
    asked = request.args.get('card', '').strip().lower()
    if asked in languages:
        g.card_lang, g.card_lang_asked = asked, True
        return asked
    stored = request.cookies.get(CARD_COOKIE, '')
    g.card_lang = stored if stored in languages else DEFAULT
    return g.card_lang


def card_lang_url(code: str) -> str:
    """This page's address showing the card in another language."""
    args = [(k, v) for k, v in request.args.items(multi=True) if k != 'card']
    args.append(('card', code))
    return request.path + '?' + urlencode(args)


def register(app: Flask) -> None:
    """Install after the staging gate, so the gate still runs first."""
    app.jinja_env.add_extension('jinja2.ext.i18n')
    app.jinja_env.install_gettext_callables(gettext, ngettext, newstyle=True)  # type: ignore[attr-defined]
    app.jinja_env.filters['number'] = format_number
    app.jinja_env.filters['date_short'] = format_date
    from notices import localize  # imports this module: loaded here, not at the top
    app.jinja_env.filters['notice'] = localize

    @app.before_request
    def _pick_language():
        g.lang, g.lang_asked = _choose()

    @app.after_request
    def _remember_language(response):
        if g.get('lang_asked'):
            response.set_cookie(COOKIE, g.lang, max_age=COOKIE_MAX_AGE, samesite='Lax',
                                secure=request.is_secure, httponly=True)
        if g.get('card_lang_asked'):
            response.set_cookie(CARD_COOKIE, g.card_lang, max_age=COOKIE_MAX_AGE, samesite='Lax',
                                secure=request.is_secure, httponly=True)
        if enabled() and response.mimetype == 'text/html':
            response.vary.add('Accept-Language')
            response.vary.add('Cookie')
        return response

    @app.context_processor
    def _language_context():
        languages = offered()
        return {
            'lang': current(),
            'languages': [(c, NAMES[c]) for c in languages] if len(languages) > 1 else [],
            'lang_url': lang_url,
            'indexed_url': indexed_url,
        }

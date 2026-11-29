"""Language of the text drawn on the card images.

A card is drawn in English unless a language is in use (see use()). The
language is a choice of its own, separate from the language of the site:
many players read the site in German or French but play the game in English,
and a card must show the words of their in-game Controls menu.

The translations live in card_labels/<code>.json, keyed by the English text:
  labels      command labels (controlsData.py 'Name')
  groups      group titles (controlsData.py 'Group', plus 'General', 'Modifier')
  categories  category names of the 'Category' styling legend
  keys        key names printed on the keyboard card (utils.transKey output)
  fixed       the few fixed words of the cards ('Modifier %s', 'Legend'...)
Anything missing is drawn in English. The internal names (control 'Name' and
'Group') never change: the parser filters and sorts on them, only the text
written on the image is translated.
"""
import json
from contextlib import contextmanager
from contextvars import ContextVar
from functools import cache
from pathlib import Path

DEFAULT = 'en'
LABELS_DIR = Path(__file__).resolve().parent / 'card_labels'

_current = ContextVar('card_language', default=DEFAULT)


def available() -> list[str]:
    """Languages a card can be drawn in, English first."""
    return [DEFAULT] + sorted(p.stem for p in LABELS_DIR.glob('*.json'))


@cache
def _table(lang: str) -> dict:
    try:
        return json.loads((LABELS_DIR / f'{lang}.json').read_text('utf-8'))
    except (OSError, ValueError):
        return {}


@contextmanager
def use(lang: str | None):
    """Draw the cards of this block in lang (None or unknown: English)."""
    token = _current.set(lang if lang in available() else DEFAULT)
    try:
        yield
    finally:
        _current.reset(token)


def current() -> str:
    return _current.get()


def _lookup(section: str, english):
    lang = current()
    if lang == DEFAULT or not english:
        return english
    return _table(lang).get(section, {}).get(english, english)


def label(control: dict):
    """The command label of a control, as written on the card."""
    return _lookup('labels', control.get('Name'))


def group(name):
    return _lookup('groups', name)


def category(name):
    return _lookup('categories', name)


def key(name):
    return _lookup('keys', name)


def text(english: str) -> str:
    return _lookup('fixed', english)


def modifier(number) -> str:
    """'Modifier 3', the name of a modifier key on a controller card."""
    return text('Modifier %s') % number

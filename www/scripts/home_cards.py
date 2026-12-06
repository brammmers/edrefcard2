"""Choice of the cards shown under "Fresh from the catalogue" on the home page.

Taking the three most recent public cards often showed the same card three
times: a player who exports one .binds file per game mode (General, OnFoot,
Ship...) sends three cards for the same controller within a minute. The home
now shows three different setups:

- never two cards with the same set of controllers (the keyboard aside);
- never two cards from the same upload: sent a few minutes apart, or the same
  file sent again (an id plus the random suffix added when the name is taken);
- cards drawn by a published controller mapping (the modern photo cards)
  first, then the other controllers, then keyboard-only cards.
- three different controllers on the thumbnails (2026-12-06): a card whose
  controllers are all shown already is skipped, otherwise its thumbnail shows
  one not shown yet;
- drawn at random among the recent cards, the draw renewed every hour
  (web._home_data seeds it), shown newest first.

Pure functions, no Flask and no database: web._home_data feeds them.
"""
import re
from datetime import datetime, timedelta

SCAN = 300  # recent public cards examined: about four days of uploads
BATCH_WINDOW = timedelta(minutes=10)
_IGNORED = {'MOUSE'}
_SUFFIX = re.compile(r'-[a-z0-9]{3,5}$')
# Almost every upload is called Custom.4.2.binds: such an id says nothing about
# who sent it.
_GENERIC = re.compile(r'custom[-0-9]*')


def _documents(mappings):
    import json
    for row in mappings:
        try:
            mapping = json.loads(row.get('mapping_json') or '{}')
        except (TypeError, ValueError):
            mapping = {}
        yield row, mapping if isinstance(mapping, dict) else {}


def mapping_images(mappings):
    """Image names of the published mappings (a card's photo image is
    '<id>-<image>.jpg', or '<id>-<image>-<index>.jpg' for a second unit)."""
    return {mapping['image'] for _row, mapping in _documents(mappings) if mapping.get('image')}


def card_images(run_id, names, first=()):
    """Rendered images of a card among a folder's file names, the one to show
    first: photo cards (images in first), then the other controllers, the
    keyboard (text list or visual) last. Images of a longer sibling id sharing
    the prefix ('ship-4-2' and 'ship-4-2-x1y2') are left out."""
    start = run_id + '-'
    mine = [n for n in names if n.startswith(start)]
    siblings = [n[:-len('.binds')] + '-' for n in mine if n.endswith('.binds')]
    images = [n for n in mine if n.endswith('.jpg') and not any(n.startswith(s) for s in siblings)]

    def key(name):
        stem = name[len(start):-len('.jpg')]
        photo = any(stem == f or re.fullmatch(re.escape(f) + r'-\d+', stem) for f in first)
        return (stem in ('keyboard', 'keyboard-layout'), not photo, name)

    return sorted(images, key=key)


def mapped_devices(mappings):
    """Hardware id (upper case) -> controller name, for the published mappings."""
    mapped = {}
    for row, mapping in _documents(mappings):
        for device in mapping.get('device_ids') or [row.get('device_id')]:
            if device and row.get('device_name'):
                mapped[str(device).upper()] = row['device_name']
    return mapped


def controllers(device_pairs, names, mapped):
    """Controllers of a card from its 'key=display' pairs.

    Returns (names shown, keyboard last; True when one of them is drawn by a
    published mapping). A device that is neither mapped nor a known template
    draws nothing and is left out.
    """
    shown, data_driven, keyboard = [], False, False
    for pair in (device_pairs or '').split('|'):
        key, _sep, display = pair.partition('=')
        device = key.split('::')[0].strip().upper()
        if not device or device in _IGNORED:
            continue
        if device == 'KEYBOARD':
            keyboard = True
            continue
        if device in mapped:
            name, data_driven = mapped[device], True
        elif display:
            name = names.get(display, display)
        else:
            continue
        if name.lower() == 'keyboard':
            keyboard = True
        elif name not in shown:
            shown.append(name)
    shown.sort(key=str.lower)
    if keyboard:
        shown.append(names.get('keyboard', 'Keyboard'))
    return shown, data_driven


def parse_date(created_at):
    if isinstance(created_at, datetime):
        return created_at.replace(tzinfo=None)
    try:
        return datetime.fromisoformat(str(created_at)[:19])
    except ValueError:
        return None


def family(run_id):
    """Id without the random suffix added when the file name was taken, or None
    for the generic names everybody uses."""
    base = _SUFFIX.sub('', run_id or '')
    return None if not base or _GENERIC.fullmatch(base) else base


def same_upload(a, b):
    """True when two cards most likely come from the same player and session."""
    if a['family'] and a['family'] == b['family']:
        return True
    return bool(a['date'] and b['date'] and abs(a['date'] - b['date']) <= BATCH_WINDOW)


def describe(row, names, mapped):
    """Row of the database -> candidate with what the choice needs."""
    shown, data_driven = controllers(row.get('device_pairs'), names, mapped)
    setup = frozenset(n for n in shown if n.lower() != 'keyboard')
    return {
        'row': row,
        'devices': shown,
        'setup': setup,
        # 0 photo card, 1 other controllers, 2 keyboard only
        'tier': 0 if data_driven else (1 if setup else 2),
        'date': parse_date(row.get('created_at')),
        'family': family(row.get('id')),
    }


def controller_of(image):
    """Controller drawn by a card image stem: a second unit ('-1') is the same
    controller, both keyboard pictures are the keyboard."""
    if image in ('keyboard', 'keyboard-layout'):
        return 'keyboard'
    return re.sub(r'-\d+$', '', image)


def pick(candidates, images_of, count=3, rng=None):
    """Up to count varied candidates (newest first among those kept), each with
    'thumb': the image stem its thumbnail shows, never the controller of
    another thumbnail.

    candidates: newest first, as returned by describe(). images_of(row) is
    only asked for candidates that pass the other rules (a disk lookup); it
    returns the card's image stems in the order to prefer (True / False: an
    image whose controller is unknown, or none). rng: a random.Random to draw
    the cards in a random order (each tier still before the next).
    """
    chosen, shown = [], set()
    for tier in (0, 1, 2):
        pool = [c for c in candidates if c['tier'] == tier]
        if rng is not None:
            rng.shuffle(pool)
        for c in pool:
            if len(chosen) == count:
                break
            if any(c is k for k in chosen):
                continue
            if any(c['setup'] == k['setup'] or same_upload(c, k) for k in chosen):
                continue
            images = images_of(c['row'])
            if images is True:
                images = ['#' + c['row']['id']]      # nothing to compare: always new
            for image in images or ():
                if tier < 2 and controller_of(image) == 'keyboard':
                    continue                      # a controller card shows a controller
                if controller_of(image) not in shown:
                    shown.add(controller_of(image))
                    chosen.append({**c, 'thumb': image})
                    break
    order = {id(c): i for i, c in enumerate(candidates)}
    position = {id(c['row']): order[id(c)] for c in candidates}
    return sorted(chosen, key=lambda c: position[id(c['row'])])


def latest(candidates, exclude=(), count=3):
    """Most recent candidates, one per upload, none from the upload of a card in
    exclude (the text lines under the thumbnails)."""
    kept = []
    for c in candidates:
        if len(kept) == count:
            break
        if any(c is k or same_upload(c, k) for k in [*exclude, *kept]):
            continue
        kept.append(c)
    return kept

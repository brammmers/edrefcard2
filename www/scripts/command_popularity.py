"""Commands most players bind, and the ones a card leaves unbound.

The share of public cards that bind each command is computed offline
(`flask command-popularity`, a few seconds per thousand cards) and stored in
configs/command_popularity.json. A card page then lists the commands at least
THRESHOLD of the players bind and this card does not: a forgotten Boost or
landing gear shows up, while the long tail of rarely used commands stays out.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

from lxml import etree

from .controlsData import controls

FILENAME = 'command_popularity.json'
THRESHOLD = 0.6
# Cosmetic or camera-only groups: nobody misses them on a reference card.
SKIPPED_GROUPS = {'Camera', 'Holo-Me'}
# Below this many cards the shares mean nothing.
MIN_CARDS = 200

_cache = {'path': None, 'mtime': None, 'data': None}


def bound_controls(xml: str) -> set:
    """Names of the known commands bound to any device in a .binds file."""
    parser = etree.XMLParser(encoding='utf-8', resolve_entities=False, no_network=True)
    try:
        tree = etree.fromstring(xml.encode('utf-8'), parser=parser)
    except (etree.XMLSyntaxError, ValueError):
        return set()
    bound = set()
    for element in tree:
        if element.tag in bound or element.tag not in controls:
            continue
        for slot in element:
            if slot.tag not in ('Primary', 'Secondary', 'Binding'):
                continue
            device = slot.get('Device')
            if device and device != '{NoDevice}' and slot.get('Key'):
                bound.add(element.tag)
                break
    return bound


def compute(card_paths) -> dict:
    """Share of the given .binds files that bind each known command."""
    counts = dict.fromkeys(controls, 0)
    cards = 0
    for path in card_paths:
        try:
            xml = Path(path).read_text('utf-8', errors='replace')
        except OSError:
            continue
        bound = bound_controls(xml)
        if not bound:
            continue
        cards += 1
        for name in bound:
            counts[name] += 1
    return {
        'generated_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'cards': cards,
        'shares': {name: round(n / cards, 4) for name, n in counts.items()} if cards else {},
    }


def write(data: dict, configs_dir: Path) -> Path:
    path = Path(configs_dir) / FILENAME
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, indent=0, sort_keys=True), 'utf-8')
    tmp.replace(path)
    return path


def load(configs_dir: Path) -> dict | None:
    """The stored shares, read again only when the file changes."""
    path = Path(configs_dir) / FILENAME
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    if _cache['path'] != path or _cache['mtime'] != mtime:
        try:
            data = json.loads(path.read_text('utf-8'))
        except (OSError, ValueError):
            data = None
        _cache.update(path=path, mtime=mtime, data=data)
    return _cache['data']


def missing_popular(xml: str, display_groups, data: dict | None,
                    threshold: float = THRESHOLD) -> list:
    """Popular commands this card leaves unbound, grouped as on the card.

    Returns [(group, [(command name, share), ...]), ...]: groups in the order
    of controlsData, commands from the most to the least bound. Only the
    groups the card displays are considered.
    """
    if not xml or not data or data.get('cards', 0) < MIN_CARDS:
        return []
    shares = data.get('shares', {})
    bound = bound_controls(xml)
    if not bound:
        return []
    wanted = set(display_groups or ()) - SKIPPED_GROUPS
    groups = {}
    for name, control in controls.items():
        group = control['Group']
        share = shares.get(name, 0)
        if group in wanted and share >= threshold and name not in bound:
            groups.setdefault(group, []).append((name, share))
    return [(group, sorted(items, key=lambda item: -item[1]))
            for group, items in groups.items()]

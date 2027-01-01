"""Controllers of the published cards page (/list): one name per controller,
whatever way the site draws it.

A stored card names its devices as the game does, mostly by hardware ID
('334444B0'). A controller with a legacy template also stores the template name;
one drawn on a photo (published mapping) or attached by an alias stores nothing
more. Searching the stored text alone therefore missed them: 41 cards with a
right AEROMAX, none found under that name.
"""
from .home_cards import _documents


def _ids(values):
    return {str(v).strip().upper() for v in values or [] if v and str(v).strip()}


class Controller:
    """value: what the filter sends; ids: hardware IDs, upper case.

    template: name stored with a card, for a legacy controller; taken: the IDs
    that photo cards took over from the templates. unless: for the photo card of
    half of a set, the IDs of the other half (the legacy card draws both).
    templates: every template name of the site. Any other name stored with a card
    (the product name a game file gives, a template since removed) says nothing of
    the controller: its hardware ID does."""
    __slots__ = ('value', 'name', 'ids', 'template', 'taken', 'unless', 'templates')

    def __init__(self, value, name, ids, template=None, taken=frozenset(), unless=frozenset(),
                 templates=frozenset()):
        self.value, self.name, self.ids, self.template = value, name, ids, template
        self.taken, self.unless, self.templates = taken, unless, templates


def catalogue(supported, legacy_name, mappings):
    """Every controller of the site, by name. A hardware ID with a published
    photo card belongs to that card, even if a legacy template lists it too. A
    template whose every ID has one is left out: no card is drawn with it any more
    (see replaced_by)."""
    photo = []
    for row, mapping in _documents(mappings):
        ids = _ids(mapping.get('device_ids') or [row.get('device_id')])
        if ids and row.get('device_name'):
            photo.append(Controller(f"photo:{row.get('device_id')}", row['device_name'], ids,
                                    unless=_ids(mapping.get('legacy_when_device_present'))))
    taken = frozenset().union(*(c.ids for c in photo))
    templates = frozenset(info.get('Template', key) for key, info in supported.items())
    legacy = [Controller(key, legacy_name(key),
                         {d for d in _ids(info.get('HandledDevices')) if d.split('::')[0] not in taken},
                         info.get('Template', key), taken, templates=templates)
              for key, info in supported.items()
              if key != 'Keyboard' and not _replacement(info, photo)]
    return sorted(photo + legacy, key=lambda c: c.name.lower())


def _replacement(info, photo):
    """The photo cards drawn instead of a template, or [] while it still draws something
    (an ID without photo card, or the full set of a card made for half of it)."""
    ids = {d.split('::')[0] for d in _ids(info.get('HandledDevices'))}
    cards = [c for c in photo if c.ids & ids and not c.unless]
    return cards if ids and ids <= frozenset().union(*(c.ids for c in cards)) else []


def replaced_by(supported, controllers, values):
    """The filter values of an old link, those of the templates left out of the catalogue
    turned into the photo cards drawn instead."""
    photo = [c for c in controllers if not c.template]
    wanted = set()
    for value in values or []:
        cards = _replacement(supported[value], photo) if value in supported else []
        wanted.update([c.value for c in cards] or [value])
    return wanted


def matching(controllers, text):
    """Controllers whose name holds every word of the search, in any order."""
    words = (text or '').lower().split()
    return [c for c in controllers if all(w in c.name.lower() for w in words)] if words else []


def device_lookup(controllers):
    """{hardware ID: controller}. Templates can share an ID: the first by name
    answers, for the cards that store no template."""
    return {device: c for c in reversed(controllers) for device in c.ids}


def count_cards(rows, controllers):
    """{controller value: cards the filter of /list finds}, in one pass over the
    (card id, device key, template) rows of the public cards."""
    by_id, by_template, cards, found = {}, {}, {}, {c.value: 0 for c in controllers}
    for c in controllers:
        for device in c.ids:
            by_id.setdefault(device, []).append(c)
        if c.template:
            by_template.setdefault(c.template, []).append(c)
    taken = frozenset().union(*(c.taken for c in controllers))
    templates = frozenset().union(*(c.templates for c in controllers))
    for card, key, template in rows:
        cards.setdefault(card, []).append(((key or '').strip().upper(), template))
    for devices in cards.values():
        present = {key.split('::')[0] for key, _template in devices}
        used = set()
        for key, template in devices:
            device = key.split('::')[0]
            if device in taken:
                used.update(c.value for c in by_id[device] if not c.unless & present)
            elif template in templates:
                used.update(c.value for c in by_template.get(template, ()))
            else:
                used.update(c.value for c in by_id.get(device, []) + by_id.get(key, []))
        for value in used:
            found[value] += 1
    return found


def names_of(device_pairs, lookup, templates, keyboard='Keyboard'):
    """Names of the controllers of one card, from its 'key=template' pairs, the
    keyboard last: its photo card, else the template stored with the card, else
    the template its hardware ID belongs to now (alias added later), else the
    name stored with the card when it is no template. A device with neither is
    left out."""
    pairs = [p.partition('=') for p in (device_pairs or '').split('|')]
    present = {key.split('::')[0].strip().upper() for key, _sep, _template in pairs}
    names, has_keyboard = set(), False
    for key, _sep, template in pairs:
        key = key.strip().upper()
        device = key.split('::')[0]
        if device == 'KEYBOARD':
            has_keyboard = True
        elif device and device != 'MOUSE':
            known = lookup.get(device) or lookup.get(key)
            if known and not known.template and not known.unless & present:
                names.add(known.name)
            elif template in templates:
                names.add(templates[template])
            elif known:
                if known.template:
                    names.add(known.name)
            elif template:
                names.add(template)
    shown = sorted(names, key=str.lower)
    return shown + [keyboard] if has_keyboard else shown

"""Public "What's new" page: the site's milestones, written by hand, and the
controller news, read from the database (scripts.database.get_new_controller_dates).

Only what a player notices goes here: new controllers and visible changes of
the site; no bug fixes, infrastructure or security. A milestone is one short
sentence in English, marked with N_() so that pybabel extracts it, and
translated in translations/{de,fr}/LC_MESSAGES/messages.po.
"""
from datetime import date


def N_(message):
    """Mark a text for extraction; it is translated when the page is drawn."""
    return message


# Newest first is not required: the page sorts by date.
MILESTONES = [
    ('2026-07-04', N_('First card drawn on a photo of the controller (VIRPIL CDT-AEROMAX R), on beta.edrefcard.info.')),
    ('2026-11-16', N_('edrefcard.info now runs the new version of the site, tested since July on beta.edrefcard.info.')),
    ('2026-11-18', N_('New home page.')),
    ('2026-11-23', N_('Contact form, for a missing controller, a wrong card or anything else.')),
    ('2026-11-29', N_('The site is available in German and French, and a card can be drawn in German or French.')),
    ('2026-11-30', N_('The VKB S-TECS Modern Throttle cards are drawn on a photo of the throttle, '
                      'virtual-controller mode included.')),
    ('2026-12-06', N_('Every card uses the same symbols, chosen by a vote on the forum: arrows for directions, '
                      'a ring for a press, turning arrows for encoders, double arrows for axes.')),
    ('2026-12-06', N_('Visual keyboard in German QWERTZ.')),
    ('2026-12-08', N_('Each card lists the commands most players bind that it leaves unbound.')),
    ('2026-12-11', N_('Cards show the Manifest Scan Neutraliser of the Law and Disorder update, '
                      'and the on-foot Ping.')),
    ('2026-12-13', N_('New controller: your bindings can move to it from your card or your file, each button going '
                      'where the owners of the new controller put the same commands.')),
    ('2026-12-13', N_('Find a card: describe your controllers and how you play, and the search reads the controllers '
                      'and bindings of every public card, not only its title.')),
    ('2026-12-13', N_('Each card shows other public cards made for the same controllers, the closest bindings first.')),
    ('2026-12-13', N_('A controller sold with different modules can have several layouts: each card shows the one '
                      'that fits its bindings, and a link switches between them. First one: the VKB S-TECS '
                      'Modern Throttle Standard.')),
]


def entries(controller_news, translate, alias_name=lambda key: key):
    """Days of news, newest first: [{'date': date, 'milestones': [...],
    'cards': [names], 'aliases': [names]}]. translate(msgid) gives the text in
    the page's language; alias_name(legacy key) the name of the existing card."""
    days = {}

    def day(iso):
        try:
            when = date.fromisoformat(iso[:10])
        except ValueError:
            return None
        return days.setdefault(when, {'date': when, 'milestones': [], 'cards': [], 'aliases': []})

    for iso, text in MILESTONES:
        d = day(iso)
        if d is not None:
            d['milestones'].append(translate(text))
    for item in controller_news:
        d = day(item['date'])
        if d is None:
            continue
        key, name = ('cards', item['name']) if item['kind'] == 'card' else ('aliases', alias_name(item['name']))
        if name not in d[key]:
            d[key].append(name)
    for d in days.values():
        d['cards'].sort(key=str.lower)
        d['aliases'].sort(key=str.lower)
    return [days[k] for k in sorted(days, reverse=True)]

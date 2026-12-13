"""Public page: find a public card by describing it (scripts/card_search.py).

GET /search?q=<free text>
"""
from flask import Blueprint, current_app, render_template, request, url_for

from extensions import limiter
from i18n import _
from scripts import card_search, database, logError

search_bp = Blueprint('search', __name__)

MAX_QUERY = 200
LIMIT = 60


def setup_labels():
    """Setup tags a result meets, as shown under its title."""
    return {
        'hosas': 'HOSAS',
        'hotas': 'HOTAS',
        'pedals': _('rudder pedals'),
        'gamepad': _('gamepad'),
        'keyboard': _('keyboard and mouse'),
    }


def activity_labels():
    """Activities of the comparison line, in its order."""
    return {
        'exploration': _('exploration'),
        'combat': _('combat'),
        'OnFoot': _('on foot'),
        'SRV': _('SRV'),
        'Fighter': _('fighters'),
        'Head look': _('head look'),
        'Multicrew': _('multicrew'),
    }


# Always on the line; the others only when the card covers them.
MAIN_ACTIVITIES = ('exploration', 'combat', 'OnFoot', 'SRV')


def activity_line(counts, notable):
    """[{'label', 'count', 'notable'}] for the comparison line of a result."""
    line = []
    for key, label in activity_labels().items():
        count = counts.get(key, 0)
        if key in MAIN_ACTIVITIES or count >= card_search.ACTIVITY_MIN:
            line.append({'label': label, 'count': count, 'notable': key in notable})
    return line


def _date(value):
    if hasattr(value, 'strftime'):
        return value.strftime('%Y-%m-%d')
    return str(value or '')[:10]


SIMILAR_SHOWN = 5


def similar_items(run_id, xml=None):
    """Public cards for the same controllers, as shown at the foot of a card."""
    try:
        own = database.get_configuration(run_id) or {}
        found = card_search.similar(current_app.config['CONFIGS_FOLDER'], run_id, xml,
                                    limit=SIMILAR_SHOWN * 2, title=own.get('description'))
    except Exception as exc:
        logError(f'similar cards for {run_id}: {exc}\n')
        return []
    items = []
    for hit in found:
        row = database.get_configuration(hit['id'])
        if not row or not row.get('is_public'):
            continue
        description = row.get('description') or ''
        items.append({
            'url': url_for('web.show_binds', run_id=hit['id']),
            'description': '' if card_search.is_default_title(description) else description,
            # what differs from the card's own controllers, nothing when they are the same
            'extra': hit.get('extra', []),
            'missing': hit.get('missing', []),
            'activities': activity_line(hit.get('counts', {}), hit.get('notable', [])),
            'date': _date(row.get('created_at')),
        })
        if len(items) >= SIMILAR_SHOWN:
            break
    return items


@search_bp.route('/search')
@limiter.limit('30 per minute')
def search():
    query = request.args.get('q', '').strip()[:MAX_QUERY]
    found, items, unavailable = None, [], False
    if query:
        try:
            found = card_search.search(current_app.config['CONFIGS_FOLDER'], query, limit=LIMIT)
        except Exception as exc:
            logError(f'search: {exc}\n')
            found = None
        if found is None:
            unavailable = True
        else:
            labels = setup_labels()
            for hit in found['results']:
                row = database.get_configuration(hit['id'])
                if not row or not row.get('is_public'):
                    continue
                description = row.get('description') or ''
                items.append({
                    'url': url_for('web.show_binds', run_id=hit['id']),
                    'description': '' if card_search.is_default_title(description) else description,
                    'controllers': hit['controllers'],
                    'reasons': [labels.get(r, r) for r in hit['reasons']],
                    'activities': activity_line(hit.get('counts', {}), hit.get('notable', [])),
                    'date': _date(row.get('created_at')),
                })
    return render_template('search.html', query=query, items=items,
                           unavailable=unavailable, max_query=MAX_QUERY)

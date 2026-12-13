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


def reason_labels():
    """Facets a result meets, as shown under it."""
    return {
        'hosas': 'HOSAS',
        'hotas': 'HOTAS',
        'pedals': _('rudder pedals'),
        'gamepad': _('gamepad'),
        'keyboard': _('keyboard and mouse'),
        'OnFoot': _('on foot'),
        'SRV': _('SRV'),
        'Fighter': _('fighters'),
        'Scanners': _('exploration scanners'),
        'Galaxy map': _('galaxy map'),
        'Head look': _('head look'),
        'Multicrew': _('multicrew'),
    }


def _date(value):
    if hasattr(value, 'strftime'):
        return value.strftime('%Y-%m-%d')
    return str(value or '')[:10]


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
            labels = reason_labels()
            for hit in found['results']:
                row = database.get_configuration(hit['id'])
                if not row or not row.get('is_public'):
                    continue
                items.append({
                    'url': url_for('web.show_binds', run_id=hit['id']),
                    'description': row.get('description') or '',
                    'controllers': hit['controllers'],
                    'reasons': [labels.get(r, r) for r in hit['reasons']],
                    'date': _date(row.get('created_at')),
                })
    return render_template('search.html', query=query, items=items,
                           unavailable=unavailable, max_query=MAX_QUERY)

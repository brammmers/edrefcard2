"""Public page: move a player's bindings to another controller (scripts/transpose.py).

GET /transpose            upload form (?from=<card id> starts from a stored card)
POST /transpose           the moved file, offered for download, and what moved where
"""
import json
import re

from flask import Blueprint, abort, current_app, render_template, request

import i18n
from contact import same_origin
from extensions import limiter
from i18n import _
from scripts import card_language, database, logError
from scripts import transpose as tr
from scripts.controlsData import controls
from scripts.models import Config

transpose_bp = Blueprint('transpose', __name__)

MAX_BYTES = 512000
BINDINGS_FOLDER = r'%LOCALAPPDATA%\Frontier Developments\Elite Dangerous\Options\Bindings'
_ROOT = re.compile(r'<Root\s([^>]*)>')
_ATTR = re.compile(r'(\w+)="([^"]*)"')


def input_label(key, names=None):
    """Joy_12 -> "Button 12" in the page language, with the name of the control on the
    photo card when there is one ("Button 1 (TRIGGER)")."""
    kind, value, sign = tr.key_parts(key)
    if kind == 'button':
        text = _('Button %(n)s', n=value)
    elif kind == 'axis':
        text = _('%(axis)s axis', axis=value)
    elif kind == 'hat':
        directions = {'up': _('up'), 'down': _('down'), 'left': _('left'), 'right': _('right')}
        text = _('Hat %(n)s %(direction)s', n=value[0], direction=directions[value[1]])
    else:
        text = value
    if sign:
        text = f'{text} {sign}'
    name = (names or {}).get(tr.physical(key))
    return f'{text} ({name})' if name else text


def _control_names(target):
    """Input -> name of its box on a published photo card ({} for a legacy card)."""
    if not target['ref'].startswith('mapping:'):
        return {}
    try:
        row = database.get_controller_mapping(int(target['ref'].split(':', 1)[1]))
        snapshot = json.loads(row.get('published_snapshot') or 'null')
        mapping = json.loads((snapshot or row)['mapping_json'])
    except Exception:
        return {}
    names = {}
    for box in mapping.get('boxes', []):
        for item in box.get('rows', []):
            if item.get('joy') and box.get('label'):
                names.setdefault(item['joy'], box['label'])
    return names


def _file_name(xml):
    """Custom.4.2.binds: the name the game gives a preset file."""
    root = _ROOT.search(xml[:2000])
    attrs = dict(_ATTR.findall(root.group(1))) if root else {}
    parts = [attrs.get('PresetName') or 'Custom', attrs.get('MajorVersion') or '4',
             attrs.get('MinorVersion') or '0']
    name = '.'.join(re.sub(r'[^\w-]', '', p) or 'x' for p in parts)
    return f'{name}.binds'


def _card_xml(run_id):
    if not run_id or not Config.isValidName(run_id):
        return None
    path = Config(run_id).pathWithSuffix('.binds')
    try:
        return path.read_text(encoding='utf-8')
    except OSError:
        return None


def _uploaded_xml():
    """(xml, error message)."""
    file = request.files.get('bindings')
    if not file or not file.filename:
        return None, _('Choose your .binds file.')
    if not file.filename.endswith('.binds'):
        return None, _('Only .binds files are allowed')
    data = file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        return None, _('File too large. Maximum size is 500KB')
    try:
        xml = data.decode('utf-8')
    except UnicodeDecodeError:
        return None, _('Invalid file encoding. UTF-8 required')
    if '<Root' not in xml or xml.count('<!ENTITY') > 10:
        return None, _('This is not an Elite Dangerous bindings file.')
    return xml, None


def _controllers(xml, catalog, keypads):
    """Controllers of the file, named when EDRefCard knows them. A keypad whose
    bindings are only the game's default preset is left out (tr.keypads)."""
    names = {device: target['name'] for target in catalog for device, _ in target['ids']}
    return [{'id': device, 'name': names.get(device) or keypads.get(device.upper()), 'count': count}
            for device, count in tr.controllers_in(xml) if keypads.get(device.upper(), True)]


def _result(xml, old, target, new_id):
    """What the result part of the page shows."""
    data = tr.stats(current_app.config['CONFIGS_FOLDER'], [d for d, _ in target['ids']])
    rows, _mapping = tr.plan(xml, old, new_id, data)
    out = tr.rewrite(xml, old, new_id, rows)
    names = _control_names(target)
    lang = i18n.current() if i18n.current() in card_language.available() else 'en'
    order = {name: (c.get('Group', ''), c.get('Order', 0)) for name, c in controls.items()}
    groups = {'moved': [], 'spare': [], 'redo': []}
    with card_language.use(lang):
        for row in sorted(rows, key=lambda r: (order.get(r['command'], ('~', 0)), r['command'])):
            control = controls.get(row['command'])
            item = {
                'command': card_language.label(control) if control else row['command'],
                'mode': card_language.group(control['Group']) if control else '',
                'old': input_label(row['old']) if row['device'] == old else row['old'],
                'new': input_label(row['new'], names) if row['new'] else None,
                'modifiers': [input_label(k) for k in row['modifiers']],
                'new_modifiers': [input_label(k, names) for k in row['new_modifiers'] or []],
                'share': round(row['share'] * 100),
                'reason': row['reason'],
            }
            if row['device'] != old:
                item['old'] = f"{row['old']} ({row['device']})"
            if row['reason'] in ('unknown', 'modifier'):
                groups['redo'].append(item)
            elif row['reason'] == 'spare':
                groups['spare'].append(item)
            else:
                groups['moved'].append(item)
    return {'groups': groups, 'file': out, 'file_name': _file_name(xml),
            'cards': data['cards'], 'total': len(rows)}


@transpose_bp.route('/transpose', methods=['GET', 'POST'])
@limiter.limit('20 per hour', methods=['POST'])
@limiter.limit('60 per minute', methods=['GET'])
def transpose():
    try:
        catalog = tr.catalog()
    except Exception as e:
        logError(f'transpose: catalog unavailable: {e}\n')
        catalog = []
    try:
        keypads = tr.keypads()
    except Exception as e:
        logError(f'transpose: keypads unavailable: {e}\n')
        keypads = {}
    context = {'catalog': catalog, 'keypads': keypads, 'error': None, 'result': None, 'values': {},
               'bindings_folder': BINDINGS_FOLDER,
               'ids_json': {t['ref']: t['ids'] for t in catalog}}
    run_id = (request.values.get('from') or '').strip()
    xml = _card_xml(run_id) if run_id else None
    if run_id and xml is None:
        run_id = ''
    context['from_card'] = run_id
    context['controllers'] = _controllers(xml, catalog, keypads) if xml else []

    if request.method == 'GET':
        return render_template('transpose.html', **context)

    if not same_origin():
        abort(403, description='Cross-origin request blocked')
    values = {key: (request.form.get(key) or '').strip() for key in ('old', 'target', 'new_id')}
    context['values'] = values
    if xml is None:
        xml, error = _uploaded_xml()
        if error:
            context['error'] = error
            return render_template('transpose.html', **context), 400
        context['controllers'] = _controllers(xml, catalog, keypads)
    target = next((t for t in catalog if t['ref'] == values['target']), None)
    present = {c['id'] for c in context['controllers']}
    if values['old'] not in present:
        context['error'] = _('Choose the controller you are leaving: it must be one of the file.')
    elif target is None:
        context['error'] = _('Choose your new controller in the list.')
    else:
        ids = [d for d, _ in target['ids']]
        new_id = values['new_id'] if values['new_id'] in ids else ids[0]
        if new_id == values['old']:
            context['error'] = _('This file already uses that controller.')
        else:
            try:
                context['result'] = _result(xml, values['old'], target, new_id)
            except Exception as e:
                logError(f'transpose failed: {e}\n')
                context['error'] = _('Something went wrong. Please try again later.')
            context['target'] = target
            context['new_id'] = new_id
    status = 400 if context['error'] else 200
    return render_template('transpose.html', **context), status

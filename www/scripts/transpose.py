"""Move a player's bindings from one controller to another.

A player who changes controller starts again from an empty .binds. Here the bindings of the
old controller move to the new one, input by input, following what the owners of the new
controller do (read from the stored cards: no model, no guess):

- statistics of a controller = for each command, the inputs it is bound to on that
  controller's cards (bindings that need a modifier on the same controller are left out:
  they say where a shifted layer goes, not where the command lives);
- each input of the old controller moves as a whole, with every command it carries (ship
  fire and SRV fire stay on one trigger), to the input of the new controller where the
  owners put those commands most; the inputs that agree most are placed first and each new
  input takes one old input, so no conflict can appear;
- an axis goes to an axis, a button or hat direction to a button or hat direction; inputs
  of the new controller the player already uses are left alone;
- modifiers follow their input when it moved; the rest (commands no owner binds, a
  modifier input without commands) is listed for the player to redo by hand.

Only the slots of the old controller change: keyboard, mouse and other controllers stay as
they are, and the file keeps its layout (text edits, not an XML rewrite).
"""
import collections
import hashlib
import json
import random
import re
import time
from pathlib import Path

from . import binds_text

# Cards read for the statistics of one controller.
SAMPLE = 400
# A target needs this many cards to be offered.
MIN_CARDS = 30
# An input proposed for a command needs this many owners.
MIN_OWNERS = 2
# Statistics files are computed again after a week.
STATS_MAX_AGE = 7 * 24 * 3600
STATS_DIR = '_transpose'

NOT_CONTROLLERS = {'Keyboard', 'Mouse', '{NoDevice}', ''}

_MODIFIER = re.compile(r'<Modifier\s+Device="([^"]*)"\s+Key="([^"]*)"\s*/>')


def slots(xml):
    """(command, slot, device, key, [(modifier device, key), ...]) for every bound slot."""
    for _start, _end, command, inner in binds_text.blocks(xml):
        for slot in binds_text.SLOT.finditer(inner):
            device, key = slot.group(2), slot.group(3)
            if device in ('{NoDevice}', '') or not key:
                continue
            yield command, slot.group(1), device, key, _MODIFIER.findall(slot.group(4) or '')


def controllers_in(xml):
    """Controllers of a .binds file and how many commands each one carries, most used first."""
    count = collections.Counter(device for _, _, device, _, _ in slots(xml)
                                if device not in NOT_CONTROLLERS)
    return count.most_common()


def key_parts(key):
    """('button', '12', ''), ('axis', 'RZ', '+'), ('hat', ('1', 'up'), '') or ('other', key, '')."""
    sign = ''
    if key.startswith(('Pos_', 'Neg_')):
        sign = '+' if key.startswith('Pos_') else '-'
        key = key[4:]
    m = re.fullmatch(r'Joy_(\d+)', key)
    if m:
        return 'button', m.group(1), sign
    m = re.fullmatch(r'Joy_(R?[XYZ]|[UV])Axis', key)
    if m:
        return 'axis', m.group(1), sign
    m = re.fullmatch(r'Joy_POV(\d)(Up|Down|Left|Right)', key)
    if m:
        return 'hat', (m.group(1), m.group(2).lower()), sign
    return 'other', key, sign


def key_label(key):
    """Joy_12 -> Button 12, Pos_Joy_ZAxis -> Z axis +, Joy_POV1Up -> Hat 1 up (English)."""
    kind, value, sign = key_parts(key)
    text = {'button': lambda: f'Button {value}', 'axis': lambda: f'{value} axis',
            'hat': lambda: f'Hat {value[0]} {value[1]}', 'other': lambda: value}[kind]()
    return f'{text} {sign}' if sign else text


# ---- targets and their statistics -------------------------------------------------

_CATALOG = {'at': 0.0, 'data': None}
_CATALOG_SECONDS = 3600


def keypads():
    """{hardware ID: name} of the keypads that type keyboard keys (reads_keyboard
    cards, Razer Tartarus). None is offered as a new controller: which key sends
    what is set by each player. The name is '' when the keypad has no joystick
    input of its own: its bindings in a file are the game's default preset, not
    a controller to leave."""
    from . import database
    found = {}
    for row in database.get_published_controller_mappings():
        try:
            mapping = json.loads(row.get('mapping_json') or '{}')
        except ValueError:
            continue
        if not mapping.get('reads_keyboard'):
            continue
        own = any('Joy_' in str(line.get('joy') or '')
                  for box in mapping.get('boxes') or [] for line in box.get('rows') or [])
        for device in mapping.get('device_ids') or [row['device_id']]:
            found[str(device).upper()] = (row.get('device_name') or '') if own else ''
    return found


def catalog():
    """Controllers a player can move to: those with enough stored cards.

    [{'ref': 'legacy:<key>' | 'mapping:<id>', 'name', 'cards', 'ids': [[id, cards], ...]}],
    by name; ids most used first (the first one is written in the new file by default)."""
    if _CATALOG['data'] is not None and time.time() - _CATALOG['at'] < _CATALOG_SECONDS:
        return _CATALOG['data']
    from . import database
    from .bindingsData import apply_legacy_device_aliases, supportedDevices
    from .device_names import legacy_name

    apply_legacy_device_aliases(database.list_legacy_device_aliases())
    targets = {}
    for key, device in supportedDevices.items():
        if key == 'Keyboard':
            continue
        ids = {h.split('::')[0] for h in device.get('HandledDevices', [])} - NOT_CONTROLLERS
        targets[f'legacy:{key}'] = {'name': legacy_name(key), 'ids': ids}
    for row in database.get_published_controller_mappings():
        try:
            mapping = json.loads(row.get('mapping_json') or '{}')
        except ValueError:
            mapping = {}
        if mapping.get('reads_keyboard'):
            continue  # see keypads()
        ids = {str(d) for d in mapping.get('device_ids') or [row['device_id']]}
        name = row.get('device_name') or mapping.get('title') or f'mapping {row["id"]}'
        targets[f'mapping:{row["id"]}'] = {'name': name, 'ids': ids}
        # a published photo card replaces the legacy card of the same IDs
        for target in list(targets.values()):
            if target is not targets[f'mapping:{row["id"]}']:
                target['ids'] -= ids
    with database.get_db() as conn:
        counts = collections.Counter()
        for (device_key,) in conn.execute('SELECT device_key FROM config_devices'):
            counts[device_key.split('::')[0]] += 1
    data = []
    for ref, target in targets.items():
        ids = sorted(([d, counts.get(d, 0)] for d in target['ids'] if counts.get(d)),
                     key=lambda item: (-item[1], item[0]))
        cards = sum(n for _, n in ids)
        if cards >= MIN_CARDS:
            data.append({'ref': ref, 'name': target['name'], 'cards': cards, 'ids': ids})
    data.sort(key=lambda t: t['name'].lower())
    _CATALOG.update(at=time.time(), data=data)
    return data


def compute_stats(configs_dir, ids, seed=1):
    """{'cards': n, 'commands': {command: {slot kind: {key: owners}}}} for these hardware IDs.

    Slot kind is 'axis' (Binding element) or 'button' (Primary/Secondary)."""
    from . import database

    ids = set(ids)
    with database.get_db() as conn:
        run_ids = sorted({run_id for run_id, device_key in conn.execute(
            'SELECT config_id, device_key FROM config_devices')
            if device_key.split('::')[0] in ids})
    if len(run_ids) > SAMPLE:
        run_ids = random.Random(seed).sample(run_ids, SAMPLE)
    commands = collections.defaultdict(lambda: {'axis': collections.Counter(),
                                                'button': collections.Counter()})
    cards = 0
    for run_id in run_ids:
        path = Path(configs_dir) / run_id[:2] / f'{run_id}.binds'
        try:
            xml = path.read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue
        seen = set()
        for command, slot, device, key, modifiers in slots(xml):
            if device in ids and not any(d in ids for d, _ in modifiers):
                seen.add((command, 'axis' if slot == 'Binding' else 'button', key))
        if seen:
            cards += 1
        for command, kind, key in seen:
            commands[command][kind][key] += 1
    return {'cards': cards, 'commands': {c: {k: dict(v) for k, v in kinds.items() if v}
                                         for c, kinds in commands.items()}}


def stats(configs_dir, ids, now=None):
    """compute_stats() kept a week in configs/_transpose/."""
    name = hashlib.sha1(','.join(sorted(ids)).encode()).hexdigest()[:16]
    path = Path(configs_dir) / STATS_DIR / f'{name}.json'
    now = time.time() if now is None else now
    try:
        if now - path.stat().st_mtime < STATS_MAX_AGE:
            return json.loads(path.read_text('utf-8'))
    except (OSError, ValueError):
        pass
    data = compute_stats(configs_dir, ids)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data), 'utf-8')
    tmp.replace(path)
    return data


# ---- the move ----------------------------------------------------------------------

def physical(key):
    """Pos_Joy_ZAxis -> Joy_ZAxis: a half axis used as a button is still that axis."""
    return key[4:] if key.startswith(('Pos_', 'Neg_')) else key


def _is_axis(key):
    return 'Axis' in physical(key)


def _moved(key, mapping):
    """The key on the new controller, or None when its input did not move."""
    target = mapping.get(physical(key))
    if target is None:
        return None
    return key[:4] + target if key != physical(key) else target


def plan(xml, old_device, new_device, data):
    """Where each binding of old_device goes on new_device.

    Returns (rows, mapping). mapping: old input -> new input. One row per slot that uses
    the old controller: {'command', 'slot', 'device', 'old', 'new', 'modifiers',
    'new_modifiers', 'owners', 'share', 'reason'}; new is None when the binding cannot be
    moved and reason says why ('unknown': no owner binds these commands on a free input,
    'modifier': its modifier input did not move); reason 'spare' with a new key = moved to a
    free input because its usual places were taken. share = owners of the command on the
    new input / owners binding the command on the new controller."""
    bound = list(slots(xml))
    busy = {physical(key) for _, _, device, key, _ in bound if device == new_device != old_device}
    rows, by_input = [], collections.defaultdict(list)
    for command, slot, device, key, modifiers in bound:
        held = [k for d, k in modifiers if d == old_device]
        if device != old_device and not held:
            continue
        row = {'command': command, 'slot': slot, 'device': device, 'old': key, 'new': None,
               'modifiers': held, 'new_modifiers': None, 'owners': 0, 'share': 0.0,
               'reason': None}
        rows.append(row)
        if device == old_device:
            by_input[physical(key)].append(row)

    def owners(row):
        found = data['commands'].get(row['command'], {}).get(
            'axis' if row['slot'] == 'Binding' else 'button', {})
        per = collections.Counter()
        for key, n in found.items():
            per[physical(key)] += n
        return per, sum(found.values())

    scores = collections.Counter()
    for old_input, items in by_input.items():
        for row in items:
            per, total = owners(row)
            for new_input, n in per.items():
                if n >= MIN_OWNERS and new_input not in busy \
                        and _is_axis(new_input) == _is_axis(old_input):
                    scores[(old_input, new_input)] += n / total
    mapping, used = {}, set()
    for (old_input, new_input), _ in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0])):
        if old_input not in mapping and new_input not in used:
            mapping[old_input] = new_input
            used.add(new_input)
    # Inputs left over (their places were taken): the free inputs of the same type that
    # the owners use least, so nothing the player had is lost.
    usage = collections.Counter()
    for kinds in data['commands'].values():
        for found in kinds.values():
            for key, n in found.items():
                usage[physical(key)] += n
    spare = sorted((key for key, n in usage.items() if n >= MIN_OWNERS
                    and key not in used and key not in busy),
                   key=lambda key: (usage[key], key))
    # commands the owners know first, then the inputs carrying the most commands
    known = {i: sum(1 for row in items if owners(row)[1]) for i, items in by_input.items()}
    left = sorted((i for i in by_input if i not in mapping),
                  key=lambda i: (-known[i], -len(by_input[i]), i))
    for old_input in left:
        new_input = next((k for k in spare if _is_axis(k) == _is_axis(old_input)), None)
        if new_input is not None:
            spare.remove(new_input)
            mapping[old_input] = new_input
            for row in by_input[old_input]:
                row['reason'] = 'spare'

    for row in rows:
        moved_modifiers = [_moved(k, mapping) for k in row['modifiers']]
        if None in moved_modifiers:
            row['reason'] = 'modifier'
            continue
        row['new_modifiers'] = moved_modifiers
        if row['device'] != old_device:      # another device's key held with a modifier
            continue
        row['new'] = _moved(row['old'], mapping)
        if row['new'] is None:
            row['reason'] = 'unknown'
            continue
        per, total = owners(row)
        row['owners'] = per.get(physical(row['new']), 0)
        row['share'] = round(row['owners'] / total, 2) if total else 0.0
    return rows, mapping


def rewrite(xml, old_device, new_device, rows):
    """The .binds text with the old controller's slots moved (or cleared when they cannot be)."""
    where = {(row['command'], row['slot']): row for row in rows}

    def slot(match, command):
        row = where.get((command, match.group(1)))
        if row is None:
            return match.group(0)
        if row['device'] == old_device and row['new'] is None:
            return f'<{match.group(1)} Device="{{NoDevice}}" Key="" />'
        text = match.group(0)
        if row['device'] == old_device:
            text = text.replace(f'Device="{old_device}" Key="{row["old"]}"',
                                f'Device="{new_device}" Key="{row["new"]}"', 1)
        for old, new in zip(row['modifiers'], row['new_modifiers'] or []):
            text = text.replace(f'<Modifier Device="{old_device}" Key="{old}"',
                                f'<Modifier Device="{new_device}" Key="{new}"', 1)
        return text

    return binds_text.replace_blocks(
        xml, lambda command, inner: binds_text.SLOT.sub(lambda m: slot(m, command), inner))

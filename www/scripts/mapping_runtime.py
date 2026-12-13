"""Pure input-matching rules shared by parsing, rendering and coverage checks."""
import re


def normalize_input(key):
    return key[4:] if key.startswith(('Neg_', 'Pos_')) else key


def matches_input(mapped_key, input_key):
    """A full axis covers both directions; a half-axis only covers itself."""
    if mapped_key.startswith(('Neg_', 'Pos_')):
        return mapped_key == input_key
    return mapped_key == normalize_input(input_key)


def missing_inputs(mapping, keys):
    mapped = [row.get('joy', '') for box in mapping.get('boxes', [])
              for row in box.get('rows', []) if row.get('joy')]
    return sorted(key for key in set(keys)
                  if not any(matches_input(candidate, key) for candidate in mapped))


def used_inputs(physical_keys, modifiers, device_ids, device_index):
    """Include modifier-only buttons as well as ordinary bound actions."""
    used = {control.get('InputKey', pk['Key'])
            for pk in physical_keys.values()
            if pk['Device'] in device_ids and int(pk['DeviceIndex']) == device_index
            for bind in pk.get('Binds', {}).values()
            for control in bind.get('Controls', {}).values()}
    for entries in modifiers.values():
        for modifier in entries:
            if (modifier.get('Device') in device_ids and
                    int(modifier.get('DeviceIndex', 0)) == device_index and
                    modifier.get('Key') and modifier['Key'] != 'HOLD'):
                used.add(modifier['Key'])
    return used


def bound_commands(physical_keys, device_ids, device_index):
    """{input key: [command names]} bound on one controller."""
    bound = {}
    for pk in physical_keys.values():
        if pk['Device'] not in device_ids or int(pk['DeviceIndex']) != device_index:
            continue
        for bind in pk.get('Binds', {}).values():
            for name, control in bind.get('Controls', {}).items():
                bound.setdefault(control.get('InputKey', pk['Key']), []).append(name)
    return bound


# A command whose name says a direction ('UI_Left', 'UpThrustButton', 'CamZoomIn')
# tells which way the player expects the input to go.
_DIRECTION = re.compile(r'(Left|Right|Up|Down)(?![a-z])|Zoom(In|Out)(?![a-z])')


def command_direction(name):
    match = _DIRECTION.search(name)
    if not match:
        return None
    if match.group(2):
        return 'up' if match.group(2) == 'In' else 'down'
    return match.group(1).lower()


def layout_score(mapping, bound):
    """How well a layout of a controller fits the bindings of one card.

    +1 for each bound command whose direction matches the arrow of its input on
    this layout, -1 when it points the other way, -2 for each bound input the
    layout does not have. Two layouts of the same hardware ID (other modules,
    other numbering) are told apart this way."""
    symbols = {}
    for box in mapping.get('boxes', []):
        for row in box.get('rows', []):
            if row.get('joy') and row.get('symbol') in ('up', 'down', 'left', 'right'):
                symbols[row['joy']] = row['symbol']
    score = -2 * len(missing_inputs(mapping, bound))
    for key, names in bound.items():
        arrow = symbols.get(key)
        if not arrow:
            continue
        for name in names:
            direction = command_direction(name)
            if direction == arrow:
                score += 1
            elif direction:
                score -= 1
    return score


def choose_layout(candidates, bound, wanted=None):
    """The layout to draw among [(mapping_id, mapping)], the default first.

    wanted: mapping ids the reader picked on the page; otherwise the best
    layout_score, the default on a tie."""
    if wanted:
        for mapping_id, mapping in candidates:
            if mapping_id in wanted:
                return mapping_id, mapping
    best = candidates[0]
    best_score = layout_score(best[1], bound) if len(candidates) > 1 else 0
    for candidate in candidates[1:]:
        score = layout_score(candidate[1], bound)
        if score > best_score:
            best, best_score = candidate, score
    return best


def mapping_software_warning(devices):
    if not any(key.split('::')[0] == 'ThrustMasterWarthogCombined' for key in devices):
        return ''
    return ('<h2>Virtual Warthog device detected</h2>'
            'This bindings file refers to a combined virtual Warthog device, '
            'commonly created by Thrustmaster TARGET. This does not establish '
            'which software is currently running. If controls are missing, '
            'check the virtual-device mapping and the in-game bindings.')

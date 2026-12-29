"""Unknown controllers: which supported controller each one behaves like.

A manufacturer often ships the same hardware under a new USB ID (new firmware, another
module, a re-flashed base). Players then get the "unknown controller" banner although a
card exists. Each pending unknown ID of the triage queue is compared, by usage, with the
supported IDs of the same manufacturer:

- profile of an ID = for each input (Neg_/Pos_ folded into the axis), the commands players
  bind to it, read from the stored cards that contain the ID;
- score of unknown U against known K = for each input of U, cosine of the two command
  distributions, weighted by how many U cards bind that input. Two halves of the cards of
  the same supported controller reach 0.67 to 0.96 (median 0.88, 2026-12-12).

The overall score is not enough: on 2026-12-12 a VIRPIL ID with another button numbering
(33448194, rejected) scored 0.68, a true variant (33444391, attached) 0.69. Buttons and the
other inputs (axes, hats) are therefore scored apart, and the share of U's inputs that match
nothing is reported. Only IDs of the same manufacturer are proposed: generic joysticks look
like the Thrustmaster T.Flight Stick X because they keep the game's default bindings, which
says nothing about the hardware.

The report is stored in configs/unknown_report.json (read by /admin/controllers). The hourly
scheduler of app.py computes it again every Monday and sends a Discord summary
(run_weekly); `flask unknown-report` computes it on demand. A mapper still validates every
alias: the report only proposes.
"""
import collections
import json
import logging
import math
import random
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import binds_text

logger = logging.getLogger(__name__)

FILENAME = 'unknown_report.json'
# Monday (weekday 0), 08:00 UTC: one report a week.
REPORT_WEEKDAY, REPORT_HOUR = 0, 8
# Cards read per supported ID (enough for a stable profile, bounded run time).
SAMPLE = 120
# Fewer cards than this for the unknown ID: the scores are only a hint.
MIN_CARDS = 3
# Fewer inputs than this: nothing is proposed. A single axis bound to the throttle matches
# any controller (334401F7, one axis, was "likely" a WarBRD stick on 2026-12-28).
MIN_INPUTS = 5
# Discord limits an embed description to 4096 characters.
MAX_LENGTH = 3800

# USB vendor IDs (first four hex digits of the hardware ID) seen on EDRefCard.
VENDORS = {
    '231D': 'VKB', '3344': 'VIRPIL', '044F': 'Thrustmaster', '046D': 'Logitech',
    '06A3': 'Saitek / Logitech', '0738': 'Mad Catz / Saitek', '068E': 'CH Products',
    '10F5': 'Turtle Beach', '346E': 'Moza', '4098': 'WinWing', '045E': 'Microsoft',
    '054C': 'Sony', '1532': 'Razer', '2DC8': '8BitDo', '0F0D': 'Hori', '0E8F': 'GreenAsia',
    '0079': 'DragonRise (generic)', '03EB': 'Atmel (DIY)', '1209': 'pid.codes (DIY)',
    '2341': 'Arduino (DIY)', '1B4F': 'SparkFun (DIY)', '0483': 'STMicro (DIY)',
    '16C0': 'V-USB (DIY)', '16D0': 'MCS (DIY)', '1DD2': 'Leo Bodnar', '3EB0': 'Turtle Beach',
}
# Boards that many unrelated home-made or generic controllers share: never an alias.
GENERIC_VENDORS = {'0079', '03EB', '1209', '2341', '1B4F', '0483', '16C0', '16D0', '0E8F'}

_SLOT = re.compile(r'Device="([0-9A-Fa-f]{8})"\s+Key="([^"]+)"')
_BUTTON = re.compile(r'Joy_\d+$')
_PRESET = re.compile(r'<Root\s[^<>]*PresetName="([^"]*)"')
_USB_ID = re.compile(r'[0-9A-F]{8}')


def vendor(device_id):
    return VENDORS.get(device_id[:4].upper(), '')


def _cos(a, b):
    num = sum(v * b.get(k, 0) for k, v in a.items())
    den = math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values()))
    return num / den if den else 0.0


def read_profiles(configs_dir, wanted):
    """wanted: run id -> hardware IDs to read in that card.

    Returns (profiles, uses, presets): profiles[dev][input] = Counter of commands,
    uses[dev][input] = number of cards binding that input, presets[dev] = Counter of the
    game presets the cards were made from (a default preset binds the same inputs on any
    hardware, so it can explain a high score)."""
    profiles = collections.defaultdict(lambda: collections.defaultdict(collections.Counter))
    uses = collections.defaultdict(collections.Counter)
    presets = collections.defaultdict(collections.Counter)
    for run_id, devices in wanted.items():
        path = Path(configs_dir) / run_id[:2] / f'{run_id}.binds'
        try:
            xml = path.read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue
        seen = collections.defaultdict(set)
        for _start, _end, command, inner in binds_text.blocks(xml):
            for dev, key in _SLOT.findall(inner):
                dev = dev.upper()
                if dev in devices:
                    key = re.sub(r'^(Neg|Pos)_', '', key)
                    profiles[dev][key][command] += 1
                    seen[dev].add(key)
        preset = _PRESET.search(xml[:2000])
        for dev, keys in seen.items():
            uses[dev].update(keys)
            presets[dev][preset.group(1) if preset else ''] += 1
    return profiles, uses, presets


def compare(prof_u, uses_u, prof_k):
    """Scores of an unknown profile against a known one (see the module docstring)."""
    parts = {'all': [0.0, 0], 'buttons': [0.0, 0], 'other': [0.0, 0]}
    unmatched = 0
    for key, weight in uses_u.items():
        c = _cos(prof_u[key], prof_k[key]) if key in prof_k else 0.0
        if c < 0.1:
            unmatched += weight
        for part in ('all', 'buttons' if _BUTTON.match(key) else 'other'):
            parts[part][0] += weight * c
            parts[part][1] += weight
    total = parts['all'][1]
    if not total:
        return None

    def ratio(part):
        value, weight = parts[part]
        return round(value / weight, 3) if weight else None

    return {'score': ratio('all'), 'buttons': ratio('buttons'), 'other': ratio('other'),
            'unmatched': round(unmatched / total, 3)}


def confidence(match, cards, inputs=MIN_INPUTS):
    """'strong', 'possible' or None.

    Thresholds from the 2026-12-12 review: attached variants scored buttons 0.65 / 0.80 and
    axes 0.89 / 0.85; 33448194, rejected (another button numbering), reaches buttons 0.60."""
    if match is None or match['score'] < 0.45 or inputs < MIN_INPUTS:
        return None
    parts_ok = all(match[p] is None or match[p] >= 0.62 for p in ('buttons', 'other'))
    if match['score'] >= 0.6 and parts_ok and match['unmatched'] <= 0.25 and cards >= MIN_CARDS:
        return 'strong'
    return 'possible'


def known_devices():
    """Supported hardware ID -> target {'kind', 'target', 'name'}.

    kind 'legacy' (legacy card or one of its reviewed aliases, target = legacy key) or
    'mapping' (published data-driven card, target = mapping id)."""
    from . import database
    from .bindingsData import apply_legacy_device_aliases, supportedDevices

    apply_legacy_device_aliases(database.list_legacy_device_aliases())
    known = {}
    for key, device in supportedDevices.items():
        if key == 'Keyboard':
            continue
        for handled in device.get('HandledDevices', []):
            dev = handled.split('::')[0].upper()
            if re.fullmatch(r'[0-9A-F]{8}', dev):
                known.setdefault(dev, {'kind': 'legacy', 'target': key, 'name': key})
    for row in database.get_published_controller_mappings():
        try:
            mapping = json.loads(row.get('mapping_json') or '{}')
        except ValueError:
            mapping = {}
        name = row.get('device_name') or mapping.get('title') or f'mapping {row["id"]}'
        for dev in mapping.get('device_ids') or [row['device_id']]:
            known[str(dev).upper()] = {'kind': 'mapping', 'target': row['id'], 'name': name}
    return known


def compute(configs_dir, seed=1):
    """Compare every pending unknown ID with the supported IDs of its manufacturer."""
    from . import database

    started = time.time()
    known = known_devices()
    pending = {row['device_id'].upper(): row for row in database.list_unknown_devices()
               if row['device_id'].upper() not in known}
    cards = collections.defaultdict(set)
    with database.get_db() as conn:
        for run_id, device_key in conn.execute('SELECT config_id, device_key FROM config_devices'):
            dev = device_key.split('::')[0].upper()
            if dev in pending or dev in known:
                cards[dev].add(run_id)

    vendors = {dev[:4] for dev in pending if dev[:4] not in GENERIC_VENDORS}
    candidates = sorted(dev for dev in known if dev[:4] in vendors and cards.get(dev))
    rng = random.Random(seed)
    wanted = collections.defaultdict(set)
    for dev in pending:
        for run_id in cards.get(dev, ()):
            wanted[run_id].add(dev)
    for dev in candidates:
        ids = sorted(cards[dev])
        for run_id in (rng.sample(ids, SAMPLE) if len(ids) > SAMPLE else ids):
            wanted[run_id].add(dev)
    profiles, uses, presets = read_profiles(configs_dir, wanted)

    devices = []
    for dev, row in pending.items():
        entry = {'device_id': dev, 'vendor': vendor(dev), 'cards': len(cards.get(dev, ())),
                 'inputs': len(uses.get(dev, ())), 'sightings': row.get('sighting_count'),
                 'first_seen': str(row.get('first_seen') or ''),
                 'last_run_id': row.get('last_run_id'), 'match': None}
        if presets.get(dev):
            name, count = presets[dev].most_common(1)[0]
            entry['preset'] = {'name': name, 'share': round(count / sum(presets[dev].values()), 2)}
        if not _USB_ID.fullmatch(dev):
            entry['note'] = 'not a USB ID'
        elif dev[:4] in GENERIC_VENDORS:
            entry['note'] = 'generic board'
        elif uses.get(dev):
            best = None
            for k in candidates:
                if k[:4] != dev[:4] or k not in profiles:
                    continue
                scores = compare(profiles[dev], uses[dev], profiles[k])
                if scores and (best is None or scores['score'] > best['score']):
                    best = {**scores, 'known_id': k, **known[k]}
            if best:
                best['confidence'] = confidence(best, entry['cards'], entry['inputs'])
                entry['match'] = best
        devices.append(entry)
    rank = {'strong': 0, 'possible': 1, None: 2}
    devices.sort(key=lambda e: (rank[(e['match'] or {}).get('confidence')], -e['cards'],
                                e['device_id']))
    return {'generated_at': datetime.now(UTC).isoformat(timespec='seconds'),
            'seconds': round(time.time() - started, 1), 'cards_read': len(wanted),
            'devices': devices}


def write(data, configs_dir):
    path = Path(configs_dir) / FILENAME
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, indent=1), 'utf-8')
    tmp.replace(path)
    return path


def load(configs_dir):
    """The stored report, or None."""
    try:
        return json.loads((Path(configs_dir) / FILENAME).read_text('utf-8'))
    except (OSError, ValueError):
        return None


def _line(entry, web_root):
    head = f'`{entry["device_id"]}` {entry["vendor"] or "unknown vendor"}, ' \
           f'{entry["cards"]} card{"s" if entry["cards"] != 1 else ""}'
    match = entry.get('match')
    if match and match.get('confidence'):
        parts = ', '.join(f'{label} {match[key]:.2f}' for key, label in
                          (('buttons', 'buttons'), ('other', 'axes')) if match[key] is not None)
        return f'{head}: **{match["name"]}** (like {match["known_id"]}), ' \
               f'score {match["score"]:.2f} ({parts})'
    if entry.get('last_run_id'):
        return f'{head}, [{entry["last_run_id"]}]({web_root}binds/{entry["last_run_id"]})'
    return head


def new_since(data):
    """Date (database format) after which an ID counts as new: the report before this one,
    or a week before it when that date is not stored."""
    if not data or not data.get('generated_at'):
        return None
    before = data.get('previous_at')
    if not before:
        before = (datetime.fromisoformat(data['generated_at']) - timedelta(days=7)).isoformat()
    return before.replace('T', ' ')[:19]


def grouped(devices, since=None):
    """(strong, possible, new, others): the groups of the Discord report and of
    /admin/controllers, so that both always show the same thing."""
    groups = ([], [], [], [])
    for entry in devices:
        level = (entry.get('match') or {}).get('confidence')
        if level:
            groups[0 if level == 'strong' else 1].append(entry)
        else:
            groups[2 if since and str(entry.get('first_seen') or '') > since else 3].append(entry)
    return groups


def summary(data, web_root, since=None):
    """Discord text: likely aliases, then the IDs first seen since the previous report."""
    devices = data['devices']
    strong, possible, new, _others = grouped(devices, since)
    lines = [f'{len(devices)} unknown IDs pending. '
             f'[Review them]({web_root}admin/controllers#unknown-devices)']
    for title, group in (('Same hardware as a supported controller, likely', strong),
                         ('Possibly the same hardware, check the inputs', possible),
                         ('New since the last report, no match', new)):
        if group:
            lines.append(f'\n**{title}**')
            lines.extend(_line(e, web_root) for e in group[:10])
            if len(group) > 10:
                lines.append(f'and {len(group) - 10} more')
    text = '\n'.join(lines)
    if len(text) > MAX_LENGTH:
        text = text[:MAX_LENGTH].rsplit('\n', 1)[0] + '\n(truncated)'
    return text


def refresh(configs_dir):
    previous = load(configs_dir)
    data = compute(configs_dir)
    data['previous_at'] = previous.get('generated_at') if previous else None
    write(data, configs_dir)
    return data


def run_weekly(configs_dir, now=None, notifier=None, web_root=None):
    """Scheduler entry point (hourly). Every Monday at REPORT_HOUR: compute the report and
    send the Discord summary. At any other hour: compute it only when no report exists yet
    (first start), without sending. Returns the text sent, or None. Never raises."""
    now = now or datetime.now(UTC)
    previous = load(configs_dir)
    due = now.weekday() == REPORT_WEEKDAY and now.hour == REPORT_HOUR
    if previous and due:
        try:
            age = now - datetime.fromisoformat(previous['generated_at'])
            due = age.total_seconds() > 20 * 3600   # a restarted scheduler runs it once
        except (KeyError, ValueError):
            pass
    if not due and previous is not None:
        return None
    try:
        data = refresh(configs_dir)
    except Exception as exc:
        logger.error('Unknown controllers report failed: %s', exc)
        return None
    logger.info('Unknown controllers report: %s IDs, %s cards read in %s s',
                len(data['devices']), data['cards_read'], data['seconds'])
    if not due:
        return None
    try:
        if web_root is None:
            from .models import Config
            web_root = Config.webRoot()
        if notifier is None:
            from admin.backup import DiscordNotifier
            notifier = DiscordNotifier.from_settings()
        since = previous['generated_at'].replace('T', ' ')[:19] if previous else None
        text = summary(data, web_root, since)
        if notifier.send_notification('Unknown controllers: weekly report', text, success=True):
            return text
    except Exception as exc:
        logger.error('Unknown controllers report not sent: %s', exc)
    return None

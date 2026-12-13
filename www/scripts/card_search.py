"""Natural-language search of the public cards.

The descriptions players give their cards are tiny (median 14 characters:
"x56", "kr_VKB_2"), so the search reads what a card really holds: its
controllers and what they are bound to. Once a day (`refresh_if_stale`, also
`flask card-search-index`) every public card gets a profile and a short English
text built from its .binds file; the text is embedded through OpenRouter and
indexed in SQLite FTS5. Vectors are kept by text hash, so a card is embedded
again only when its text changes.

A query goes through three branches fused by reciprocal rank (the mechanism of
Cinepite's lib/semantic.ts): facets read in the query without any model
(controllers, setup, activities), the dense branch (cosine over the vectors,
held in memory) and the lexical branch (FTS5). Without OpenRouter the search
falls back to the facets and the lexical branch.
"""
import hashlib
import json
import logging
import os
import re
import sqlite3
import time
import unicodedata
import urllib.request
from collections import Counter, OrderedDict
from pathlib import Path

from lxml import etree

from .controlsData import controls

logger = logging.getLogger(__name__)

INDEX_FILE = 'card_search.db'
MODEL = 'qwen/qwen3-embedding-8b'
DIM = 1024
QUERY_PREFIX = ('Instruct: Given a search request for Elite Dangerous control bindings, '
                'retrieve the bindings cards that match it\nQuery: ')
OPENROUTER_URL = 'https://openrouter.ai/api/v1/embeddings'
BATCH = 64
MAX_AGE = 24 * 3600
RRF_K = 60
DENSE_POOL = 200
LEXICAL_POOL = 100

KEYBOARD, MOUSE = 'Keyboard', 'Mouse'
GAMEPAD_RE = re.compile(r'gamepad|xbox|dualshock|f710', re.I)
PEDALS_RE = re.compile(r'pedal|rudder', re.I)
THROTTLE_RE = re.compile(r'throttle|stecs|quadrant|mtp', re.I)
PANEL_RE = re.compile(r'panel|deck|mfd', re.I)

# Activities, as players name them, each a set of commands of controlsData.
# Counted on the controllers only: a card that puts 19 exploration commands on its
# stick says more than one that leaves them on the keyboard.
EXPLORATION_SHIP = {'GalaxyMapOpen', 'SystemMapOpen', 'HyperSuperCombination', 'Hyperspace',
                    'EngageSupercruise', 'Supercruise', 'TargetNextRouteSystem'}
ACTIVITIES = OrderedDict([
    ('exploration', 'exploration (FSS and DSS scanners, galaxy map, jumps)'),
    ('combat', 'ship combat (weapons, targets, defences, power)'),
    ('OnFoot', 'on foot'),
    ('SRV', 'SRV driving'),
    ('Fighter', 'fighter orders'),
    ('Head look', 'head look'),
    ('Multicrew', 'multicrew'),
])
# An activity counts as covered from this many commands on the controllers, and
# stands out when the card is in the top quarter of the cards for it (the game's
# presets already put most scanner commands on a controller: 91 % of the cards).
ACTIVITY_MIN = 3
NOTABLE_QUANTILE = 0.75


def activity_of(tag, control):
    group = control.get('Group')
    if group in ('Scanners', 'Galaxy map') or tag in EXPLORATION_SHIP:
        return 'exploration'
    if group == 'Ship' and control.get('Category') == 'Combat':
        return 'combat'
    if group in ACTIVITIES:
        return group
    return None


# ---- profile of a card -------------------------------------------------------

def device_names():
    """Device attribute of a .binds file (upper case) -> controller name."""
    from . import database
    from .bindingsData import apply_legacy_device_aliases, supportedDevices
    from .device_names import legacy_name

    apply_legacy_device_aliases(database.list_legacy_device_aliases())
    names = {}
    for key, device in supportedDevices.items():
        if key == 'Keyboard':
            continue
        for handled in device.get('HandledDevices', []):
            names.setdefault(handled.split('::')[0].upper(), legacy_name(key))
    for row in database.get_published_controller_mappings():
        try:
            mapping = json.loads(row.get('mapping_json') or '{}')
        except ValueError:
            mapping = {}
        name = row.get('device_name') or mapping.get('title')
        if not name:
            continue
        for dev in mapping.get('device_ids') or [row['device_id']]:
            names[str(dev).upper()] = name
    return names


def profile(xml, names):
    """What a .binds file binds, by device kind and command group."""
    parser = etree.XMLParser(encoding='utf-8', resolve_entities=False, no_network=True)
    try:
        root = etree.fromstring(xml.encode('utf-8'), parser=parser)
    except (etree.XMLSyntaxError, ValueError):
        return None
    controllers = Counter()
    unknown = Counter()
    groups = Counter()
    kinds = Counter()
    modifiers = set()
    counts = Counter()
    bound = set()
    for element in root:
        control = controls.get(element.tag)
        if not control:
            continue
        for slot in element:
            if slot.tag not in ('Primary', 'Secondary', 'Binding'):
                continue
            device, key = slot.get('Device') or '', slot.get('Key') or ''
            if not key or device in ('', '{NoDevice}'):
                continue
            slot_mods = sorted((m.get('Device') or '', m.get('Key')) for m in slot.findall('Modifier') if m.get('Key'))
            modifiers.update(slot_mods)
            bound.add((element.tag, device.upper(), key, tuple(slot_mods)))
            if device == KEYBOARD:
                kinds['keyboard'] += 1
                continue
            if device == MOUSE:
                kinds['mouse'] += 1
                continue
            name = names.get(device.split('::')[0].upper())
            if name:
                controllers[name] += 1
            else:
                unknown[device] += 1
            kinds['controller'] += 1
            groups[control['Group']] += 1
            activity = activity_of(element.tag, control)
            if activity:
                counts[activity] += 1
    return {
        'controllers': [n for n, _ in controllers.most_common()],
        'unknown': len(unknown),
        'groups': dict(groups),
        'counts': dict(counts),
        'kinds': dict(kinds),
        'modifiers': len(modifiers),
        # the same bindings, whatever the title: game presets and files uploaded again
        'binds_hash': hashlib.sha1(repr(sorted(bound)).encode('utf-8')).hexdigest()[:16],
    }


def setup(p):
    """Setup tags of a profile: hosas, hotas, pedals, gamepad, keyboard."""
    names = p['controllers']
    tags = set()
    sticks = [n for n in names if not (GAMEPAD_RE.search(n) or PEDALS_RE.search(n)
                                       or THROTTLE_RE.search(n) or PANEL_RE.search(n))]
    throttles = [n for n in names if THROTTLE_RE.search(n)]
    if any(PEDALS_RE.search(n) for n in names):
        tags.add('pedals')
    if any(GAMEPAD_RE.search(n) for n in names):
        tags.add('gamepad')
    if len(sticks) >= 2 and not throttles:
        tags.add('hosas')
    if throttles and (sticks or re.search(r'hotas|x5[256]|warthog|t\.?16000m fcs', ' '.join(names), re.I)):
        tags.add('hotas')
    elif re.search(r'hotas|x5[256]|warthog|t\.?16000m fcs', ' '.join(names), re.I):
        tags.add('hotas')
    if not p['kinds'].get('controller'):
        tags.add('keyboard')
    return tags


def activities(p):
    return [a for a in ACTIVITIES if p.get('counts', {}).get(a, 0) >= ACTIVITY_MIN]


def notable(p, thresholds):
    """Activities where the card is in the top quarter of the cards."""
    counts = p.get('counts', {})
    return [a for a in ACTIVITIES
            if counts.get(a, 0) >= max(ACTIVITY_MIN, thresholds.get(a, ACTIVITY_MIN))]


def thresholds_of(profiles):
    """Per activity, the count reached by the top quarter of the cards with controllers."""
    result = {}
    with_controllers = [p for p in profiles if p['kinds'].get('controller')]
    for activity in ACTIVITIES:
        values = sorted(p.get('counts', {}).get(activity, 0) for p in with_controllers)
        if values:
            result[activity] = values[min(len(values) - 1, int(len(values) * NOTABLE_QUANTILE))]
    return result


def profile_text(p, description, thresholds=None):
    """Short English text of a card, the one that is embedded."""
    parts = [f'Elite Dangerous bindings card "{description.strip()}".' if description.strip()
             else 'Elite Dangerous bindings card.']
    tags = setup(p)
    if p['controllers']:
        parts.append('Controllers: ' + ', '.join(p['controllers'][:6]) + '.')
    if p['unknown']:
        parts.append(f'{p["unknown"]} other controller(s).')
    words = []
    if 'hosas' in tags:
        words.append('HOSAS (two flight sticks)')
    if 'hotas' in tags:
        words.append('HOTAS (stick and throttle)')
    if 'pedals' in tags:
        words.append('rudder pedals')
    if 'gamepad' in tags:
        words.append('gamepad')
    if 'keyboard' in tags:
        words.append('keyboard and mouse only')
    elif p['kinds'].get('keyboard', 0) + p['kinds'].get('mouse', 0) > p['kinds'].get('controller', 0):
        words.append('mostly keyboard and mouse')
    if words:
        parts.append('Setup: ' + ', '.join(words) + '.')
    counts = p.get('counts', {})
    standing = set(notable(p, thresholds or {}))
    acts = [f'{ACTIVITIES[a]} {counts[a]}' + (' (more than most cards)' if a in standing else '')
            for a in activities(p)]
    if acts:
        parts.append('Commands on the controllers: ' + ', '.join(acts) + '.')
    if p['modifiers']:
        parts.append(f'Uses {p["modifiers"]} modifier key(s) for extra layers.')
    return ' '.join(parts)


# ---- embeddings --------------------------------------------------------------

def embed(texts, key=None, timeout=30):
    """Vectors of the texts through OpenRouter, in order (float lists of DIM)."""
    key = key or os.environ.get('OPENROUTER_API_KEY')
    if not key:
        raise RuntimeError('OPENROUTER_API_KEY is not set')
    body = json.dumps({'model': MODEL, 'input': list(texts), 'dimensions': DIM,
                       'provider': {'sort': 'price'}}).encode('utf-8')
    request = urllib.request.Request(OPENROUTER_URL, data=body, method='POST', headers={
        'Authorization': f'Bearer {key}',
        'Content-Type': 'application/json',
        'HTTP-Referer': 'https://edrefcard.info',
        'X-Title': 'EDRefCard',
    })
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.loads(response.read().decode('utf-8'))
    rows = sorted(data.get('data') or [], key=lambda r: r.get('index', 0))
    vectors = [r.get('embedding') for r in rows]
    if len(vectors) != len(texts) or any(not v or len(v) != DIM for v in vectors):
        raise RuntimeError('OpenRouter returned unexpected embeddings')
    return vectors


# ---- index -------------------------------------------------------------------

def _connect(path):
    conn = sqlite3.connect(str(path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.executescript('''
        CREATE TABLE IF NOT EXISTS cards (
            id TEXT PRIMARY KEY, description TEXT, controllers TEXT, text TEXT,
            text_hash TEXT, profile TEXT, views INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS vectors (
            text_hash TEXT NOT NULL, model TEXT NOT NULL, vec BLOB NOT NULL,
            PRIMARY KEY (text_hash, model));
        CREATE VIRTUAL TABLE IF NOT EXISTS cards_fts USING fts5(
            id UNINDEXED, description, controllers, text, tokenize='unicode61 remove_diacritics 2');
        CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
    ''')
    return conn


def build(configs_dir, embedder=embed, names=None):
    """Profile every public card, embed the new texts and write the index."""
    import numpy as np
    from . import database

    configs_dir = Path(configs_dir)
    names = device_names() if names is None else names
    with database.get_db() as conn:
        cards = [dict(r) for r in conn.execute(
            'SELECT id, description, view_count FROM configurations WHERE is_public = 1')]
    profiles = []
    for card in cards:
        path = configs_dir / card['id'][:2] / f'{card["id"]}.binds'
        try:
            xml = path.read_text('utf-8', errors='replace')
        except OSError:
            continue
        p = profile(xml, names)
        if p is not None:
            profiles.append((card, p))
    thresholds = thresholds_of([p for _, p in profiles])
    rows = []
    for card, p in profiles:
        description = card.get('description') or ''
        text = profile_text(p, '' if is_default_title(description) else description, thresholds)
        p['setup'] = sorted(setup(p))
        p['activities'] = activities(p)
        p['notable'] = notable(p, thresholds)
        rows.append((card['id'], description, ', '.join(p['controllers']), text,
                     hashlib.sha1(text.encode('utf-8')).hexdigest(), json.dumps(p),
                     int(card.get('view_count') or 0)))
    index = _connect(configs_dir / INDEX_FILE)
    try:
        have = {r[0] for r in index.execute('SELECT text_hash FROM vectors WHERE model = ?', (MODEL,))}
        todo = OrderedDict((r[4], r[3]) for r in rows if r[4] not in have)
        embedded = 0
        error = None
        hashes = list(todo)
        for start in range(0, len(hashes), BATCH):
            chunk = hashes[start:start + BATCH]
            try:
                vectors = embedder([todo[h] for h in chunk])
            except Exception as exc:  # keep the cards, the lexical branch still works
                error = str(exc)
                logger.error('Card search: embedding failed: %s', exc)
                break
            index.executemany('INSERT OR REPLACE INTO vectors VALUES (?, ?, ?)',
                              [(h, MODEL, np.asarray(v, dtype=np.float32).tobytes())
                               for h, v in zip(chunk, vectors)])
            index.commit()
            embedded += len(chunk)
        with index:
            index.execute('DELETE FROM cards')
            index.execute('DELETE FROM cards_fts')
            index.executemany('INSERT INTO cards VALUES (?, ?, ?, ?, ?, ?, ?)', rows)
            index.executemany('INSERT INTO cards_fts (id, description, controllers, text) VALUES (?, ?, ?, ?)',
                              [(r[0], r[1], r[2], r[3]) for r in rows])
            index.execute('DELETE FROM vectors WHERE text_hash NOT IN (SELECT text_hash FROM cards)')
            index.execute('INSERT OR REPLACE INTO meta VALUES (?, ?)',
                          ('built_at', time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())))
            index.execute('INSERT OR REPLACE INTO meta VALUES (?, ?)', ('thresholds', json.dumps(thresholds)))
        return {'cards': len(rows), 'embedded': embedded, 'error': error}
    finally:
        index.close()


DEFAULT_TITLE = re.compile(r'Configuration [\w.-]+')


def is_default_title(description):
    """'Configuration custom-4-2-1p18': the title the site gives a card nobody named."""
    return not description.strip() or bool(DEFAULT_TITLE.fullmatch(description.strip()))


def refresh_if_stale(configs_dir, max_age=MAX_AGE, now=None):
    """Scheduler entry point: build the index when it is missing or a day old."""
    path = Path(configs_dir) / INDEX_FILE
    now = time.time() if now is None else now
    try:
        if now - path.stat().st_mtime < max_age:
            return False
    except OSError:
        pass
    try:
        started = time.time()
        result = build(configs_dir)
    except Exception as exc:
        logger.error('Card search index failed: %s', exc)
        return False
    logger.info('Card search index: %s cards, %s embedded in %.1f s',
                result['cards'], result['embedded'], time.time() - started)
    return True


# ---- query -------------------------------------------------------------------

_loaded = {'path': None, 'mtime': None, 'data': None}
_query_cache = OrderedDict()
QUERY_CACHE_MAX = 500


def load(configs_dir):
    """Index held in memory, read again when the file changes."""
    import numpy as np

    path = Path(configs_dir) / INDEX_FILE
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    if _loaded['path'] == path and _loaded['mtime'] == mtime:
        return _loaded['data']
    conn = _connect(path)
    try:
        cards = [dict(r) for r in conn.execute(
            'SELECT c.id, c.description, c.controllers, c.profile, c.views, c.text_hash, v.vec FROM cards c '
            'LEFT JOIN vectors v ON v.text_hash = c.text_hash AND v.model = ?', (MODEL,))]
    finally:
        conn.close()
    ids, matrix_rows = [], []
    for card in cards:
        card['profile'] = json.loads(card['profile'])
        if card['vec']:
            ids.append(card['id'])
            matrix_rows.append(np.frombuffer(card['vec'], dtype=np.float32))
        del card['vec']
    matrix = np.vstack(matrix_rows) if matrix_rows else np.zeros((0, DIM), dtype=np.float32)
    if len(matrix):
        matrix = matrix / np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-9)
    conn = _connect(path)
    try:
        row = conn.execute("SELECT value FROM meta WHERE key = 'thresholds'").fetchone()
    finally:
        conn.close()
    thresholds = json.loads(row[0]) if row else {}
    data = {'cards': {c['id']: c for c in cards}, 'ids': ids, 'matrix': matrix, 'thresholds': thresholds}
    _loaded.update(path=path, mtime=mtime, data=data)
    return data


def _fold(text):
    text = unicodedata.normalize('NFKD', text.lower())
    return ''.join(ch for ch in text if not unicodedata.combining(ch))


# Words players use, in English, French and German.
SETUP_WORDS = {
    'hosas': r'\bhosas\b|two sticks|dual sticks?|deux (manches|joysticks)|zwei (sticks|joysticks)',
    'hotas': r'\bhotas\b',
    'pedals': r'\bpedals?\b|\brudders?\b|palonnier|pedale|pedalen|seitenruder',
    'gamepad': r'gamepad|game pad|\bpad\b|controller only|manette de jeu|\bxbox\b|\bps[45]\b|dualshock|dualsense',
    'keyboard': r'keyboard|\bkbm\b|\bkb ?\+ ?m\b|clavier|tastatur',
}
ACTIVITY_WORDS = {
    'OnFoot': r'on ?foot|odyssey|a pied|zu (fuss|fuß)|fps',
    'SRV': r'\bsrv\b|buggy|scarab|scorpion|rover',
    'Fighter': r'\bfighters?\b|\bslf\b|chasseur|jager',
    'exploration': (r'explor|erkund|\bfss\b|\bdss\b|scanner|deep space|galaxy map|galmap|carte galactique'
                    r'|galaxiekarte|neutron|carto|long range|longue distance'),
    'combat': (r'combat|\bpvp\b|\bpve\b|bounty|dogfight|\bfight(ing)?\b|conflict zone|\bcz\b|thargoid|\bax\b'
               r'|chasse aux primes|kopfgeld|kampf'),
    'Head look': r'\bvr\b|virtual reality|realite virtuelle|head ?look|track ?ir|vue libre',
    'Multicrew': r'multi ?crew|multiequipage',
}
# Nicknames that do not appear in the official names.
NICKNAMES = {
    r'\bt16k\b|\bt\.?16000m?\b': 't.16000m',
    r'\bx-?56\b': 'x56',
    r'\bx-?55\b': 'x55',
    r'\bx-?52 ?pro\b': 'x52 pro',
    r'\bx-?52\b': 'x52',
    r'\bwarthog\b': 'warthog',
    r'\bhotas ?4\b|\bhotas four\b': 't.flight hotas 4',
    r'\bhotas ?x\b|\bhotas one\b': 't.flight hotas x',
    r'\bgladiator\b|\bgnx\b|\bnxt\b': 'gladiator',
    r'\bkosmosima\b|\bscg\b': 'kosmosima',
    r'\bs-?tecs\b': 'stecs',
    r'\bgunfighter\b|\bmcg\b': 'gunfighter',
    r'\balpha prime\b': 'alpha prime',
    r'\bconstellation alpha\b|\bvpc alpha\b|\bvirpil alpha\b': 'constellation alpha',
    r'\bmongoost\b|\bcm[23]\b': 'mongoost',
    r'\bursa minor\b': 'ursa minor',
    r'\borion\b': 'orion',
    r'\bsol-?r\b': 'sol-r',
    r'\bextreme ?3d\b': 'extreme 3d pro',
    r'\bcougar\b': 'cougar',
    r'\bfighterstick\b': 'fighterstick',
    r'\bcombatstick\b': 'combatstick',
    r'\btca\b': 'tca sidestick',
    r'\btwcs\b': 't.16000m fcs',
    r'\bvelocityone\b|\bflightdeck\b': 'velocityone',
    r'\bmoza\b': 'moza',
    r'\bwinwing\b|\bwinctrl\b': 'winctrl',
    r'\bvirpil\b|\bvpc\b': 'virpil',
    r'\bvkb\b': 'vkb',
    r'\bthrustmaster\b': 'thrustmaster',
    r'\bsaitek\b|\blogitech\b': 'saitek|logitech',
    r'\baeromax\b': 'aeromax',
    r'\bvmax\b': 'vmax',
    r'\bcrosswind\b': 'crosswind',
}


def facets(query):
    """Controllers, setup and activities read in the query, without any model."""
    q = _fold(query)
    wanted = []
    for pattern, token in NICKNAMES.items():
        if re.search(pattern, q):
            wanted.append(token)
    # 'x52 pro' already said, do not also ask for any x52
    if 'x52 pro' in wanted and 'x52' in wanted:
        wanted.remove('x52')
    setups = [tag for tag, pattern in SETUP_WORDS.items() if re.search(pattern, q)]
    acts = [group for group, pattern in ACTIVITY_WORDS.items() if re.search(pattern, q)]
    if re.search(r'\bleft\b|gauche|\blinks\b', q):
        side = 'left'
    elif re.search(r'\bright\b|droite|\brechts\b', q):
        side = 'right'
    else:
        side = None
    return {'controllers': wanted, 'setup': setups, 'activities': acts, 'side': side}


def _controller_match(names, token):
    # 'S-TECS' and 'STECS', 'SOL-R' and 'SOLR' are the same controller
    text = _fold(' | '.join(names)).replace('-', '')
    return any(part.replace('-', '') in text for part in token.split('|'))


def _facet_score(card, plan, thresholds=None):
    """Share of the asked facets the card has (1 = all), the setup tags it meets, and
    how strongly it covers the asked activities (1 = the top quarter of the cards)."""
    p = card['profile']
    counts = p.get('counts', {})
    asked, met, reasons, intensity = 0, 0, [], 0.0
    for token in plan['controllers']:
        asked += 1
        if _controller_match(p['controllers'], token):
            met += 1
    for tag in plan['setup']:
        asked += 1
        if tag in p.get('setup', []):
            met += 1
            reasons.append(tag)
    for activity in plan['activities']:
        asked += 1
        if counts.get(activity, 0) >= ACTIVITY_MIN:
            met += 1
        top = max((thresholds or {}).get(activity, ACTIVITY_MIN), 1)
        intensity += min(counts.get(activity, 0) / top, 2.0)
    return (met / asked if asked else 0.0), reasons, intensity


def _fts_query(query):
    words = [w for w in re.findall(r'[\w.+-]+', _fold(query)) if len(w) >= 2]
    words = [re.sub(r'[^\w]', '', w) for w in words]
    words = [w for w in words if w and w not in STOPWORDS][:8]
    return ' OR '.join(f'"{w}"' for w in words) if words else None


STOPWORDS = set('''a an the and or for with my your me i to of in on at by from is are be that this
a la le les des du de un une et ou pour avec mon ma mes sur dans en au aux qui que je cherche
der die das ein eine und oder fur mit mein meine auf im in zu ich suche
card cards carte cartes karte karten config configuration binding bindings layout setup
looking find search want need'''.split())


def _rrf(*lists):
    scores = {}
    for ranked in lists:
        for rank, cid in enumerate(ranked):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (RRF_K + rank)
    return scores


def embed_query(query, embedder=embed):
    text = QUERY_PREFIX + query[:500]
    if text in _query_cache:
        _query_cache.move_to_end(text)
        return _query_cache[text]
    vec = embedder([text])[0]
    _query_cache[text] = vec
    if len(_query_cache) > QUERY_CACHE_MAX:
        _query_cache.popitem(last=False)
    return vec


def search(configs_dir, query, limit=60, embedder=embed):
    """Card ids for a free-text query, best first, with the facets each one meets.

    Returns {'results': [{'id', 'reasons'}], 'facets': plan, 'dense': bool} or None
    when the index does not exist yet."""
    import numpy as np

    data = load(configs_dir)
    if data is None:
        return None
    query = query.strip()[:300]
    plan = facets(query)
    lists = []
    dense = False
    if len(data['ids']):
        try:
            vec = np.asarray(embed_query(query, embedder), dtype=np.float32)
            vec = vec / max(float(np.linalg.norm(vec)), 1e-9)
            sims = data['matrix'] @ vec
            top = np.argsort(-sims)[:DENSE_POOL]
            lists.append([data['ids'][i] for i in top])
            dense = True
        except Exception as exc:
            logger.warning('Card search: query embedding failed, lexical only: %s', exc)
    fts = _fts_query(query)
    if fts:
        conn = _connect(Path(configs_dir) / INDEX_FILE)
        try:
            lists.append([r[0] for r in conn.execute(
                'SELECT id FROM cards_fts WHERE cards_fts MATCH ? ORDER BY rank LIMIT ?',
                (fts, LEXICAL_POOL))])
        except sqlite3.OperationalError:
            pass
        finally:
            conn.close()
    has_facets = any(plan[k] for k in ('controllers', 'setup', 'activities'))
    if has_facets:
        # structured branch: every card meeting all the facets, most viewed first
        thresholds = data.get('thresholds', {})
        full = [(c, _facet_score(c, plan, thresholds)) for c in data['cards'].values()]
        full = [(c, f) for c, f in full if f[0] == 1.0]
        # the strongest on the asked activities first, then the most viewed
        full.sort(key=lambda cf: (-cf[1][2], -cf[0]['views']))
        full = [c for c, _ in full]
        lists.append([c['id'] for c in full[:DENSE_POOL]])
    scores = _rrf(*lists)
    results = []
    for cid, score in scores.items():
        card = data['cards'].get(cid)
        if not card:
            continue
        share, reasons, intensity = _facet_score(card, plan, data.get('thresholds', {}))
        if has_facets and plan['controllers'] and not all(
                _controller_match(card['profile']['controllers'], t) for t in plan['controllers']):
            continue  # a named controller is a hard filter
        side = plan['side']
        bonus = 0.0
        if side and any(side in _fold(n) for n in card['profile']['controllers']):
            bonus += 0.002
        # facets first, then the fused rank, then a light popularity nudge
        results.append((share, intensity, score + bonus + 0.0005 * np.log1p(card['views']), cid, reasons))
    # facets met first, then how strongly the card covers the asked activities, then the fused rank
    results.sort(key=lambda r: (-r[0], -round(r[1], 2), -r[2]))
    # the same card uploaded again (same description, controllers and coverage) shows once
    seen, unique = set(), []
    for item in results:
        text_hash = data['cards'][item[3]].get('text_hash')
        if text_hash in seen:
            continue
        seen.add(text_hash)
        unique.append(item)
    return {
        'results': [{'id': cid, 'reasons': reasons,
                     'controllers': data['cards'][cid]['profile']['controllers'],
                     'counts': data['cards'][cid]['profile'].get('counts', {}),
                     'notable': data['cards'][cid]['profile'].get('notable', [])}
                    for _, _, _, cid, reasons in unique[:limit]],
        'facets': plan,
        'dense': dense,
    }


# ---- similar cards -----------------------------------------------------------

SIMILAR_LIMIT = 5
SIMILAR_MIN_BINDINGS = 10   # a card binding almost nothing on its controllers shows nothing useful
SIMILAR_MIN_OVERLAP = 0.6   # share of controllers in common (Jaccard): 3 of 4, 2 of 3, not 1 of 2
NAMES_MAX_AGE = 600
SIMILAR_CACHE_MAX = 2000

_names_cache = {'at': 0.0, 'names': None}


def _cached_names():
    """Device id -> controller name, read again every ten minutes."""
    now = time.time()
    if _names_cache['names'] is None or now - _names_cache['at'] > NAMES_MAX_AGE:
        _names_cache.update(at=now, names=device_names())
    return _names_cache['names']


def _style(p):
    """Unit vector of what a card binds on its controllers: command groups and activities."""
    import math

    vec = {('g', k): v for k, v in p.get('groups', {}).items()}
    vec.update({('a', k): v for k, v in p.get('counts', {}).items()})
    norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
    return {k: v / norm for k, v in vec.items()}


TITLE_NOISE = {'cmdr', 'cmd', 'my', 'the', 'elite', 'dangerous', 'ed', 'new', 'custom', 'config',
               'configuration', 'binds', 'bindings', 'binding', 'v', 'version'}
PRESET_COPIES = 5   # the same bindings on this many cards: a game preset or a shared file


def _title_key(description):
    """First two meaningful words of a title: one player's versions of a card share them."""
    if is_default_title(description or ''):
        return None
    words = [w for w in re.findall(r'[a-z]+', _fold(description)) if len(w) > 1 and w not in TITLE_NOISE]
    return ' '.join(words[:2]) or None


def _same_series(a, b):
    """'nyatto' and 'nyatto hosas': one title starts with the other, word for word."""
    a, b = a.split(), b.split()
    return a[:len(b)] == b or b[:len(a)] == a


def similar(configs_dir, run_id, xml=None, limit=SIMILAR_LIMIT, names=None, title=None):
    """Public cards made for the same controllers as this one, closest bindings first.

    Cards with exactly the same controllers come first, then cards sharing most of
    them. Within each group, the closer what the controllers are bound to (command
    groups and activities), the higher. Left out: the card itself, the cards with
    the very same bindings (copies, game presets: one shown at most) and the other
    versions of one player's card (same first words of the title).
    Returns [{'id', 'controllers', 'counts', 'notable', 'same'}]; [] without an index."""
    import math

    data = load(configs_dir)
    if data is None:
        return []
    own = data['cards'].get(run_id)
    cache = data.setdefault('similar_cache', OrderedDict())
    if own and (run_id, limit) in cache:
        return cache[(run_id, limit)]
    if own:
        mine, own_title = own['profile'], own.get('description')
    else:
        if not xml:
            return []
        mine = profile(xml, _cached_names() if names is None else names)
        if mine is None:
            return []
        own_title = title
    controllers = set(mine['controllers'])
    if not controllers or mine['kinds'].get('controller', 0) < SIMILAR_MIN_BINDINGS:
        return []
    copies = data.get('binds_copies')
    if copies is None:
        copies = data['binds_copies'] = Counter(c['profile'].get('binds_hash', i) for i, c in data['cards'].items())
    style = _style(mine)
    picked = []
    for cid, card in data['cards'].items():
        p = card['profile']
        # an index built before the fingerprint existed: every card counts as different
        if cid == run_id or p.get('binds_hash', cid) == mine.get('binds_hash', run_id):
            continue
        if p['kinds'].get('controller', 0) < SIMILAR_MIN_BINDINGS:
            continue
        theirs = set(p['controllers'])
        common = controllers & theirs
        if not common:
            continue
        same = theirs == controllers
        if not same and len(common) / len(controllers | theirs) < SIMILAR_MIN_OVERLAP:
            continue
        other = _style(p)
        closeness = sum(v * other.get(k, 0.0) for k, v in style.items())
        titled = 0.0 if is_default_title(card.get('description') or '') else 0.03
        preset = 0.1 if copies.get(p.get('binds_hash', cid), 0) >= PRESET_COPIES else 0.0
        score = closeness + titled - preset + 0.01 * math.log1p(card.get('views') or 0)
        picked.append((same, score, cid))
    picked.sort(key=lambda t: (not t[0], -t[1]))
    seen_binds, seen_titles, results = set(), [_title_key(own_title)] if _title_key(own_title) else [], []
    for same, _, cid in picked:
        card = data['cards'][cid]
        binds, title = card['profile'].get('binds_hash', cid), _title_key(card.get('description'))
        if binds in seen_binds or (title and any(_same_series(title, t) for t in seen_titles)):
            continue
        seen_binds.add(binds)
        if title:
            seen_titles.append(title)
        theirs = card['profile']['controllers']
        results.append({'id': cid, 'same': same,
                        'controllers': theirs,
                        'extra': [n for n in theirs if n not in controllers],
                        'missing': [n for n in mine['controllers'] if n not in theirs],
                        'counts': card['profile'].get('counts', {}),
                        'notable': card['profile'].get('notable', [])})
        if len(results) >= limit:
            break
    if own:
        cache[(run_id, limit)] = results
        while len(cache) > SIMILAR_CACHE_MAX:
            cache.popitem(last=False)
    return results

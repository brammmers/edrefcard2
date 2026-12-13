"""Natural-language search of the public cards (scripts/card_search.py, /search)."""
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Blueprint, Flask

from scripts import card_search as cs
from scripts import database

NAMES = {'SAITEKX56JOYSTICK': 'Logitech X56 (Saitek X56 Rhino)',
         'SAITEKX56THROTTLE': 'Logitech X56 (Saitek X56 Rhino)',
         '231D3200': 'VKB Gladiator NXT Premium Left', '231D0200': 'VKB Gladiator NXT Premium Right',
         '231D011F': 'VKB T-Rudder Mk.V', 'GAMEPAD': 'Gamepad (Xbox layout)'}


def binds(rows):
    body = ''.join(f'<{cmd}><Primary Device="{dev}" Key="{key}" /></{cmd}>' for cmd, dev, key in rows)
    return f'<?xml version="1.0"?><Root PresetName="Custom" MajorVersion="4">{body}</Root>'


X56_EXPLORER = binds([('PrimaryFire', 'SaitekX56Joystick', 'Joy_1'),
                      ('ExplorationFSSEnter', 'SaitekX56Throttle', 'Joy_2'),
                      ('ExplorationFSSQuit', 'SaitekX56Throttle', 'Joy_3'),
                      ('ExplorationFSSCameraPitchIncreaseButton', 'SaitekX56Throttle', 'Joy_4'),
                      ('HumanoidPrimaryFireButton', 'SaitekX56Joystick', 'Joy_5'),
                      ('HumanoidJumpButton', 'SaitekX56Joystick', 'Joy_6'),
                      ('HumanoidCrouchButton', 'SaitekX56Joystick', 'Joy_7')])
HOSAS_PEDALS = binds([('PrimaryFire', '231D0200', 'Joy_1'), ('SecondaryFire', '231D3200', 'Joy_1'),
                      ('YawAxisRaw', '231D011F', 'Joy_RZAxis')])
KEYBOARD = binds([('PrimaryFire', 'Mouse', 'Mouse_1'), ('UpThrustButton', 'Keyboard', 'Key_R')])


def fake_embedder(texts):
    """Two-dimension-ish vectors padded to DIM: x56 cards and queries point one way."""
    out = []
    for text in texts:
        low = text.lower()
        vec = [0.0] * cs.DIM
        vec[0] = 1.0 if 'x56' in low else 0.0
        vec[1] = 1.0 if ('hosas' in low or 'gladiator' in low) else 0.0
        vec[2] = 1.0 if 'keyboard' in low else 0.0
        vec[3] = 0.1
        out.append(vec)
    return out


class ProfileTests(unittest.TestCase):
    def test_profile_setup_and_activities(self):
        p = cs.profile(X56_EXPLORER, NAMES)
        self.assertEqual(p['controllers'], ['Logitech X56 (Saitek X56 Rhino)'])
        self.assertIn('hotas', cs.setup(p))
        self.assertEqual(cs.activities(p), ['exploration', 'OnFoot'])
        self.assertEqual(p['counts'], {'combat': 1, 'exploration': 3, 'OnFoot': 3})
        text = cs.profile_text(p, 'My explorer', {'exploration': 3, 'OnFoot': 20})
        self.assertIn('"My explorer"', text)
        self.assertIn('exploration (FSS and DSS scanners, galaxy map, jumps) 3 (more than most cards)', text)
        self.assertIn('on foot 3', text)
        self.assertNotIn('on foot 3 (more', text)
        h = cs.profile(HOSAS_PEDALS, NAMES)
        self.assertEqual(cs.setup(h), {'hosas', 'pedals'})
        self.assertEqual(cs.setup(cs.profile(KEYBOARD, NAMES)), {'keyboard'})
        self.assertIsNone(cs.profile('<not xml', NAMES))

    def test_facets_in_three_languages(self):
        self.assertEqual(cs.facets('X56 HOTAS for exploration')['controllers'], ['x56'])
        f = cs.facets('carte t16k pour jouer à pied en VR')
        self.assertEqual((f['controllers'], f['activities']), (['t.16000m'], ['OnFoot', 'Head look']))
        self.assertEqual(cs.facets('nur Tastatur und Maus')['setup'], ['keyboard'])
        self.assertEqual(cs.facets('X52 Pro')['controllers'], ['x52 pro'])
        self.assertEqual(cs.facets('Gladiator HOSAS mit Pedalen')['setup'], ['hosas', 'pedals'])


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='edrefcard-card-search-')
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(setattr, database, 'DB_PATH', database.DB_PATH)
        backup = types.ModuleType('admin.backup')
        backup.init_backup_tables = lambda conn: None
        with patch.dict(sys.modules, {'admin.backup': backup}):
            database.init_db(Path(self.temp.name) / 'test.db')
        self.configs = Path(self.temp.name) / 'configs'
        cards = (('aaa001', 'x56 explorer', X56_EXPLORER, 1),
                 ('aaa002', 'hosas', HOSAS_PEDALS, 1),
                 ('aaa003', 'kbm', KEYBOARD, 1),
                 ('aaa004', 'private x56', X56_EXPLORER, 0),
                 ('aaa005', 'x56 explorer', X56_EXPLORER, 1))  # the same card uploaded again
        for run_id, description, xml, public in cards:
            path = self.configs / run_id[:2] / f'{run_id}.binds'
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(xml, 'utf-8')
            with database.get_db() as conn:
                conn.execute('INSERT INTO configurations (id, description, is_public) VALUES (?, ?, ?)',
                             (run_id, description, public))
        cs._loaded.update(path=None, mtime=None, data=None)
        cs._query_cache.clear()

    def build(self, embedder=fake_embedder):
        return cs.build(self.configs, embedder=embedder, names=NAMES)

    def test_public_cards_only_and_vectors_reused(self):
        self.assertEqual(self.build(), {'cards': 4, 'embedded': 3, 'error': None})
        calls = []
        self.assertEqual(self.build(lambda t: calls.append(t) or fake_embedder(t))['embedded'], 0)
        self.assertEqual(calls, [])

    def test_search_ranks_and_filters_by_named_controller(self):
        self.build()
        found = cs.search(self.configs, 'X56 for exploration', embedder=fake_embedder)
        self.assertTrue(found['dense'])
        # x56 is a hard filter, and the copy uploaded again shows once
        self.assertEqual(len(found['results']), 1)
        self.assertIn(found['results'][0]['id'], ('aaa001', 'aaa005'))
        self.assertEqual(found['results'][0]['counts']['exploration'], 3)
        found = cs.search(self.configs, 'two sticks and rudder pedals', embedder=fake_embedder)
        self.assertEqual(found['results'][0]['id'], 'aaa002')

    def test_without_openrouter_the_lexical_branch_still_answers(self):
        def down(texts):
            raise RuntimeError('no key')
        self.assertEqual(self.build(down)['error'], 'no key')
        found = cs.search(self.configs, 'kbm', embedder=down)
        self.assertFalse(found['dense'])
        self.assertEqual([r['id'] for r in found['results']], ['aaa003'])

    def test_the_card_strongest_on_the_asked_activity_comes_first(self):
        more = binds([('ExplorationFSSEnter', 'SaitekX56Throttle', f'Joy_{n}') for n in range(1, 4)]
                     + [('GalaxyMapOpen', 'SaitekX56Throttle', 'Joy_5'), ('SystemMapOpen', 'SaitekX56Throttle', 'Joy_6'),
                        ('Hyperspace', 'SaitekX56Throttle', 'Joy_7'), ('PrimaryFire', 'SaitekX56Joystick', 'Joy_1')])
        path = self.configs / 'bb' / 'bbb001.binds'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(more, 'utf-8')
        with database.get_db() as conn:
            conn.execute("INSERT INTO configurations (id, description, is_public) VALUES ('bbb001', 'Configuration custom-4-2-ab12', 1)")
        self.build()
        found = cs.search(self.configs, 'x56 for deep space exploration', embedder=fake_embedder)
        self.assertEqual([r['id'] for r in found['results']][0], 'bbb001')
        self.assertIn('exploration', found['results'][0]['notable'])
        self.assertTrue(cs.is_default_title('Configuration custom-4-2-ab12'))
        self.assertFalse(cs.is_default_title('My X56 configuration'))

    def test_no_index_yet(self):
        self.assertIsNone(cs.search(self.configs, 'anything', embedder=fake_embedder))


def x56_card(exploration, combat, offset=0):
    """An X56 card with this many exploration and combat commands on the controllers."""
    scanners = ['ExplorationFSSEnter', 'ExplorationFSSQuit', 'ExplorationFSSCameraPitchIncreaseButton',
                'ExplorationFSSCameraPitchDecreaseButton', 'ExplorationFSSZoomIn', 'ExplorationFSSZoomOut',
                'GalaxyMapOpen', 'SystemMapOpen', 'Hyperspace', 'Supercruise']
    weapons = ['PrimaryFire', 'SecondaryFire', 'CycleFireGroupNext', 'CycleFireGroupPrevious',
               'SelectHighestThreat', 'DeployHardpointToggle', 'ChargeECM', 'FireChaffLauncher',
               'UseShieldCell', 'DeployHeatSink']
    rows = [(cmd, 'SaitekX56Throttle', f'Joy_{n + 1 + offset}') for n, cmd in enumerate(scanners[:exploration])]
    rows += [(cmd, 'SaitekX56Joystick', f'Joy_{n + 1 + offset}') for n, cmd in enumerate(weapons[:combat])]
    return binds(rows)


class SimilarTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='edrefcard-similar-')
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(setattr, database, 'DB_PATH', database.DB_PATH)
        backup = types.ModuleType('admin.backup')
        backup.init_backup_tables = lambda conn: None
        with patch.dict(sys.modules, {'admin.backup': backup}):
            database.init_db(Path(self.temp.name) / 'test.db')
        self.configs = Path(self.temp.name) / 'configs'
        self.mine = x56_card(10, 2)
        cards = (('s01', 'Alpha HOTAS', self.mine, 1),
                 ('s02', 'Deep space', x56_card(9, 3, offset=1), 1),     # an explorer too: first
                 ('s03', 'Gunship', x56_card(2, 10), 1),
                 ('s04', 'Alpha HOTAS v2', x56_card(10, 3, offset=2), 1),  # same player, another version
                 ('s05', 'Copy of gunship', x56_card(2, 10), 1),          # same bindings as s03
                 ('s06', 'hosas', HOSAS_PEDALS, 1),                        # other controllers
                 ('s07', 'tiny', X56_EXPLORER, 1),                         # binds too little to compare
                 ('s08', 'private', self.mine, 0))
        for run_id, description, xml, public in cards:
            path = self.configs / run_id[:2] / f'{run_id}.binds'
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(xml, 'utf-8')
            with database.get_db() as conn:
                conn.execute('INSERT INTO configurations (id, description, is_public) VALUES (?, ?, ?)',
                             (run_id, description, public))
        cs._loaded.update(path=None, mtime=None, data=None)
        cs.build(self.configs, embedder=fake_embedder, names=NAMES)

    def test_same_controllers_closest_bindings_first(self):
        found = cs.similar(self.configs, 's01')
        ids = [r['id'] for r in found]
        self.assertEqual(ids[0], 's02')
        self.assertEqual(len(ids), 2)
        self.assertIn(ids[1], ('s03', 's05'))   # one of the two identical cards
        self.assertTrue(all(r['same'] for r in found))
        self.assertEqual(found[0]['counts']['exploration'], 9)

    def test_a_card_outside_the_index_is_read_from_its_file(self):
        found = cs.similar(self.configs, 's08', xml=self.mine, names=NAMES)
        ids = [r['id'] for r in found]
        self.assertNotIn('s01', ids)            # the very same bindings
        self.assertEqual(ids[0], 's04')         # untitled here: another player's version is fine
        found = cs.similar(self.configs, 's08', xml=self.mine, names=NAMES, title='Alpha HOTAS v3')
        self.assertEqual([r['id'] for r in found][0], 's02')
        self.assertEqual(cs.similar(self.configs, 's08'), [])
        self.assertEqual(cs.similar(self.configs, 's09', xml=KEYBOARD, names=NAMES), [])

    def test_page_helper_drops_cards_made_private_since(self):
        import search_page
        app = make_app()
        app.config['CONFIGS_FOLDER'] = self.configs
        with database.get_db() as conn:
            conn.execute("UPDATE configurations SET is_public = 0 WHERE id = 's02'")
        with app.test_request_context():
            items = search_page.similar_items('s01')
        self.assertEqual(len(items), 1)
        self.assertEqual((items[0]['extra'], items[0]['missing']), ([], []))   # same controllers
        self.assertTrue(cs._same_series('nyatto', 'nyatto hosas'))
        self.assertFalse(cs._same_series('dual alphas', 'dual alpha'))
        self.assertIn('/binds/s0', items[0]['url'])


TEMPLATES = Path(__file__).resolve().parents[1] / 'www' / 'templates'


def make_app():
    import contact
    import i18n
    import search_page
    from extensions import limiter
    app = Flask(__name__, template_folder=str(TEMPLATES))
    app.secret_key = 'test-secret-not-a-real-secret'
    app.config.update(RATELIMIT_STORAGE_URI='memory://', CONFIGS_FOLDER=Path('.'))
    web = Blueprint('web', __name__)
    for rule, name in (('/', 'index'), ('/privacy', 'privacy'), ('/ed.css', 'serve_css'),
                       ('/binds/<run_id>', 'show_binds'), ('/list', 'list_configs')):
        web.add_url_rule(rule, name, lambda **kw: '')
    app.register_blueprint(web)
    app.register_blueprint(contact.contact_bp)
    app.register_blueprint(search_page.search_bp)
    app.context_processor(lambda: {'version': 'test'})
    i18n.register(app)
    limiter.init_app(app)
    with app.app_context():
        limiter.reset()
    return app


class PageTests(unittest.TestCase):
    def setUp(self):
        self.client = make_app().test_client()

    def test_empty_page_shows_examples(self):
        page = self.client.get('/search').get_data(as_text=True)
        self.assertIn('HOSAS VKB Gladiator with rudder pedals', page)

    def test_results_with_their_reasons(self):
        found = {'results': [{'id': 'aaa001', 'reasons': ['hotas'],
                              'controllers': ['Logitech X56 (Saitek X56 Rhino)'],
                              'counts': {'exploration': 19, 'combat': 2, 'Fighter': 5}, 'notable': ['exploration']}],
                 'facets': {}, 'dense': True}
        row = {'id': 'aaa001', 'description': 'x56 explorer', 'is_public': 1, 'created_at': '2026-12-01 10:00'}
        with patch('scripts.card_search.search', return_value=found), \
                patch('scripts.database.get_configuration', return_value=row):
            page = self.client.get('/search?q=x56').get_data(as_text=True)
        self.assertIn('x56 explorer', page)
        self.assertIn('HOTAS', page)
        self.assertIn('<span class="is-notable">exploration 19</span>', page)
        self.assertIn('fighters 5', page)       # covered, so shown
        self.assertNotIn('multicrew 0', page)   # not covered, not a main activity
        self.assertIn('Logitech X56 (Saitek X56 Rhino)', page)

    def test_index_missing(self):
        with patch('scripts.card_search.search', return_value=None):
            page = self.client.get('/search?q=x56').get_data(as_text=True)
        self.assertIn('not ready yet', page)


if __name__ == '__main__':
    unittest.main()

"""`flask arrange-mapping`: arranged layouts are saved as drafts, never published."""

import copy
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import click

import commands
from scripts import database, layout_optimizer

ROOT = Path(__file__).resolve().parents[1]
WWW = ROOT / 'www'
SPACE_MAX = json.loads((ROOT / 'tests/fixtures/space_max_photo_layout.json').read_text('utf-8'))
DEVICE = '231D0139'


# The editor's Auto-arrange button. The app is imported in a child process:
# importing it initializes a database and rewires Config for the interpreter.
PROBE = textwrap.dedent('''
    import json, os, sys, types
    try:
        import wand.image  # noqa: F401
    except ImportError:
        for name in ('wand', 'wand.image', 'wand.drawing', 'wand.color', 'wand.font'):
            module = types.ModuleType(name)
            sys.modules[name] = module
            for attr in ('Image', 'Drawing', 'Color', 'Font'):
                setattr(module, attr, type(attr, (), {'__init__': lambda self, *a, **k: None}))
    www, fixture = sys.argv[1], sys.argv[2]
    sys.path.insert(0, www)
    os.chdir(www)
    import app as appmod
    from scripts import database
    from werkzeug.security import generate_password_hash

    origin = {'Origin': 'http://localhost'}
    database.create_user('mapper2', generate_password_hash('probe-password'), 'mapper')
    mapping = json.load(open(fixture, encoding='utf-8'))
    tops = {}
    for b in mapping['boxes']:
        x = b['box_xy'][0]
        b['box_xy'] = [x, tops.get(x, 260)]
        b.pop('leader_via_y', None)
        tops[x] = b['box_xy'][1] + b['box_wh'][1] + 16
    out = {}
    anonymous = appmod.app.test_client()
    out['anonymous'] = anonymous.post('/admin/mapping-editor/auto-arrange', headers=origin,
                                      json={'mapping': mapping}).status_code
    client = appmod.app.test_client()
    client.post('/admin/login', headers=origin,
                data={'username': 'mapper2', 'password': 'probe-password'})
    r = client.post('/admin/mapping-editor/auto-arrange', headers=origin, json={'mapping': mapping})
    body = r.get_json()
    out['arranged'] = [r.status_code, body['before'], body['after'], len(body['boxes']),
                       sorted(body['boxes']['0'])]
    flow = dict(mapping, layout='flow')
    r = client.post('/admin/mapping-editor/auto-arrange', headers=origin, json={'mapping': flow})
    out['flow'] = [r.status_code, 'flow' in r.get_json()['error']]
    out['saved'] = database.list_controller_mappings()
    print('PROBE=' + json.dumps(out))
''')


def jumbled():
    """The Space Max card with its boxes stacked in mapping order, no detours."""
    mapping = copy.deepcopy(SPACE_MAX)
    mapping['device_ids'] = [DEVICE]
    tops = {}
    for b in mapping['boxes']:
        x = b['box_xy'][0]
        y = tops.get(x, 260)
        b['box_xy'] = [x, y]
        b.pop('leader_via_y', None)
        tops[x] = y + b['box_wh'][1] + 16
    return mapping


class ArrangeCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='edrefcard-arrange-tests-')
        self.addCleanup(self.temp.cleanup)
        self.old_path = database.DB_PATH
        self.addCleanup(setattr, database, 'DB_PATH', self.old_path)
        # The backup module imports the web app; stub only its table setup.
        backup = types.ModuleType('admin.backup')
        backup.init_backup_tables = lambda conn: None
        with patch.dict(sys.modules, {'admin.backup': backup}):
            database.init_db(Path(self.temp.name) / 'test.db')
        self.mapping = jumbled()
        self.mid = database.create_controller_mapping(
            DEVICE, SPACE_MAX['title'], SPACE_MAX['image'], SPACE_MAX['image'] + '.jpg',
            SPACE_MAX['width'], SPACE_MAX['height'], json.dumps(self.mapping))
        self.public = database.get_controller_mapping(self.mid)['published_snapshot']

    def test_saves_a_draft_and_leaves_the_public_revision(self):
        report = commands.arrange_mapping_draft(DEVICE.lower(), 'tester', time_limit=1.5,
                                                restarts=1)
        self.assertTrue(report['changed'])
        self.assertLess(len(report['after']), len(report['before']))
        row = database.get_controller_mapping(self.mid)
        self.assertEqual(row['has_draft'], 1)
        self.assertEqual(row['status'], 'published')
        self.assertEqual(row['published_snapshot'], self.public)
        self.assertEqual(row['updated_by'], 'tester')
        saved = json.loads(row['mapping_json'])
        self.assertEqual(len(layout_optimizer.find_conflicts(saved['boxes'])), len(report['after']))
        self.assertEqual([b['label'] for b in saved['boxes']],
                         [b['label'] for b in self.mapping['boxes']])
        self.assertEqual([b['rows'] for b in saved['boxes']],
                         [b['rows'] for b in self.mapping['boxes']])
        audit = database.list_mapping_audit()
        self.assertEqual(audit[0]['action'], 'auto-arrange')
        self.assertEqual(audit[0]['actor'], 'tester')

    def test_rows_can_be_given_more_room(self):
        report = commands.arrange_mapping_draft(DEVICE, time_limit=0.5, restarts=1, top=230,
                                                bottom=3340, save=False)
        columns = report['result'].details['columns']
        self.assertEqual({(c['top'], c['bottom']) for c in columns}, {(230, 3340)})

    def test_dry_run_saves_nothing(self):
        before = database.get_controller_mapping(self.mid)
        report = commands.arrange_mapping_draft(DEVICE, time_limit=0.5, restarts=1, save=False)
        self.assertIsNone(report['saved'])
        self.assertEqual(database.get_controller_mapping(self.mid), before)
        self.assertEqual(database.list_mapping_audit(), [])

    def test_unknown_device_and_flow_cards_are_refused(self):
        with self.assertRaises(click.ClickException):
            commands.arrange_mapping_draft('FFFF0000', time_limit=0.5, save=False)
        flow = dict(self.mapping, layout='flow')
        database.save_controller_draft(DEVICE, 'Flow', flow, 'tester',
                                       database.get_controller_mapping(self.mid)['updated_at'],
                                       self.mid)
        with self.assertRaises(click.ClickException):
            commands.arrange_mapping_draft(DEVICE, time_limit=0.5, save=False)


@unittest.skipUnless(all(importlib.util.find_spec(name) for name in ('flask', 'flask_limiter')),
                     'application dependencies required')
class AutoArrangeButtonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='edrefcard-autoarrange-',
                                               ignore_cleanup_errors=True)
        env = {**os.environ, 'EDREFCARD_CONFIGS_DIR': cls.temp.name,
               'EDREFCARD_ADMIN_USER': 'admin', 'EDREFCARD_ADMIN_PASS': 'probe-password',
               'APP_ENV': 'development', 'APP_URL': ''}
        for name in ('ACCESS_TOKEN', 'TRUSTED_PROXY_HOPS', 'RATELIMIT_STORAGE_URI'):
            env.pop(name, None)
        fixture = ROOT / 'tests/fixtures/space_max_photo_layout.json'
        completed = subprocess.run([sys.executable, '-c', PROBE, str(WWW), str(fixture)],
                                   capture_output=True, text=True, env=env, timeout=120)
        lines = [line for line in completed.stdout.splitlines() if line.startswith('PROBE=')]
        if not lines:
            raise AssertionError(f'probe failed: {completed.stdout} {completed.stderr}')
        cls.out = json.loads(lines[-1][len('PROBE='):])

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_needs_a_signed_in_mapper(self):
        self.assertIn(self.out['anonymous'], (302, 401, 403))

    def test_returns_positions_and_saves_nothing(self):
        status, before, after, count, keys = self.out['arranged']
        self.assertEqual(status, 200)
        self.assertLess(after, before)
        self.assertEqual(count, len(SPACE_MAX['boxes']))
        self.assertEqual(keys, ['box_wh', 'box_xy', 'leader_via_y'])
        self.assertEqual(self.out['saved'], [])

    def test_cards_without_leaders_get_an_explanation(self):
        self.assertEqual(self.out['flow'], [400, True])


if __name__ == '__main__':
    unittest.main()

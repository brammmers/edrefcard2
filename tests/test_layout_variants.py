"""Several layouts of one controller (same hardware ID, other modules or numbering)."""
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import database
from scripts.mapping_runtime import bound_commands, choose_layout, command_direction, layout_score

from test_rendering_safety import functions


def hat(label, directions, push):
    rows = [{'symbol': symbol, 'number': key[4:], 'joy': key, 'type': 'Digital'}
            for key, symbol in directions.items()]
    rows.append({'symbol': 'push', 'number': push[4:], 'joy': push, 'type': 'Digital'})
    return {'label': label, 'rows': rows}


# Two numberings of one throttle: the MB1 hat on 29-32, or a hat on 31-34
LAYOUT_A = {'image': 'stecs', 'title': 'STECS Standard', 'layout_name': 'MB1 hat', 'boxes': [
    hat('MB1', {'Joy_32': 'up', 'Joy_30': 'right', 'Joy_31': 'down', 'Joy_29': 'left'}, 'Joy_21'),
    {'label': 'RADIO', 'rows': [{'symbol': 'up', 'joy': 'Joy_34'}, {'symbol': 'down', 'joy': 'Joy_33'}]}]}
LAYOUT_B = {'image': 'stecs', 'title': 'STECS Standard', 'layout_name': 'MB1 mini-stick',
            'variant_of': 'STECS', 'boxes': [
    hat('MB2', {'Joy_34': 'up', 'Joy_32': 'right', 'Joy_33': 'down', 'Joy_31': 'left'}, 'Joy_23'),
    {'label': 'ROCKER', 'rows': [{'symbol': 'up', 'joy': 'Joy_30'}, {'symbol': 'down', 'joy': 'Joy_29'}]}]}

ON_B = {'Joy_31': ['LeftThrustButton', 'UI_Left'], 'Joy_32': ['RightThrustButton'],
        'Joy_33': ['DownThrustButton'], 'Joy_34': ['UpThrustButton', 'UI_Up']}
ON_A = {'Joy_29': ['LeftThrustButton'], 'Joy_30': ['RightThrustButton'],
        'Joy_31': ['DownThrustButton'], 'Joy_32': ['UpThrustButton']}


def physical(bound, device='STECS'):
    return {f'{device}::0::{key}': {'Device': device, 'DeviceIndex': 0, 'Key': key,
                                     'Binds': {'': {'Controls': {name: {'InputKey': key} for name in names}}}}
            for key, names in bound.items()}


class ChoiceTests(unittest.TestCase):
    def test_directions_of_command_names(self):
        self.assertEqual([command_direction(n) for n in
                          ('UI_Left', 'RollLeftButton', 'UpThrustButton', 'CamZoomOut', 'UseBoostJuice')],
                         ['left', 'left', 'up', 'down', None])

    def test_the_layout_matching_the_bindings_wins(self):
        candidates = [(8, LAYOUT_A), (40, LAYOUT_B)]
        self.assertEqual(choose_layout(candidates, ON_B)[0], 40)
        self.assertEqual(choose_layout(candidates, ON_A)[0], 8)
        self.assertGreater(layout_score(LAYOUT_B, ON_B), layout_score(LAYOUT_A, ON_B))

    def test_the_default_on_a_tie_and_the_reader_pick_first(self):
        candidates = [(8, LAYOUT_A), (40, LAYOUT_B)]
        self.assertEqual(choose_layout(candidates, {'Joy_33': ['LandingGearToggle']})[0], 8)
        self.assertEqual(choose_layout(candidates, ON_B, wanted=[8])[0], 8)
        self.assertEqual(choose_layout(candidates, ON_A, wanted=[999])[0], 8)

    def test_bound_commands_of_one_controller(self):
        self.assertEqual(bound_commands(physical(ON_A), ['STECS'], 0)['Joy_29'], ['LeftThrustButton'])
        self.assertEqual(bound_commands(physical(ON_A), ['OTHER'], 0), {})


class RendererTests(unittest.TestCase):
    def render(self, bound, wanted=None):
        rows = [{'id': 40, 'status': 'published', 'device_id': 'STECS~2', 'mapping_json': json.dumps(LAYOUT_B)},
                {'id': 8, 'status': 'published', 'device_id': 'STECS',
                 'mapping_json': json.dumps({**LAYOUT_A, 'device_ids': ['STECS']})}]
        drawn = []
        web = functions('www/web.py', ['render_data_driven'], {
            'database': SimpleNamespace(
                get_published_controller_mappings=lambda variants=False: rows if variants else rows[1:],
                is_layout_variant=lambda row: 'variant_of' in row['mapping_json']),
            'createDataDrivenImage': lambda m, *a, **kw: drawn.append(m['layout_name']),
            'logError': lambda *a: None})
        layouts = []
        created, handled = web['render_data_driven'](physical(bound), {}, {'STECS::0': {}}, None, False,
                                                     'Group', None, wanted, layouts)
        return drawn, layouts, handled

    def test_one_drawing_per_card_with_the_choice_reported(self):
        drawn, layouts, handled = self.render(ON_B)
        self.assertEqual((drawn, handled), (['MB1 mini-stick'], {'STECS::0'}))
        self.assertEqual(layouts, [{'device': 'STECS::0', 'chosen': 40, 'title': 'STECS Standard',
                                    'options': [(8, 'MB1 hat'), (40, 'MB1 mini-stick')]}])
        self.assertEqual(self.render(ON_B, wanted=[8])[0], ['MB1 hat'])
        self.assertEqual(self.render(ON_A)[0], ['MB1 hat'])


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='edrefcard-layouts-')
        self.addCleanup(temp.cleanup)
        self.addCleanup(setattr, database, 'DB_PATH', database.DB_PATH)
        backup = types.ModuleType('admin.backup')
        backup.init_backup_tables = lambda conn: None
        with patch.dict(sys.modules, {'admin.backup': backup}):
            database.init_db(Path(temp.name) / 'test.db')

    def test_a_layout_is_not_listed_as_another_controller(self):
        database.create_controller_mapping('STECS', 'STECS Standard', 'stecs', 'stecs.jpg', 10, 10,
                                           json.dumps({**LAYOUT_A, 'device_ids': ['STECS']}))
        database.create_controller_mapping('STECS~2', 'STECS Standard', 'stecs', 'stecs.jpg', 10, 10,
                                           json.dumps({**LAYOUT_B, 'device_ids': ['STECS~2']}))
        self.assertEqual([r['device_id'] for r in database.get_published_controller_mappings()], ['STECS'])
        self.assertEqual(sorted(r['device_id'] for r in database.get_published_controller_mappings(variants=True)),
                         ['STECS', 'STECS~2'])


if __name__ == '__main__':
    unittest.main()

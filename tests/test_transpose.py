"""Moving a player's bindings to another controller (scripts/transpose.py, /transpose)."""
import io
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Blueprint, Flask

from scripts import database
from scripts import transpose as tr

OLD, NEW = '11111111', '22222222'


def stats(**commands):
    """stats(PrimaryFire={'button': {'Joy_1': 90}}, ...) in the format of compute_stats()."""
    return {'cards': 100, 'commands': commands}


DATA = stats(
    PrimaryFire={'button': {'Joy_1': 90, 'Joy_2': 5}},
    BuggyPrimaryFireButton={'button': {'Joy_1': 40}},
    SecondaryFire={'button': {'Joy_2': 70, 'Joy_1': 10}},
    Supercruise={'button': {'Joy_3': 30}},
    Hyperspace={'button': {'Joy_3': 50}},
    PitchAxisRaw={'axis': {'Joy_YAxis': 95}},
    ThrottleAxis={'axis': {'Joy_ZAxis': 80}},
    UIFocus={'button': {'Joy_4': 20}},
    LandingGearToggle={'button': {'Joy_5': 3, 'Joy_6': 2}},
)

BINDS = f'''<?xml version="1.0" encoding="UTF-8" ?>
<Root PresetName="Custom" MajorVersion="4" MinorVersion="2">
	<PitchAxisRaw>
		<Binding Device="{OLD}" Key="Joy_RYAxis" />
		<Inverted Value="1" />
		<Deadzone Value="0.00000000" />
	</PitchAxisRaw>
	<PrimaryFire>
		<Primary Device="Keyboard" Key="Key_Space" />
		<Secondary Device="{OLD}" Key="Joy_7" />
	</PrimaryFire>
	<BuggyPrimaryFireButton>
		<Primary Device="{OLD}" Key="Joy_7" />
		<Secondary Device="{{NoDevice}}" Key="" />
	</BuggyPrimaryFireButton>
	<SecondaryFire>
		<Primary Device="{OLD}" Key="Joy_8" />
		<Secondary Device="{{NoDevice}}" Key="" />
	</SecondaryFire>
	<Hyperspace>
		<Primary Device="{OLD}" Key="Joy_9">
			<Modifier Device="{OLD}" Key="Joy_8" />
		</Primary>
		<Secondary Device="{{NoDevice}}" Key="" />
	</Hyperspace>
	<Supercruise>
		<Primary Device="{OLD}" Key="Joy_9" />
		<Secondary Device="{{NoDevice}}" Key="" />
	</Supercruise>
	<UIFocus>
		<Primary Device="Keyboard" Key="Key_LeftAlt">
			<Modifier Device="{OLD}" Key="Joy_15" />
		</Primary>
		<Secondary Device="{{NoDevice}}" Key="" />
	</UIFocus>
	<LandingGearToggle>
		<Primary Device="{OLD}" Key="Joy_10" />
		<Secondary Device="{{NoDevice}}" Key="" />
	</LandingGearToggle>
	<ShipSpotLightToggle>
		<Primary Device="{OLD}" Key="Joy_11" />
		<Secondary Device="{{NoDevice}}" Key="" />
	</ShipSpotLightToggle>
	<ThrottleAxis>
		<Binding Device="33333333" Key="Joy_ZAxis" />
		<Inverted Value="0" />
		<Deadzone Value="0.00000000" />
	</ThrottleAxis>
</Root>
'''


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.rows, self.mapping = tr.plan(BINDS, OLD, NEW, DATA)
        self.by = {(r['command'], r['slot']): r for r in self.rows}

    def test_an_input_moves_with_all_its_commands(self):
        # ship and SRV fire shared Joy_7: both go to the trigger the owners use
        self.assertEqual(self.by[('PrimaryFire', 'Secondary')]['new'], 'Joy_1')
        self.assertEqual(self.by[('BuggyPrimaryFireButton', 'Primary')]['new'], 'Joy_1')
        self.assertEqual(self.by[('PrimaryFire', 'Secondary')]['share'], 0.95)
        self.assertEqual(self.mapping['Joy_8'], 'Joy_2')
        self.assertEqual(self.by[('Supercruise', 'Primary')]['new'], 'Joy_3')

    def test_an_axis_goes_to_an_axis(self):
        self.assertEqual(self.by[('PitchAxisRaw', 'Binding')]['new'], 'Joy_YAxis')

    def test_modifiers_follow_their_input_or_are_listed(self):
        hyper = self.by[('Hyperspace', 'Primary')]
        self.assertEqual((hyper['new'], hyper['new_modifiers']), ('Joy_3', ['Joy_2']))
        focus = self.by[('UIFocus', 'Primary')]   # Joy_15 carries no command: cannot move
        self.assertEqual((focus['new'], focus['reason']), (None, 'modifier'))

    def test_left_over_inputs_take_a_free_input_and_unknown_commands_are_listed(self):
        gear = self.by[('LandingGearToggle', 'Primary')]
        self.assertEqual((gear['new'], gear['reason']), ('Joy_5', None))
        light = self.by[('ShipSpotLightToggle', 'Primary')]   # no owner binds it: a free input
        self.assertEqual((light['new'], light['reason']), ('Joy_6', 'spare'))
        # no free input left: listed
        data = stats(PrimaryFire={'button': {'Joy_1': 90}})
        by = {(r['command'], r['slot']): r for r in tr.plan(BINDS, OLD, NEW, data)[0]}
        self.assertEqual((by[('SecondaryFire', 'Primary')]['new'],
                          by[('SecondaryFire', 'Primary')]['reason']), (None, 'unknown'))

    def test_inputs_the_player_already_uses_on_the_new_controller_stay_free(self):
        binds = BINDS.replace('<Binding Device="33333333" Key="Joy_ZAxis" />',
                              f'<Binding Device="{NEW}" Key="Joy_YAxis" />')
        rows, mapping = tr.plan(binds, OLD, NEW, DATA)
        self.assertNotEqual(mapping.get('Joy_RYAxis'), 'Joy_YAxis')

    def test_taken_places_fall_back_on_spare_inputs(self):
        data = stats(PrimaryFire={'button': {'Joy_1': 90}}, SecondaryFire={'button': {'Joy_1': 70}},
                     Supercruise={'button': {'Joy_4': 2, 'Joy_5': 9}})
        binds = BINDS.replace('Key="Joy_9" />', 'Key="Joy_12" />')
        rows, mapping = tr.plan(binds, OLD, NEW, data)
        by = {(r['command'], r['slot']): r for r in rows}
        secondary = by[('SecondaryFire', 'Primary')]
        self.assertEqual((secondary['new'], secondary['reason']), ('Joy_4', 'spare'))


class RewriteTests(unittest.TestCase):
    def test_only_the_old_controller_changes(self):
        rows, _ = tr.plan(BINDS, OLD, NEW, DATA)
        out = tr.rewrite(BINDS, OLD, NEW, rows)
        self.assertNotIn(f'Device="{OLD}"', out.replace(f'Modifier Device="{OLD}" Key="Joy_15"', ''))
        self.assertIn(f'<Binding Device="{NEW}" Key="Joy_YAxis" />\n\t\t<Inverted Value="1" />', out)
        self.assertIn(f'<Primary Device="{NEW}" Key="Joy_3">\n\t\t\t<Modifier Device="{NEW}" Key="Joy_2" />', out)
        self.assertIn('<Primary Device="Keyboard" Key="Key_Space" />', out)
        self.assertIn('<Binding Device="33333333" Key="Joy_ZAxis" />', out)
        # a key held with a modifier that could not move is kept as it was
        self.assertIn(f'<Modifier Device="{OLD}" Key="Joy_15" />', out)
        self.assertEqual(len(out.splitlines()), len(BINDS.splitlines()))
        self.assertTrue(out.startswith('<?xml version="1.0" encoding="UTF-8" ?>\n<Root PresetName="Custom"'))

    def test_a_binding_that_cannot_move_is_cleared(self):
        rows, _ = tr.plan(BINDS, OLD, NEW, stats(PrimaryFire={'button': {'Joy_1': 90}}))
        out = tr.rewrite(BINDS, OLD, NEW, rows)
        self.assertIn('<SecondaryFire>\n\t\t<Primary Device="{NoDevice}" Key="" />', out)
        self.assertIn('<Hyperspace>\n\t\t<Primary Device="{NoDevice}" Key="" />\n', out)


class HelperTests(unittest.TestCase):
    def test_controllers_and_labels(self):
        self.assertEqual(tr.controllers_in(BINDS), [(OLD, 8), ('33333333', 1)])
        self.assertEqual([tr.key_label(k) for k in
                          ('Joy_12', 'Joy_RZAxis', 'Pos_Joy_XAxis', 'Joy_POV2Left', 'Joy_UAxis', 'Key_A')],
                         ['Button 12', 'RZ axis', 'X axis +', 'Hat 2 left', 'U axis', 'Key_A'])


class KeypadTests(unittest.TestCase):
    """Razer Tartarus: a keypad that types keyboard keys is not a controller to move to."""
    ROWS = [{'id': i, 'device_id': ids[0], 'device_name': name,
             'mapping_json': json.dumps({'device_ids': ids, 'reads_keyboard': keypad,
                                         'boxes': [{'rows': [{'joy': key}]} for key in keys]})}
            for i, name, ids, keypad, keys in (
                (1, 'Photo stick', ['AAAA0001'], False, ['Joy_1']),
                (2, 'Keypad', ['aaaa0002'], True, ['Key_W']),
                (3, 'Analog keypad', ['AAAA0003'], True, ['Key_W', 'Joy_XAxis']))]

    def test_only_a_keypad_with_its_own_joystick_inputs_has_a_name(self):
        with patch('scripts.database.get_published_controller_mappings', return_value=self.ROWS):
            self.assertEqual(tr.keypads(), {'AAAA0002': '', 'AAAA0003': 'Analog keypad'})

    def test_keypads_are_not_in_the_catalog(self):
        with tempfile.TemporaryDirectory() as tmp:
            saved = database.DB_PATH
            try:
                database.init_db(Path(tmp) / 'test.db')
                with database.get_db() as conn:
                    conn.execute('PRAGMA foreign_keys = OFF')
                    conn.executemany('INSERT INTO config_devices (config_id, device_key) VALUES (?, ?)',
                                     [(f'c{n}', f'{device}::0') for n in range(tr.MIN_CARDS)
                                      for device in ('AAAA0001', 'aaaa0002', 'AAAA0003')])
                with patch('scripts.database.get_published_controller_mappings', return_value=self.ROWS), \
                     patch.dict(tr._CATALOG, {'data': None, 'at': 0}):
                    self.assertEqual([t['ref'] for t in tr.catalog()], ['mapping:1'])
            finally:
                database.DB_PATH = saved

    def test_the_file_lists_only_the_controllers_one_can_leave(self):
        import transpose_page
        xml = ('<Root><A><Primary Device="AAAA0002" Key="Joy_1" /></A><B><Primary Device="AAAA0003" Key="Joy_2" /></B>'
               '<C><Primary Device="BBBB0001" Key="Joy_3" /></C></Root>')
        found = transpose_page._controllers(xml, [], {'AAAA0002': '', 'AAAA0003': 'Analog keypad'})
        self.assertEqual({c['id']: c['name'] for c in found}, {'AAAA0003': 'Analog keypad', 'BBBB0001': None})


TEMPLATES = Path(__file__).resolve().parents[1] / 'www' / 'templates'
CATALOG = [{'ref': 'legacy:NewStick', 'name': 'New Stick', 'cards': 120, 'ids': [[NEW, 100], ['22222223', 20]]},
           {'ref': 'mapping:7', 'name': 'Old Stick', 'cards': 50, 'ids': [[OLD, 50]]}]
ORIGIN = {'Origin': 'http://localhost'}


def make_app():
    import contact
    import i18n
    import transpose_page
    from extensions import limiter
    app = Flask(__name__, template_folder=str(TEMPLATES))
    app.secret_key = 'test-secret-not-a-real-secret'
    app.config.update(RATELIMIT_STORAGE_URI='memory://', CONFIGS_FOLDER=Path('.'))
    web = Blueprint('web', __name__)
    for rule, name in (('/', 'index'), ('/privacy', 'privacy'), ('/ed.css', 'serve_css'),
                       ('/binds/<run_id>', 'show_binds'), ('/static/<path:filename>', 'serve_static')):
        web.add_url_rule(rule, name, lambda **kw: '')
    app.register_blueprint(web)
    app.register_blueprint(contact.contact_bp)
    app.register_blueprint(transpose_page.transpose_bp)
    app.context_processor(lambda: {'version': 'test'})
    i18n.register(app)
    limiter.init_app(app)
    with app.app_context():
        limiter.reset()
    return app


class PageTests(unittest.TestCase):
    def setUp(self):
        for target, value in (('scripts.transpose.catalog', CATALOG),
                              ('scripts.transpose.keypads', {}),
                              ('scripts.transpose.stats', DATA)):
            p = patch(target, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        names = patch('transpose_page._control_names', return_value={'Joy_1': 'TRIGGER'})
        names.start()
        self.addCleanup(names.stop)
        self.client = make_app().test_client()

    def post(self, headers=ORIGIN, **form):
        data = {'bindings': (io.BytesIO(BINDS.encode()), 'Custom.4.2.binds'), **form}
        return self.client.post('/transpose', data=data, headers=headers,
                                content_type='multipart/form-data')

    def test_form_lists_the_controllers_with_enough_cards(self):
        page = self.client.get('/transpose').get_data(as_text=True)
        self.assertIn('<option value="legacy:NewStick" >New Stick (120 cards)</option>', page)
        self.assertIn('type="file" id="bindings"', page)

    def test_the_folder_of_the_bindings_can_be_copied(self):
        import transpose_page
        html = self.client.get('/transpose').get_data(as_text=True)
        self.assertIn(f'data-copy="{transpose_page.BINDINGS_FOLDER}"', html)
        home = (TEMPLATES / 'index.html').read_text(encoding='utf-8')
        escaped = transpose_page.BINDINGS_FOLDER.replace('\\', '\\\\')
        self.assertIn(f"copy_path('{escaped}')", home)

    def test_the_moved_file_is_offered_with_what_moved_where(self):
        response = self.post(old=OLD, target='legacy:NewStick')
        page = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200, page)
        self.assertIn('moved to the New Stick', page)
        self.assertIn('Download Custom.4.2.binds', page)
        self.assertIn('Button 1 (TRIGGER)', page)
        self.assertIn('To redo by hand (1)', page)       # UIFocus held with Joy_15
        moved = json.loads(re.search(r'id="transpose-file">(.*?)</script>', page, re.S).group(1))
        self.assertIn(f'<Binding Device="{NEW}" Key="Joy_YAxis" />', moved)

    def test_another_hardware_id_of_the_controller_can_be_chosen(self):
        page = self.post(old=OLD, target='legacy:NewStick', new_id='22222223').get_data(as_text=True)
        self.assertIn('Device=\\"22222223\\"', page)
        page = self.post(old=OLD, target='legacy:NewStick', new_id='99999999').get_data(as_text=True)
        self.assertIn(f'Device=\\"{NEW}\\"', page)      # not an ID of that controller

    def test_bad_requests(self):
        self.assertEqual(self.post(old='33333334', target='legacy:NewStick').status_code, 400)
        self.assertEqual(self.post(old=OLD, target='legacy:Nope').status_code, 400)
        self.assertEqual(self.post(old=OLD, target='mapping:7').status_code, 400)   # same controller
        self.assertEqual(self.post(headers={'Origin': 'https://evil.example'},
                                   old=OLD, target='legacy:NewStick').status_code, 403)
        response = self.client.post('/transpose', data={'old': OLD, 'target': 'legacy:NewStick'},
                                    headers=ORIGIN)
        self.assertEqual(response.status_code, 400)
        self.assertIn('Choose your .binds file.', response.get_data(as_text=True))


if __name__ == '__main__':
    unittest.main()

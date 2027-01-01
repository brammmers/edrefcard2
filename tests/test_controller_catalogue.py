"""/list finds the cards of a controller by the name the site gives it."""
import json
import tempfile
import unittest
from pathlib import Path

from scripts import controller_catalogue as cc
from scripts import database

SUPPORTED = {
    'T16000MFCS': {'Template': 't16000mfcs', 'HandledDevices': ['T16000MFCS', 'T16000MTHROTTLE']},
    'Warthog': {'Template': 'warthog', 'HandledDevices': ['WHStick', 'WHThrottle']},
    'VPC-ALPHA-Right': {'Template': 'vpc-alpha-right', 'HandledDevices': ['33444130', '334400D4']},  # + alias
    'Keyboard': {'Template': 'keyboard', 'HandledDevices': ['Keyboard']},
}
NAMES = {'T16000MFCS': 'Thrustmaster T.16000M FCS', 'Warthog': 'Thrustmaster HOTAS Warthog',
         'VPC-ALPHA-Right': 'VIRPIL Constellation ALPHA Right'}
TEMPLATES = {'t16000mfcs': NAMES['T16000MFCS'], 'warthog': NAMES['Warthog'],
             'vpc-alpha-right': NAMES['VPC-ALPHA-Right'], 'keyboard': 'Keyboard'}


def mapping(name, *ids, **extra):
    return {'device_id': ids[0], 'device_name': name,
            'mapping_json': json.dumps({'device_ids': list(ids), **extra})}


MAPPINGS = [mapping('VIRPIL CDT-AEROMAX R Flightstick', '334444B0', 'VIRPILRAEROMAX'),
            mapping('Thrustmaster HOTAS Warthog Throttle', 'WHThrottle', legacy_when_device_present=['WHStick'])]


class CatalogueTests(unittest.TestCase):
    def setUp(self):
        self.all = cc.catalogue(SUPPORTED, NAMES.get, MAPPINGS)

    def names(self, pairs):
        return cc.names_of(pairs, cc.device_lookup(self.all), TEMPLATES, 'Clavier')

    def test_photo_cards_are_listed_beside_the_legacy_ones(self):
        self.assertEqual([c.value for c in self.all],
                         ['Warthog', 'photo:WHThrottle', 'T16000MFCS', 'photo:334444B0', 'VPC-ALPHA-Right'])

    def test_a_template_with_a_photo_card_for_every_id_is_left_out(self):
        both = MAPPINGS + [mapping('VIRPIL ALPHA R', '33444130'), mapping('VIRPIL ALPHA R (old)', '334400D4')]
        self.assertIn('VPC-ALPHA-Right', [c.value for c in cc.catalogue(SUPPORTED, NAMES.get, both[:-1])])
        every = cc.catalogue(SUPPORTED, NAMES.get, both)
        self.assertNotIn('VPC-ALPHA-Right', [c.value for c in every])
        # the links to its filter show the cards that replaced it, the others are unchanged
        self.assertEqual(cc.replaced_by(SUPPORTED, every, ['VPC-ALPHA-Right', 'Warthog', 'photo:334444B0', 'nope']),
                         {'photo:33444130', 'photo:334400D4', 'Warthog', 'photo:334444B0', 'nope'})
        # the card of half a set does not replace the template of the full set
        halves = [mapping('Throttle', 'WHThrottle', legacy_when_device_present=['WHStick']),
                  mapping('Stick', 'WHStick', legacy_when_device_present=['WHThrottle'])]
        self.assertIn('Warthog', [c.value for c in cc.catalogue(SUPPORTED, NAMES.get, halves)])

    def test_a_search_matches_every_word_of_a_name(self):
        self.assertEqual([c.value for c in cc.matching(self.all, 'aeromax virpil')], ['photo:334444B0'])
        self.assertEqual(cc.matching(self.all, 'aeromax thrustmaster'), [])
        self.assertEqual(cc.matching(self.all, None), [])

    def test_a_card_shows_the_real_names(self):
        self.assertEqual(self.names('Keyboard::0=keyboard|334444B0::0=|T16000MTHROTTLE::0=t16000mfcs|Mouse::0='),
                         [NAMES['T16000MFCS'], 'VIRPIL CDT-AEROMAX R Flightstick', 'Clavier'])
        self.assertEqual(self.names('334400d4::1='), [NAMES['VPC-ALPHA-Right']])       # alias added later
        self.assertEqual(self.names('ABCD1234::0=|Mouse::0='), [])                     # unknown

    def test_a_full_set_keeps_the_name_of_its_common_card(self):
        self.assertEqual(self.names('WHStick::0=warthog|WHThrottle::0=warthog'), [NAMES['Warthog']])
        self.assertEqual(self.names('WHThrottle::0='), ['Thrustmaster HOTAS Warthog Throttle'])

    def test_a_stored_name_that_is_no_template_gives_way_to_the_id(self):
        self.assertEqual(self.names('334400D4::0=RIGHT VPC Stick ALPHA'), [NAMES['VPC-ALPHA-Right']])
        self.assertEqual(self.names('334444B0::0=R-VPC Stick AEROMAX'), ['VIRPIL CDT-AEROMAX R Flightstick'])
        self.assertEqual(self.names('WHStick::0=Joystick - HOTAS|WHThrottle::0=Throttle - HOTAS'), [NAMES['Warthog']])
        self.assertEqual(self.names('ABCD1234::0=vJoy Device'), ['vJoy Device'])       # no controller for this ID
        # a template of the site stays the answer, whatever the ID says
        self.assertEqual(self.names('334400D4::0=t16000mfcs'), [NAMES['T16000MFCS']])


class ListTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = database.DB_PATH
        database.init_db(Path(self.tmp.name) / 'test.db')
        for card, title, devices in (
                ('byid', 'My setup', {'334444B0::0': None, 'Keyboard::0': 'keyboard'}),
                ('byname', 'Other', {'VIRPILRAeromax::1': None}),
                ('bytitle', 'AeroMax travel', {'Keyboard::0': 'keyboard'}),
                ('oldcard', 'Old', {'T16000MFCS::0': 't16000mfcs'}),
                ('alias', 'Alpha later', {' 334400D4::0': None}),  # space seen in real files
                ('fullset', 'Both', {'WHStick::0': 'warthog', 'WHThrottle::0': 'warthog'}),
                ('halfset', 'Half', {'WHThrottle::0': 'warthog'}),
                ('product', 'Product name', {'334400D4::0': 'RIGHT VPC Stick', 'Keyboard::0': 'keyboard'}),
                ('othertpl', 'Known template', {'334400D4::0': 't16000mfcs'}),
                ('productset', 'Product names', {'WHStick::0': 'Stick - HOTAS', 'WHThrottle::0': 'Throttle - HOTAS'}),
                ('nobody', 'Unknown', {'ABCD1234::0': 'vJoy Device'})):
            database.create_configuration(config_id=card, description=title, display_groups=['Ship'])
            with database.get_db() as conn:
                conn.executemany('INSERT INTO config_devices (config_id, device_key, device_display_name) '
                                 'VALUES (?, ?, ?)', [(card, k, v) for k, v in devices.items()])
        self.all = cc.catalogue(SUPPORTED, NAMES.get, MAPPINGS)

    def tearDown(self):
        database.DB_PATH = self.saved
        self.tmp.cleanup()

    def search(self, text):
        rows, total = database.list_configurations(search=text, search_controllers=cc.matching(self.all, text))
        self.assertEqual(len(rows), total)
        return {r['id'] for r in rows}

    def filter(self, *values):
        rows, _total = database.list_configurations(controllers=[c for c in self.all if c.value in values])
        return {r['id'] for r in rows}

    def test_a_controller_name_finds_the_cards_that_store_its_id(self):
        self.assertEqual(self.search('aeromax'), {'byid', 'byname', 'bytitle'})
        self.assertEqual(self.search('virpil aeromax'), {'byid', 'byname'})
        self.assertEqual(self.search('T.16000M'), {'oldcard', 'othertpl'})
        self.assertEqual(self.search('constellation alpha'), {'alias', 'product'})
        self.assertEqual(self.search('nothing such'), set())

    def test_the_filter_covers_photo_cards_and_aliases(self):
        self.assertEqual(self.filter('photo:334444B0'), {'byid', 'byname'})
        self.assertEqual(self.filter('T16000MFCS', 'VPC-ALPHA-Right'), {'oldcard', 'alias', 'product', 'othertpl'})
        self.assertEqual(self.filter('gone'), set())
        self.assertEqual(len(database.list_configurations()[0]), 11)

    def test_half_of_a_set_and_the_full_set_are_told_apart(self):
        self.assertEqual(self.filter('Warthog'), {'fullset', 'productset'})
        self.assertEqual(self.filter('photo:WHThrottle'), {'halfset'})
        self.assertEqual(self.filter('Warthog', 'photo:WHThrottle'), {'fullset', 'halfset', 'productset'})

    def test_a_name_that_is_no_template_does_not_hide_the_alias(self):
        self.assertEqual(self.filter('VPC-ALPHA-Right'), {'alias', 'product'})
        self.assertEqual(self.filter('T16000MFCS'), {'oldcard', 'othertpl'})
        self.assertEqual(self.search('vjoy'), {'nobody'})                              # the stored text
        with_nobody = [c.value for c in self.all if 'nobody' in self.filter(c.value)]
        self.assertEqual(with_nobody, [])
        counts = cc.count_cards(database.public_card_devices(), self.all)
        self.assertEqual((counts['VPC-ALPHA-Right'], counts['T16000MFCS']), (2, 2))

    def test_the_counts_of_the_devices_page_are_the_cards_of_the_filter(self):
        with database.get_db() as conn:
            conn.execute("UPDATE configurations SET is_public = 0 WHERE id = 'byname'")
        counts = cc.count_cards(database.public_card_devices(), self.all)
        self.assertEqual(counts['photo:334444B0'], 1)
        for controller in self.all:
            _rows, total = database.list_configurations(controllers=[controller])
            self.assertEqual(counts[controller.value], total, controller.value)

    def test_the_names_shown_are_the_ones_found(self):
        lookup = cc.device_lookup(self.all)
        for controller in self.all:
            rows, _total = database.list_configurations(controllers=[controller])
            for row in rows:
                self.assertIn(controller.name, cc.names_of(row['device_pairs'], lookup, TEMPLATES))
        for row in database.list_configurations()[0]:
            shown = set(cc.names_of(row['device_pairs'], lookup, TEMPLATES))
            for controller in self.all:
                if controller.name in shown:
                    self.assertIn(row['id'], self.filter(controller.value), controller.value)


if __name__ == '__main__':
    unittest.main()

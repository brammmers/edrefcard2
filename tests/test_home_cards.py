"""Cards shown under "Fresh from the catalogue": varied, recent, photo cards first."""
import json
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from scripts import database, home_cards

NOW = datetime(2026, 11, 30, 17, 36)
NAMES = {'hotasx': 'TFlight HOTASX', 'x56': 'Saitek X56', 'x52pro': 'Saitek X52 Pro',
         't16000mfcs': 'T16000M FCS', 'keyboard': 'Keyboard'}
MAPPINGS = [
    {'device_id': '044F0422', 'device_name': 'Thrustmaster SOL-R Flightstick',
     'mapping_json': json.dumps({'image': 'thrustmaster-sol-r', 'device_ids': ['044F0422']})},
    {'device_id': '231D012D', 'device_name': 'VKB S-TECS Modern Throttle Standard',
     'mapping_json': json.dumps({'image': 'vkb-stecs-standard',
                                 'device_ids': ['231D012C', '231d012d']})},
]
MAPPED = home_cards.mapped_devices(MAPPINGS)


def row(run_id, minutes_ago, *pairs):
    return {'id': run_id, 'description': run_id,
            'created_at': (NOW - timedelta(minutes=minutes_ago)).isoformat(sep=' '),
            'device_pairs': '|'.join(pairs)}


HOTASX = ('ThrustMasterTFlightHOTASX::0=hotasx', 'Keyboard::0=keyboard', 'Mouse::0=')
X56 = ('SaitekX56Joystick::0=x56', 'SaitekX56Throttle::0=x56', 'Keyboard::0=keyboard')


def pick(rows, without_images=()):
    candidates = [home_cards.describe(r, NAMES, MAPPED) for r in rows]
    chosen = home_cards.pick(candidates, lambda r: r['id'] not in without_images)
    return [c['row']['id'] for c in chosen]


class ControllersTests(unittest.TestCase):
    def test_names_are_readable_with_the_keyboard_last(self):
        shown, data_driven = home_cards.controllers('|'.join(X56), NAMES, MAPPED)
        self.assertEqual(shown, ['Saitek X56', 'Keyboard'])
        self.assertFalse(data_driven)

    def test_a_mapped_device_is_named_after_its_mapping(self):
        # Drawn by a mapping: no display name is stored with the card.
        shown, data_driven = home_cards.controllers(
            '044F0422::0=|Keyboard::0=keyboard|Mouse::0=', NAMES, MAPPED)
        self.assertEqual(shown, ['Thrustmaster SOL-R Flightstick', 'Keyboard'])
        self.assertTrue(data_driven)

    def test_virtual_units_and_case_of_ids_fold_into_one_controller(self):
        shown, data_driven = home_cards.controllers(
            '231D012D::0=vkb-stecs-1|231D012D::1=vkb-stecs-2|231d012c::0=', NAMES, MAPPED)
        self.assertEqual(shown, ['VKB S-TECS Modern Throttle Standard'])
        self.assertTrue(data_driven)

    def test_an_unknown_device_draws_nothing_and_is_left_out(self):
        shown, _dd = home_cards.controllers('33448196::0=|Keyboard::0=keyboard', NAMES, MAPPED)
        self.assertEqual(shown, ['Keyboard'])

    def test_mapping_images(self):
        self.assertEqual(home_cards.mapping_images(MAPPINGS + [{'mapping_json': 'not json'}]),
                         {'thrustmaster-sol-r', 'vkb-stecs-standard'})


class CardImagesTests(unittest.TestCase):
    FIRST = {'vkb-stecs-mt-standard-photo', 'sol-r4'}

    def test_the_photo_card_comes_before_an_old_template(self):
        names = ['vkbsetup-4-2-6egq-keyboard.jpg', 'vkbsetup-4-2-6egq-render.json',
                 'vkbsetup-4-2-6egq-vkb-gladiator-nxt-premium-right.jpg',
                 'vkbsetup-4-2-6egq-vkb-stecs-mt-standard-photo.jpg', 'vkbsetup-4-2-6egq.binds']
        self.assertEqual(home_cards.card_images('vkbsetup-4-2-6egq', names, self.FIRST), [
            'vkbsetup-4-2-6egq-vkb-stecs-mt-standard-photo.jpg',
            'vkbsetup-4-2-6egq-vkb-gladiator-nxt-premium-right.jpg',
            'vkbsetup-4-2-6egq-keyboard.jpg'])

    def test_the_visual_keyboard_comes_last(self):
        # Seen on the home: 'keyboard-layout' sorted before 'sol-r4'.
        names = ['solr-keyboard-layout.jpg', 'solr-sol-r4.jpg']
        self.assertEqual(home_cards.card_images('solr', names),
                         ['solr-sol-r4.jpg', 'solr-keyboard-layout.jpg'])

    def test_a_second_unit_of_a_photo_card_counts_as_a_photo(self):
        names = ['a-legacy.jpg', 'a-sol-r4-1.jpg']
        self.assertEqual(home_cards.card_images('a', names, self.FIRST)[0], 'a-sol-r4-1.jpg')

    def test_images_of_a_longer_sibling_id_are_left_out(self):
        names = ['ship-4-2-x56.jpg', 'ship-4-2-x1y2.binds', 'ship-4-2-x1y2-x56.jpg', 'ship-4-2.binds']
        self.assertEqual(home_cards.card_images('ship-4-2', names), ['ship-4-2-x56.jpg'])


class SameUploadTests(unittest.TestCase):
    def test_family_strips_the_random_suffix(self):
        self.assertEqual(home_cards.family('ship-4-2'), 'ship-4-2')
        self.assertEqual(home_cards.family('vkbsetup-4-2-6egq'), 'vkbsetup-4-2')
        self.assertEqual(home_cards.family('x56elite-4-2-k5m'), 'x56elite-4-2')

    def test_the_default_file_name_says_nothing(self):
        for run_id in ('custom-4-2', 'custom-4-2-46wo', 'custom-4-2-2026-11-29-21-57-13'):
            self.assertIsNone(home_cards.family(run_id))

    def test_a_file_sent_again_hours_later_is_the_same_upload(self):
        self.assertEqual(pick([
            row('thrustmastersolr1-4-2-k38u', 0, '044F0422::0='),
            row('thrustmastersolr1-4-2', 13 * 60, '044F0422::0=', 'SaitekX52Pro::0=x52pro'),
            row('custom-4-2-aaaa', 20 * 60, *X56),
        ]), ['thrustmastersolr1-4-2-k38u', 'custom-4-2-aaaa'])


class PickTests(unittest.TestCase):
    def test_one_card_per_upload_session(self):
        # The case seen on the home on 2026-11-30: General, OnFoot and Ship
        # for the same T.Flight HOTAS X, a minute apart.
        rows = [row('general-4-2-ywfd', 0, *HOTASX), row('onfoot-4-2-0c8x', 1, *HOTASX),
                row('ship-4-2', 2, *HOTASX), row('custom-4-2-46wo', 60, *X56),
                row('custom-4-2-2v63', 120, 'SaitekX52Pro::0=x52pro', 'Keyboard::0=keyboard')]
        self.assertEqual(pick(rows), ['general-4-2-ywfd', 'custom-4-2-46wo', 'custom-4-2-2v63'])

    def test_cards_a_few_minutes_apart_are_one_upload_even_with_other_controllers(self):
        rows = [row('a-mode', 0, *HOTASX), row('b-mode', 8, *X56),
                row('custom-4-2-later', 30, 'SaitekX52Pro::0=x52pro')]
        self.assertEqual(pick(rows), ['a-mode', 'custom-4-2-later'])

    def test_no_two_cards_with_the_same_controllers(self):
        # Different players, hours apart: the keyboard does not make a setup different.
        rows = [row('custom-4-2-aaaa', 0, *X56),
                row('custom-4-2-bbbb', 60, 'SaitekX56Joystick::0=x56', 'SaitekX56Throttle::0=x56'),
                row('custom-4-2-cccc', 120, 'T16000MFCS::0=t16000mfcs')]
        self.assertEqual(pick(rows), ['custom-4-2-aaaa', 'custom-4-2-cccc'])

    def test_photo_cards_come_first_then_the_others_then_keyboard_only(self):
        rows = [row('keys-only', 0, 'Keyboard::0=keyboard'),
                row('custom-4-2-aaaa', 60, *X56),
                row('custom-4-2-bbbb', 120, *HOTASX),
                row('solr', 600, '044F0422::0=', 'Keyboard::0=keyboard')]
        # Newest first among the cards kept.
        self.assertEqual(pick(rows), ['custom-4-2-aaaa', 'custom-4-2-bbbb', 'solr'])
        rows.pop(1)
        self.assertEqual(pick(rows), ['keys-only', 'custom-4-2-bbbb', 'solr'])

    def test_a_virtual_throttle_card_counts_as_a_photo_card(self):
        rows = [row('custom-4-2-aaaa', 0, *X56), row('custom-4-2-bbbb', 60, *HOTASX),
                row('custom-4-2-cccc', 120, 'T16000MFCS::0=t16000mfcs'),
                row('vkb-setup', 900, '231D0200::0=vkb-gladiator-nxt-premium-right',
                    '231D012D::0=vkb-stecs-1', '231D012D::1=vkb-stecs-2')]
        self.assertEqual(pick(rows), ['custom-4-2-aaaa', 'custom-4-2-bbbb', 'vkb-setup'])

    def test_cards_without_rendered_images_are_skipped(self):
        rows = [row('solr', 0, '044F0422::0='), row('custom-4-2-aaaa', 60, *X56),
                row('custom-4-2-bbbb', 120, *HOTASX)]
        self.assertEqual(pick(rows, without_images={'solr'}),
                         ['custom-4-2-aaaa', 'custom-4-2-bbbb'])

    def test_images_are_only_looked_up_for_cards_that_pass_the_other_rules(self):
        rows = [row('general-4-2-ywfd', 0, *HOTASX)] + [
            row(f'mode{i}-4-2', 1, *HOTASX) for i in range(50)]
        asked = []
        candidates = [home_cards.describe(r, NAMES, MAPPED) for r in rows]
        home_cards.pick(candidates, lambda r: asked.append(r['id']) or True)
        self.assertEqual(asked, ['general-4-2-ywfd'])

    def test_empty_catalogue(self):
        self.assertEqual(pick([]), [])

    def test_three_thumbnails_show_three_different_controllers(self):
        # Both rudder cards would show the Orion rudder: the second one shows
        # its other controller, a card with only that rudder is skipped.
        rows = [row('custom-4-2-aw8k', 0, *X56),
                row('first-custom-4-2', 60, *HOTASX),
                row('custom-4-2-to0j', 120, 'T16000MFCS::0=t16000mfcs'),
                row('custom-4-2-zzzz', 180, 'SaitekX52Pro::0=x52pro')]
        images = {'custom-4-2-aw8k': ['orion-rudder', 'x56', 'keyboard'],
                  'first-custom-4-2': ['orion-rudder', 'warthog', 'keyboard'],
                  'custom-4-2-to0j': ['orion-rudder', 'keyboard'],
                  'custom-4-2-zzzz': ['x52pro']}
        candidates = [home_cards.describe(r, NAMES, MAPPED) for r in rows]
        chosen = home_cards.pick(candidates, lambda r: images[r['id']])
        self.assertEqual([(c['row']['id'], c['thumb']) for c in chosen],
                         [('custom-4-2-aw8k', 'orion-rudder'), ('first-custom-4-2', 'warthog'),
                          ('custom-4-2-zzzz', 'x52pro')])

    def test_a_second_unit_is_the_same_controller_and_a_controller_card_never_shows_the_keyboard(self):
        self.assertEqual(home_cards.controller_of('vkb-stecs-standard-1'), 'vkb-stecs-standard')
        self.assertEqual(home_cards.controller_of('keyboard-layout'), 'keyboard')
        rows = [row('custom-4-2-aaaa', 0, *X56), row('custom-4-2-bbbb', 60, *HOTASX)]
        candidates = [home_cards.describe(r, NAMES, MAPPED) for r in rows]
        images = {'custom-4-2-aaaa': ['x56'], 'custom-4-2-bbbb': ['x56-1', 'keyboard']}
        chosen = home_cards.pick(candidates, lambda r: images[r['id']])
        self.assertEqual([c['row']['id'] for c in chosen], ['custom-4-2-aaaa'])

    def test_a_random_draw_still_puts_photo_cards_first_and_lists_newest_first(self):
        import random
        rows = [row(f'custom-4-2-{i:04d}', i * 60, 'T16000MFCS::0=t16000mfcs') for i in range(12)]
        rows.append(row('solr', 2000, '044F0422::0='))
        candidates = [home_cards.describe(r, NAMES, MAPPED) for r in rows]
        seen = set()
        for seed in range(6):
            chosen = home_cards.pick(candidates, lambda r: [r['id']], rng=random.Random(seed))
            ids = [c['row']['id'] for c in chosen]
            self.assertIn('solr', ids)                     # the only photo card, always kept
            dates = [c['date'] for c in chosen]
            self.assertEqual(dates, sorted(dates, reverse=True))
            seen.add(tuple(ids))
        self.assertGreater(len(seen), 1)                   # the draw does change


class TextLinesTests(unittest.TestCase):
    def test_latest_cards_one_per_upload_and_none_from_a_thumbnail_upload(self):
        rows = [row('general-4-2-ywfd', 0, *HOTASX), row('onfoot-4-2-0c8x', 1, *HOTASX),
                row('ship-4-2', 2, *HOTASX), row('virpil1-4-2', 81, 'Keyboard::0=keyboard'),
                row('seatac4-4-2', 82, *X56), row('custom-4-2-46wo', 404, *X56),
                row('custom-4-2-aaaa', 500, *X56), row('custom-4-2-bbbb', 505, *HOTASX),
                row('solr', 682, '044F0422::0='), row('x52-4-2', 900, 'SaitekX52Pro::0=x52pro')]
        candidates = [home_cards.describe(r, NAMES, MAPPED) for r in rows]
        chosen = home_cards.pick(candidates, lambda r: True)
        self.assertEqual([c['row']['id'] for c in chosen],
                         ['general-4-2-ywfd', 'seatac4-4-2', 'solr'])
        # OnFoot and Ship came with General, virpil1 a minute before SeaTac4;
        # custom-4-2-bbbb followed custom-4-2-aaaa.
        lines = home_cards.latest(candidates, chosen)
        self.assertEqual([c['row']['id'] for c in lines],
                         ['custom-4-2-46wo', 'custom-4-2-aaaa', 'x52-4-2'])


class RecentPublicCardsQueryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='edrefcard-home-tests-')
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(setattr, database, 'DB_PATH', database.DB_PATH)
        backup = types.ModuleType('admin.backup')
        backup.init_backup_tables = lambda conn: None
        with patch.dict(sys.modules, {'admin.backup': backup}):
            database.init_db(Path(self.temp.name) / 'test.db')

    def test_pairs_keep_mapped_devices_without_a_display_name(self):
        database.create_configuration(
            'older', devices={'SaitekX52Pro::0': {'Template': 'x52pro'}},
            created_at=NOW - timedelta(hours=1))
        database.create_configuration(
            'solr', devices={'044F0422::0': None, 'Keyboard::0': {'Template': 'keyboard'}},
            created_at=NOW)
        database.create_configuration('hidden', is_public=False, created_at=NOW)
        rows = database.list_recent_public_cards(10)
        self.assertEqual([r['id'] for r in rows], ['solr', 'older'])
        self.assertEqual(sorted(rows[0]['device_pairs'].split('|')),
                         ['044F0422::0=', 'Keyboard::0=keyboard'])
        shown, data_driven = home_cards.controllers(rows[0]['device_pairs'], NAMES, MAPPED)
        self.assertEqual(shown, ['Thrustmaster SOL-R Flightstick', 'Keyboard'])
        self.assertTrue(data_driven)

    def test_limit_counts_cards_not_devices(self):
        for i in range(5):
            database.create_configuration(
                f'card{i}', devices={'A::0': {'Template': 'x56'}, 'B::0': {'Template': 'x56'}},
                created_at=NOW - timedelta(minutes=i))
        self.assertEqual([r['id'] for r in database.list_recent_public_cards(3)],
                         ['card0', 'card1', 'card2'])


if __name__ == '__main__':
    unittest.main()

"""The render cache of a card depends only on what can change its drawing."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import web
from scripts import database


def add_mapping(conn, device_id, mapping, status='published'):
    doc = json.dumps(mapping) if isinstance(mapping, dict) else mapping
    snapshot = json.dumps({'device_name': device_id, 'template_name': 't', 'image_filename': 'i.jpg',
                           'image_width': 1, 'image_height': 1, 'mapping_json': doc})
    return conn.execute(
        'INSERT INTO controller_mappings (device_id, device_name, template_name, image_filename, '
        'image_width, image_height, mapping_json, status, published_snapshot) '
        'VALUES (?, ?, ?, ?, 1, 1, ?, ?, ?)',
        (device_id, device_id, 't', 'i.jpg', doc, status, snapshot)).lastrowid


class DependencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = database.DB_PATH
        database.init_db(Path(self.tmp.name) / 'test.db')
        database._mapping_hardware_ids.cache_clear()
        with database.get_db() as conn:
            self.vkb = add_mapping(conn, '231D0200', {'device_ids': ['231D0200', '231d0201']})
            self.variant = add_mapping(conn, '231D0200-B', {'variant_of': '231D0200'})
            self.virpil = add_mapping(conn, '334401F8', {})
            self.broken = add_mapping(conn, 'BROKEN', '{not json')
            add_mapping(conn, 'DRAFT', {}, status='draft')
            conn.execute("INSERT INTO legacy_device_aliases (device_id, legacy_key) "
                         "VALUES ('334400CD', 'VPC-WarBRD-DELTA-Right'), ('33440194', 'X')")

    def tearDown(self):
        database.DB_PATH = self.saved
        database._mapping_hardware_ids.cache_clear()
        self.tmp.cleanup()

    def ids(self, devices):
        mappings, aliases = database.get_render_dependencies(devices)
        return [m[0] for m in mappings], [a[0] for a in aliases]

    def test_only_the_hardware_of_the_card_counts(self):
        mappings, aliases = self.ids({'231D0200', '334400CD', 'Keyboard'})
        # the VKB mapping, its layout variant, and an unreadable mapping
        # (it might concern any card)
        self.assertEqual(mappings, [self.vkb, self.variant, self.broken])
        self.assertEqual(aliases, ['334400CD'])
        # the mapping's other hardware ID (lower case in the document); the
        # variant is drawn for its base ID only, as in render_data_driven
        self.assertEqual(self.ids({'231D0201'})[0], [self.vkb, self.broken])

    def test_a_card_without_mapped_hardware_ignores_every_publication(self):
        self.assertEqual(self.ids({'Keyboard', 'Mouse'}), ([self.broken], []))

    def test_without_devices_everything_counts_as_before(self):
        mappings, aliases = database.get_render_dependencies()
        self.assertEqual(len(mappings), 4)
        self.assertEqual(len(aliases), 2)

    def test_a_new_version_of_a_mapping_is_read_again(self):
        self.assertNotIn(self.virpil, self.ids({'33448196'})[0])
        with database.get_db() as conn:
            conn.execute("UPDATE controller_mappings SET published_snapshot = ?, "
                         "updated_at = '2030-01-01' WHERE id = ?",
                         (json.dumps({'device_name': 'x', 'template_name': 't',
                                      'image_filename': 'i.jpg', 'image_width': 1,
                                      'image_height': 1,
                                      'mapping_json': json.dumps({'device_ids': ['33448196']})}),
                          self.virpil))
        self.assertIn(self.virpil, self.ids({'33448196'})[0])


class SignatureTests(unittest.TestCase):
    XML = ('<Root><A><Primary Device="231D0200" Key="Joy_1" />'
           '<Secondary Device="Keyboard" Key="Key_A" /></A></Root>')

    def signature(self, mappings, aliases, xml=XML):
        with patch.object(database, 'get_render_dependencies',
                          side_effect=lambda devices: (mappings, aliases)) as dep, \
             patch.object(web.Config, 'webRoot', return_value='https://x/'):
            sig = web._render_signature(xml, ['Ship'], 'None', 'text')
        return sig, dep.call_args.args[0]

    def test_the_card_hardware_is_passed_and_drives_the_signature(self):
        sig, devices = self.signature([[1, 'a']], [])
        self.assertEqual(devices, {'231D0200', 'Keyboard'})
        self.assertEqual(sig, self.signature([[1, 'a']], [])[0])
        self.assertNotEqual(sig, self.signature([[1, 'b']], [])[0])

    def test_the_build_stamp_follows_the_content_not_the_dates(self):
        with tempfile.TemporaryDirectory() as tmp:
            www = Path(tmp)
            (www / 'scripts').mkdir()
            (www / 'res').mkdir()
            (www / 'web.py').write_text('x', 'utf-8')
            drawing = www / 'scripts' / 'renderer.py'
            other = www / 'scripts' / 'card_search.py'
            drawing.write_text('draw', 'utf-8')
            other.write_text('search', 'utf-8')

            def stamp():
                web._render_build_stamp = None
                with patch.object(web, '__file__', str(www / 'web.py')):
                    return web._render_build()
            saved = web._render_build_stamp
            try:
                first = stamp()
                os.utime(drawing, (1, 1))
                self.assertEqual(stamp(), first)           # new checkout, same code
                other.write_text('search v2', 'utf-8')
                self.assertEqual(stamp(), first)           # not a drawing module
                drawing.write_text('draw v2', 'utf-8')
                self.assertNotEqual(stamp(), first)
            finally:
                web._render_build_stamp = saved


if __name__ == '__main__':
    unittest.main()

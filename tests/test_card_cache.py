"""Cache of the generated cards: what `flask clean-cache` keeps and deletes."""
import datetime
import os
import tempfile
import time
import unittest
from pathlib import Path

from flask import Flask

import commands
from scripts import card_cache, database

DAY = 86400


def touch(path, age_days=0.0, size=10, now=None):
    """A file last used age_days ago (access and modification times)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'x' * size)
    t = (now or time.time()) - age_days * DAY
    os.utime(path, (t, t))
    return path


class Folder:
    """A configs folder with cards made of .binds, images, PDF and render record."""

    def __init__(self, root):
        self.root = Path(root)

    def card(self, card_id, age_days=0.0, lang=None, size=10):
        folder = self.root / card_id[:2]
        touch(folder / f'{card_id}.binds', 400)
        images = folder / lang if lang else folder
        files = [touch(images / f'{card_id}-render.json', age_days, 1),
                 touch(images / f'{card_id}-x52.jpg', age_days, size),
                 touch(images / f'{card_id}-keyboard.jpg', age_days, size)]
        return files


class ScanTests(unittest.TestCase):
    def test_files_go_to_the_longest_card_id_and_languages_are_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Folder(tmp)
            f.card('custom-4-2')
            f.card('custom-4-2-abc')
            f.card('custom-4-2-abc', lang='fr')
            cards, orphans = card_cache.scan(tmp)
            found = sorted((c.card_id, c.folder.name, len(c.files)) for c in cards)
            self.assertEqual(found, [('custom-4-2', 'cu', 3), ('custom-4-2-abc', 'cu', 3),
                                     ('custom-4-2-abc', 'fr', 3)])
            self.assertEqual(orphans, 0)

    def test_only_cache_files_of_card_folders_are_considered(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            Folder(tmp).card('abcdef')
            touch(root / 'controllers' / 'photo.jpg')       # controller photo
            touch(root / 'backups' / 'ab' / 'abcdef-x.jpg')  # not a card folder
            touch(root / 'ab' / 'gone-x52.jpg')               # source archived elsewhere
            cards, orphans = card_cache.scan(tmp)
            names = sorted(p.name for c in cards for p in c.files)
            self.assertEqual(names, ['abcdef-keyboard.jpg', 'abcdef-render.json', 'abcdef-x52.jpg'])
            self.assertEqual(orphans, 1)


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Folder(self.tmp.name)
        self.now = time.time()

    def tearDown(self):
        self.tmp.cleanup()

    def cards(self):
        return {c.card_id: c for c in card_cache.scan(self.tmp.name)[0]}

    def test_cards_unused_for_days_go_but_recent_ones_stay(self):
        self.folder.card('oldold', 3)
        self.folder.card('recent', 1)
        evict, keep = card_cache.plan(self.cards().values(), self.now, days=2)
        self.assertEqual([c.card_id for c in evict], ['oldold'])
        self.assertEqual([c.card_id for c in keep], ['recent'])

    def test_last_use_is_the_access_time_not_the_creation(self):
        files = self.folder.card('viewed', 10)
        os.utime(files[0], (self.now - 3600 * 5, self.now - 10 * DAY))  # page shown 5 h ago
        evict, _ = card_cache.plan(self.cards().values(), self.now, days=2)
        self.assertEqual(evict, [])

    def test_days_below_the_relatime_floor_are_raised(self):
        self.folder.card('onedot', 1.5)
        evict, _ = card_cache.plan(self.cards().values(), self.now, days=1)
        self.assertEqual(evict, [])

    def test_max_size_evicts_the_least_recently_used_and_protected_last(self):
        self.folder.card('aaaaaa', 0.5, size=100)
        self.folder.card('bbbbbb', 0.4, size=100)
        self.folder.card('cccccc', 0.3, size=100)
        self.folder.card('dddddd', 0.0, size=100)  # used just now: never evicted
        evict, keep = card_cache.plan(self.cards().values(), self.now, days=2,
                                      max_bytes=450, protected={'aaaaaa'})
        self.assertEqual([c.card_id for c in evict], ['bbbbbb', 'cccccc'])
        evict, _ = card_cache.plan(self.cards().values(), self.now, days=2,
                                   max_bytes=150, protected={'aaaaaa'})
        self.assertEqual([c.card_id for c in evict], ['bbbbbb', 'cccccc', 'aaaaaa'])

    def test_protected_cards_survive_the_age_limit(self):
        self.folder.card('popula', 20)
        evict, _ = card_cache.plan(self.cards().values(), self.now, days=2, protected={'popula'})
        self.assertEqual(evict, [])

    def test_delete_removes_the_render_record_first_and_nothing_else(self):
        files = self.folder.card('gonego', 5)
        card = self.cards()['gonego']
        removed = []
        real_unlink = Path.unlink

        def spy(path, *a, **k):
            removed.append(path.name)
            return real_unlink(path, *a, **k)
        Path.unlink = spy
        try:
            self.assertEqual(card.delete(), 3)
        finally:
            Path.unlink = real_unlink
        self.assertEqual(removed[0], 'gonego-render.json')
        self.assertTrue((Path(self.tmp.name) / 'go' / 'gonego.binds').exists())
        self.assertFalse(any(p.exists() for p in files))


class UseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = database.DB_PATH
        database.init_db(Path(self.tmp.name) / 'test.db')
        card_cache._seen.clear()
        card_cache._seen_day = None

    def tearDown(self):
        database.DB_PATH = self.saved
        self.tmp.cleanup()

    def test_a_view_refreshes_the_access_time_and_counts_the_day_once(self):
        now = time.time()
        render = touch(Path(self.tmp.name) / 'ab' / 'abcdef-render.json', 3)
        mtime = render.stat().st_mtime
        card_cache.record_use('abcdef', render, now)
        card_cache.record_use('abcdef', render, now + 60)
        st = render.stat()
        self.assertAlmostEqual(st.st_atime, now, delta=2)
        self.assertAlmostEqual(st.st_mtime, mtime, delta=0.01)
        with database.get_db() as conn:
            rows = conn.execute('SELECT * FROM card_use_days').fetchall()
        self.assertEqual(len(rows), 1)

    def test_robot_views_refresh_the_cache_but_make_no_card_popular(self):
        bot = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
               '(KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36')
        reader = bot.replace('Chrome/132', 'Chrome/159')
        self.assertFalse(card_cache.counts_as_reader(bot))
        self.assertFalse(card_cache.counts_as_reader('Mozilla/5.0 (compatible; Googlebot/2.1)'))
        self.assertFalse(card_cache.counts_as_reader(''))
        self.assertTrue(card_cache.counts_as_reader(reader))
        self.assertTrue(card_cache.counts_as_reader(
            'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 '
            '(KHTML, like Gecko) Version/18.2 Safari/605.1.15'))
        now = time.time()
        render = touch(Path(self.tmp.name) / 'ab' / 'abcdef-render.json', 3)
        card_cache.record_use('abcdef', render, now, reader=False)
        self.assertAlmostEqual(render.stat().st_atime, now, delta=2)
        with database.get_db() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM card_use_days').fetchone()[0], 0)

    def test_a_missing_render_record_or_database_never_raises(self):
        database.DB_PATH = Path(self.tmp.name) / 'missing' / 'nowhere' / 'x.db'
        card_cache.record_use('abcdef', Path(self.tmp.name) / 'none.json')

    def test_popular_cards_are_the_ones_seen_on_most_days(self):
        today = datetime.date.today()
        for back, ids in ((0, 'abc'), (1, 'ab'), (2, 'a'), (40, 'bbbbbb')):
            for i in ids:
                database.record_card_use_day(i, (today - datetime.timedelta(days=back)).isoformat())
        since = (today - datetime.timedelta(days=30)).isoformat()
        self.assertEqual(database.popular_card_ids(since, 2, 10), ['a', 'b'])
        self.assertEqual(database.popular_card_ids(since, 2, 1), ['a'])
        self.assertEqual(database.popular_card_ids(since, 2, 0), [])
        self.assertEqual(database.prune_card_use_days(since), 1)


class CommandTests(unittest.TestCase):
    def test_the_command_keeps_popular_cards_and_reports_for_the_cron(self):
        with tempfile.TemporaryDirectory() as tmp:
            saved = database.DB_PATH
            try:
                database.init_db(Path(tmp) / 'test.db')
                f = Folder(tmp)
                f.card('popula', 5)
                f.card('oldold', 5)
                f.card('recent', 0.5)
                today = datetime.date.today()
                for back in (1, 3):
                    database.record_card_use_day(
                        'popula', (today - datetime.timedelta(days=back)).isoformat())
                app = Flask(__name__)
                app.config['CONFIGS_FOLDER'] = Path(tmp)
                app.cli.add_command(commands.clean_cache_command)
                runner = app.test_cli_runner()

                out = runner.invoke(args=['clean-cache', '--days', '1', '--dry-run']).output
                self.assertIn('raised to 2', out)
                self.assertIn('Would delete 3 files.', out)
                self.assertTrue((Path(tmp) / 'ol' / 'oldold-x52.jpg').exists())

                out = runner.invoke(args=['clean-cache', '--days', '2']).output
                self.assertIn('Deleted 3 files.', out)
                self.assertFalse((Path(tmp) / 'ol' / 'oldold-x52.jpg').exists())
                self.assertTrue((Path(tmp) / 'ol' / 'oldold.binds').exists())
                self.assertTrue((Path(tmp) / 'po' / 'popula-x52.jpg').exists())
                self.assertTrue((Path(tmp) / 're' / 'recent-x52.jpg').exists())
            finally:
                database.DB_PATH = saved


if __name__ == '__main__':
    unittest.main()

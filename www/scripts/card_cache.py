"""Cache of the generated card images: what to keep, what to evict.

A card's images (``.jpg``), PDF exports (``.pdf``) and render record
(``-render.json``) are drawn again on its next view, so they can be deleted to
bound the disk space. They live in ``configs/<id[:2]>/`` and, for the other
card languages, in ``configs/<id[:2]>/<lang>/``. Nothing else is ever deleted
here: not the ``.binds`` sources, not the controller photos
(``configs/controllers``), not the database or the backups.

Two signals decide what stays:
- the last use of a card, read from the access time of its files. The card
  page refreshes the access time of the render record itself (at most once an
  hour), so the answer does not depend on the ``relatime`` mount option, which
  only moves an access time once a day;
- the days on which a reader (not a robot) opened a card page (table
  ``card_use_days``): the cards people come back to on several days are kept
  first.

The unit is a card in one language: its images, PDFs and render record go
together, since a render record whose images are missing draws everything again.
"""
import datetime
import os
import re
import threading
import time
from pathlib import Path

CACHE_SUFFIXES = ('.jpg', '.pdf')
RENDER_SUFFIX = '-render.json'
MIN_DAYS = 2            # relatime moves an access time at most once a day
MIN_IDLE = 3600         # a card shown within the hour is never evicted
POPULAR_WINDOW_DAYS = 30
POPULAR_MIN_DAYS = 2
TOUCH_EVERY = 3600

_seen_lock = threading.Lock()
_seen_day = None
_seen = set()


def _today(now=None):
    return datetime.datetime.fromtimestamp(now or time.time(), datetime.timezone.utc).date()


# The botnet of December 2026 (infra repo, services/umami-gate/README.md) runs a
# real Chrome on Windows 10 and announces a random version between 130 and 154,
# while browsers in use were at 158-159. Indexing robots name themselves.
_BOTNET_CHROME = re.compile(r'Windows NT 10\.0.*Chrome/(1[3-4]\d|15[0-4])\.')
_ROBOT = re.compile(r'bot|crawl|spider|slurp|fetch|python|curl|wget|headless', re.I)


def counts_as_reader(user_agent):
    """False for the robots, whose views must not make a card popular."""
    ua = user_agent or ''
    return bool(ua) and not _ROBOT.search(ua) and not _BOTNET_CHROME.search(ua)


def record_use(config_id, render_path, now=None, reader=True):
    """A card page was shown: refresh its last use and, for a reader (not a
    robot), count the day. Never raises; one database write per card and day
    in each worker."""
    global _seen_day
    now = now or time.time()
    try:
        st = os.stat(render_path)
        if now - st.st_atime > TOUCH_EVERY:
            os.utime(render_path, (now, st.st_mtime))  # access time only
    except OSError:
        pass
    if not reader:
        return
    day = _today(now).isoformat()
    with _seen_lock:
        if _seen_day != day:
            _seen_day = day
            _seen.clear()
        if config_id in _seen:
            return
        _seen.add(config_id)
    try:
        from . import database
        database.record_card_use_day(config_id, day)
    except Exception:
        with _seen_lock:
            _seen.discard(config_id)


class CardFiles:
    """The cached files of one card in one language folder."""
    __slots__ = ('card_id', 'folder', 'files', 'size', 'last_use')

    def __init__(self, card_id, folder):
        self.card_id, self.folder = card_id, folder
        self.files, self.size, self.last_use = [], 0, 0.0

    def add(self, path, st):
        self.files.append(path)
        self.size += st.st_size
        self.last_use = max(self.last_use, st.st_atime, st.st_mtime)

    def delete(self):
        """Render record first: a page shown meanwhile draws the card again."""
        removed = 0
        for path in sorted(self.files, key=lambda p: not p.name.endswith(RENDER_SUFFIX)):
            try:
                path.unlink()
                removed += 1
            except FileNotFoundError:
                pass
        return removed


def _is_cache_file(name):
    return name.endswith(RENDER_SUFFIX) or name.endswith(CACHE_SUFFIXES)


def _owner(name, ids):
    """Longest card id the file name starts with ('<id>-...'), or None.
    Ids can be prefixes of one another ('custom-4-2' and 'custom-4-2-abc')."""
    best = None
    for i, ch in enumerate(name):
        if ch == '-' and name[:i] in ids:
            best = name[:i]
    return best


def scan(configs_dir):
    """Every cached card of the configs folder, plus the number of cache files
    that belong to no card on disk (kept: their source may be archived)."""
    cards, orphans = [], 0
    configs_dir = Path(configs_dir)
    for folder in sorted(configs_dir.iterdir()):
        if not folder.is_dir() or len(folder.name) > 2:
            continue
        ids, subfolders = set(), [folder]
        for entry in folder.iterdir():
            if entry.is_dir():
                if len(entry.name) == 2:
                    subfolders.append(entry)
            elif entry.name.endswith('.binds'):
                ids.add(entry.name[:-len('.binds')])
        for sub in subfolders:
            groups = {}
            for path in sub.iterdir():
                if not _is_cache_file(path.name):
                    continue
                try:
                    st = path.stat()
                except OSError:
                    continue
                if not path.is_file():
                    continue
                owner = _owner(path.name, ids)
                if owner is None:
                    orphans += 1
                    continue
                group = groups.get(owner)
                if group is None:
                    group = groups[owner] = CardFiles(owner, sub)
                group.add(path, st)
            cards.extend(groups.values())
    return cards, orphans


def plan(cards, now, days, max_bytes=None, protected=frozenset()):
    """Cards to delete: unused for `days`, then the least recently used until
    the cache fits in max_bytes. Protected cards go only when the others are
    not enough, and no card used within MIN_IDLE goes at all."""
    cutoff = now - max(days, MIN_DAYS) * 86400
    evict, keep = [], []
    for card in cards:
        if card.card_id not in protected and card.last_use < cutoff:
            evict.append(card)
        else:
            keep.append(card)
    if max_bytes is not None:
        total = sum(c.size for c in keep)
        if total > max_bytes:
            keep.sort(key=lambda c: (c.card_id in protected, c.last_use))
            for card in list(keep):
                if total <= max_bytes:
                    break
                if now - card.last_use < MIN_IDLE:
                    continue
                evict.append(card)
                keep.remove(card)
                total -= card.size
    return evict, keep


def protected_ids(now, keep_top):
    """Featured cards and the cards shown on the most days of the last month."""
    from . import database
    since = (_today(now) - datetime.timedelta(days=POPULAR_WINDOW_DAYS)).isoformat()
    ids = set(database.featured_card_ids())
    ids.update(database.popular_card_ids(since, POPULAR_MIN_DAYS, keep_top))
    return ids


def prune_use_days(now):
    from . import database
    before = (_today(now) - datetime.timedelta(days=POPULAR_WINDOW_DAYS)).isoformat()
    return database.prune_card_use_days(before)

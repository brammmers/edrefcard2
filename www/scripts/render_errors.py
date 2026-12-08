"""Cards that fail to draw: remembered in the database, reported once a day on Discord.

A failure used to go to error.log only: the narrow-key bug of the visual keyboard broke five
cards from 2026-11-11 to 2026-12-08 and nobody knew until a player wrote. Each failing card is
now recorded (card_render_errors) and the hourly scheduler of app.py sends at most one Discord
message a day, only when new failures appeared, grouped by error so a bug hitting 500 cards
stays one line.
"""
import logging
import re
from collections import OrderedDict

from . import database

logger = logging.getLogger(__name__)

# Hour (UTC) of the daily digest.
DIGEST_HOUR = 7
# Discord limits an embed description to 4096 characters.
MAX_LENGTH = 3800
CARDS_PER_ERROR = 3


def record(run_id, exc):
    """Called by the card pages when drawing fails. Never raises."""
    try:
        database.record_card_render_error(run_id, f'{type(exc).__name__}: {exc}')
    except Exception as e:
        logger.error('Cannot record the render error of %s: %s', run_id, e)


def clear(run_id):
    try:
        database.clear_card_render_errors(run_id)
    except Exception as e:
        logger.error('Cannot clear the render errors of %s: %s', run_id, e)


def _kind(error):
    """The error without its numbers, so one bug is one line of the digest."""
    return re.sub(r'-?\d+', 'N', error)


def digest(rows, web_root):
    """Text of the digest: one paragraph per kind of error, a few card links each."""
    groups = OrderedDict()
    for row in rows:
        groups.setdefault(_kind(row['error']), []).append(row)
    lines = []
    for kind, items in groups.items():
        cards = len({item['run_id'] for item in items})
        links = ', '.join(f'[{item["run_id"]}]({web_root}binds/{item["run_id"]})'
                          for item in items[:CARDS_PER_ERROR])
        more = f' and {cards - CARDS_PER_ERROR} more' if cards > CARDS_PER_ERROR else ''
        plural = 's' if cards > 1 else ''
        lines.append(f'**{cards} card{plural}**: `{kind[:200]}`\n{links}{more}')
    text = '\n\n'.join(lines)
    if len(text) > MAX_LENGTH:
        text = text[:MAX_LENGTH].rsplit('\n', 1)[0] + '\n\n(truncated)'
    return text


def send_daily_digest(now=None, notifier=None, web_root=None):
    """Scheduler entry point: send the digest of the new failures, once a day.

    Returns the text sent, or None (wrong hour, nothing new, no webhook, send failed:
    the rows stay pending for the next day)."""
    import datetime
    now = now or datetime.datetime.now(datetime.UTC)
    if now.hour != DIGEST_HOUR:
        return None
    try:
        rows = database.list_unnotified_card_render_errors()
        if not rows:
            return None
        if web_root is None:
            from .models import Config
            web_root = Config.webRoot()
        if notifier is None:
            from admin.backup import DiscordNotifier
            notifier = DiscordNotifier.from_settings()
        cards = len({row['run_id'] for row in rows})
        text = digest(rows, web_root)
        if not notifier.send_notification(
                f'{cards} card{"s" if cards > 1 else ""} failed to draw since the last digest',
                text, success=False):
            return None
        database.mark_card_render_errors_notified(rows)
        return text
    except Exception as e:
        logger.error('Card error digest failed: %s', e)
        return None

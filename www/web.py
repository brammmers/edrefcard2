import os
import re
import tempfile
import threading
from pathlib import Path
from flask import Blueprint, render_template, request, url_for, send_from_directory, current_app, abort, redirect
from markupsafe import Markup, escape
from extensions import limiter
from scripts import (
    Config,
    Errors,
    supportedDevices,
    parseBindings,
    parseFormData,
    createHOTASImage,
    appendKeyboardImage,
    createKeyboardLayoutImage,
    createBlockImage,
    createDataDrivenImage,
    logError,
    slugify
)
from scripts import database
from scripts.device_names import legacy_name
from search_page import similar_items
import i18n
from i18n import _
from scripts import card_language
from scripts import render_errors
from scripts import card_cache
from scripts.draw_lock import DRAW_LOCK



web_bp = Blueprint('web', __name__)

# Extensions servable as static front-end assets (never source code or data files).
_STATIC_ASSET_EXTS = frozenset({'.css', '.js', '.ico', '.png', '.jpg', '.jpeg', '.svg', '.woff', '.woff2', '.txt', '.map'})
# Extensions servable from the configs directory (generated artifacts only, never the DB/logs).
_CONFIG_SERVABLE_EXTS = frozenset({'.jpg', '.jpeg', '.binds'})

# keyboard_display form value -> visual layout name in keyboardLayouts
_VISUAL_KEYBOARD_LAYOUTS = {
    'visual-ansi': 'ANSI 104',
    'visual-iso-qwertz': 'ISO 105 QWERTZ',
    'visual-iso-azerty': 'ISO 105 AZERTY',
}

# Route handlers


def render_data_driven(physical_keys, modifiers, devices, config, public, styling, errors=None,
                       wanted_layouts=None, layouts=None):
    """Render data-driven cards for any device matching a controller_mappings entry.

    Returns (image_base_names, handled_device_keys). The clean image + box layout
    come from controller_mappings; the binding text comes from the uploaded config.

    A controller can have several layouts (same hardware ID, other modules or
    numbering): the one drawn is the reader's pick (wanted_layouts, mapping ids)
    or the one that fits the bindings best (mapping_runtime.choose_layout).
    layouts, when given, receives one entry per such controller:
    {'device': key, 'chosen': id, 'options': [(id, name)]}.
    """
    import json
    from scripts.mapping_runtime import bound_commands, choose_layout
    created, handled = [], set()
    try:
        rows = database.get_published_controller_mappings(variants=True)
    except Exception as e:
        logError(f"data-driven: cannot load mappings: {e}\n")
        return created, handled
    index = {}
    # the default layout of a controller first, its variants after it
    for row in sorted(rows, key=database.is_layout_variant):
        # Draft mappings (mapper work awaiting admin review) are not rendered
        if row.get('status', 'published') != 'published':
            continue
        try:
            m = json.loads(row['mapping_json'])
        except Exception:
            continue
        ids = [m['variant_of']] if m.get('variant_of') else (m.get('device_ids') or [row.get('device_id')])
        for did in ids:
            if did:
                # Case-insensitive: .binds device IDs are uppercase, mappers
                # may store them in any case (see get_controller_mapping_by_device_id)
                index.setdefault(str(did).upper(), []).append((row.get('id'), m))
    if not index:
        return created, handled
    for device_key in list(devices.keys()):
        parts = device_key.split('::')
        if len(parts) != 2:
            continue
        dev_id, idx = parts[0], parts[1]
        try:
            idx = int(idx)
        except ValueError:
            continue
        candidates = index.get(dev_id.upper())
        if not candidates:
            continue
        mapping_id, m = choose_layout(candidates, bound_commands(physical_keys, [dev_id], idx),
                                      wanted_layouts)
        if len(candidates) > 1 and layouts is not None:
            layouts.append({'device': device_key, 'chosen': mapping_id,
                            'title': candidates[0][1].get('title') or dev_id,
                            'options': [(mid, cm.get('layout_name') or cm.get('title') or str(mid))
                                        for mid, cm in candidates]})
        # Same hardware in another mode, left to legacy templates. The S-TECS
        # virtual controllers no longer reach this point: the parser merges
        # them onto index 0 (parser._mergeVirtualControllers).
        if any(f'{dev_id}::{i}' in devices for i in m.get('legacy_when_index_present') or []):
            continue
        # Half of a set whose legacy card draws both parts (Warthog stick and
        # throttle): the photo card is for the players who use this half alone.
        bound_ids = {key.split('::')[0].upper() for key in devices}
        if any(str(other).upper() in bound_ids for other in m.get('legacy_when_device_present') or []):
            continue
        # A keypad that types keyboard keys (Razer Tartarus): the card shows the
        # keyboard commands of the keys it sends. Its Joy_* rows, if any, hold its
        # own joystick inputs (Tartarus Pro, analog keys). One card, whatever the index.
        keyboard = bool(m.get('reads_keyboard'))
        own_inputs = any(str(row.get('joy') or '').startswith(('Joy_', 'Neg_Joy_', 'Pos_Joy_'))
                         for box in m.get('boxes', []) for row in box.get('rows', []))
        if keyboard and (m['image'] in created or ('Keyboard::0' not in devices and not own_inputs)):
            handled.add(device_key)
            continue
        draw_idx = 0 if keyboard else idx
        try:
            createDataDrivenImage(m, config, public, physicalKeys=physical_keys,
                                  modifiers=modifiers, styling=styling,
                                  imageDevices=['Keyboard', dev_id] if keyboard else [dev_id],
                                  deviceIndex=draw_idx)
            created.append(m['image'] if draw_idx == 0 else f"{m['image']}-{draw_idx}")
            handled.add(device_key)
        except Exception as e:
            logError(f"data-driven render failed for {device_key}: {e}\n")
            continue
        # Continuous enrichment: surface inputs this user actually bound that the
        # mapping doesn't cover yet (VIRPIL configs vary per user), with a
        # ready-to-open editor URL that merges them as an UNASSIGNED box.
        try:
            from scripts.mapping_runtime import missing_inputs, used_inputs
            used = used_inputs(physical_keys, modifiers, [dev_id], idx)
            miss = missing_inputs(m, used)
            if miss:
                logError(f"data-driven: {dev_id} inputs not in mapping: {', '.join(miss)} "
                         f"-> /admin/mapping-editor?device={dev_id}&from={config.name}\n")
                if errors is not None:
                    from notices import coverage_notice
                    warning = coverage_notice(dev_id, m.get('title') or dev_id, miss,
                                              extra=bool(m.get('inputs_complete')))
                    if warning not in errors.misconfigurationWarnings:
                        errors.misconfigurationWarnings += warning
        except Exception as e:
            logError(f"data-driven enrichment check failed for {device_key}: {e}\n")
    return created, handled


def _layout_links(run_id, layouts):
    """Switch between the layouts of a controller that has several, for the card page."""
    from urllib.parse import urlencode
    links = []
    for entry in layouts or []:
        ids = {int(mid) for mid, _ in entry['options']}
        keep = [(k, v) for k, v in request.args.items(multi=True)
                if not (k == 'layout' and v.isdigit() and int(v) in ids)] if request.method == 'GET' else []
        options = [{'name': name, 'current': int(mid) == int(entry['chosen']),
                    'url': url_for('web.show_binds', run_id=run_id) + '?' + urlencode(keep + [('layout', mid)])}
                   for mid, name in entry['options']]
        links.append({'title': entry['title'], 'options': options})
    return links


# ---- render cache ------------------------------------------------------------
# A card page used to redraw every image with ImageMagick on each view, which
# is slow and is what made a worker grow to 1.4 GB. The result of a render is
# now remembered next to the images ('<id>-render.json') together with a
# signature of everything it depends on. A view with an unchanged signature
# and all its images still on disk serves the stored result without drawing.
_RENDER_CACHE_VERSION = 1
_DEVICE_ATTR = re.compile(r'\bDevice="([^"]+)"')
_render_build_stamp = None


# Modules that never take part in drawing a card: editing them must not redraw
# every card. Any other module counts, new ones included.
_NOT_DRAWING = frozenset({
    'binds_text.py', 'card_cache.py', 'card_search.py', 'command_popularity.py', 'controller_catalogue.py',
    'home_cards.py', 'draw_lock.py', 'live_import.py', 'mapping_diff.py', 'mapping_lint.py', 'mapping_validation.py',
    'pdf_import.py', 'render_errors.py', 'scaffold.py', 'transpose.py', 'unknown_report.py',
})


def _render_build():
    """Identifies the rendering code and artwork of this deployment, so a
    new release never serves cards drawn by the previous one.

    Built from the content of the files, not their dates: every deployment
    checks the repository out again, so dates change even when nothing that
    draws a card did, and every card was drawn again after each release."""
    global _render_build_stamp
    if _render_build_stamp is None:
        import hashlib
        from scripts import __version__
        www = Path(__file__).resolve().parent
        digest = hashlib.sha256(__version__.encode('utf-8'))
        for pattern in ('web.py', 'scripts/*.py', 'scripts/card_labels/*.json', 'res/*.jpg'):
            for path in sorted(www.glob(pattern)):
                if path.name in _NOT_DRAWING and path.parent.name == 'scripts':
                    continue
                try:
                    content = path.read_bytes()
                except OSError:
                    continue
                digest.update(path.relative_to(www).as_posix().encode('utf-8') + b'\0')
                digest.update(hashlib.sha256(content).digest())
        _render_build_stamp = f'{__version__}:{digest.hexdigest()[:16]}'
    return _render_build_stamp


def _render_signature(xml, display_groups, styling, keyboard_display, card_lang='en', layouts=None):
    import hashlib
    import json
    # only the hardware of this card: publishing a mapping or an alias for
    # another controller leaves its cached images valid
    mappings, aliases = database.get_render_dependencies(set(_DEVICE_ATTR.findall(xml)))
    extra = {'card_lang': card_lang} if card_lang != 'en' else {}  # English keeps its signatures
    if layouts:
        extra['layouts'] = sorted(layouts)
    from scripts import renderer
    if renderer.CARD_GAME_LABEL:  # printed before the address on every card
        extra['game'] = renderer.CARD_GAME_LABEL
    payload = json.dumps({
        **extra,
        'cache': _RENDER_CACHE_VERSION,
        'build': _render_build(),
        'source': hashlib.sha256(xml.encode('utf-8')).hexdigest(),
        'groups': sorted(display_groups),
        'styling': styling,
        'keyboard': keyboard_display,
        'web_root': Config.webRoot(),  # printed on every card
        'mappings': mappings,
        'aliases': aliases,
    }, sort_keys=True)
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def _load_render_cache(config, signature):
    """Stored render result for this signature, or None. Never raises."""
    import json
    try:
        path = config.pathWithNameAndSuffix('render', '.json')
        with open(path, encoding='utf-8') as handle:
            data = json.load(handle)
        if data.get('signature') != signature:
            return None
        files = data['files']
        if not all(isinstance(name, str) and Path(name).name == name
                   and (path.parent / name).is_file() for name in files):
            return None  # an image was cleaned up: draw again
        if not (isinstance(data['created_images'], list) and isinstance(data['data_driven_images'], list)
                and isinstance(data['unsupported_devices'], list) and isinstance(data['errors'], dict)):
            return None
        return data
    except Exception:
        return None


def _drop_rendered_images(config):
    """Delete this card's generated images and PDFs before drawing it again.
    Never raises: a file that cannot be removed is only logged."""
    for path in config.ownedFiles():
        if path.suffix.lower() in ('.jpg', '.pdf'):
            try:
                path.unlink(missing_ok=True)
            except OSError as e:
                logError(f'stale image not removed for {config.name}: {e}\n')


def _store_render_cache(config, signature, result):
    """Remember a successful render. Never raises."""
    import json
    temp_name = None
    try:
        path = config.pathWithNameAndSuffix('render', '.json')
        files = sorted(p.name for p in config.ownedFiles() if p.suffix.lower() == '.jpg')
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent,
                                         suffix='.tmp', delete=False) as handle:
            temp_name = handle.name
            json.dump({'signature': signature, 'files': files, **result}, handle)
        os.replace(temp_name, path)
        temp_name = None
    except Exception as e:
        logError(f'render cache not stored for {config.name}: {e}\n')
    finally:
        if temp_name and os.path.exists(temp_name):
            os.unlink(temp_name)


def _render_result(errors, created_images, data_driven_images, unsupported_devices,
                   keyboard_layout_image, layouts):
    """What the render cache keeps besides the images."""
    return {
        'created_images': created_images,
        'data_driven_images': data_driven_images,
        'unsupported_devices': unsupported_devices,
        'keyboard_layout_image': keyboard_layout_image,
        'layouts': layouts,
        'errors': {
            'unhandled_devices_warnings': errors.unhandledDevicesWarnings,
            'misconfiguration_warnings': errors.misconfigurationWarnings,
            'device_warnings': errors.deviceWarnings,
            'errors': errors.errors,
        },
    }


_IGNORED_DEVICES = ('Mouse::0', 'ArduinoLeonardo::0', 'vJoy::0', 'vJoy::1', '16D00AEA::0')


def _unknown_device_keys(devices, handled_dd=()):
    """Device keys of the bindings that no card draws (legacy or published mapping)."""
    return [key for key, device in devices.items()
            if device is None and key not in _IGNORED_DEVICES and key not in handled_dd]


# Controllers recorded per file. Nobody owns more unknown ones, and a file made up of
# thousands of invented IDs used to send one Discord message for each.
_MAX_UNKNOWN_DEVICES = 8


def _record_unknown_devices(run_id, device_keys):
    """Feed the admin triage queue (/admin/controllers); one Discord message for the
    file, only for controllers never seen before. Never raises."""
    first_seen = []
    device_ids = list(dict.fromkeys(key.split('::')[0] for key in device_keys))
    for device_id in device_ids[:_MAX_UNKNOWN_DEVICES]:
        logError(f'{run_id}: found unsupported device {device_id} '
                 f'-> scaffold: /admin/mapping-editor?device={device_id}&from={run_id}\n')
        try:
            if database.record_unknown_device(device_id, run_id):
                first_seen.append(device_id)
        except Exception as e:
            logError(f'{run_id}: cannot record unknown device sighting: {e}\n')
    if first_seen:
        # The player does not wait for Discord
        threading.Thread(target=_notify_unknown_devices, args=(run_id, first_seen), daemon=True).start()


def _notify_unknown_devices(run_id, device_ids):
    try:
        from admin.backup import DiscordNotifier
        DiscordNotifier.from_settings().send_notification(
            'New unknown controller',
            f'Seen for the first time in config "{run_id}": {", ".join(device_ids)}. '
            'Triage on /admin/controllers.')
    except Exception as e:
        logError(f'{run_id}: unknown controller notification not sent: {e}\n')


def _unknown_controller_warning(run_id):
    return f'<h1>Unknown controller detected</h1>You have a device that is not supported at this time. Please report it with the link below (your card reference "{run_id}" is filled in for you) and we will attempt to add support for it.'


def generate_legacy_images(physical_keys, modifiers, devices, config, public,
                           styling, misconfiguration_warnings, skip_device_keys=()):
    """Render the legacy template-based cards for every supported device
    present in the parsed bindings, except the device keys already drawn from
    a published controller mapping (skip_device_keys): the mapping wins.

    Shared by web.generate, web.show_binds and the API (was duplicated 3x).
    Returns (created_images, unsupported_devices): created_images entries are
    '<DeviceKey>::<index>', unsupported_devices lists devices whose template
    image is missing on disk.
    """
    created_images = []
    unsupported_devices = []
    already_handled_devices = []

    for supported_device_key, supported_device in supportedDevices.items():
        if supported_device_key == 'Keyboard':
            continue
        for device_index in range(4):
            handled = False
            device_key = None
            for handled_device in supported_device.get('KeyDevices', supported_device.get('HandledDevices')):
                if handled_device.find('::') > -1:
                    if device_index == int(handled_device.split('::')[1]) and devices.get(handled_device) is not None:
                        handled = True
                        device_key = handled_device
                        break
                else:
                    if devices.get(f'{handled_device}::{device_index}') is not None:
                        handled = True
                        device_key = f'{handled_device}::{device_index}'
                        break

            if not handled or device_key in already_handled_devices or device_key in skip_device_keys:
                continue

            try:
                createHOTASImage(
                    physical_keys, modifiers,
                    supported_device['Template'],
                    supported_device['HandledDevices'],
                    40, config, public, styling, device_index,
                    misconfiguration_warnings
                )
                created_images.append(f'{supported_device_key}::{device_index}')
                for handled_device in supported_device['HandledDevices']:
                    already_handled_devices.append(f'{handled_device}::{device_index}')
            except FileNotFoundError as e:
                logError(f"Template missing: {e}\n")
                unsupported_devices.append(supported_device_key)

    return created_images, unsupported_devices


def _error_html(title, detail=None):
    """Error page message: translated text, escaped values (the error template
    renders its message as HTML)."""
    message = Markup('<h1>%s</h1>') % title
    if detail:
        message += Markup('<p>%s</p>') % detail
    return message


def _missing_commands(xml, display_groups, card_lang='en'):
    """Popular commands the card leaves unbound, labelled as on the card.

    [(group title, [(command label, percent of public cards), ...]), ...];
    empty when the shares were never computed (flask command-popularity)."""
    from scripts import command_popularity
    from scripts.controlsData import controls
    try:
        data = command_popularity.load(current_app.config['CONFIGS_FOLDER'])
        groups = command_popularity.missing_popular(xml, display_groups, data)
    except Exception as e:
        logError(f'missing commands unavailable: {e}\n')
        return []
    with card_language.use(card_lang):
        return [(card_language.group(group),
                 [(card_language.label(controls[name]), round(share * 100))
                  for name, share in items])
                for group, items in groups]


def _config_not_found(run_id=None):
    """404 page for an unknown or malformed config id."""
    if run_id is None:
        message = _error_html(_('Configuration not found'))
    else:
        message = _error_html(_('Configuration "%(ref)s" not found', ref=run_id))
    return render_template('error.html', error_message=message), 404


# ---- home page -------------------------------------------------------------
# The home shows live figures, the latest public cards and the controller list.
# They change slowly, so the result is kept a couple of minutes per worker
# rather than querying the database on every visit.
_HOME_CACHE = {'at': 0.0, 'data': None}
_HOME_CACHE_SECONDS = 120
_HOME_THUMB_WIDTH = 720


def _home_card_images(run_id, listing=None, first=()):
    """Rendered controller images of a config (keyboard last), excluding the
    images of a longer sibling id sharing the same prefix.

    listing(dir) -> file names lets the home list each folder once instead of
    once per card. first: image names (mapping 'image') to put in front, so the
    thumbnail shows the photo card rather than an old template.
    """
    config_dir = Path(current_app.config['CONFIGS_FOLDER']) / run_id[:2]
    try:
        names = listing(config_dir) if listing else os.listdir(config_dir)
    except OSError:
        return []
    from scripts import home_cards
    return [config_dir / n for n in home_cards.card_images(run_id, names, first)]


def _home_device_names(community_rows):
    """Template name (as stored with each card) -> name shown on the home."""
    names = {}
    for key, info in supportedDevices.items():
        names.setdefault(info.get('Template', key), legacy_name(key))
    for row in community_rows:
        if row.get('template_name') and row.get('device_name'):
            names[row['template_name']] = row['device_name']
    return names


def _home_date(created_at):
    if hasattr(created_at, 'strftime'):
        return created_at
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(created_at)[:19])
    except ValueError:
        return None


def _home_data():
    """Figures, latest public cards and controllers for the home page."""
    import time
    now = time.monotonic()
    if _HOME_CACHE['data'] is not None and now - _HOME_CACHE['at'] < _HOME_CACHE_SECONDS:
        return _HOME_CACHE['data']

    from scripts.database import get_configuration_stats
    data = {'total': None, 'public': None, 'controllers': None,
            'cards': [], 'rows': [], 'community': [], 'popular': []}
    community = []
    try:
        community = sorted(database.get_published_controller_mappings(),
                           key=lambda r: str(r.get('updated_at') or ''), reverse=True)
        data['community'] = [r['device_name'] for r in community if r.get('device_name')]
    except Exception as e:
        logError(f'home: cannot load community mappings: {e}\n')
    names = _home_device_names(community)

    try:
        stats = get_configuration_stats()
        data['total'] = stats.get('total_configurations')
        data['public'] = stats.get('public_configurations')
        for row in stats.get('popular_devices', []):
            name = names.get(row['device_display_name'], row['device_display_name'])
            if name.lower() != 'keyboard' and name not in data['popular']:
                data['popular'].append(name)
    except Exception as e:
        logError(f'home: cannot load stats: {e}\n')
    data['controllers'] = len([n for n in supportedDevices if n.lower() != 'keyboard']) + len(data['community'])

    try:
        from scripts import home_cards
        mapped = home_cards.mapped_devices(community)
        candidates = [home_cards.describe(row, names, mapped)
                      for row in database.list_recent_public_cards(home_cards.SCAN)]
        first = home_cards.mapping_images(community)
        listings = {}

        def listing(folder):
            if folder not in listings:
                listings[folder] = os.listdir(folder)
            return listings[folder]

        def images_of(row):
            if not Config.isValidName(row['id']):
                return []
            start = len(row['id']) + 1
            return [p.name[start:-len('.jpg')] for p in _home_card_images(row['id'], listing, first)]

        # A new random draw every hour among the recent cards
        import random
        chosen = home_cards.pick(candidates, images_of, rng=random.Random(int(time.time() // 3600)))

        def item(c):
            return {
                'url': url_for('web.show_binds', run_id=c['row']['id']),
                'title': c['row'].get('description') or '',  # empty: "Untitled" in the template
                'devices': ', '.join(c['devices']),  # empty: "Unknown" in the template
                'date': _home_date(c['row'].get('created_at')),
            }

        for c in chosen:
            data['cards'].append({**item(c), 'thumb': url_for('web.home_thumb', run_id=c['row']['id'],
                                                              image=c['thumb'])})
        data['rows'] = [item(c) for c in home_cards.latest(candidates, chosen)]
    except Exception as e:
        logError(f'home: cannot load recent cards: {e}\n')

    _HOME_CACHE.update(at=now, data=data)
    return data


@web_bp.route('/')
def index():
    """Render the home page."""
    return render_template('index.html', home=_home_data())


@web_bp.route('/thumb/<run_id>.jpg')
@limiter.limit("120 per minute")
def home_thumb(run_id):
    """Small preview of a card's first controller image, for the home page.

    Built once from the rendered card with Pillow and kept under
    configs/_thumbs/, so the home never ships full-size card images. The
    preview is named after its source image: when the image to show changes
    (a photo card published, a keyboard image put last), a new one is built.
    """
    if not Config.isValidName(run_id):
        abort(404)
    try:
        from scripts import home_cards
        first = home_cards.mapping_images(database.get_published_controller_mappings())
    except Exception:
        first = ()
    images = _home_card_images(run_id, first=first)
    if not images:
        abort(404)
    # ?image=<stem>: the controller the home chose for this card (one of its
    # own images only), else its first image
    wanted = request.args.get('image', '')
    source = next((p for p in images if p.name == f'{run_id}-{wanted}.jpg'), images[0])
    thumbs_dir = Path(current_app.config['CONFIGS_FOLDER']) / '_thumbs'
    thumb = thumbs_dir / source.name
    if not thumb.exists():
        from PIL import Image
        thumbs_dir.mkdir(parents=True, exist_ok=True)
        with Image.open(source) as img:
            img = img.convert('RGB')
            if img.width > _HOME_THUMB_WIDTH:
                img = img.resize((_HOME_THUMB_WIDTH, round(img.height * _HOME_THUMB_WIDTH / img.width)),
                                 Image.LANCZOS)
            with tempfile.NamedTemporaryFile(dir=thumbs_dir, suffix='.tmp', delete=False) as out:
                tmp = out.name
            img.save(tmp, 'JPEG', quality=80, optimize=True)
            os.replace(tmp, thumb)
        # Preview of the former naming (one per card, whatever its source).
        (thumbs_dir / f'{run_id}.jpg').unlink(missing_ok=True)
    return send_from_directory(thumbs_dir, thumb.name, max_age=3600)

@web_bp.route('/privacy')
def privacy():
    """Render the Privacy Policy and Legal Notice page."""
    return render_template('privacy.html')


@web_bp.route('/changelog')
def changelog():
    """What's new: the site's milestones and the controllers added, by day."""
    import whats_new
    try:
        news = database.get_new_controller_dates()
    except Exception as e:
        logError(f'changelog: cannot load controller news: {e}\n')
        news = []
    # aliases are named after the legacy card they join (scripts/device_names.py)
    days = whats_new.entries(news, i18n.gettext, alias_name=legacy_name)
    return render_template('changelog.html', days=days)

@web_bp.route('/generate', methods=['POST'])
@limiter.limit("10 per hour")
def generate():
    """Process uploaded bindings file and generate reference cards."""
    errors = Errors()
    
    # Check description validity
    description = request.form.get('description', '')
    if len(description) > 0 and not description[0].isalnum():
        return render_template('error.html', 
                               error_message=_('That is not a valid description. Leading punctuation is not allowed.'))
    
    # Check for uploaded file
    no_file = _error_html(_('No bindings file supplied; please go back and select your binds file as per the instructions.'))
    if 'bindings' not in request.files:
        return render_template('error.html', error_message=no_file)
    
    file = request.files['bindings']
    if not file or not file.filename:
        return render_template('error.html', error_message=no_file)
    
    # Enhanced file validation
    if not file.filename.endswith('.binds'):
        return render_template('error.html',
                               error_message=_error_html(_('Only .binds files are allowed')))
    
    try:
        # Read one byte past the limit at most: the global MAX_CONTENT_LENGTH
        # (sized for admin backup uploads) must not let a public upload
        # load 100 MB in memory before being rejected.
        xml_bytes = file.read(512001)
        if len(xml_bytes) > 512000:
            return render_template('error.html',
                                   error_message=_error_html(_('File too large. Maximum size is 500KB')))
        
        xml = xml_bytes.decode('utf-8')
        if xml.count('<!ENTITY') > 10:
            return render_template('error.html',
                                   error_message=_error_html(_('Invalid XML structure detected')))
        
    except UnicodeDecodeError:
        return render_template('error.html',
                               error_message=_error_html(_('Invalid file encoding. UTF-8 required')))
    except Exception as e:
        logError(f"File validation error: {e}\n")
        return render_template('error.html',
                               error_message=_error_html(_('File validation failed')))
    
    # Parse form options
    display_groups = parseFormData(request.form)
    keyboard_display = request.form.get('keyboard_display', 'text')
    styling = 'None'
    if request.form.get('styling') == 'group':
        styling = 'Group'
    elif request.form.get('styling') == 'category':
        styling = 'Category'
    elif request.form.get('styling') == 'modifier':
        styling = 'Modifier'
    
    # Reserve a unique config ID derived from the filename (never reuses or
    # overwrites an existing card, see Config.claimUnique)
    base_id = slugify(file.filename.rsplit('.', 1)[0] if '.' in file.filename else file.filename)
    config = Config.claimUnique(
        base_id, is_taken=lambda name: database.get_configuration(name) is not None)
    run_id = config.name
    
    binds_path = config.pathWithSuffix('.binds')
    with open(str(binds_path), 'w', encoding='utf-8') as f:
        f.write(xml)
    
    # If no description provided, try to extract PresetName from XML
    if not description or len(description.strip()) == 0:
        import re
        preset_match = re.search(r'PresetName="([^"]+)"', xml)
        if preset_match:
            preset_name = preset_match.group(1)
            # Use preset name if meaningful (not generic like 'Custom' or 'Empty')
            if preset_name and preset_name not in ('Custom', 'Empty', ''):
                description = preset_name
            else:
                description = f"Configuration {run_id}"
        else:
            description = f"Configuration {run_id}"


    
    public = True
    # Public-catalogue opt-out: the card stays reachable by its link, it just
    # never appears in /list (second report of the misleading old "Publish"
    # label, after Brammmers: BiscuitMx, forum post 10852xxx)
    list_publicly = request.form.get('public') == 'on'
    data_driven_images = []
    handled_dd = set()
    layouts = []
    created_images = []
    unsupported_devices = []
    keyboard_layout_image = False
    devices = {}

    DRAW_LOCK.acquire()
    try:
        (physical_keys, modifiers, devices) = parseBindings(run_id, xml, display_groups, errors)

        # Data-driven controllers (from controller_mappings) - rendered from the
        # clean image + box layout, filled with this config's real bindings.
        # First, so that a published mapping replaces a legacy template.
        dd_created, handled_dd = render_data_driven(physical_keys, modifiers, devices,
                                                    config, public, styling, errors, layouts=layouts)
        data_driven_images.extend(dd_created)

        created_images, unsupported_devices = generate_legacy_images(
            physical_keys, modifiers, devices, config, public, styling,
            errors.misconfigurationWarnings, handled_dd)

        if devices.get('Keyboard::0') is not None:
            layout = _VISUAL_KEYBOARD_LAYOUTS.get(keyboard_display)
            if layout:
                result = createKeyboardLayoutImage(
                    physical_keys, modifiers, layout, config, styling
                )
                if result is True:
                    keyboard_layout_image = True
                else:
                    # Fallback to text list if visual not available
                    appendKeyboardImage(created_images, physical_keys, modifiers, display_groups, run_id, public)
            else:
                appendKeyboardImage(created_images, physical_keys, modifiers, display_groups, run_id, public)

    except RuntimeError as e:
        logError(f'Runtime error in generation for {run_id}: {e}\n')
        errors.errors = f'<h1>System Error</h1><p>{escape(str(e))}</p>'
    except Exception as e:
        logError(f'Unexpected error in generation for {run_id}: {e}\n')
        render_errors.record(run_id, e)
        import traceback
        traceback.print_exc()
        errors.errors = '<h1>Unexpected System Error</h1><p>An unexpected error occurred while processing your request. Please try again later.</p>'
    finally:
        DRAW_LOCK.release()
    
    unknown_devices = _unknown_device_keys(devices, handled_dd)
    if unknown_devices:
        _record_unknown_devices(run_id, unknown_devices)
        if errors.unhandledDevicesWarnings == '':
            errors.unhandledDevicesWarnings = _unknown_controller_warning(run_id)
    
    if len(created_images) == 0 and len(data_driven_images) == 0 and not keyboard_layout_image and not errors.misconfigurationWarnings and not errors.unhandledDevicesWarnings and not errors.errors:
        errors.errors = '<h1>The file supplied does not have any bindings for a supported controller or keyboard.</h1>'
    
    # The card page then shows these images instead of drawing them again
    if not errors.errors:
        try:
            _store_render_cache(
                config, _render_signature(xml, display_groups, styling, keyboard_display),
                _render_result(errors, created_images, data_driven_images, unsupported_devices,
                               keyboard_layout_image, layouts))
        except Exception as e:
            logError(f'render cache not stored for {run_id}: {e}\n')

    # Store configuration in SQLite database (no longer using .replay pickle files)
    try:

        database.create_configuration(
            config_id=run_id,
            description=description,
            styling=styling,
            display_groups=display_groups,
            devices=devices,
            keyboard_display=keyboard_display,
            unhandled_warnings=errors.unhandledDevicesWarnings,
            device_warnings=errors.deviceWarnings,
            misc_warnings=errors.misconfigurationWarnings,
            is_public=list_publicly
        )
    except Exception as e:
        logError(f"Database insertion error for {run_id}: {e}")
    
    refcard_url_dynamic = url_for('web.show_binds', run_id=run_id, _external=True)
    binds_url_dynamic = url_for('web.serve_config', path=f"{run_id[:2]}/{run_id}.binds", _external=True)

    return render_template('refcard.html',
                           run_id=run_id,
                           errors={
                               'unhandled_devices_warnings': errors.unhandledDevicesWarnings,
                               'misconfiguration_warnings': errors.misconfigurationWarnings,
                               'device_warnings': errors.deviceWarnings,
                               'errors': errors.errors,
                           },
                           created_images=created_images,
                           data_driven_images=data_driven_images,
                           keyboard_layout_image=keyboard_layout_image,
                           device_for_block_image=None,
                           public=public,
                           unlisted=not list_publicly,
                           refcard_url=refcard_url_dynamic,
                           binds_url=binds_url_dynamic,
                           unsupported_devices=unsupported_devices,
                           supported_devices=supportedDevices,
                           missing_commands=_missing_commands(xml, display_groups),
                           similar=similar_items(run_id, xml),
                           layout_links=_layout_links(run_id, layouts),
                           just_generated=True)

@web_bp.route('/stats')
def stats():
    """Show global statistics."""
    from scripts.database import get_configuration_stats
    
    try:
        stats_data = get_configuration_stats()
        
        daily_labels = [row['date'] for row in stats_data['daily_stats']]
        daily_values = [row['count'] for row in stats_data['daily_stats']]
        daily_labels.reverse()
        daily_values.reverse()
        
        # Readable names, as on the home ("Saitek X-56", not "x56"); two
        # templates of one controller add up
        try:
            names = _home_device_names(database.get_published_controller_mappings())
        except Exception as e:
            logError(f'stats: cannot load controller names: {e}\n')
            names = {}
        merged = {}
        for row in stats_data['popular_devices']:
            name = names.get(row['device_display_name'], row['device_display_name'])
            merged[name] = merged.get(name, 0) + row['count']
        stats_data['popular_devices'] = [{'device_display_name': n, 'count': c}
                                         for n, c in sorted(merged.items(), key=lambda kv: -kv[1])]
        device_labels = [row['device_display_name'] for row in stats_data['popular_devices']]
        device_values = [row['count'] for row in stats_data['popular_devices']]
        
        chart_data = {
            'daily': {'labels': daily_labels, 'values': daily_values},
            'devices': {'labels': device_labels, 'values': device_values}
        }
        
    except Exception as e:
        logError(f"Error fetching stats: {e}")
        stats_data = {}
        chart_data = {'daily': {'labels': [], 'values': []}, 'devices': {'labels': [], 'values': []}}

    return render_template('stats.html', stats=stats_data, chart_data=chart_data)

@web_bp.route('/list')
def list_configs():
    """List all public configurations."""
    import re
    
    # Get device filters from query params
    device_filters = request.args.getlist('deviceFilter')
    search_query = request.args.get('search', '').strip()
    
    # Sanitize search query: limit length and remove potentially dangerous characters
    if search_query:
        search_query = search_query[:100]  # Max 100 characters
        # Allow only alphanumeric, spaces, hyphens, underscores, and common punctuation
        search_query = re.sub(r'[^\w\s\-_.\'"]', '', search_query)
        if not search_query:  # If nothing left after sanitization
            search_query = None
    else:
        search_query = None
    
    # Sanitize page number
    try:
        page = max(1, int(request.args.get('page', 1)))
    except (ValueError, TypeError):
        page = 1
    
    per_page = 20  # Number of items per page

    # Controllers by the name the site gives them, photo cards and aliases included
    from scripts import controller_catalogue as cc
    from scripts.bindingsData import apply_legacy_device_aliases
    mappings = []
    try:
        apply_legacy_device_aliases(database.list_legacy_device_aliases())
        mappings = database.get_published_controller_mappings()
    except Exception as e:
        logError(f'list: cannot load the photo cards: {e}\n')
    controllers = cc.catalogue(supportedDevices, legacy_name, mappings)
    selected = [c for c in controllers if c.value in device_filters]

    # Retrieve configurations from database
    db_configs, total_configs = database.list_configurations(
        page=page, 
        per_page=per_page, 
        public_only=True,
        search=search_query if search_query else None,
        search_controllers=cc.matching(controllers, search_query),
        controllers=selected if device_filters else None
    )

    lookup = cc.device_lookup(controllers)
    templates = _home_device_names(mappings)
    configs = []
    for db_config in db_configs:
        config = dict(db_config)
        
        # Format timestamp (US date format, no time)
        created_at = config.get('created_at', '')
        if hasattr(created_at, 'strftime'):
            date_str = created_at.strftime('%Y-%m-%d')
        elif isinstance(created_at, str):
            date_str = created_at[:10]
        else:
            date_str = ''

        configs.append({
            'url': url_for('web.show_binds', run_id=config['id'], _external=True),
            'description': config.get('description') or '',  # empty: "Untitled" in the template
            'controllers': ', '.join(cc.names_of(config.get('device_pairs'), lookup, templates,
                                                 keyboard=_('Keyboard'))),
            'date': date_str,
        })
    
    return render_template('list.html',
                           controllers=controllers,
                           selected_controllers={c.value for c in selected},
                           items=configs,
                           total=total_configs,
                           page=page,
                           per_page=per_page)


def _same_address():
    """The address of this request, for a form or a redirect to itself."""
    query = request.query_string.decode('utf-8', 'replace')
    return request.path + ('?' + query if query else '')


@web_bp.route('/binds/<run_id>', methods=['GET', 'POST'])
@limiter.limit("60 per minute")
@limiter.limit("20 per minute", methods=['POST'])
def show_binds(run_id):
    """Show a saved configuration.

    GET shows a card whose images are ready, and never draws. Otherwise it answers with a
    small page that asks for the drawing (POST) from the browser: in December 2026, 96 % of
    the card pages were asked for by robots that load the address and nothing else, and
    nearly all the drawing was done for them.
    """
    import codecs

    # run_id comes straight from the URL: reject anything that is not a
    # generated id before it reaches the filesystem or the error page.
    if not Config.isValidName(run_id):
        return _config_not_found()

    errors = Errors()
    unsupported_devices = []
    card_lang = 'en'

    try:

        config = Config(run_id)
        binds_path = config.pathWithSuffix('.binds')
        
        # Get configuration from SQLite database (instead of .replay pickle files)
        db_config = database.get_configuration(run_id)
        
        if not binds_path.exists():
            if db_config is None:
                return _config_not_found(run_id)
            
            source_missing = True
            xml = None
        else:
            source_missing = False
            with codecs.open(str(binds_path), 'r', 'utf-8') as f:
                xml = f.read()

        # Language of the card images (scripts/card_language.py). Archived
        # images of a card whose source is gone exist in English only.
        card_lang = 'en' if source_missing else i18n.choose_card_language()
        images = config.forCardLanguage(card_lang)
        
        # Get display options from database, with sensible defaults for legacy configs
        if db_config:
            display_groups = db_config.get('display_groups', ['Galaxy map', 'General', 'Head look', 'SRV', 'Ship', 'UI'])
            styling = db_config.get('styling', 'None')
            db_config.get('description', '')
            if not source_missing:
                import re
                # Keep unrelated stored notices, but recompute coverage and
                # software detection from the current source and public mapping.
                errors.misconfigurationWarnings = re.sub(
                    r'<p data-controller-coverage="[^"]*"[^>]*>.*?</p>', '',
                    db_config.get('misconfiguration_warnings', ''), flags=re.DOTALL)

        else:
            # Fallback defaults for configs not in database (very old legacy)
            display_groups = ['Galaxy map', 'General', 'Head look', 'SRV', 'Ship', 'UI']
            styling = 'None'


    except (ValueError):
        return render_template('error.html',
                               error_message=_error_html(_('Configuration "%(ref)s" invalid', ref=run_id))), 404
    
    created_images = []
    keyboard_layout_image = False
    data_driven_images = []
    handled_dd = set()
    layouts = []

    # Layout picked by the reader for a controller that has several (?layout=<mapping id>)
    wanted_layouts = sorted({int(v) for v in request.args.getlist('layout') if v.isdigit()})[:4]

    # Serve the previous render when nothing it depends on has changed
    signature = cached = None
    rendered = False
    if not source_missing:
        try:
            signature = _render_signature(
                xml, display_groups, styling,
                db_config.get('keyboard_display', 'text') if db_config else 'text', card_lang,
                wanted_layouts)
            cached = _load_render_cache(images, signature)
        except Exception as e:
            logError(f'render cache unavailable for {run_id}: {e}\n')

    drawing = cached is None and not source_missing
    if drawing and request.method != 'POST':
        response = current_app.make_response(render_template(
            'card_pending.html', run_id=run_id, action=_same_address(),
            title=(db_config or {}).get('description')))
        response.headers['Cache-Control'] = 'no-store'
        return response

    if drawing:
        DRAW_LOCK.acquire()
    try:
        if drawing and signature:  # drawn by another request while this one waited
            cached = _load_render_cache(images, signature)
        if cached is not None:
            created_images = cached['created_images']
            data_driven_images = cached['data_driven_images']
            layouts = cached.get('layouts') or []
            unsupported_devices = cached['unsupported_devices']
            keyboard_layout_image = bool(cached.get('keyboard_layout_image'))
            errors.unhandledDevicesWarnings = cached['errors'].get('unhandled_devices_warnings', '')
            errors.misconfigurationWarnings = cached['errors'].get('misconfiguration_warnings', '')
            errors.deviceWarnings = cached['errors'].get('device_warnings', '')
            errors.errors = cached['errors'].get('errors', '')
        elif not source_missing:
            with card_language.use(card_lang):
                # Ensure directory exists for image regeneration
                images.makeDir()
                # The drawing functions keep any image already on disk, so the
                # images of a stale render (new release, settings or controller
                # mappings changed) must go first, or they would be served again.
                _drop_rendered_images(images)
                (physical_keys, modifiers, devices) = parseBindings(run_id, xml, display_groups, errors)

                # Data-driven controllers first (same order and reason as generate())
                dd_created, handled_dd = render_data_driven(physical_keys, modifiers, devices,
                                                            images, True, styling, errors,
                                                            wanted_layouts, layouts)
                data_driven_images.extend(dd_created)

                created_images, unsupported_devices = generate_legacy_images(
                    physical_keys, modifiers, devices, images, True, styling,
                    errors.misconfigurationWarnings, handled_dd)
                # Same notice as on upload (the sighting itself was recorded then)
                if _unknown_device_keys(devices, handled_dd) and not errors.unhandledDevicesWarnings:
                    errors.unhandledDevicesWarnings = _unknown_controller_warning(run_id)

                if devices.get('Keyboard::0') is not None:
                    keyboard_display = db_config.get('keyboard_display', 'text') if db_config else 'text'
                    layout = _VISUAL_KEYBOARD_LAYOUTS.get(keyboard_display)
                    if layout:
                        result = createKeyboardLayoutImage(
                            physical_keys, modifiers, layout, images, styling
                        )
                        if result is True:
                            keyboard_layout_image = True
                        else:
                            appendKeyboardImage(created_images, physical_keys, modifiers, display_groups, images, True)
                    else:
                        appendKeyboardImage(created_images, physical_keys, modifiers, display_groups, images, True)

                rendered = True

        else:
            logError(f"Source missing for {run_id}, checking existing images...")
            errors.errors = "<strong>Source file missing.</strong><br>The `.binds` file for this configuration is missing from the server. Showing archived images if available."
            
            for supported_device_key, supported_device in supportedDevices.items():
                template = supported_device['Template']
                img_path_0 = config.pathWithNameAndSuffix(template, '.jpg')
                if img_path_0.exists():
                     created_images.append(f'{supported_device_key}::0')
                img_path_1 = config.pathWithNameAndSuffix(f'{template}-1', '.jpg')
                if img_path_1.exists():
                     created_images.append(f'{supported_device_key}::1')

            # Archived data-driven images (controller_mappings)
            try:
                import json as _json
                for _row in database.get_published_controller_mappings():
                    try:
                        _img = _json.loads(_row['mapping_json']).get('image')
                    except Exception:
                        _img = None
                    if _img and config.pathWithNameAndSuffix(_img, '.jpg').exists():
                        data_driven_images.append(_img)
            except Exception:
                pass

    except RuntimeError as e:
        logError(f'Runtime error in generation for {run_id}: {e}\n')
        errors.errors = f'<h1>System Error</h1><p>{escape(str(e))}</p>'
    except Exception as e:
        logError(f'Unexpected error in generation for {run_id}: {e}\n')
        render_errors.record(run_id, e)
        # import traceback
        # traceback.print_exc()
        errors.errors = '<h1>Unexpected System Error</h1><p>An unexpected error occurred while processing your request. Please try again later.</p>'
    finally:
        if drawing:
            DRAW_LOCK.release()

    if rendered and not errors.errors:
        render_errors.clear(run_id)

    # Only a complete, error-free render is worth remembering
    if rendered and signature and not errors.errors:
        _store_render_cache(images, signature, _render_result(
            errors, created_images, data_driven_images, unsupported_devices,
            keyboard_layout_image, layouts))

    # Back to the address of the card, unless its result could not be kept: the page
    # would ask for the drawing again
    if request.method == 'POST' and signature and _load_render_cache(images, signature) is not None:
        return redirect(_same_address(), code=303)

    # Last use and days of use decide what the cache keeps (flask clean-cache)
    if not source_missing and (cached is not None or rendered):
        card_cache.record_use(run_id, images.pathWithNameAndSuffix('render', '.json'),
                              reader=card_cache.counts_as_reader(request.headers.get('User-Agent')))

    # the shared link shows the card in the language it is displayed in
    refcard_url_dynamic = url_for('web.show_binds', run_id=run_id, _external=True,
                                  card=card_lang if card_lang != 'en' else None)
    binds_url_dynamic = url_for('web.serve_config', path=f"{run_id[:2]}/{run_id}.binds", _external=True)

    return render_template('refcard.html',
                           run_id=run_id,
                           errors={
                               'unhandled_devices_warnings': errors.unhandledDevicesWarnings,
                               'misconfiguration_warnings': errors.misconfigurationWarnings,
                               'device_warnings': errors.deviceWarnings,
                               'errors': errors.errors,
                           },
                           created_images=created_images,
                           data_driven_images=data_driven_images,
                           keyboard_layout_image=keyboard_layout_image,
                           device_for_block_image=None,
                           public=True,
                           refcard_url=refcard_url_dynamic,
                           binds_url=binds_url_dynamic,
                           unsupported_devices=unsupported_devices,
                           supported_devices=supportedDevices,
                           card_lang=card_lang,
                           card_languages=i18n.card_languages(),
                           card_lang_url=i18n.card_lang_url,
                           card_language_names=i18n.NAMES,
                           missing_commands=_missing_commands(xml, display_groups, card_lang)
                           if not source_missing else [],
                           similar=similar_items(run_id, xml),
                           layout_links=_layout_links(run_id, layouts),
                           image_dir=run_id[:2] if card_lang == 'en' else f'{run_id[:2]}/{card_lang}')


@web_bp.route('/devices')
def list_devices():
    """List all supported devices."""
    from scripts.database import get_device_counts
    try:
        from scripts.bindingsData import apply_legacy_device_aliases
        apply_legacy_device_aliases(database.list_legacy_device_aliases())
    except Exception:
        pass
    try:
        counts = get_device_counts(public_only=True)
    except Exception:
        counts = {}


    devices = []
    for name in sorted(supportedDevices.keys()):
        template = supportedDevices[name].get('Template', name)
        count = counts.get(template, counts.get(name, 0))
        
        devices.append({
            'name': name,
            'label': legacy_name(name),
            'count': count,
            'handled_devices': supportedDevices[name]['HandledDevices'],
        })

    # Community-mapped controllers (published data-driven mappings)
    import json as _json
    dd_devices = []
    try:
        for row in database.get_published_controller_mappings():
            if row.get('status', 'published') != 'published':
                continue
            try:
                ids = _json.loads(row['mapping_json']).get('device_ids') or [row['device_id']]
            except Exception:
                ids = [row['device_id']]
            dd_devices.append({
                'name': row['device_name'],
                'handled_devices': ids,
                'filter': f"photo:{row['device_id']}",
                'count': database.count_configs_for_device_ids(ids),
            })
        dd_devices.sort(key=lambda d: d['name'].lower())
    except Exception as e:
        logError(f'devices page: cannot load data-driven mappings: {e}\n')

    devices.sort(key=lambda d: d['label'].lower())
    return render_template('devices.html', devices=devices, dd_devices=dd_devices)

@web_bp.route('/device/<device_name>')
def show_device(device_name):
    """Show a device's button layout."""
    try:
        with DRAW_LOCK:
            createBlockImage(device_name)
    except KeyError:
        return render_template('error.html',
                               error_message=_error_html(_('%(device)s is not a supported controller.', device=device_name))), 404
    except Exception as e:
        # e.g. missing/corrupt template image: 500s leaked here before
        logError(f'show_device {device_name}: {e}\n')
        return render_template('error.html',
                               error_message=_error_html(_('%(device)s does not have a visual layout yet.', device=device_name))), 404
    
    return render_template('refcard.html',
                           run_id='',
                           errors={
                               'unhandled_devices_warnings': '',
                               'misconfiguration_warnings': '',
                               'device_warnings': '',
                               'errors': '',
                           },
                           created_images=[],
                           device_for_block_image=device_name,
                           public=False,
                           refcard_url='',
                           binds_url='',
                           supported_devices=supportedDevices)

# PDF Generation Helper
def generate_pdf(run_id, page_format='A4', card_lang='en'):
    from fpdf import FPDF
    from PIL import Image
    import hashlib
    import io
    import fitz
    
    # Use Flask's CONFIGS_FOLDER directly for consistency with serve_config
    configs_folder = Path(current_app.config['CONFIGS_FOLDER'])
    source_dir = configs_folder / run_id[:2]
    # a card language keeps its images and PDFs in a subfolder (CardLanguageConfig)
    config_dir = source_dir if card_lang == 'en' else source_dir / card_lang
    
    pdf_filename = f"{run_id}-{page_format}.pdf"
    pdf_path = config_dir / pdf_filename
    
    # Search for images. The directory is shared with other configs and ids
    # can be prefixes of one another ('custom-4-2' vs 'custom-4-2-abc'), so
    # drop the images that belong to a longer sibling id.
    search_pattern = f"{run_id}-*.jpg"
    siblings = [p.stem + '-' for p in source_dir.glob(f"{run_id}-*.binds")]
    all_files = [p for p in config_dir.glob(search_pattern)
                 if not any(p.name.startswith(sibling) for sibling in siblings)]

    keyboard_img = None
    device_images = []
    
    for p in all_files:
        if p.name.endswith('keyboard.jpg'):
            keyboard_img = p
        else:
            device_images.append(p)
            
    device_images.sort()
    
    ordered_images = device_images
    if keyboard_img:
        ordered_images.append(keyboard_img)
    
    if not ordered_images:
        logError(f"PDF Gen: No images found for {run_id} in {config_dir}. Search pattern: {search_pattern}")
        return None

    # Embed the source signature in the PDF itself, so concurrent workers can
    # atomically replace one complete cache file, not a PDF/sidecar pair.
    try:
        sources = [(p.name, p.read_bytes()) for p in ordered_images]
        signature = hashlib.sha256(b'edrefcard-pdf-v2\0' + page_format.encode())
        for name, content in sources:
            signature.update(name.encode('utf-8') + b'\0' + hashlib.sha256(content).digest())
        cache_key = 'edrefcard-source-sha256=' + signature.hexdigest()
        if pdf_path.exists():
            try:
                with fitz.open(pdf_path) as cached:
                    if cached.metadata.get('keywords') == cache_key and len(cached) == len(sources):
                        return str(pdf_path)
            except Exception:
                pass  # A legacy or damaged cache can be safely regenerated.
    except Exception as e:
        logError(f"Error reading PDF source images for {run_id}: {e}")
        return None
        
    pdf = FPDF(orientation='P', unit='mm', format=page_format)
    pdf.set_auto_page_break(False)
    pdf.set_keywords(cache_key)
    
    for image_name, image_bytes in sources:
        try:
            with Image.open(io.BytesIO(image_bytes)) as im:
                if im.mode in ('RGBA', 'LA') or (im.mode == 'P' and 'transparency' in im.info):
                    bg = Image.new('RGB', im.size, (255, 255, 255))
                    if im.mode != 'RGBA':
                        im = im.convert('RGBA')
                    bg.paste(im, mask=im.split()[3])
                    im = bg
                elif im.mode != 'RGB':
                    im = im.convert('RGB')
                
                width, height = im.size
                ratio = width / height
                orientation = 'L' if ratio >= 1.2 else 'P'
                pdf.add_page(orientation=orientation)
                
                if orientation == 'L':
                    pw = 297 if page_format == 'A4' else 279 
                    ph = 210 if page_format == 'A4' else 216 
                else:
                    pw = 210 if page_format == 'A4' else 216 
                    ph = 297 if page_format == 'A4' else 279
                
                target_w = pw
                target_h = ph
                page_ratio = pw / ph
                
                if ratio > page_ratio:
                    w = target_w
                    h = target_w / ratio
                else:
                    h = target_h
                    w = target_h * ratio
                
                x = (pw - w) / 2
                y = (ph - h) / 2
                
                with tempfile.NamedTemporaryFile(suffix='.jpg', delete=False) as tmp_img:
                    im.save(tmp_img, 'JPEG', quality=95)
                    tmp_name = tmp_img.name
                
                try:
                    pdf.image(tmp_name, x=x, y=y, w=w, h=h)
                finally:
                    if os.path.exists(tmp_name):
                        os.unlink(tmp_name)
        except Exception as e:
            logError(f"Error adding image {image_name} to PDF: {e}")
            return None  # Never cache a partial export or overwrite the last good PDF.

    temp_pdf = None
    try:
        with tempfile.NamedTemporaryFile(suffix='.pdf', dir=config_dir, delete=False) as output:
            temp_pdf = output.name
        pdf.output(temp_pdf)
        try:
            os.replace(temp_pdf, pdf_path)
        except OSError:
            # Another worker published the same export first (Windows refuses
            # to replace a file that is being read): its file is ours if it
            # carries the same source signature.
            with fitz.open(pdf_path) as cached:
                if cached.metadata.get('keywords') != cache_key:
                    raise
    except Exception as e:
         logError(f"Error saving PDF {pdf_path}: {e}")
         return None
    finally:
        if temp_pdf and os.path.exists(temp_pdf):
            os.unlink(temp_pdf)
         
    return str(pdf_path)

@web_bp.route('/download/<run_id>/pdf', methods=['GET', 'POST'])
@limiter.limit("30 per minute")
def download_pdf(run_id):
    """Download existing or generate new PDF.

    The buttons of the card page POST. A plain link (old addresses, robots) gets a page
    with the button instead: a PDF takes seconds to make."""
    if not Config.isValidName(run_id):
        return _config_not_found()
    if request.method != 'POST':
        if not Config(run_id).pathWithSuffix('.binds').exists() and database.get_configuration(run_id) is None:
            return _config_not_found(run_id)
        return render_template('card_pending.html', run_id=run_id, action=_same_address(), pdf=True)

    format_type = request.args.get('format', 'A4')
    if format_type not in ['A4', 'Letter']:
        format_type = 'A4'
    card_lang = i18n.choose_card_language()
    lang_suffix = '' if card_lang == 'en' else f'-{card_lang}'

    try:
        with DRAW_LOCK:
            pdf_path = generate_pdf(run_id, format_type, card_lang)
        if pdf_path and os.path.exists(pdf_path):
             return send_from_directory(
                os.path.dirname(pdf_path),
                os.path.basename(pdf_path),
                as_attachment=True,
                download_name=f"EDRefCard-{run_id}{lang_suffix}-{format_type}.pdf"
            )
        else:
             return render_template('error.html',
                                    error_message=_error_html(
                                        _('No images found to generate PDF'),
                                        _('Open the reference card page first, then retry.'))), 404
    except Exception as e:
        logError(f"PDF Gen Error: {e}")
        return render_template('error.html', error_message=_error_html(_('Error generating PDF'))), 500

@web_bp.route('/configs/<path:path>')
def serve_config(path):
    """Serve generated configuration artifacts (images and .binds files only).

    The configs directory also holds the SQLite DB and logs, so access is
    restricted to an explicit allow-list of generated-artifact extensions.
    """
    if Path(path).suffix.lower() not in _CONFIG_SERVABLE_EXTS:
        abort(404)
    configs_folder = current_app.config['CONFIGS_FOLDER']
    return send_from_directory(configs_folder, path)

@web_bp.route('/scripts/bindings.py', methods=['GET', 'POST'])
def legacy_bindings_form():
    """The original EDRefCard form posted to scripts/bindings.py (same field
    names). Pages cached from the old host still send uploads there: a 307
    makes the browser repost the file to /generate, which keeps its rate limit.
    """
    if request.method == 'POST':
        return redirect(url_for('web.generate'), code=307)
    return redirect(url_for('web.index'), code=301)


@web_bp.route('/scripts/<path:filename>')
def serve_scripts(filename):
    """Serve front-end script files only (never Python source)."""
    if Path(filename).suffix.lower() != '.js':
        abort(404)
    scripts_path = current_app.config['WWW_DIR'] / 'scripts'
    return send_from_directory(scripts_path, filename)

@web_bp.route('/static/<path:filename>')
def serve_static(filename):
    """Serve static front-end assets (allow-listed extensions only).

    WWW_DIR contains source code and the configs/ data dir, so this route is
    limited to genuine asset file types to avoid exposing .py/.db/.log files.
    """
    if Path(filename).suffix.lower() not in _STATIC_ASSET_EXTS:
        abort(404)
    return send_from_directory(current_app.config['WWW_DIR'], filename)

@web_bp.route('/ed.css')
def serve_css():
    """Serve the main CSS file."""
    return send_from_directory(current_app.config['WWW_DIR'], 'ed.css')

@web_bp.route('/robots.txt')
def serve_robots():
    """Serve robots.txt (previously served by the now-disabled built-in static)."""
    return send_from_directory(current_app.config['WWW_DIR'], 'robots.txt')

@web_bp.route('/favicon.ico')
def serve_favicon():
    """Serve the favicon."""
    return send_from_directory(current_app.config['WWW_DIR'], 'favicon.ico')


@web_bp.route('/apple-touch-icon.png')
def serve_touch_icon():
    """Home-screen icon (iOS and others look for it at this address)."""
    return send_from_directory(current_app.config['WWW_DIR'] / 'static' / 'images', 'ed-mark-180.png')

@web_bp.route('/fonts/<path:filename>')
def serve_fonts(filename):
    """Serve font files."""
    return send_from_directory(current_app.config['WWW_DIR'] / 'fonts', filename)

@web_bp.route('/res/<path:filename>')
def serve_res(filename):
    """Serve resource files."""
    return send_from_directory(current_app.config['WWW_DIR'] / 'res', filename)

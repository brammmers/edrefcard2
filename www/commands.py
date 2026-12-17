import click
import time
import re
from flask.cli import with_appcontext

@click.command('clean-cache')
@click.option('--days', default=2.0, show_default=True,
              help='Delete the images of cards nobody opened for X days (2 at least).')
@click.option('--max-gb', type=float, default=None,
              help='Then delete the least recently used cards until the cache fits in X GB.')
@click.option('--keep-top', default=500, show_default=True,
              help='Keep the cards shown on the most days of the last month (0: none).')
@click.option('--dry-run', is_flag=True, help='Report what would be deleted, delete nothing.')
@with_appcontext
def clean_cache_command(days, max_gb, keep_top, dry_run):
    """Bound the cache of generated card images (scripts/card_cache.py).

    Only the *.jpg, *.pdf and *-render.json files of the card folders are
    deleted, and they are drawn again on the next view. The .binds sources,
    controller photos, database and backups are never touched.
    """
    from flask import current_app
    from scripts import card_cache

    configs_dir = current_app.config['CONFIGS_FOLDER']
    if not configs_dir.exists():
        click.echo(f"Configs directory not found: {configs_dir}")
        return

    now = time.time()
    if days < card_cache.MIN_DAYS:
        click.echo(f"--days {days:g} raised to {card_cache.MIN_DAYS}: access times "
                   f"move once a day (relatime).")
        days = card_cache.MIN_DAYS
    try:
        protected = card_cache.protected_ids(now, keep_top)
    except Exception as e:  # never let a database problem stop the cleaning
        click.echo(f"Popular cards unavailable ({e}): none kept on that ground.")
        protected = set()

    cards, orphans = card_cache.scan(configs_dir)
    max_bytes = int(max_gb * 1e9) if max_gb is not None else None
    evict, keep = card_cache.plan(cards, now, days, max_bytes, protected)

    count = 0
    if not dry_run:
        for card in evict:
            count += card.delete()
        try:
            card_cache.prune_use_days(now)
        except Exception:
            pass
    else:
        count = sum(len(card.files) for card in evict)

    freed = sum(c.size for c in evict) / 1e9
    left = sum(c.size for c in keep) / 1e9
    kept_popular = sum(1 for c in keep if c.card_id in protected)
    verb = 'Would delete' if dry_run else 'Deleted'
    click.echo(f"{verb} {count} files.")
    click.echo(f"Cache: {left:.1f} GB in {len(keep)} cards after cleaning, {freed:.1f} GB "
               f"freed ({len(evict)} cards); {kept_popular} popular cards kept, "
               f"{len(protected)} protected; {orphans} files without a card left alone.")


@click.command('find-unsupported')
@click.argument('logfile', type=click.Path(exists=True), required=False)
@with_appcontext
def find_unsupported_command(logfile):
    """Extract unsupported controls from logs.
    
    If no logfile is provided, it will check the standard error log location 
    if configured, or warn the user.
    """
    if not logfile:
        click.echo("Please provide a log file to analyze.")
        # In a real deployed env, we might default to /var/log/edrefcard.err
        return

    pattern = re.compile(r'.*No control for (.+)')
    unsupported = set()
    
    try:
        with open(logfile, encoding='utf-8', errors='ignore') as f:
            for line in f:
                match = pattern.search(line)
                if match:
                    unsupported.add(match.group(1))
        
        if unsupported:
            click.echo(f"Found {len(unsupported)} unsupported controls:")
            for control in sorted(unsupported):
                click.echo(control)
        else:
            click.echo("No unsupported controls found in the log.")
            
    except Exception as e:
        click.echo(f"Error reading log file: {e}")



@click.command('import-defaults')
@click.option('--limit', default=None, type=int, help='Limit number of files to import')
@with_appcontext
def import_defaults_command(limit):
    """Import default bindings from bindings/Defaults 3.3."""
    from flask import current_app
    from scripts import database, parser
    from scripts.models import Config, Errors
    
    # Path to Defaults 3.3 relative to www root (parent of www is project root)
    # www/../bindings/Defaults 3.3
    defaults_dir = current_app.config['WWW_DIR'].parent / 'bindings' / 'Defaults 3.3'
    
    if not defaults_dir.exists():
        click.echo(f"Defaults directory not found: {defaults_dir}")
        return

    click.echo(f"Importing defaults from {defaults_dir}...")
    
    count = 0
    errors_count = 0
    
    # Standard display groups for defaults
    display_groups = ['Ship', 'SRV', 'OnFoot', 'UI', 'Galaxy map', 'Head look', 'Scanners', 'Fighter', 'Multicrew', 'Camera', 'Holo-Me', 'Misc']
    
    bind_files = list(defaults_dir.glob('*.binds'))
    if limit:
        bind_files = bind_files[:limit]
        
    for bind_file in bind_files:
        try:
            # Create a new config with random ID
            config = Config.newRandom()
            config.makeDir()
            
            # Read and parse
            with bind_file.open('r', encoding='utf-8') as f:
                xml = f.read()
            
            # Save the .binds file (required for display)
            binds_path = config.pathWithSuffix('.binds')
            with open(str(binds_path), 'w', encoding='utf-8') as f:
                f.write(xml)
                
            parse_errors = Errors()
            (physicalKeys, modifiers, devices) = parser.parseBindings(
                config.name, xml, display_groups, parse_errors
            )
            
            if parse_errors.hasErrors():
                click.echo(f"Skipping {bind_file.name}: Parsing error")
                errors_count += 1
                continue
                
            # Create description from filename
            description = f"Default: {bind_file.stem}"
            
            # Save to database (no longer using .replay pickle files)
            database.create_configuration(

                config_id=config.name,
                description=description,
                styling='None',
                display_groups=display_groups,
                devices=devices,
                unhandled_warnings=parse_errors.unhandledDevicesWarnings,
                device_warnings=parse_errors.deviceWarnings,
                misc_warnings=parse_errors.misconfigurationWarnings
            )
            
            count += 1
            if count % 10 == 0:
                click.echo(f"Imported {count} configurations...")
                
        except Exception as e:
            click.echo(f"Error importing {bind_file.name}: {e}")
            errors_count += 1

    click.echo(f"Import complete: {count} imported, {errors_count} errors.")


@click.command('rebuild-db')
@with_appcontext
def rebuild_db_command():
    """Rebuild database from existing .binds files in configs directory."""
    from flask import current_app
    from scripts import database, parser, utils
    from scripts.models import Errors
    
    configs_dir = current_app.config['CONFIGS_FOLDER']
    click.echo(f"Scanning {configs_dir} for .binds files...")
    
    # Standard display groups
    display_groups = ['Ship', 'SRV', 'OnFoot', 'UI', 'Galaxy map', 'Head look', 'Scanners', 'Fighter', 'Multicrew', 'Camera', 'Holo-Me', 'Misc']
    
    bind_files = list(configs_dir.rglob('*.binds'))
    total_files = len(bind_files)
    
    bind_files = list(configs_dir.rglob('*.binds'))
    total_files = len(bind_files)
    
    click.echo(f"Found {total_files} .binds files. Starting rebuild (silencing warnings)...")
    
    count = 0
    errors_count = 0
    
    # Silence logError to prevent console spam
    original_log_error = utils.logError
    utils.logError = lambda msg: None
    
    try:
        for bind_file in bind_files:
            try:
                # Extract config_id from path
                # Structure is usually configs/xx/config_id.binds
                config_id = bind_file.stem
                
                # Read file
                try:
                    with bind_file.open('r', encoding='utf-8') as f:
                        xml = f.read()
                except Exception as e:
                    click.echo(f"Error reading {bind_file}: {e}")
                    errors_count += 1
                    continue
                
                # Parse bindings
                parse_errors = Errors()
                (physicalKeys, modifiers, devices) = parser.parseBindings(
                    config_id, xml, display_groups, parse_errors
                )
                
                if parse_errors.hasErrors():
                    errors_count += 1
                    continue
                
                # Create description
                # Try to get PresetName from XML, fallback to filename
                description = config_id
                try:
                    # Simple regex to avoid full XML parsing overhead just for one attribute
                    # <Root PresetName="Keyboard" ...>
                    import re
                    match = re.search(r'PresetName="([^"]+)"', xml)
                    if match:
                        preset_name = match.group(1)
                        if preset_name and preset_name != "Custom":
                            description = preset_name
                except Exception:
                    pass  # Fallback to filename on any error
                
                # Save to database
                # Note: We can't easily restore the original creation time without modifying the DB schema
                # or SQL directly, so new entries will have current timestamp.
                
                database.create_configuration(
                    config_id=config_id,
                    description=description,
                    styling='None',
                    display_groups=display_groups,
                    devices=devices,
                    unhandled_warnings=parse_errors.unhandledDevicesWarnings,
                    device_warnings=parse_errors.deviceWarnings,
                    misc_warnings=parse_errors.misconfigurationWarnings
                )
                
                count += 1
                if count % 100 == 0:
                    click.echo(f"Processed {count}/{total_files}...")
                    
            except Exception as e:
                click.echo(f"Error processing {bind_file.name}: {e}")
                errors_count += 1
                
    finally:
        # Restore original logError
        utils.logError = original_log_error
            
    click.echo(f"Rebuild complete: {count} recovered, {errors_count} errors.")


@click.command('import-live')
@click.argument('source_dir', type=click.Path(exists=True, file_okay=False))
@click.option('--dry-run', is_flag=True, help='Check everything, write nothing.')
@click.option('--limit', type=int, default=None, help='Stop after N cards.')
@click.option('--report', 'report_path', type=click.Path(dir_okay=False), default=None,
              help='Write the full per-id report as JSON.')
@with_appcontext
def import_live_command(source_dir, dry_run, limit, report_path):
    """Import the cards of the old live site from an extracted tarball.

    SOURCE_DIR holds the live configs folder (<id>.binds + <id>.replay pairs,
    any layout). Ids, titles, styling, display groups and dates are kept;
    existing ids are never overwritten.
    """
    import json

    from scripts import utils
    from scripts.live_import import import_live_configs

    original_log_error = utils.logError
    utils.logError = lambda msg: None  # the parser is chatty on old files
    try:
        report = import_live_configs(source_dir, dry_run=dry_run, limit=limit,
                                     log=click.echo)
    finally:
        utils.logError = original_log_error

    click.echo('DRY RUN, nothing written.' if dry_run else 'Import done.')
    for name, value in report.counts().items():
        click.echo(f'  {name}: {value}')
    for name in ('clashes', 'bad_replays', 'parse_errors', 'invalid_ids'):
        items = getattr(report, name)
        if items:
            click.echo(f'{name} (first 20): {items[:20]}')
    if report_path:
        with open(report_path, 'w', encoding='utf-8') as handle:
            json.dump(report.as_dict(), handle, indent=2, ensure_ascii=False)
        click.echo(f'Report written to {report_path}')


@click.command('seed-aeromax')
@with_appcontext
def seed_aeromax_command():
    """Seed a controller_mapping for the VIRPIL CDT-AEROMAX R (334444B0). Test scaffolding."""
    import json
    from scripts import database

    def r(symbol, number, joy, typ='Digital'):
        return {'symbol': symbol, 'number': number, 'joy': joy, 'type': typ}

    # Labels/numbers come from the VIRPIL CDT-AEROMAX R callout sheet (number == Joy_N
    # in game). Positions are a provisional two-column layout with NO leader lines yet:
    # exact button anchoring is done later from the manual + the click-to-place editor.
    # The mini-thruster (U axis) is a floating box (no button_xy) because the module is
    # removable (left/right/both). Empty boxes/rows are hidden per user at render time.
    # Canvas: composed wide card 4400x2560 (stick centred ~1485-2915), so the two
    # columns sit in the left/right margins. '-card' suffix avoids the stale square
    # upscayl shadowing it from the controllers/ volume.
    mapping = {
        'title': 'VIRPIL CDT-AEROMAX R Flightstick',
        'image': 'vpc-aeromax-r-card',
        'device_ids': ['334444B0'],
        'styling': 'Group',
        'boxes': [
            # --- left column (margin 0..1485) ---
            {'label': 'FIRE', 'box_xy': [70, 200], 'box_wh': [1380, 184],
             'rows': [r('stage1', '1', 'Joy_1'), r('stage2', '2', 'Joy_2')]},
            {'label': 'CMS', 'box_xy': [70, 420], 'box_wh': [1380, 328],
             'rows': [r('up', '8', 'Joy_8'), r('left', '11', 'Joy_11'),
                      r('press', '7', 'Joy_7'), r('right', '9', 'Joy_9')]},
            {'label': 'AP', 'box_xy': [70, 790], 'box_wh': [1380, 184],
             'rows': [r('up', '3', 'Joy_3'), r('down', '4', 'Joy_4')]},
            {'label': 'NWS / MSLS', 'box_xy': [70, 1010], 'box_wh': [1380, 112],
             'rows': [r('press', '5', 'Joy_5')]},
            {'label': 'GEAR', 'box_xy': [70, 1160], 'box_wh': [1380, 112],
             'rows': [r('press', '25', 'Joy_25')]},
            {'label': 'UI / FSS', 'box_xy': [70, 1310], 'box_wh': [1380, 112],
             'rows': [r('press', '6', 'Joy_6')]},
            # floating: removable mini-thruster module (no physical anchor)
            {'label': 'MINI-THRUSTER', 'box_xy': [70, 1480], 'box_wh': [1000, 112],
             'rows': [r(None, 'U', 'Joy_UAxis', 'Analogue')]},
            # --- right column (margin 2915..4400) ---
            {'label': 'VIEW / TRIM', 'box_xy': [2950, 200], 'box_wh': [1380, 400],
             'rows': [r('up', '27', 'Joy_27'), r('right', '28', 'Joy_28'),
                      r('down', '29', 'Joy_29'), r('left', '30', 'Joy_30'),
                      r('right', '16', 'Joy_16')]},
            {'label': 'POV1', 'box_xy': [2950, 640], 'box_wh': [1380, 328],
             'rows': [r('up', None, 'Joy_POV1Up'), r('right', None, 'Joy_POV1Right'),
                      r('down', None, 'Joy_POV1Down'), r('left', None, 'Joy_POV1Left')]},
            {'label': 'STICK', 'box_xy': [2950, 1010], 'box_wh': [1380, 184],
             'rows': [r(None, 'X', 'Joy_XAxis', 'Analogue'), r(None, 'Y', 'Joy_YAxis', 'Analogue')]},
            {'label': 'RUDDER (twist)', 'box_xy': [2950, 1230], 'box_wh': [1380, 112],
             'rows': [r(None, 'Z', 'Joy_ZAxis', 'Analogue')]},
            {'label': 'WHEEL BRAKE', 'box_xy': [2950, 1380], 'box_wh': [1380, 112],
             'rows': [r(None, 'RZ', 'Joy_RZAxis', 'Analogue')]},
        ],
    }
    mj = json.dumps(mapping)
    existing = database.get_controller_mapping_by_device_id('334444B0')
    if existing:
        database.update_controller_mapping(existing['id'], device_name=mapping['title'],
                                           template_name=mapping['image'],
                                           image_filename=mapping['image'] + '.jpg', mapping_json=mj)
        click.echo(f"Updated AEROMAX mapping id {existing['id']}")
    else:
        mid = database.create_controller_mapping('334444B0', mapping['title'], mapping['image'],
                                                 mapping['image'] + '.jpg', 4400, 2560, mj)
        click.echo(f"Created AEROMAX mapping id {mid}")


def arrange_mapping_draft(device_id, actor='auto-arrange', *, time_limit=60.0, restarts=2,
                          seed=0, flexible=None, top=None, bottom=None, save=True, force=False):
    """Re-arrange the boxes of a photo card and save the result as a new draft.

    Goes through the same functions as the editor's Save button: the public
    revision is left untouched and nothing is ever published. Returns a report."""
    import json
    from scripts import database
    from scripts import layout_optimizer as lo
    from scripts.mapping_lint import lint_mapping
    from scripts.mapping_validation import validate_mapping

    row = database.get_controller_mapping_by_device_id(device_id)
    if not row:
        raise click.ClickException(f'No mapping has the hardware ID {device_id}.')
    mapping = json.loads(row['mapping_json'])
    before = lo.find_conflicts(mapping.get('boxes', []))
    try:
        columns = lo.derive_columns(mapping)
        for column in columns:
            column.top = column.top if top is None else top
            column.bottom = column.bottom if bottom is None else bottom
        result = lo.arrange(mapping, columns=columns, flexible=flexible, time_limit=time_limit,
                            restarts=restarts, seed=seed)
        arranged = lo.apply_layout(mapping, result.boxes)
        validate_mapping(arranged)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    known = {i['message'] for i in lint_mapping(mapping) if i['level'] == 'error'}
    errors = [i['message'] for i in lint_mapping(arranged)
              if i['level'] == 'error' and i['message'] not in known]
    if errors:
        raise click.ClickException('The arranged mapping fails the checks: ' + '; '.join(errors))
    if len(result.conflicts) > len(before) and not force:
        raise click.ClickException(
            f'The arrangement found has more leader conflicts ({len(result.conflicts)}) than '
            f'the current one ({len(before)}): nothing saved. Try a longer --time, or --force.')
    report = {'mapping_id': row['id'], 'device_id': row['device_id'],
              'before': before, 'after': result.conflicts, 'result': result,
              'changed': arranged != mapping, 'saved': None}
    if save and report['changed']:
        try:
            fresh = database.save_controller_draft(row['device_id'], row['device_name'], arranged,
                                                   actor, row['updated_at'], row['id'])
        except database.MappingConflict as exc:
            raise click.ClickException(str(exc)) from exc
        database.log_mapping_action(
            'auto-arrange', actor, fresh['id'], row['device_id'],
            f'{len(before)} -> {len(result.conflicts)} leader conflicts; public revision unchanged')
        report['saved'] = fresh
    return report


@click.command('arrange-mapping')
@click.argument('device_id')
@click.option('--time', 'time_limit', default=60.0, show_default=True,
              help='Seconds of search (shared by the restarts).')
@click.option('--restarts', default=2, show_default=True, help='Independent searches to run.')
@click.option('--seed', default=0, show_default=True, help='Random seed (same seed, same search).')
@click.option('--flexible', default=None,
              help='Comma-separated labels of the boxes allowed to change column '
                   '(default: the controls near the middle of the photo).')
@click.option('--top', type=int, default=None,
              help='Highest box top in pixels (default: the highest box now).')
@click.option('--bottom', type=int, default=None,
              help='Lowest box bottom in pixels (default: the lowest box now).')
@click.option('--actor', default='auto-arrange', show_default=True,
              help='Name recorded in the draft history and the audit log.')
@click.option('--dry-run', is_flag=True, help='Report the result without saving it.')
@click.option('--force', is_flag=True, help='Save even if more leader conflicts remain.')
@with_appcontext
def arrange_mapping_command(device_id, time_limit, restarts, seed, flexible, top, bottom, actor,
                            dry_run, force):
    """Re-arrange the boxes of a photo card so its leader lines do not cross.

    Saves the result as a new draft of the mapping (never published): review
    it in the editor, then publish from /admin/controllers as usual."""
    labels = {s.strip() for s in flexible.split(',') if s.strip()} if flexible else None
    report = arrange_mapping_draft(device_id, actor, time_limit=time_limit, restarts=restarts,
                                   seed=seed, flexible=labels, top=top, bottom=bottom,
                                   save=not dry_run, force=force)
    result = report['result']
    click.echo(f"Mapping {report['mapping_id']} ({report['device_id']}): "
               f"{len(report['before'])} leader conflict(s) before, {len(report['after'])} after "
               f"({result.iterations} evaluations in {result.elapsed:.1f} s).")
    columns = ', '.join(f"x {c['x']:.0f} (width {c['width']:.0f})" for c in result.details['columns'])
    click.echo(f'Columns: {columns}; rows {result.details["columns"][0]["top"]:.0f} to '
               f'{result.details["columns"][0]["bottom"]:.0f}.')
    click.echo('May change column: ' + (', '.join(result.details['flexible']) or 'none'))
    for conflict in report['after']:
        click.echo(f"  - {conflict['message']}")
    if not report['changed']:
        click.echo('The current arrangement is already the best found: nothing to save.')
    elif report['saved']:
        click.echo(f"Saved as a new draft (updated {report['saved']['updated_at']}). "
                   'Not published: review it in the editor first.')
    else:
        click.echo('Dry run: nothing saved.')


@click.command('command-popularity')
@with_appcontext
def command_popularity_command():
    """Share of public cards that bind each command (for the card pages).

    Writes configs/command_popularity.json, read by the card pages to list
    the commands most players bind and a card leaves unbound."""
    from flask import current_app
    from scripts import command_popularity

    configs_dir = current_app.config['CONFIGS_FOLDER']
    started = time.time()
    data = command_popularity.refresh(configs_dir)
    path = configs_dir / command_popularity.FILENAME
    popular = sum(1 for share in data['shares'].values()
                  if share >= command_popularity.THRESHOLD)
    click.echo(f"{data['cards']} public cards read in {time.time() - started:.1f} s; "
               f"{popular} commands bound on {command_popularity.THRESHOLD:.0%} of them or more. "
               f"Saved to {path}.")


@click.command('unknown-report')
@click.option('--send', is_flag=True, help='Also send the summary to the Discord webhook.')
@with_appcontext
def unknown_report_command(send):
    """Compare the pending unknown controllers with the supported ones, by usage.

    Writes configs/unknown_report.json, shown on /admin/controllers. The scheduler
    does it every Monday and sends the summary to Discord."""
    from flask import current_app
    from scripts import unknown_report

    configs_dir = current_app.config['CONFIGS_FOLDER']
    previous = unknown_report.load(configs_dir)
    data = unknown_report.refresh(configs_dir)
    since = previous['generated_at'].replace('T', ' ')[:19] if previous else None
    from scripts.models import Config
    text = unknown_report.summary(data, Config.webRoot(), since)
    click.echo(text)
    click.echo(f"\n{len(data['devices'])} IDs, {data['cards_read']} cards read in {data['seconds']} s.")
    if send:
        from admin.backup import DiscordNotifier
        sent = DiscordNotifier.from_settings().send_notification(
            'Unknown controllers: weekly report', text, success=True)
        click.echo('Sent to Discord.' if sent else 'Not sent (no webhook or send failed).')


@click.command('card-search-index')
@with_appcontext
def card_search_command():
    """Build the index of /search: profile of every public card, embeddings of the new texts.

    Needs OPENROUTER_API_KEY for the embeddings; without it the cards are indexed
    for the lexical branch only. The scheduler does it once a day."""
    from flask import current_app
    from scripts import card_search

    result = card_search.build(current_app.config['CONFIGS_FOLDER'])
    click.echo(f"{result['cards']} cards indexed, {result['embedded']} texts embedded.")
    if result['error']:
        click.echo(f"Embedding stopped: {result['error']}")

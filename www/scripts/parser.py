#!/usr/bin/env python3
"""
EDRefCard Parser Module

This module contains functions for parsing Elite: Dangerous bindings files
and form data.
"""

import html
from collections import OrderedDict

from lxml import etree

from .utils import logError
from .mapping_runtime import mapping_software_warning

# Import data files
try:
    from .bindingsData import supportedDevices
except ImportError:  # pragma: no cover
    from bindingsData import supportedDevices

try:
    from .controlsData import controls
except ImportError:  # pragma: no cover
    from controlsData import controls


# Display group form field to name mapping
DISPLAY_GROUP_FIELDS = {
    'showgalaxymap': 'Galaxy map',
    'showheadlook': 'Head look',
    'showsrv': 'SRV',
    'showscanners': 'Scanners',
    'showship': 'Ship',
    'showui': 'UI',
    'showfighter': 'Fighter',
    'showonfoot': 'OnFoot',
    'showmulticrew': 'Multicrew',
    'showcamera': 'Camera',
    'showsettlement': 'Settlement',
    'showcommandercreator': 'Holo-Me',
    'showmisc': 'Misc',
}

# Every display group, for callers without a form (API, batch import).
# Single source of truth: hand-written copies drifted ('On Foot' instead of
# 'OnFoot', 'Settlement' forgotten) and silently dropped those bindings.
ALL_DISPLAY_GROUPS = tuple(DISPLAY_GROUP_FIELDS.values())


# VKB S-TECS family. In "virtual controllers" mode the firmware splits the
# throttle into devices of 32 buttons sharing one product id: the game sees
# them as DeviceIndex 0, 1, 2... and numbers each from Joy_1. Virtual
# controller n carries physical buttons 32(n-1)+1 to 32n, which matches the
# single-device numbering (the old VC1/VC2 templates of the Standard list
# VC2 Joy_1..26 as Radio, A1, A2, C1, B1-B5, SW1, SW2, TGL, EN1, EN2, lever,
# i.e. buttons 33 to 58). The game does not always enumerate them in order:
# the first virtual controller is the one carrying the axes.
VIRTUAL_CONTROLLER_DEVICES = frozenset({
    '231D012B', '231D012C', '231D012D', '231D012E',
    '231D0136', '231D0137', '231D0138', '231D0139',
})
VIRTUAL_CONTROLLER_SIZE = 32


def _lastButtons():
    """Highest button number of each published controller mapping, by device id.
    Empty when the database is not available (standalone tools, unit tests)."""
    import json
    import re
    try:
        from . import database
        rows = database.get_published_controller_mappings()
    except Exception:
        return {}
    last = {}
    for row in rows:
        try:
            mapping = json.loads(row['mapping_json'])
        except Exception:
            continue
        numbers = [int(m.group(1)) for box in mapping.get('boxes') or []
                   for r in box.get('rows') or []
                   for m in [re.fullmatch(r'Joy_(\d+)', r.get('joy') or '')] if m]
        if not numbers:
            continue
        for device in mapping.get('device_ids') or [row.get('device_id')]:
            if device:
                last[str(device).upper()] = max(numbers)
    return last


def _mergeVirtualControllers(tree, lastButtons=None):
    """Rewrite S-TECS virtual-controller bindings onto DeviceIndex 0 with the
    physical button numbers, so one card shows the whole throttle.

    Bindings and modifiers are rewritten alike. Indexes below the first
    virtual controller (leftovers from another session) keep their numbers.
    The game may also give the same virtual controller another index in a
    later session: an index whose buttons would land past the last button of
    the hardware (lastButtons, by device id) is taken as the highest lower
    virtual controller where they all fit.
    """
    import re
    lastButtons = lastButtons or {}
    elements = [e for e in tree.iter()
                if isinstance(e.tag, str)
                and (e.get('Device') or '').upper() in VIRTUAL_CONTROLLER_DEVICES]
    by_device = {}
    for e in elements:
        try:
            index = int(e.get('DeviceIndex') or 0)
        except ValueError:
            continue
        by_device.setdefault(e.get('Device'), []).append((e, index))
    for device, items in by_device.items():
        if not any(index > 0 for _e, index in items):
            continue
        axes = {}
        for e, index in items:
            key = e.get('Key') or ''
            if 'Axis' in key:
                axes.setdefault(index, set()).add(re.sub(r'^(Neg_|Pos_)', '', key))
        # First virtual controller = the index with the most axes (lowest on a tie).
        first = min(axes, key=lambda i: (-len(axes[i]), i)) if axes else 0
        buttons = {}
        for e, index in items:
            match = re.fullmatch(r'(Neg_|Pos_)?Joy_(\d+)', e.get('Key') or '')
            if match and int(match.group(2)) <= VIRTUAL_CONTROLLER_SIZE:
                buttons.setdefault(index, []).append((e, match.group(1) or '', int(match.group(2))))
        last = lastButtons.get(device.upper())
        for index, slots in buttons.items():
            if index <= first:
                continue
            rank = index - first
            if last:
                highest = max(k for _e, _p, k in slots)
                fits = [n for n in range(rank, 0, -1)
                        if VIRTUAL_CONTROLLER_SIZE * n + highest <= last]
                rank = fits[0] if fits else rank
            for e, prefix, k in slots:
                e.set('Key', f'{prefix}Joy_{k + VIRTUAL_CONTROLLER_SIZE * rank}')
        for e, index in items:
            if index != 0:
                e.set('DeviceIndex', '0')


def parseFormData(form_data):
    """Parse form data from Flask request.form (dict-like object).
    
    This is a Flask-compatible version that works with dict-like objects.
    
    Args:
        form_data: A dict-like object (e.g., Flask's request.form)
    
    Returns:
        List of display groups to show
    """
    displayGroups = []
    for field, group in DISPLAY_GROUP_FIELDS.items():
        if form_data.get(field):
            displayGroups.append(group)
    return displayGroups


def parseBindings(runId, xml, displayGroups, errors):
    """Parse an Elite: Dangerous bindings XML file.
    
    This is the main parsing function that extracts controller bindings
    from the game's .binds XML format.
    
    Args:
        runId: Configuration run identifier
        xml: XML string content of the binds file
        displayGroups: List of groups to include in output
        errors: Errors object to populate with any errors
    
    Returns:
        Tuple of (physicalKeys, modifiers, devices)
    """
    try:
        from .bindingsData import apply_legacy_device_aliases
        from . import database
        apply_legacy_device_aliases(database.list_legacy_device_aliases())
    except Exception:
        # Parsing remains available in standalone tools and unit tests before
        # the application database has been initialized.
        pass

    parser = etree.XMLParser(encoding='utf-8', resolve_entities=False)
    
    try:
        tree = etree.fromstring(bytes(xml, 'utf-8'), parser=parser)
    except SyntaxError as e:
        errors.errors = '''<h3>There was a problem parsing the file you supplied.</h3>
        <p>%s.</p>
        <p>Possibly you submitted the wrong file, or hand-edited it and made a mistake.</p>''' % html.escape(str(e), quote=True)
        xml = '<root></root>'
        tree = etree.fromstring(bytes(xml, 'utf-8'), parser=parser)
    
    physicalKeys = {}
    modifiers = {}
    hotasModifierNum = 1
    keyboardModifierNum = 101
    devices = {}

    # Device detection
    hasT16000MThrottle = len(tree.findall(".//*[@Device='T16000MTHROTTLE']")) > 0
    
    # VPC MongoosT-50CM3 Throttle 32 Button mode detection
    vpcCM3Throttle32buttonmode = False
    if len(tree.findall(".//*[@Device='33448197']")) > 0:
        vpcCM3Throttle32buttonmode = len(tree.findall(".//*[@DeviceIndex='2']")) > 0
    if len(tree.findall(".//*[@Device='33440197']")) > 0:
        vpcCM3Throttle32buttonmode = len(tree.findall(".//*[@DeviceIndex='1']")) > 0
        
    cm3Split = _cm3SplitDevices(tree)

    _mergeVirtualControllers(tree, _lastButtons())

    xmlBindings = (tree.findall(".//Binding") +
                   tree.findall(".//Primary") + 
                   tree.findall(".//Secondary"))
    
    for xmlBinding in xmlBindings:
        controlName = xmlBinding.getparent().tag

        hasHoldModifier = xmlBinding.find("Hold") is not None

        device = xmlBinding.get('Device')
        if not device or device == '{NoDevice}' or not xmlBinding.get('Key'):
            continue

        # Device rewrites for specific hardware configurations
        if device == 'T16000M' and hasT16000MThrottle:
            device = 'T16000MFCS'

        deviceIndex = xmlBinding.get('DeviceIndex', 0)

        # VPC MongoosT-50CM3 Throttle 32 button split mode rewrites
        device, deviceIndex = _rewriteVPCDevice(
            device, deviceIndex, vpcCM3Throttle32buttonmode
        )
        split = cm3Split.get(device, {}).get(str(deviceIndex))
        if split:
            device, deviceIndex = split, '0'

        key = xmlBinding.get('Key')
        device = _gamepadDevice(device, deviceIndex, key)

        # Remove Neg_ and Pos_ prefixes for digital buttons on analogue devices
        if key is not None:
            if key.startswith('Neg_'):
                key = key.replace('Neg_', '', 1)
            if key.startswith('Pos_'):
                key = key.replace('Pos_', '', 1)

        def modifierSortKey(modifierInfo):
            modifierDevice = _gamepadDevice(modifierInfo.get('Device'),
                                            modifierInfo.get('DeviceIndex', 0),
                                            modifierInfo.get('Key'))
            if modifierDevice == 'T16000M' and hasT16000MThrottle:
                modifierDevice = 'T16000MFCS'
            return '%s::%s::%s' % (
                modifierDevice, 
                modifierInfo.get('DeviceIndex', 0), 
                modifierInfo.get('Key')
            )

        # Use a fake modifier for hold button actions
        if hasHoldModifier:
            xmlBinding.append(etree.Element(
                'Modifier',
                Device=str(device), DeviceIndex=str(deviceIndex), Key='HOLD'
            ))
            
        modifiersInfo = sorted(xmlBinding.findall('Modifier'), key=modifierSortKey)
        modifiersKey = 'Unmodified'

        if modifiersInfo:
            modifiersKey = '/'.join(modifierSortKey(m) for m in modifiersInfo)
            
            # See if we already have the modifier
            keyModifiers = modifiers.setdefault(modifiersKey, [])
            foundKeyModifier = any(
                km.get('ModifierKey') == modifiersKey for km in keyModifiers
            )
            
            if not foundKeyModifier:
                # Create individual modifiers
                for modifierInfo in modifiersInfo:
                    modifier = {'ModifierKey': modifiersKey}
                    modifierDevice = _gamepadDevice(modifierInfo.get('Device'),
                                                    modifierInfo.get('DeviceIndex', 0),
                                                    modifierInfo.get('Key'))
                    
                    if modifierDevice == 'T16000M' and hasT16000MThrottle:
                        modifierDevice = 'T16000MFCS'
                    
                    modifier['Number'] = (keyboardModifierNum 
                                          if modifierDevice == 'Keyboard' 
                                          else hotasModifierNum)
                    modifier['Device'] = modifierDevice
                    modifier['DeviceIndex'] = modifierInfo.get('DeviceIndex', 0)
                    modifier['Key'] = modifierInfo.get('Key')
                    
                    modifierKey = '%s::%s::%s' % (
                        modifierDevice, 
                        modifierInfo.get('DeviceIndex', 0), 
                        modifierInfo.get('Key')
                    )
                    modifiers.setdefault(modifierKey, []).append(modifier)
                
                # Add composite modifier if multiple modifiers
                if '/' in modifiersKey:
                    modifier = {
                        'ModifierKey': modifiersKey,
                        'Number': (keyboardModifierNum 
                                   if modifierInfo.get('Device') == 'Keyboard' 
                                   else hotasModifierNum)
                    }
                    keyModifiers.append(modifier)
                
                # Increment modifier numbers
                if modifierInfo.get('Device') == 'Keyboard':
                    keyboardModifierNum += 1
                else:
                    hotasModifierNum += 1
        
        # Get control info
        control = controls.get(controlName)
        if control is None:
            logError('%s: No control for %s\n' % (runId, controlName))
            control = {
                'Group': 'General',
                'Name': controlName,
                'Order': 999,
                'HideIfSameAs': [],
                'Type': 'Digital'
            }
        
        if control['Group'] not in displayGroups:
            continue

        itemKey = '%s::%s::%s' % (device, deviceIndex, key)
        deviceKey = '%s::%s' % (device, deviceIndex)
        
        # Find the supported device
        thisDevice = None
        for supportedDevice in supportedDevices.values():
            if deviceKey in supportedDevice['HandledDevices']:
                thisDevice = supportedDevice
                break
            if device in supportedDevice['HandledDevices']:
                thisDevice = supportedDevice
                break
        
        devices[deviceKey] = thisDevice
        
        # Create or update physical key entry
        physicalKey = physicalKeys.get(itemKey)
        if physicalKey is None:
            physicalKey = {
                'Device': device,
                'DeviceIndex': deviceIndex,
                'BaseKey': xmlBinding.get('Key'),
                'Key': key,
                'Binds': {}
            }
            physicalKeys[itemKey] = physicalKey
        
        # Create or update bind entry
        bind = physicalKey['Binds'].setdefault(modifiersKey, {'Controls': OrderedDict()})
        # Legacy cards aggregate half-axis actions. Retain each action's original
        # input so data-driven rows can distinguish opposite directions.
        bind['Controls'][controlName] = {**control, 'InputKey': xmlBinding.get('Key')}

    errors.deviceWarnings = mapping_software_warning(devices)
    return (physicalKeys, modifiers, devices)


def _gamepadDevice(device, deviceIndex, key):
    """Draw an unknown pad in Xbox mode on the generic gamepad card.

    Elite writes XInput pads as GamePad_* keys under the pad's own hardware ID
    (8BitDo, GameSir, newer Microsoft pads...). The layout is the Xbox one
    whatever the ID, so a device no template handles is renamed 'GamePad'.
    Pads that have their own card (Xbox Elite, Steam...) keep it.
    """
    bare = key or ''
    for prefix in ('Neg_', 'Pos_'):
        if bare.startswith(prefix):
            bare = bare[len(prefix):]
    if not bare.startswith('GamePad_') or device == 'GamePad':
        return device
    deviceKey = '%s::%s' % (device, deviceIndex)
    for supportedDevice in supportedDevices.values():
        handled = supportedDevice['HandledDevices']
        if device in handled or deviceKey in handled:
            return device
    return 'GamePad'


# MongoosT-50CM3 throttles whose firmware reports these IDs (December 2026).
# In 32-button mode the throttle shows up as several game controllers under the
# same ID, one per DeviceIndex.
CM3_SPLIT_IDS = ('33448194', '33440194')
_CM3_SPLIT_PARTS = ('VPC-MongoosT-50CM3-Throttle-32B0', 'VPC-MongoosT-50CM3-Throttle-32B1',
                    'VPC-MongoosT-50CM3-Throttle-32B2')


def _cm3SplitDevices(tree):
    """{device: {DeviceIndex: split part}} for the CM3 throttles bound under
    several indexes (32-button mode). The part that carries the axes is 32B1,
    as on the split templates; the other indexes take 32B0 then 32B2 in
    order. Without axes to go by, indexes map in order. A throttle bound under
    one index only (128-button mode) is left to the standard card."""
    result = {}
    for device in CM3_SPLIT_IDS:
        indexes, withAxes = set(), set()
        for element in tree.iter():
            if not isinstance(element.tag, str) or element.get('Device') != device:
                continue
            try:
                index = int(element.get('DeviceIndex') or 0)
            except ValueError:
                continue
            indexes.add(index)
            if 'Axis' in (element.get('Key') or ''):
                withAxes.add(index)
        if len(indexes) < 2:
            continue
        ordered = sorted(indexes)
        if len(withAxes) == 1:
            axes = withAxes.pop()
            others = [i for i in ordered if i != axes]
            ordered = others[:1] + [axes] + others[1:]
        result[device] = {str(index): part for index, part in zip(ordered, _CM3_SPLIT_PARTS)}
    return result


def _rewriteVPCDevice(device, deviceIndex, vpcCM3Throttle32buttonmode):
    """Rewrite VPC MongoosT-50CM3 device IDs based on configuration.
    
    Args:
        device: Original device ID
        deviceIndex: Original device index
        vpcCM3Throttle32buttonmode: Whether 32-button mode is detected
    
    Returns:
        Tuple of (device, deviceIndex) with any rewrites applied
    """
    if device == "33448197" and vpcCM3Throttle32buttonmode:
        if deviceIndex == "0":
            device = "VPC-MongoosT-50CM3-Throttle-32B0"
        elif deviceIndex == "1":
            device = "VPC-MongoosT-50CM3-Throttle-32B1"
            deviceIndex = "0"
        elif deviceIndex == "2":
            device = "VPC-MongoosT-50CM3-Throttle-32B2"
            deviceIndex = "0"

    if device == "33448198":
        if deviceIndex == "0":
            device = "VPC-MongoosT-50CM3-Throttle-32B-NS0"
        elif deviceIndex == "1":
            device = "VPC-MongoosT-50CM3-Throttle-32B-NS1"
            deviceIndex = "0"

    if device == "33440197" and vpcCM3Throttle32buttonmode:
        if deviceIndex == "0":
            device = "VPC-MongoosT-50CM3-Throttle-32B1"
        elif deviceIndex == "1":
            device = "VPC-MongoosT-50CM3-Throttle-32B0"
            deviceIndex = "0"
        elif deviceIndex == "2":
            device = "VPC-MongoosT-50CM3-Throttle-32B2"
            deviceIndex = "0"

    return device, deviceIndex


def isRedundantSpecialisation(control, bind):
    """Check if a binding is a redundant specialisation.
    
    Some controls are more specific versions of others (e.g., 
    'GalMap Pitch Up' vs 'Pitch Up'). If both are bound to the 
    same key, we can hide the more specific one.
    
    Args:
        control: Control dictionary with 'HideIfSameAs' list
        bind: Bind dictionary with 'Controls' ordered dict
    
    Returns:
        True if this is a redundant specialisation, False otherwise
    """
    moreGeneralControls = control.get('HideIfSameAs', [])
    if len(moreGeneralControls) == 0:
        return False
    
    for moreGeneralMatch in bind.get('Controls').keys():
        if moreGeneralMatch in moreGeneralControls:
            return True
    
    return False

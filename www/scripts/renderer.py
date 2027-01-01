#!/usr/bin/env python3
"""
EDRefCard Renderer Module

This module contains functions for generating reference card images
using the Wand/ImageMagick library.
"""

import math
import re
import copy
from collections import OrderedDict

try:
    from wand.drawing import Drawing
    from wand.image import Image
    from wand.font import Font
    from wand.color import Color
except ImportError as e:
    # Log the error but don't fail immediately to allow app to start
    print(f"Warning: Failed to import wand (ImageMagick): {e}")
    Drawing = None
    Image = None
    Font = None
    Color = None

from .models import Config
from . import card_language
from .utils import getFontPath, transKey, logError
from .mapping_runtime import matches_input, normalize_input

# Looked at before res/ for a card background (keyboard.jpg...), for a site
# built on this one: folders, or functions name -> path or None (screfcard:
# sc/titles.py, the backgrounds without "Elite: Dangerous" in their title).
TEMPLATE_OVERRIDES: list = []

# Game named on every card, before its address ("Star Citizen · https://...");
# None: the address alone. A player who prints cards for two games tells them apart.
CARD_GAME_LABEL = None
# The game the titles baked into the res/ templates already name ("Elite: Dangerous
# XBox Controller Bindings"): a card drawn on such a template gets the address alone
# when the site's game is that one, instead of naming it twice.
TEMPLATE_TITLE_GAME = 'Elite: Dangerous'


def cardUrlLine(url, baked_title=False):
    """The address line of a card, with the game's name when the site sets one.
    baked_title: the card's template prints its own title (legacy and keyboard cards)."""
    if not CARD_GAME_LABEL or (baked_title and CARD_GAME_LABEL == TEMPLATE_TITLE_GAME):
        return url
    return f'{CARD_GAME_LABEL} \u00b7 {url}'


# Groups and categories listed in the legend of the visual keyboard; None:
# every one the renderer knows (a site built on this one shows its own).
LEGEND_GROUPS = None
LEGEND_CATEGORIES = None


def _template_override(name):
    """Path of a background given by TEMPLATE_OVERRIDES, None otherwise."""
    from pathlib import Path as _Path
    for entry in TEMPLATE_OVERRIDES:
        if callable(entry):
            try:
                found = entry(name)
            except Exception as e:  # a broken override must not stop the card
                logError(f'template override failed for {name}: {e}\n')
                found = None
            if found:
                return str(found)
            continue
        candidate = _Path(entry) / name
        if candidate.is_file():
            return str(candidate)
    return None


# Import data files
try:
    from .bindingsData import supportedDevices, hotasDetails, extraBoxes
except ImportError:  # pragma: no cover
    from bindingsData import supportedDevices, hotasDetails, extraBoxes

# Import styles (lazy to avoid circular imports)
_styles_initialized = False
groupStyles = None
categoryStyles = None
ModifierStyles = None


def _init_styles():
    """Lazily initialize styles to avoid circular imports."""
    global _styles_initialized, groupStyles, categoryStyles, ModifierStyles
    if not _styles_initialized:
        try:
            from .styles import groupStyles as gs, categoryStyles as cs, ModifierStyles as ms
        except ImportError:
            from styles import groupStyles as gs, categoryStyles as cs, ModifierStyles as ms
        groupStyles = gs
        categoryStyles = cs
        ModifierStyles = ms
        _styles_initialized = True


# Templates whose default top-left URL spot is occupied by artwork and need the URL
# elsewhere. The mirrored left-handed TCA sidestick has a wide central box that sits
# under the default position, so the URL goes to the clear bottom-left instead.
_URL_POSITION_OVERRIDES = {
    'tca-left': (30, 2110),
}


def writeUrlToDrawing(config, drawing, public, source=None, baked_title=False):
    """Write the reference card URL to the image.

    Args:
        config: Config object
        drawing: Wand Drawing context
        public: Whether this is a public reference card
        source: Template name, used to look up a per-template URL position override
        baked_title: the template prints the card's title (see cardUrlLine)
    """
    url = config.refcardURL() if public else Config.webRoot()
    x, y = _URL_POSITION_OVERRIDES.get(source, (23, 252))
    drawing.push()
    drawing.font = getFontPath('SemiBold', 'Normal')
    drawing.font_size = 36
    drawing.text(x=x, y=y, body=cardUrlLine(url, baked_title))
    drawing.pop()


def createKeyboardImage(physicalKeys, modifiers, source, imageDevices, 
                        biggestFontSize, displayGroups, runId, public):
    """Create a keyboard reference card image.
    
    Args:
        physicalKeys: Dictionary of physical key bindings
        modifiers: Dictionary of modifier key bindings
        source: Template image name
        imageDevices: List of device names to include
        biggestFontSize: Maximum font size to use
        displayGroups: List of control groups to display
        runId: Configuration run identifier
        public: Whether this is a public configuration
    
    Returns:
        True if image was created successfully
    """
    if Drawing is None:
        raise RuntimeError("Image generation library (ImageMagick/Wand) is not installed or failed to load.")
        
    _init_styles()
    # a Config (possibly for a card language, see Config.forCardLanguage) or an id
    config = runId if isinstance(runId, Config) else Config(runId)
    filePath = config.pathWithNameAndSuffix(source, '.jpg')

    # Check if already exists
    if filePath.exists():
        return True
    
    with Image(filename=_template_override(source + '.jpg') or '../res/' + source + '.jpg') as sourceImg:
        with Drawing() as context:
            # Font defaults
            context.font = getFontPath('Regular', 'Normal')
            context.text_antialias = True
            context.font_style = 'normal'
            context.stroke_width = 1
            context.fill_opacity = 1
            context.fill_color = Color('Black')

            # Add URL to title
            writeUrlToDrawing(config, context, public, source, baked_title=True)

            # Organize outputs by group
            outputs = {group: {} for group in displayGroups}

            # Find bindings and order them
            for _physicalKeySpec, physicalKey in physicalKeys.items():
                itemDevice = physicalKey.get('Device')
                itemKey = physicalKey.get('Key')

                if itemDevice not in imageDevices:
                    continue

                for modifier, bind in physicalKey.get('Binds').items():
                    for _controlKey, control in bind.get('Controls').items():
                        bindInfo = {
                            'Control': control,
                            'Key': itemKey,
                            'Modifiers': []
                        }

                        if modifier != 'Unmodified':
                            for _modifierKey, modifierControls in modifiers.items():
                                for modifierControl in modifierControls:
                                    if (modifierControl.get('ModifierKey') == modifier 
                                            and modifierControl.get('Key') is not None):
                                        bindInfo['Modifiers'].append(modifierControl.get('Key'))

                        # A command can sit on several keys, and two commands can
                        # share a label: each key keeps its line
                        line = (control['Name'], itemKey, tuple(bindInfo['Modifiers']))
                        outputs[control['Group']][line] = bindInfo

            # Everything to write, in order: (text, is_title, surround, newLine)
            entries = []
            for displayGroup in displayGroups:
                if not outputs[displayGroup]:
                    continue

                entries.append((card_language.group(displayGroup), True, False, True))

                orderedOutputs = OrderedDict(
                    sorted(outputs[displayGroup].items(),
                           key=lambda x: x[1].get('Control').get('Order'))
                )
                for _bindKey, bind in orderedOutputs.items():
                    for modifier in bind.get('Modifiers', []):
                        entries.append((card_language.key(transKey(modifier)), False, True, False))
                    entries.append((card_language.key(transKey(bind.get('Key'))), False, True, False))
                    entries.append((card_language.label(bind.get('Control')), False, False, True))

            with Drawing() as measure:
                fontSize = _fitKeyboardFontSize(measure, sourceImg, entries, biggestFontSize)
            (font, groupTitleFont) = _keyboardFonts(fontSize)
            context.stroke_width = 1
            context.stroke_color = Color('Black')
            context.fill_opacity = 0

            screenState = _keyboardScreenState(fontSize / biggestFontSize)
            writeEntries(context, sourceImg, entries, screenState, font, groupTitleFont)

            context.draw(sourceImg)
            sourceImg.save(filename=str(filePath))
    
    return True


CARD_WIDTH = 3840
KEYBOARD_RIGHT_MARGIN = 40
KEYBOARD_MIN_FONT_SIZE = 16


def _keyboardScreenState(scale=1.0):
    return {
        'baseX': 60,
        'baseY': 320,
        'maxWidth': 0,
        'thisWidth': 0,
        'currentX': 60,
        'currentY': 320,
        'rightEdge': 0,
        'scale': scale,  # spacing between keys, lines and columns
    }


def _keyboardFonts(size):
    path = getFontPath('Regular', 'Normal')
    return (Font(path, antialias=True, size=size),
            Font(path, antialias=True, size=size * 2))


def _fitKeyboardFontSize(context, img, entries, biggestFontSize):
    """Largest font size, from biggestFontSize down, whose columns fit the card.

    The text keyboard card fills columns from left to right. With many keys
    bound (third-party tools bind almost every key) the last columns used to
    run past the right edge and were cut off (brammmers/edrefcard2#42), so
    the layout is measured first and shrinks until it fits. The spacing
    shrinks with the font (a uniform zoom out), otherwise the fixed gaps
    take most of the room at small sizes. A card that already fits is
    drawn exactly as before.
    """
    size = biggestFontSize
    while size > KEYBOARD_MIN_FONT_SIZE:
        (font, groupTitleFont) = _keyboardFonts(size)
        state = _keyboardScreenState(size / biggestFontSize)
        writeEntries(context, img, entries, state, font, groupTitleFont, draw=False)
        if state['rightEdge'] <= CARD_WIDTH - KEYBOARD_RIGHT_MARGIN:
            break
        size -= 1
    return size


_JOY_AXES = {
    'XAxis': 'X axis', 'YAxis': 'Y axis', 'ZAxis': 'Z axis',
    'RXAxis': 'X rotation', 'RYAxis': 'Y rotation', 'RZAxis': 'Z rotation',
    'UAxis': 'Slider 1', 'VAxis': 'Slider 2',
}


def inputLabel(key):
    """'Button 5', 'X axis', 'Hat 1 up' for a controller input (Joy_5, Joy_XAxis,
    Joy_POV1Up); keyboard keys as on the keyboard card."""
    if key is None:
        return ''
    if key.startswith('Text_'):          # already the label (a site's own inputs)
        return key[len('Text_'):]
    bare, sign = key, ''
    for prefix, mark in (('Neg_', ' -'), ('Pos_', ' +')):
        if bare.startswith(prefix):
            bare, sign = bare[len(prefix):], mark
    if not bare.startswith('Joy_'):
        return transKey(key)
    rest = bare[4:]
    if rest.isdigit():
        return f'Button {rest}{sign}'
    if rest in _JOY_AXES:
        return _JOY_AXES[rest] + sign
    match = re.fullmatch(r'POV(\d+)(Up|Down|Left|Right)', rest)
    if match:
        return f'Hat {match.group(1)} {match.group(2).lower()}{sign}'
    return rest + sign


def deviceListEntries(physicalKeys, modifiers, device, deviceIndex, displayGroups):
    """What a list card writes, in order: (text, is_title, surround, newLine)."""
    rows: dict = {group: [] for group in displayGroups}
    for physicalKey in physicalKeys.values():
        if physicalKey.get('Device') != device or str(physicalKey.get('DeviceIndex')) != str(deviceIndex):
            continue
        for modifier, bind in physicalKey.get('Binds').items():
            held = []
            if modifier != 'Unmodified':
                for modifierControls in modifiers.values():
                    for modifierControl in modifierControls:
                        if modifierControl.get('ModifierKey') == modifier and modifierControl.get('Key') is not None:
                            held.append(modifierControl.get('Key'))
            for control in bind.get('Controls').values():
                if control['Group'] in rows:
                    rows[control['Group']].append((control.get('Order', 999), inputLabel(physicalKey.get('Key')),
                                                   held, control))
    if not any(rows.values()):
        return []

    entries = []
    for group in displayGroups:
        if not rows[group]:
            continue
        entries.append((card_language.group(group), True, False, True))
        for _, label, held, control in sorted(rows[group], key=lambda row: (row[0], row[1])):
            for key in held:
                entries.append((inputLabel(key), False, True, False))
            entries.append((label, False, True, False))
            entries.append((card_language.label(control), False, False, True))
    return entries


def createDeviceListImage(physicalKeys, modifiers, device, deviceIndex, title, name,
                          displayGroups, config, public, biggestFontSize=40):
    """A card listing the bindings of one controller that no card draws.

    For a controller without a photo card or a template (an unknown stick,
    a vJoy device): its title, then each group with its inputs and actions,
    laid out in columns like the text keyboard card. One line for each
    action and input, so an action bound to two buttons shows both.
    Returns True when the card exists, False when the controller has no
    binding in the chosen groups.
    """
    if Drawing is None:
        raise RuntimeError("Image generation library (ImageMagick/Wand) is not installed or failed to load.")
    _init_styles()
    filePath = config.pathWithNameAndSuffix(name, '.jpg')
    if filePath.exists():
        return True

    entries = deviceListEntries(physicalKeys, modifiers, device, deviceIndex, displayGroups)
    if not entries:
        return False

    with Image(width=CARD_WIDTH, height=2160, background=Color('White')) as sourceImg:
        with Drawing() as context:
            context.text_antialias = True
            context.fill_opacity = 1
            context.fill_color = Color('Black')
            context.font = getFontPath('SemiBold', 'Normal')
            context.font_size = 140
            context.text(x=32, y=170, body=title)
            context.font = getFontPath('Regular', 'Normal')
            context.font_style = 'normal'
            context.stroke_width = 1
            writeUrlToDrawing(config, context, public)

            with Drawing() as measure:
                fontSize = _fitKeyboardFontSize(measure, sourceImg, entries, biggestFontSize)
            (font, groupTitleFont) = _keyboardFonts(fontSize)
            context.stroke_color = Color('Black')
            context.fill_opacity = 0
            screenState = _keyboardScreenState(fontSize / biggestFontSize)
            writeEntries(context, sourceImg, entries, screenState, font, groupTitleFont)
            context.draw(sourceImg)
            sourceImg.save(filename=str(filePath))
    _cropToContent(filePath)
    return True


LIST_CARD_MIN_HEIGHT = 720      # a short list keeps a printable strip, not a sliver
LIST_CARD_MARGIN = 80


def _cropToContent(filePath):
    """Cut a list card below its last line: one binding no longer takes a whole page."""
    try:
        from PIL import Image as PILImage, ImageOps
        with PILImage.open(filePath) as img:
            box = ImageOps.invert(img.convert('L')).point(lambda v: 255 if v > 40 else 0).getbbox()
            if not box:
                return
            height = min(img.height, max(LIST_CARD_MIN_HEIGHT, box[3] + LIST_CARD_MARGIN))
            if height < img.height:
                img.crop((0, 0, img.width, height)).save(filePath, quality=92)
    except Exception as e:
        logError(f'list card not cropped ({filePath}): {e}\n')


def appendKeyboardImage(createdImages, physicalKeys, modifiers, displayGroups, runId, public):
    """Create and append a keyboard image to the list of created images.
    
    Args:
        createdImages: List to append created image name to
        physicalKeys: Dictionary of physical key bindings
        modifiers: Dictionary of modifier bindings
        displayGroups: List of control groups to display
        runId: Configuration run identifier
        public: Whether this is a public configuration
    """
    def countKeyboardItems(physicalKeys):
        keyboardItems = 0
        for physicalKey in physicalKeys.values():
            if physicalKey.get('Device') == 'Keyboard':
                for bind in physicalKey.get('Binds').values():
                    keyboardItems += len(bind.get('Controls'))
        return keyboardItems
    
    def fontSizeForKeyBoardItems(physicalKeys):
        keyboardItems = countKeyboardItems(physicalKeys)
        if keyboardItems > 48:
            fontSize = 40 - int(((keyboardItems - 48) / 20) * 4)
            if fontSize < 24:
                fontSize = 24
        else:
            fontSize = 40
        return fontSize
    
    fontSize = fontSizeForKeyBoardItems(physicalKeys)
    createKeyboardImage(physicalKeys, modifiers, 'keyboard', ['Keyboard'], 
                        fontSize, displayGroups, runId, public)
    createdImages.append('Keyboard')


# ---------------------------------------------------------------------------
# Keyboard layout image – ported from clockbrain/edrefcard2 PR #39
# ---------------------------------------------------------------------------

def _prepareCapList(physicalKeys, modifiers, styling, keyboardLayout):
    """Build a faceBandset mapping cap labels to their binding bands."""
    unmapped = []
    capReverseMap = {}
    for keyboardRow in keyboardLayout:
        for keyboardItem in keyboardRow:
            if isinstance(keyboardItem, dict):
                continue
            if isinstance(keyboardItem, list):
                lcaseKey = keyboardItem[1].casefold()
                capReverseMap[lcaseKey] = keyboardItem[0]
            else:
                lcaseKey = f'Key_{keyboardItem}'.casefold()
                capReverseMap[lcaseKey] = keyboardItem

    faceBandset = {}
    for _physicalKeySpec, physicalKey in physicalKeys.items():
        if physicalKey.get('Device') != 'Keyboard':
            continue
        itemKey = physicalKey.get('Key')
        if itemKey is None:
            continue
        cap = capReverseMap.get(itemKey.casefold())
        if cap is None and itemKey not in unmapped:
            unmapped.append(itemKey)
        binds = physicalKey.get('Binds', {}).items()
        if binds:
            faceBandset[cap] = {}
        for bindKey, controlList in binds:
            for controlTag, control in controlList.get('Controls', {}).items():
                entry = None
                if styling == 'Group':
                    entry = control.get('Group')
                elif styling == 'Category':
                    entry = control.get('Category')
                else:
                    # For 'None' and 'Modifier' modes, fall back to group colours
                    # so the visual keyboard always shows meaningful colours.
                    # Modifier strip colours still indicate which modifier is used.
                    entry = control.get('Group')
                bandIndex = f'{entry}::{controlTag}::{bindKey}'
                skip = False
                for sameAs in control.get('HideIfSameAs', []):
                    if f'{entry}::{sameAs}::{bindKey}' in faceBandset.get(cap, {}):
                        skip = True
                        break
                if not skip and bandIndex not in faceBandset.get(cap, {}):
                    color = 'White'
                    if styling == 'Category':
                        color = categoryStyles.get(entry, categoryStyles.get('General')).get('Color')
                    else:
                        # 'Group', 'Modifier', and 'None' all use group colours
                        color = groupStyles.get(entry, groupStyles.get('General')).get('Color')
                    stripColors = []
                    hold = False
                    if bindKey == 'Keyboard::0::HOLD':
                        hold = True
                    elif bindKey != 'Unmodified':
                        for modifier in modifiers.get(bindKey, []):
                            modColor = ModifierStyles.index(modifier.get('Number') - 101).get('Color')
                            stripColors.append(modColor)
                    faceBandset[cap][bandIndex] = {
                        'Label': card_language.label(control) or '',
                        'Color': color,
                        'StripColors': stripColors,
                        'Hold': hold,
                    }

    for _modifierKey, modifierControls in modifiers.items():
        for modifier in modifierControls:
            if modifier.get('Device') != 'Keyboard':
                continue
            itemKey = modifier.get('Key')
            if itemKey is None:
                continue
            cap = capReverseMap.get(itemKey.casefold())
            if cap is None and itemKey != 'HOLD' and itemKey not in unmapped:
                unmapped.append(itemKey)
            if faceBandset.get(cap) is None:
                faceBandset[cap] = {}
            bandIndex = f"Modifier::{modifier.get('Number')}::Modifier"
            color = ModifierStyles.index(modifier.get('Number') - 101).get('Color')
            faceBandset[cap][bandIndex] = {
                'Label': card_language.text('Modifier-%s') % (modifier.get('Number') - 100),
                'Color': color, 'StripColors': [], 'Hold': False,
            }

    return faceBandset, unmapped


def _balance_wrap(text, num_lines):
    """Wrap text across num_lines with balanced line lengths."""
    from itertools import combinations as _comb
    words = text.split()
    if num_lines <= 1 or len(words) <= 1:
        return text
    word_lengths = [len(w) for w in words]
    total_chars = sum(word_lengths)
    ideal_length = total_chars / num_lines
    best_score = float('inf')
    best_breaks = None
    for breaks in _comb(range(1, len(words)), num_lines - 1):
        segments = []
        start = 0
        for b in breaks:
            segments.append(word_lengths[start:b])
            start = b
        segments.append(word_lengths[start:])
        line_lengths = [sum(seg) + len(seg) - 1 for seg in segments]
        score = max(abs(line_len - ideal_length) for line_len in line_lengths)
        if score < best_score:
            best_score = score
            best_breaks = breaks
    result = []
    start = 0
    for b in best_breaks:
        result.append(' '.join(words[start:b]))
        start = b
    result.append(' '.join(words[start:]))
    return '\n'.join(result)


def _contrastColor(bg_color):
    """Return black or white depending on background luminance (WCAG formula).

    Args:
        bg_color: A Wand Color object

    Returns:
        A Wand Color object ('Black' or 'White')
    """
    try:
        r = bg_color.red
        g = bg_color.green
        b = bg_color.blue
        # Relative luminance (linearised sRGB)
        def _lin(c):
            return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
        lum = 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)
        return Color('White') if lum < 0.35 else Color('Black')
    except Exception:
        return Color('Black')

def _writeCenteredWrapableText(context, sourceImg, x, y, w, h, text):
    """Draw text centered and word-wrapped within a rectangle."""
    def _writeCentered(ctx, img, x, y, w, h, t):
        m = ctx.get_font_metrics(img, t, multiline=True)
        x2 = int(round(x + (w - m.text_width) / 2))
        y2 = int(round(y + (h - stdH) / 2 + m.ascender))
        ctx.text(x=x2, y=y2, body=t)

    # ImageMagick refuses to measure an empty line, and a space at the end of a
    # label used to make one: the whole card failed.
    text = ' '.join(text.split())
    if not text:
        return
    metrics = context.get_font_metrics(sourceImg, 'A', multiline=False)
    stdH = metrics.text_height
    maxLines = max(int(h / stdH), 1)
    spaces = text.count(' ')
    if spaces < maxLines:
        text = text.replace(' ', '\n', maxLines - 1)
    else:
        text = _balance_wrap(text, maxLines)
    lines = text.split('\n')
    y2 = y - stdH * (len(lines) - 1) / 2
    for line in lines:
        _writeCentered(context, sourceImg, x, y2, w, h, line)
        y2 += stdH


def _drawFaceBands(context, sourceImg, faceBands, faceX, faceWidth, faceTop, faceBottom):
    """Draw one horizontal colored band per binding on the key face."""
    bandTop = faceTop
    # Wand refuses a rectangle of zero or negative size: a narrow key holding
    # many bindings, or a binding with several modifiers (one strip each),
    # used to break the whole card (width must be positive, not -15).
    bandHeight = max(int((faceBottom - faceTop) / len(faceBands)), 3)
    for bandIndex, controlSet in faceBands.items():
        # modifier strips share the key face, leaving room for the label
        strips = len(controlSet['StripColors'])
        bandWidth = min(30, max((faceWidth - 20) // strips, 1)) if strips else 30
        context.stroke_color = Color('DarkGrey')
        context.stroke_width = 1
        bandInset = 0
        bindKey = '::'.join(bandIndex.split('::')[2:])
        if bindKey == 'Keyboard::0::HOLD':
            context.stroke_color = Color('Black')
            context.stroke_width = 6
        elif bindKey not in ('Unmodified', 'Modifier'):
            for bandColor in controlSet['StripColors']:
                context.fill_color = bandColor
                context.rectangle(int(faceX + bandInset), top=bandTop,
                                  width=bandWidth, height=bandHeight - 2, radius=5)
                bandInset += bandWidth

        context.fill_color = controlSet['Color']
        context.rectangle(int(faceX + bandInset), top=bandTop,
                          width=max(faceWidth - bandInset, 1), height=bandHeight - 2, radius=5)
        # Text should be drawn solid, without the border stroke from the rectangle
        context.stroke_color = Color('transparent')
        context.fill_color = _contrastColor(controlSet['Color'])
        _writeCenteredWrapableText(context, sourceImg, faceX, bandTop,
                                   faceWidth, bandHeight, controlSet['Label'])
        bandTop += bandHeight


def _drawKeyLabel(context, sourceImg, x, y, width, height, bottom, label):
    """Draw the physical key label (e.g. 'A', 'Tab') at the bottom of the key."""
    if label != '':
        context.push()
        context.stroke_color = Color('Black')
        context.stroke_width = 1
        context.fill_color = Color('Black')
        label = label.replace('\n', ' .. ')
        metrics = context.get_font_metrics(sourceImg, label, multiline=False)
        context.text(x=int(x + (width - metrics.text_width) / 2),
                     y=int(y + height - bottom) + 24, body=label)
        context.pop()


def _roundCorners(points, radius):
    """Round the corners of a 5-right-angle notched polygon (for ISO Enter)."""
    steps = 3
    step_rad = (math.pi / 2) / steps
    rounded = [points[0]]
    for i in range(1, 6):
        prev = points[i - 1]
        curr = points[i]
        if curr[0] > prev[0] and curr[1] == prev[1]:
            direction = math.pi / 2
            dx, dy = -1, 1
        elif curr[0] == prev[0] and curr[1] > prev[1]:
            direction = math.pi * 2
            dx, dy = -1, -1
        elif curr[0] < prev[0] and curr[1] == prev[1]:
            direction = math.pi * 1.5
            dx, dy = 1, -1
        else:
            direction = math.pi
            dx, dy = 1, 1
        cx = curr[0] + radius * dx
        cy = curr[1] + radius * dy
        for j in range(steps + 1):
            angle = direction - j * step_rad
            rounded.append((cx + radius * math.cos(angle),
                             cy - radius * math.sin(angle)))
    return rounded


def _drawKey(context, sourceImg, capConfig, capSpecial, cap, faceBands):
    """Draw a single keycap (rectangle or ISO polygon) with bands and label."""
    offsetX = int(capConfig['capWidth'] * capSpecial.get('x', 0))
    offsetY = int(capConfig['capHeight'] * capSpecial.get('y', 0))
    capConfig['x'] += offsetX
    capConfig['y'] += offsetY
    capWidth = int(capConfig['capWidth'] * capSpecial.get('w', 1))
    capHeight = int(capConfig['capHeight'] * capSpecial.get('h', 1))
    capRadius = capConfig['capRadius']
    capAdjustX = 0

    faceX = capConfig['x'] + capConfig['capSideInset']
    faceWidth = capWidth - (capConfig['capSideInset'] * 2)
    faceTop = int(capConfig['y'] + capConfig['capTopInset'])
    faceBottom = int(capConfig['y'] + capHeight - capConfig['capBottomInset'])

    context.stroke_color = Color('Black')
    context.stroke_width = 3
    context.fill_color = Color('Silver')
    context.fill_opacity = 1

    if any(k in capSpecial for k in ('x2', 'y2', 'w2', 'h2')):
        # ISO Enter — draw as a notched polygon
        ox2 = int(capConfig['capWidth'] * capSpecial.get('x2', 0))
        oy2 = int(capConfig['capHeight'] * capSpecial.get('y2', 0))
        cw2 = int(capConfig['capWidth'] * capSpecial.get('w2', 1))
        ch2 = int(capConfig['capHeight'] * capSpecial.get('h2', 1))
        points = []
        if capSpecial.get('y2', 0) == 0:
            if capSpecial.get('x2', 0) < 0:
                points = [
                    (capConfig['x'], capConfig['y'] + ch2),
                    (capConfig['x'] + ox2, capConfig['y'] + ch2),
                    (capConfig['x'] + ox2, capConfig['y']),
                    (capConfig['x'] + capWidth, capConfig['y']),
                    (capConfig['x'] + capWidth, capConfig['y'] + capHeight),
                    (capConfig['x'], capConfig['y'] + capHeight),
                ]
                capAdjustX = -int(capConfig['capWidth'] * capSpecial.get('x', 0))
            else:
                points = [
                    (capConfig['x'] + capWidth, capConfig['y'] + ch2),
                    (capConfig['x'] + capWidth, capConfig['y'] + capHeight),
                    (capConfig['x'], capConfig['y'] + capHeight),
                    (capConfig['x'], capConfig['y']),
                    (capConfig['x'] + cw2, capConfig['y']),
                    (capConfig['x'] + cw2, capConfig['y'] + ch2),
                ]
            capWidth = cw2
        elif capSpecial.get('y2', 0) > 0:
            if capSpecial.get('x2', 0) < 0:
                points = [
                    (capConfig['x'], capConfig['y'] + oy2),
                    (capConfig['x'], capConfig['y']),
                    (capConfig['x'] + capWidth, capConfig['y']),
                    (capConfig['x'] + capWidth, capConfig['y'] + capHeight),
                    (capConfig['x'] + ox2, capConfig['y'] + capHeight),
                    (capConfig['x'] + ox2, capConfig['y'] + oy2),
                ]
            else:
                points = [
                    (capConfig['x'] + capWidth, capConfig['y'] + oy2),
                    (capConfig['x'] + cw2, capConfig['y'] + oy2),
                    (capConfig['x'] + cw2, capConfig['y'] + capHeight),
                    (capConfig['x'], capConfig['y'] + capHeight),
                    (capConfig['x'], capConfig['y']),
                    (capConfig['x'] + capWidth, capConfig['y']),
                ]
        context.polygon(_roundCorners(points, capRadius))
    else:
        context.rectangle(capConfig['x'], top=capConfig['y'],
                          width=capWidth, height=capHeight, radius=capRadius)

    label = cap.split('__')[0]
    context.font_size = capConfig['capFontSize']
    _drawKeyLabel(context, sourceImg, faceX, capConfig['y'],
                  width=faceWidth, height=capHeight,
                  bottom=capConfig['capBottomInset'], label=label)

    context.stroke_color = Color('Silver')
    context.stroke_width = 1
    context.fill_color = Color('White')
    if faceBands is None:
        context.rectangle(faceX, top=faceTop, width=faceWidth,
                          height=capHeight - (capConfig['capTopInset'] + capConfig['capBottomInset']),
                          radius=5)
    else:
        _drawFaceBands(context, sourceImg, faceBands, faceX, faceWidth, faceTop, faceBottom)

    capConfig['x'] += capAdjustX + capWidth


def _drawLegendEntry(context, sourceImg, label, color, strip_colors, hold, capConfig):
    """Draw a single legend entry using a fake face band."""
    bindKey = 'Keyboard::0::HOLD' if hold else ('Modified' if strip_colors else 'Unmodified')
    fakeBands = {
        f'Legend::Legend::{bindKey}': {
            'Label': label, 'Color': color,
            'StripColors': strip_colors, 'Hold': hold,
        }
    }
    _drawKey(context, sourceImg, capConfig, {}, '', fakeBands)


def _writeKeyboardLayout(context, sourceImg, physicalKeys, modifiers, styling, layout):
    """Iterate through the keyboard layout rows and draw each key."""
    try:
        from .keyboardLayouts import keyboardLayouts
    except ImportError:
        from keyboardLayouts import keyboardLayouts

    keyboardLayout = keyboardLayouts.get(layout)

    faceBandset, unmapped = _prepareCapList(physicalKeys, modifiers, styling, keyboardLayout)

    stdcapWidth = 165
    stdcapHeight = 220
    capConfig = {
        'x': 0, 'y': 0,
        'capWidth': stdcapWidth, 'capHeight': stdcapHeight,
        'capTopInset': 10, 'capBottomInset': 35,
        'capSideInset': 15, 'capRadius': 25,
        'capFontSize': 18,
    }
    keyboardX = 60
    keyboardY = 320

    context.font = getFontPath('Regular', 'Normal')
    context.text_antialias = True
    context.stroke_color = Color('Black')
    context.fill_color = Color('Black')
    context.fill_opacity = 1

    # Legend
    legendX = 60
    legendXStep = stdcapWidth * 1.5
    legendY = 1850
    legendYStep = 150
    context.font_size = 32
    context.text(x=legendX, y=legendY + 60, body=card_language.text('Legend'))
    legendX += legendXStep

    capConfig['capFontSize'] = 24
    if styling == 'Category':
        legendEntries = categoryStyles.items()
        shown = LEGEND_CATEGORIES
    else:
        # 'Group', 'Modifier', 'None' all use group colours in the visual keyboard
        legendEntries = groupStyles.items()
        shown = LEGEND_GROUPS
    if shown is not None:
        legendEntries = sorted(((label, style) for label, style in legendEntries if label in shown),
                               key=lambda entry: list(shown).index(entry[0]))

    capConfig['x'] = legendX
    capConfig['y'] = legendY
    capConfig['capWidth'] = int(stdcapWidth * 1.2)
    capConfig['capHeight'] = stdcapHeight // 2
    translate = card_language.category if styling == 'Category' else card_language.group
    for label, style in legendEntries:
        _drawLegendEntry(context, sourceImg, translate(label), style['Color'], [], False, capConfig)
        if (capConfig['x'] + capConfig['capWidth']) > 3800:
            capConfig['x'] = 60 + legendXStep
            capConfig['y'] += legendYStep

    modColor = ModifierStyles.index(0).get('Color')
    _drawLegendEntry(context, sourceImg, card_language.text('Modified'), 'White', [f'{modColor}'], False, capConfig)
    if (capConfig['x'] + capConfig['capWidth']) > 3800:
        capConfig['x'] = 60 + legendXStep
        capConfig['y'] += legendYStep
    _drawLegendEntry(context, sourceImg, card_language.text('Hold'), 'White', [], True, capConfig)

    # Draw keyboard rows
    capConfig['capWidth'] = stdcapWidth
    capConfig['capHeight'] = stdcapHeight
    capConfig['y'] = keyboardY
    capConfig['capFontSize'] = 18

    for keyboardRow in keyboardLayout:
        capConfig['x'] = keyboardX
        capSpecial = {}
        for keyboardItem in keyboardRow:
            if isinstance(keyboardItem, dict):
                capSpecial = keyboardItem
                continue
            cap = keyboardItem[0] if isinstance(keyboardItem, list) else keyboardItem
            faceBands = faceBandset.get(cap)
            _drawKey(context, sourceImg, capConfig, capSpecial, cap, faceBands)
            capSpecial = {}
        capConfig['y'] += stdcapHeight

    if unmapped:
        context.stroke_color = Color('Black')
        context.fill_color = Color('Black')
        context.font_size = 24
        context.text(x=50, y=2050, body=card_language.text('No keycaps for: ') + str(unmapped).replace('Key_', '')[1:-1])


def createKeyboardLayoutImage(physicalKeys, modifiers, layout, config, styling):
    """Create a visual keyboard layout image by drawing ANSI/ISO keys as keycaps.

    Ported from clockbrain/edrefcard2 PR #39.  Draws each key as a silver
    rounded rectangle with a coloured inset band for each binding.
    A legend is drawn at the bottom of the image.

    Args:
        physicalKeys: dict of physical key bindings from parseBindings
        modifiers: dict of modifier bindings from parseBindings
        layout: 'ANSI 104', 'ISO 105', or 'ЙЦУКЕН'
        config: Config object (for output path and URL)
        styling: 'None', 'Group', 'Category', or 'Modifier'

    Returns:
        True on success, None if layout not supported
    """
    if Drawing is None:
        raise RuntimeError("Image generation library (ImageMagick/Wand) is not installed.")

    try:
        from .keyboardLayouts import keyboardLayouts
    except ImportError:
        from keyboardLayouts import keyboardLayouts

    if layout not in keyboardLayouts:
        return None

    _init_styles()

    filePath = config.pathWithNameAndSuffix('keyboard-layout', '.jpg')
    if filePath.exists():
        return True

    # Find the template image (white background with title)
    from pathlib import Path as _Path
    override = _template_override('keyboard-layout.jpg')
    for candidate in ([_Path(override)] if override else []) + [
        _Path('../res/keyboard-layout.jpg'),
        _Path('res/keyboard-layout.jpg'),
        _Path('static/images/keyboard-layout.jpg'),
        _Path('/app/www/res/keyboard-layout.jpg'),
        _Path('/app/www/static/images/keyboard-layout.jpg'),
    ]:
        if candidate.exists():
            sourceImagePath = candidate
            break
    else:
        return None  # No template found

    with Image(filename=str(sourceImagePath)) as sourceImg:
        with Drawing() as context:
            context.font = getFontPath('Regular', 'Normal')
            context.text_antialias = True
            context.font_style = 'normal'
            context.stroke_width = 1
            context.fill_opacity = 1
            context.fill_color = Color('Black')

            # Write URL at top
            context.font_size = 36
            context.text(x=60, y=280, body=cardUrlLine(config.refcardURL(), baked_title=True))

            _writeKeyboardLayout(context, sourceImg, physicalKeys, modifiers, styling, layout)

            context.draw(sourceImg)
            sourceImg.save(filename=str(filePath))

    return True


def writeEntries(context, img, entries, screenState, font, groupTitleFont, draw=True):
    """Write the (text, isTitle, surround, newLine) entries of a text card in columns.

    A group title keeps its first line with it: when that line would not fit
    below the title, the title starts the next column instead of staying
    alone at the bottom of this one."""
    for i, (text, isTitle, surround, newLine) in enumerate(entries):
        keep = 0
        if isTitle and i + 1 < len(entries):
            context.font = font.path
            context.font_size = font.size
            following = context.get_font_metrics(img, entries[i + 1][0] or 'invalid', multiline=False)
            keep = int(following.text_height + round(32 * screenState.get('scale', 1.0)))
        writeText(context, img, text, screenState, groupTitleFont if isTitle else font,
                  surround, newLine, draw=draw, keepBelow=keep)


def writeText(context, img, text, screenState, font, surround, newLine, draw=True, keepBelow=0):
    """Write text to an image with wrapping support.

    Args:
        context: Wand Drawing context
        img: Wand Image
        text: Text to write
        screenState: Dictionary tracking current position
        font: Font to use
        surround: Whether to draw a box around the text
        newLine: Whether to move to next line after writing
        draw: False only measures: the position advances and
            screenState['rightEdge'] records the right-most pixel used
        keepBelow: room the next line needs in the same column (a group
            title and its first line), 0 for any other text
    """
    # Spacing in pixels at scale 1, shrunk with the font by _fitKeyboardFontSize
    scale = screenState.get('scale', 1.0)
    border = max(1, round(4 * scale))
    lineGap = round(32 * scale)
    columnGap = round(49 * scale)
    keyGap = round(48 * scale)
    grid = 48 * scale

    context.font = font.path
    context.font_style = 'normal'
    context.font_size = font.size

    context.push()
    
    context.stroke_width = 0
    context.fill_opacity = 1 
    context.fill_color = Color('Black')

    if text is None or text == '':
        context.fill_color = Color('Red')
        text = 'invalid'

    metrics = context.get_font_metrics(img, text, multiline=False)
    
    # Check if we need to wrap to next column
    if (screenState['currentY'] + int(metrics.text_height + lineGap) + keepBelow > 2160
            and screenState['currentY'] > screenState['baseY']):
        screenState['currentY'] = screenState['baseY']
        screenState['baseX'] = screenState['baseX'] + screenState['maxWidth'] + columnGap
        screenState['currentX'] = screenState['baseX']
        screenState['maxWidth'] = 0
        screenState['thisWidth'] = 0
    
    x = screenState['currentX']
    y = screenState['currentY'] + int(metrics.ascender)
    if draw:
        context.text(x=x, y=y, body=text)
    context.pop()

    right = x + int(metrics.text_width) + (border * 4 if surround else 0)
    screenState['rightEdge'] = max(screenState.get('rightEdge', 0), right)

    if surround:
        y = screenState['currentY'] - border
        if draw:
            context.rectangle(
                left=x - (border * 4),
                top=y - (border * 2),
                width=int(metrics.text_width) + (border * 8),
                height=int(metrics.text_height) + (border * 4),
                radius=round(30 * scale)
            )
        width = int(metrics.text_width + keyGap)
    else:
        width = int(int((metrics.text_width + 1.5 * grid) / grid) * grid)

    screenState['thisWidth'] += width

    if newLine:
        if screenState['thisWidth'] > screenState['maxWidth']:
            screenState['maxWidth'] = screenState['thisWidth']
        screenState['currentY'] += int(metrics.text_height + lineGap)
        screenState['currentX'] = screenState['baseX']
        screenState['thisWidth'] = 0
    else:
        screenState['currentX'] += width


def createBlockImage(supportedDeviceKey, strokeColor='Red', fillColor='LightGreen', dryRun=False):
    """Create a block diagram image showing all controls on a device.
    
    Args:
        supportedDeviceKey: Name of the supported device
        strokeColor: Color for control box borders
        fillColor: Color for control box fills
        dryRun: If True, don't actually save the image
    
    Raises:
        KeyError: If device is not supported
    """
    if Drawing is None and not dryRun:
        raise RuntimeError("Image generation library (ImageMagick/Wand) is not installed or failed to load.")
        
    _init_styles()
    supportedDevice = supportedDevices[supportedDeviceKey]
    templateName = supportedDevice['Template']
    config = Config(templateName)
    config.makeDir()
    filePath = config.pathWithSuffix('.jpg')
    
    with Image(filename='../res/' + supportedDevice['Template'] + '.jpg') as sourceImg:
        with Drawing() as context:
            if not dryRun:        
                context.font = getFontPath('Regular', 'Normal')
                context.text_antialias = True
                context.font_style = 'normal'
            maxFontSize = 40

            for keyDevice in supportedDevice.get('KeyDevices', supportedDevice.get('HandledDevices')):
                for (keycode, box) in hotasDetails[keyDevice].items():
                    if keycode == 'displayName':
                        continue
                    if not dryRun:        
                        context.stroke_width = 1
                        context.stroke_color = Color(strokeColor)
                        context.fill_color = Color(fillColor)
                        context.rectangle(
                            top=box['y'], 
                            left=box['x'], 
                            width=box['width'], 
                            height=box.get('height', 54)
                        )
                        context.stroke_width = 0
                        context.fill_color = Color('Black')
                        sourceTexts = [{
                            'Text': keycode, 
                            'Group': 'General', 
                            'Style': groupStyles['General']
                        }]
                        texts = layoutText(sourceImg, context, sourceTexts, box, maxFontSize)
                        for text in texts:
                            context.font_size = text['Size']
                            context.font = text['Style']['Font']
                            context.text(x=text['X'], y=text['Y'], body=text['Text'])
            
            if not dryRun:        
                context.draw(sourceImg)
                sourceImg.save(filename=str(filePath))


def isRedundantSpecialisation(control, bind):
    """Check if a binding is a redundant specialisation.
    
    Args:
        control: Control dictionary with 'HideIfSameAs' list
        bind: Bind dictionary with 'Controls' ordered dict
    
    Returns:
        True if this is a redundant specialisation
    """
    moreGeneralControls = control.get('HideIfSameAs', [])
    if len(moreGeneralControls) == 0:
        return False
    
    for moreGeneralMatch in bind.get('Controls').keys():
        if moreGeneralMatch in moreGeneralControls:
            return True
    
    return False


def createHOTASImage(physicalKeys, modifiers, source, imageDevices, biggestFontSize, 
                     config, public, styling, deviceIndex, misconfigurationWarnings):
    """Create a HOTAS reference card image.
    
    Args:
        physicalKeys: Dictionary of physical key bindings
        modifiers: Dictionary of modifier bindings
        source: Template image name
        imageDevices: List of device names to include
        biggestFontSize: Maximum font size
        config: Config object
        public: Whether this is public
        styling: Styling mode ('None', 'Group', 'Category', 'Modifier')
        deviceIndex: Device index (0 or 1)
```
        misconfigurationWarnings: Current misconfiguration warnings string
    
    Returns:
        True if image was created successfully
    """
    if Drawing is None:
        raise RuntimeError("Image generation library (ImageMagick/Wand) is not installed or failed to load.")

    _init_styles()

    runId = config.name
    
    if deviceIndex == 0:
        name = source
    else:
        name = '%s-%s' % (source, deviceIndex)
    filePath = config.pathWithNameAndSuffix(name, '.jpg')
    
    # Check if already exists
    if filePath.exists():
        return True
    
    # Ensure template exists
    from pathlib import Path
    template_path = Path('../res') / (source + '.jpg')
    if not template_path.exists():
        raise FileNotFoundError(f"Template image '../res/{source}.jpg' not found")
    template_path = Path(_template_override(source + '.jpg') or template_path)

    with Image(filename=str(template_path)) as sourceImg:

        with Drawing() as context:
            # Font defaults
            context.font = getFontPath('Regular', 'Normal')
            context.text_antialias = True
            context.font_style = 'normal'
            context.stroke_width = 0
            context.fill_color = Color('Black')
            context.fill_opacity = 1

            # Add URL to title
            writeUrlToDrawing(config, context, public, source, baked_title=True)

            for box in _boundExtraBoxes(physicalKeys, imageDevices, deviceIndex):
                _drawExtraBox(context, box)

            for physicalKeySpec, physicalKey in physicalKeys.items():
                itemDevice = physicalKey.get('Device')
                itemDeviceIndex = int(physicalKey.get('DeviceIndex'))
                itemDeviceKey = f'{itemDevice}::{itemDeviceIndex}'
                itemKey = physicalKey.get('Key')

                # Only show for appropriate device
                if itemDevice not in imageDevices and itemDeviceKey not in imageDevices:
                    continue

                # Only show for appropriate index
                if itemDeviceIndex != deviceIndex: 
                    continue

                # Find control details
                texts = []
                hotasDetail = None
                try:
                    if itemDeviceKey in hotasDetails:
                        hotasDetail = hotasDetails.get(itemDeviceKey).get(itemKey)
                    else:
                        hotasDetail = hotasDetails.get(itemDevice).get(itemKey)
                except AttributeError:
                    hotasDetail = None
                
                if hotasDetail is None:
                    logError('%s: No drawing box found for %s\n' % (runId, physicalKeySpec))
                    continue

                # Get modifiers
                for keyModifier in modifiers.get(physicalKeySpec, []):
                    if styling == 'Modifier':
                        style = ModifierStyles.index(keyModifier.get('Number'))
                    else:
                        style = groupStyles.get('Modifier')
                    texts.append({
                        'Text': card_language.modifier(keyModifier.get('Number')), 
                        'Group': 'Modifier', 
                        'Style': style
                    })
                
                # Handle positive/negative modifiers for joystick axes
                if '::Joy' in physicalKeySpec:
                    for variant in ['::Pos_Joy', '::Neg_Joy']:
                        for keyModifier in modifiers.get(physicalKeySpec.replace('::Joy', variant), []):
                            if styling == 'Modifier':
                                style = ModifierStyles.index(keyModifier.get('Number'))
                            else:
                                style = groupStyles.get('Modifier')
                            texts.append({
                                'Text': card_language.modifier(keyModifier.get('Number')), 
                                'Group': 'Modifier', 
                                'Style': style
                            })

                # Get unmodified bindings
                for modifier, bind in physicalKey.get('Binds').items():
                    if modifier == 'Unmodified':
                        for _controlKey, control in bind.get('Controls').items():
                            if isRedundantSpecialisation(control, bind):
                                continue
                            
                            # Check for misconfigured analogue controls
                            if (control.get('Type') == 'Digital' 
                                    and control.get('HasAnalogue') is True 
                                    and hotasDetail.get('Type') == 'Analogue'):
                                if misconfigurationWarnings == '':
                                    misconfigurationWarnings = (
                                        '<h1>Misconfiguration detected</h1>'
                                        'You have one or more analogue controls configured incorrectly. '
                                        'Please see <a href="https://forums.frontier.co.uk/threads/627609/">'
                                        'this thread</a> for details of the problem and how to correct it.<br/> '
                                        '<b>Your misconfigured controls:</b> <b>%s</b> ' % control['Name']
                                    )
                                else:
                                    misconfigurationWarnings = '%s, <b>%s</b>' % (
                                        misconfigurationWarnings, control['Name']
                                    )

                            # Determine style
                            if styling == 'Modifier':
                                style = ModifierStyles.index(0)
                            elif styling == 'Category':
                                style = categoryStyles.get(control.get('Category', 'General'))
                            else:
                                style = groupStyles.get(control.get('Group'))
                            
                            texts.append({
                                'Text': card_language.label(control),
                                'Group': control.get('Group'),
                                'Style': style
                            })

                # Get modified bindings
                for curModifierNum in range(1, 200):
                    for modifier, bind in physicalKey.get('Binds').items():
                        if modifier != 'Unmodified':
                            keyModifiers = modifiers.get(modifier)
                            modifierNum = 0
                            for keyModifier in keyModifiers:
                                if keyModifier['ModifierKey'] == modifier:
                                    modifierNum = keyModifier['Number']
                                    break
                            
                            if modifierNum != curModifierNum:
                                continue
                            
                            for _controlKey, control in bind.get('Controls').items():
                                if isRedundantSpecialisation(control, bind):
                                    continue
                                
                                if styling == 'Modifier':
                                    style = ModifierStyles.index(curModifierNum)
                                    texts.append({
                                        'Text': card_language.label(control),
                                        'Group': 'Modifier',
                                        'Style': style
                                    })
                                elif styling == 'Category':
                                    style = categoryStyles.get(control.get('Category', 'General'))
                                    texts.append({
                                        'Text': '%s[%s]' % (card_language.label(control), curModifierNum),
                                        'Group': control.get('Group'),
                                        'Style': style
                                    })
                                else:
                                    style = groupStyles.get(control.get('Group'))
                                    texts.append({
                                        'Text': '%s[%s]' % (card_language.label(control), curModifierNum),
                                        'Group': control.get('Group'),
                                        'Style': style
                                    })

                # Layout and render texts
                texts = layoutText(sourceImg, context, texts, hotasDetail, biggestFontSize)
                for text in texts:
                    context.font_size = text['Size']
                    context.font = text['Style']['Font']
                    if styling != 'None':
                        context.fill_color = text['Style']['Color']
                    context.text(x=text['X'], y=text['Y'], body=text['Text'])

            # Add standalone modifiers
            for modifierSpec, keyModifiers in modifiers.items():
                modifierTexts = []
                for keyModifier in keyModifiers:
                    if keyModifier.get('Device') not in imageDevices:
                        continue
                    if int(keyModifier.get('DeviceIndex')) != deviceIndex:
                        continue
                    if '/' in modifierSpec:
                        continue
                    
                    # Check if already handled
                    variants = [modifierSpec]
                    if '::Joy' in modifierSpec:
                        variants.extend([
                            modifierSpec.replace('::Pos_Joy', '::Joy'),
                            modifierSpec.replace('::Neg_Joy', '::Joy')
                        ])
                    if any(physicalKeys.get(v) is not None for v in variants):
                        continue

                    modifierKey = keyModifier.get('Key')
                    hotasDetail = hotasDetails.get(keyModifier.get('Device')).get(modifierKey)
                    if hotasDetail is None:
                        logError('%s: No location for %s\n' % (runId, modifierSpec))
                        continue

                    if styling == 'Modifier':
                        style = ModifierStyles.index(keyModifier.get('Number'))
                    else:
                        style = groupStyles.get('Modifier')
                    modifierTexts.append({
                        'Text': card_language.modifier(keyModifier.get('Number')),
                        'Group': 'Modifier',
                        'Style': style
                    })

                if modifierTexts:
                    modifierTexts = layoutText(sourceImg, context, modifierTexts, hotasDetail, biggestFontSize)
                    for text in modifierTexts:
                        context.font_size = text['Size']
                        context.font = text['Style']['Font']
                        if styling != 'None':
                            context.fill_color = text['Style']['Color']
                        context.text(x=text['X'], y=text['Y'], body=text['Text'])

            context.draw(sourceImg)
            sourceImg.save(filename=str(filePath))
    
    return True


def _boundExtraBoxes(physicalKeys, imageDevices, deviceIndex):
    """Boxes missing from the artwork (bindingsData.extraBoxes) that this card needs:
    those with at least one bound input."""
    boxes = []
    for device, candidates in extraBoxes.items():
        if device not in imageDevices:
            continue
        bound = {key.get('Key') for key in physicalKeys.values()
                 if key.get('Device') == device and int(key.get('DeviceIndex')) == deviceIndex}
        boxes += [box for box in candidates if bound & {key for key, _symbol in box['rows']}]
    return boxes


def _drawExtraBox(context, box):
    """Draw the frame of such a box in the style of the templates; the commands are
    then written in it like in any other box."""
    x, y, width, rows = box['x'], box['y'], box['width'], box['rows']
    height = 16 + 56 * len(rows)
    stroke = box.get('stroke', 8)
    context.push()
    context.stroke_color = Color(box.get('leader_ink', 'Black'))
    context.stroke_width = 8
    context.stroke_line_cap = 'round'
    if box.get('leader'):
        context.line(*box['leader'])
    context.stroke_color = Color('Black')
    context.stroke_width = stroke
    context.fill_color = Color('White')
    context.rectangle(left=x, top=y, width=width, height=height)
    context.stroke_width = 2
    context.stroke_color = Color('#9A9A9A')
    for row in range(1, len(rows)):
        context.line((x + 4, y + 8 + 56 * row), (x + width - 4, y + 8 + 56 * row))
    context.stroke_width = stroke
    context.stroke_color = Color('Black')
    context.line((x + 60, y), (x + 60, y + height))
    context.stroke_width = 0
    context.stroke_color = Color('transparent')
    context.fill_color = Color('Black')
    if box.get('title'):
        context.font = getFontPath('SemiBold', 'Normal')
        context.font_size = 38
        context.text(x=x, y=y - 18, body=card_language.text(box['title']))
    for row, (_key, symbol) in enumerate(rows):
        middle = y + 36 + 56 * row
        if symbol in ('L', 'R'):
            context.font = getFontPath('SemiBold', 'Normal')
            context.font_size = 36
            context.text(x=x + 21, y=middle + 13, body=card_language.text(symbol))
        else:
            _drawGlyph(context, symbol, x + 32, middle, 38)
    context.pop()


def layoutText(img, context, texts, hotasDetail, biggestFontSize):
    """Calculate text layout within a bounding box.
    
    Args:
        img: Wand Image for font metrics
        context: Drawing context
        texts: List of text dictionaries
        hotasDetail: Bounding box info (x, y, width, height)
        biggestFontSize: Maximum font size
    
    Returns:
        List of texts with X, Y, Size added
    """
    width = hotasDetail.get('width')
    height = hotasDetail.get('height', 54)
    if width <= 0 or height <= 0:
        raise ValueError('Text area must have positive width and height.')
    if not texts:
        return []

    # Calculate best fit font size
    fontSize = calculateBestFitFontSize(context, width, height, texts, biggestFontSize)

    # Calculate positions
    currentX = hotasDetail.get('x')
    currentY = hotasDetail.get('y')
    maxX = hotasDetail.get('x') + hotasDetail.get('width')

    for text in texts:
        text['Size'] = fontSize
        context.font = text['Style']['Font']
        context.font_size = fontSize
        metrics = context.get_font_metrics(img, text['Text'], multiline=False)
        
        if currentX + int(metrics.text_width) > maxX:
            currentX = hotasDetail.get('x')
            currentY = currentY + fontSize
        
        text['X'] = currentX
        text['Y'] = currentY + int(metrics.ascender)
        currentX = currentX + int(metrics.text_width + metrics.character_width)

    # Center texts vertically
    textHeight = currentY + fontSize - hotasDetail.get('y')
    yOffset = int((height - textHeight) / 2) - int(fontSize / 6)
    for text in texts:
        text['Y'] = text['Y'] + yOffset

    return texts


def calculateBestFitFontSize(context, width, height, texts, biggestFontSize):
    """Calculate the best font size to fit texts in a box.
    
    Args:
        context: Drawing context
        width: Box width
        height: Box height
        texts: List of text dictionaries
        biggestFontSize: Starting font size
    
    Returns:
        Best fit font size
    """
    if width <= 0 or height <= 0:
        raise ValueError('Text area must have positive width and height.')
    maxFontSize = max(1, min(int(biggestFontSize), 256))
    if not texts:
        return maxFontSize
    context.push()
    try:
        with Image(width=max(1, math.ceil(width)), height=max(1, math.ceil(height))) as img:
            for fontSize in range(maxFontSize, 0, -1):
                currentX = 0
                currentY = 0
                tooLong = False
                for text in texts:
                    context.font = text['Style']['Font']
                    context.font_size = fontSize
                    metrics = context.get_font_metrics(img, text['Text'], multiline=False)
                    # Every command must fit on its own, including commands
                    # encountered after the first item on a line.
                    if int(metrics.text_width) > width:
                        tooLong = True
                        break
                    if currentX + int(metrics.text_width) > width:
                        currentX = 0
                        currentY += fontSize
                    text['X'] = currentX
                    text['Y'] = currentY + int(metrics.ascender)
                    currentX += int(metrics.text_width + metrics.character_width)
                if not tooLong and currentY + metrics.text_height <= height:
                    return fontSize
        raise ValueError('Text does not fit this box even at the minimum font size. Enlarge the box.')
    finally:
        context.pop()


def calculateBestFontSize(context, text, hotasDetail, biggestFontSize):
    """Calculate the best font size for a single text in a box.
    
    Args:
        context: Drawing context
        text: Text string
        hotasDetail: Bounding box info
        biggestFontSize: Starting font size
    
    Returns:
        Tuple of (formatted_text, font_size, metrics)
    """
    width = hotasDetail.get('width')
    height = hotasDetail.get('height', 54)
    if width <= 0 or height <= 0:
        raise ValueError('Text area must have positive width and height.')
    
    with Image(width=width, height=height) as img:
        fontSize = biggestFontSize
        fits = False
        
        while not fits and fontSize >= 1:
            fitText = text
            context.font_size = fontSize
            metrics = context.get_font_metrics(img, fitText, multiline=False)
            
            if metrics.text_width <= hotasDetail.get('width'):
                fits = True
            else:
                lines = max(int(height / metrics.text_height), 1)
                if lines == 1:
                    fontSize = fontSize - 1
                else:
                    fitText = ''
                    minLineLength = int(len(text) / lines)
                    regex = r'.{%s}[^,]*, |.+' % minLineLength
                    matches = re.findall(regex, text)
                    for match in matches:
                        if fitText == '':
                            fitText = match
                        else:
                            fitText = '%s\n%s' % (fitText, match)

                    metrics = context.get_font_metrics(img, fitText, multiline=True)
                    if metrics.text_width <= hotasDetail.get('width'):
                        fits = True
                    else:
                        fontSize = fontSize - 1

    if not fits:
        raise ValueError('Text does not fit this box even at the minimum font size. Enlarge the box.')
    return (fitText, fontSize, metrics)


# ============== Data-driven controller rendering (feature B1) ==============
# Renders a card by DRAWING the chrome (box frame, leader line, group header,
# per-row symbol + number) from a mapping_json structure, on top of a CLEAN
# controller image - instead of relying on an artwork baked into the template.
# Legacy createHOTASImage is unchanged. Binding text rendering is reused from
# layoutText (added in a later step).

_LEADER_COLOR = '#962320'
_LEADER_EDGE = 12   # a straight leader keeps this far from the box's top and bottom edges


# Card notation "A" (forum vote of 2026-11-27, chosen 2026-12-06): the original
# EdRefCard arrows, drawn as vector shapes because Exo 2 has no arrow glyphs.
# Thin arrows for directions, a ring for a press, a half / full disc for the two
# stages of a trigger, Phosphor icons for encoder turns and rotary axes
# (_ICON_PATHS), a double arrow for linear axes. Levers keep push / pull.
_SYMBOL_GLYPHS = {
    'press': '○', 'up': '↑', 'right': '→', 'down': '↓', 'left': '←',
    'stage1': '◐', 'stage2': '●', 'push': 'push', 'pull': 'pull',
    'ccw': '↺', 'cw': '↻', 'mid': '–',   # encoder turns, switch centre
    'axis_h': '↔', 'axis_v': '↕', 'axis_rot': '⟳',
}
_SYMBOL_WORDS = ('push', 'pull')
_SYMBOL_INK = '#333333'

_AXIS_KEYS = {'Joy_XAxis': 'X', 'Joy_YAxis': 'Y', 'Joy_ZAxis': 'Z', 'Joy_RXAxis': 'RX',
              'Joy_RYAxis': 'RY', 'Joy_RZAxis': 'RZ', 'Joy_UAxis': 'U', 'Joy_VAxis': 'V'}
# Axis glyph from the box label, then from the axis letter.
_AXIS_ROTARY_WORDS = ('DIAL', 'KNOB', 'ROTARY', 'WHEEL', 'TWIST', 'RING', 'ENCODER', 'POTENTIOMETER')
_AXIS_LINEAR_WORDS = ('THROTTLE', 'LEVER', 'SLIDER', 'PADDLE', 'BRAKE', 'TOE', 'COLLECTIVE')


def _axisSymbol(joy, label):
    """Default glyph of an axis row: rotary for a dial, vertical for a lever, else by letter."""
    words = (label or '').upper()
    if any(w in words for w in _AXIS_ROTARY_WORDS):
        return 'axis_rot'
    if 'RUDDER' in words:
        return 'axis_h'
    if any(w in words for w in _AXIS_LINEAR_WORDS):
        return 'axis_v'
    letter = _AXIS_KEYS.get(joy)
    if letter in ('X', 'RX'):
        return 'axis_h'
    if letter in ('Y', 'RY'):
        return 'axis_v'
    return 'axis_rot'


def _notationRows(box, mapped_rows):
    """Rows of a box with the card notation applied (the box is a render copy).

    A plain button (the only row of its box in the mapping) gets no symbol;
    an axis row without a symbol gets one from _axisSymbol, and its letter in
    the number column when the mapping gives none."""
    lone = mapped_rows == 1
    for row in box.get('rows', []):
        symbol = row.get('symbol')
        if lone and symbol == 'press':
            row['symbol'] = None
        joy = row.get('joy')
        if joy in _AXIS_KEYS:
            if not symbol:
                row['symbol'] = _axisSymbol(joy, box.get('label'))
            if row.get('number') in (None, ''):
                row['number'] = _AXIS_KEYS[joy]
    return box


def _symbolColumnWidth(symbol):
    """Width reserved for the symbol column (wider for the words push / pull)."""
    if not _SYMBOL_GLYPHS.get(symbol or ''):
        return 0
    return 80 if symbol in _SYMBOL_WORDS else 44


def _numberColumnWidth(number):
    """Width reserved for the number column: 56 px fits three digits, a longer
    label such as a mode prefix ('M2 27') gets 14 px per extra character."""
    return 56 + 14 * max(0, len(str(number)) - 3)


def _rotated(points, angle, cx, cy):
    """Points around (0, 0) turned by angle degrees (clockwise, y down) and moved to (cx, cy)."""
    a = math.radians(angle)
    c, s = math.cos(a), math.sin(a)
    return [(cx + px * c - py * s, cy + px * s + py * c) for px, py in points]


def _arrowHead(context, tip, angle, size):
    """Open chevron at tip; angle 0 points up."""
    context.polyline(_rotated([(-size * 0.24, size * 0.27), (0, 0), (size * 0.24, size * 0.27)],
                              angle, *tip))


# Turns are Phosphor icons (https://github.com/phosphor-icons/core, MIT licence):
# arrow-clockwise-bold / arrow-counter-clockwise-bold for encoder turns (same
# stroke weight as the drawn arrows), arrows-clockwise for a rotary axis.
_ICON_PATHS = {
    'cw': 'M244 56v48a12 12 0 0 1-12 12h-48a12 12 0 1 1 0-24h17.1l-19-17.38c-.13-.12-.26-.24-.38-.37A76 76 0 1 0 127 204h1a75.53 75.53 0 0 0 52.15-20.72a12 12 0 0 1 16.49 17.45A99.45 99.45 0 0 1 128 228h-1.37a100 100 0 1 1 71.88-170.94L220 76.72V56a12 12 0 0 1 24 0',
    'ccw': 'M228 128a100 100 0 0 1-98.66 100H128a99.4 99.4 0 0 1-68.62-27.29a12 12 0 0 1 16.48-17.45a76 76 0 1 0-1.57-109c-.13.13-.25.25-.39.37L54.89 92H72a12 12 0 0 1 0 24H24a12 12 0 0 1-12-12V56a12 12 0 0 1 24 0v20.72l21.48-19.66A100 100 0 0 1 228 128',
    'axis_rot': 'M224 48v48a8 8 0 0 1-8 8h-48a8 8 0 0 1 0-16h28.69l-14.63-14.63a79.56 79.56 0 0 0-56.13-23.43h-.45a79.52 79.52 0 0 0-55.89 22.77a8 8 0 0 1-11.18-11.44a96 96 0 0 1 135 .79L208 76.69V48a8 8 0 0 1 16 0m-37.59 135.29a80 80 0 0 1-112.47-.66L59.31 168H88a8 8 0 0 0 0-16H40a8 8 0 0 0-8 8v48a8 8 0 0 0 16 0v-28.69l14.63 14.63A95.43 95.43 0 0 0 130 222.06h.53a95.36 95.36 0 0 0 67.07-27.33a8 8 0 0 0-11.18-11.44Z',
}
_ICON_CACHE = {}


def _drawIcon(context, symbol, cx, cy, size):
    """Composite a Phosphor icon, size x size, centred on (cx, cy)."""
    size = max(8, int(round(size)))
    key = (symbol, size)
    if key not in _ICON_CACHE:
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256" viewBox="0 0 256 256">'
               f'<path fill="{_SYMBOL_INK}" d="{_ICON_PATHS[symbol]}"/></svg>').encode()
        with Image(blob=svg, format='svg', background=Color('transparent'), resolution=300) as icon:
            icon.resize(size, size)
            _ICON_CACHE[key] = icon.make_blob('png')
    with Image(blob=_ICON_CACHE[key], format='png') as icon:
        context.composite(operator='over', left=cx - size / 2, top=cy - size / 2,
                          width=size, height=size, image=icon)


def _drawGlyph(context, symbol, cx, cy, size):
    """Draw one notation glyph centred on (cx, cy) in a size x size square."""
    if symbol in _ICON_PATHS:
        _drawIcon(context, symbol, cx, cy, size)
        return
    angles = {'up': 0, 'right': 90, 'down': 180, 'left': 270, 'axis_v': 0, 'axis_h': 90}
    half = size * 0.46
    context.push()
    context.stroke_color = Color(_SYMBOL_INK)
    context.fill_color = Color('transparent')
    context.stroke_width = max(2, size * 0.1)
    context.stroke_line_cap = 'round'
    context.stroke_line_join = 'round'
    if symbol in ('up', 'right', 'down', 'left'):
        tail, tip = _rotated([(0, half), (0, -half)], angles[symbol], cx, cy)
        context.line(tail, tip)
        _arrowHead(context, tip, angles[symbol], size)
    elif symbol in ('axis_h', 'axis_v'):
        end_a, end_b = _rotated([(0, half), (0, -half)], angles[symbol], cx, cy)
        context.line(end_a, end_b)
        _arrowHead(context, end_b, angles[symbol], size * 0.85)
        _arrowHead(context, end_a, angles[symbol] + 180, size * 0.85)
    elif symbol in ('press', 'stage1', 'stage2'):
        r = size * 0.30
        context.circle((cx, cy), (cx + r, cy))
        if symbol != 'press':
            context.fill_color = Color(_SYMBOL_INK)
            context.stroke_width = 1
            if symbol == 'stage2':
                context.circle((cx, cy), (cx + r, cy))
            else:               # left half filled
                context.polygon([(cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a)))
                                 for a in range(90, 271, 10)])
    elif symbol == 'mid':
        context.line((cx - size * 0.25, cy), (cx + size * 0.25, cy))
    context.pop()


def _drawControlSymbol(context, x, y_center, symbol, scale=1):
    """Render the glyph of a control in the symbol column, vertically centred on y_center."""
    if not _SYMBOL_GLYPHS.get(symbol or ''):
        return
    if symbol in _SYMBOL_WORDS:
        context.push()
        context.stroke_color = Color('transparent')
        context.fill_color = Color(_SYMBOL_INK)
        context.font = getFontPath('Bold', 'Normal')
        context.font_size = max(1, 24 * scale)
        context.text(x=int(x), y=int(y_center + 8 * scale), body=symbol)
        context.pop()
        return
    _drawGlyph(context, symbol, x + 14 * scale, y_center, 30 * scale)


def _dataDrivenRowHeights(context, sourceImg, rows, width, available_height, biggestFontSize):
    """Measure content at one shared font size within the editor's height budget.

    Normal rows keep 6 px vertical padding and a 54 px minimum. This also
    keeps the symbol/number gutters identical to their drawing geometry.
    Tiny existing boxes retain the original fitting path instead of growing
    beyond their reserved space. The caller's rows and context are preserved.
    """
    count = max(len(rows), 1)
    font_size = max(1, min(int(biggestFontSize), 256))
    if not rows or available_height < 54 * count:
        return [available_height / count] * count, font_size
    context.push()
    try:
        for size in range(font_size, 0, -1):
            heights = []
            for row in rows:
                scale = min(1, width / 400)
                gutters = 16 + (_symbolColumnWidth(row.get('symbol')) if row.get('symbol') else 0)
                if row.get('number') is not None:
                    gutters += _numberColumnWidth(row['number'])
                text_width = width - gutters * scale - 2 * min(10, width * 0.04)
                if text_width <= 0:
                    raise ValueError('Controller row must have a positive text width.')
                current_x = current_y = 0
                content_height = size
                for text in row.get('_texts') or []:
                    context.font = text['Style']['Font']
                    context.font_size = size
                    metrics = context.get_font_metrics(sourceImg, text['Text'], multiline=False)
                    if int(metrics.text_width) > text_width:
                        break
                    if current_x + int(metrics.text_width) > text_width:
                        current_x = 0
                        current_y += size
                    content_height = max(content_height, current_y + size,
                                         current_y + metrics.text_height)
                    current_x += int(metrics.text_width + metrics.character_width)
                else:
                    heights.append(max(54, math.ceil(content_height) + 12))
                    continue
                break  # An individual command needs a smaller font.
            else:
                if sum(heights) <= available_height:
                    return heights, size
        raise ValueError('Text does not fit this box even at the minimum font size. Enlarge the box.')
    finally:
        context.pop()


def _leaderPoints(x, y, w, h, bx, by, via=None):
    """Points of the leader line from a box (x, y, w, h) to its button (bx, by).

    The line leaves the box side facing the button and bends once halfway
    (orthogonal elbow). A button straight above or below the box, within its
    width, gets a vertical line from the box's top or bottom edge instead:
    the elbow would otherwise run its vertical stretch across the box itself
    (SEM SW1 on the Omni Throttle + SEM card, 2026-12-14).

    via (leader_via_y): optional detour for a control boxed in by its
    neighbours (a hat between two buttons): run above or below the hardware at
    that height, then drop vertically onto the centre of the control.
    """
    if via is None and x < bx < x + w and (by > y + h or by < y):
        edge = y + h if by > y + h else y
        return [(bx, edge), (bx, by)]
    sx = x + w if bx >= x + w else x
    level = via if via is not None else by
    # Leave the box at the height the line runs at when that height is
    # beside the box: a straight line instead of a small step at midx.
    sy = level if y + _LEADER_EDGE <= level <= y + h - _LEADER_EDGE else y + h / 2
    midx = (sx + bx) / 2
    if via is not None:
        points = [(sx, sy), (midx, sy), (midx, via), (bx, via), (bx, by)]
    else:
        points = [(sx, sy), (midx, sy), (midx, by), (bx, by)]
    return [p for i, p in enumerate(points) if i == 0 or p != points[i - 1]]


# Highlight of a box on a dense controller (optional 'highlight': {'xywh': [x, y, w, h]} or
# {'points': [[x, y], ...]}, plus 'color': '#rrggbb'): a light veil of the controls' own
# colour over the part of the photo the box covers, with a sharp outline, and the same
# colour as a swatch in the box header. The leader stays, so colour is never the only
# link between a box and its controls.
_ZONE_FILL_OPACITY = 0.45
_ZONE_STROKE = 8


def _drawZone(context, box):
    zone = box.get('highlight')
    if not zone or box.get('no_chrome'):
        return
    context.push()
    context.fill_color = Color(zone['color'])
    context.fill_opacity = _ZONE_FILL_OPACITY
    context.stroke_color = Color(zone['color'])
    context.stroke_opacity = 1
    context.stroke_width = _ZONE_STROKE
    context.stroke_line_join = 'round'
    if zone.get('points'):
        context.polygon([tuple(p) for p in zone['points']])
    else:
        x, y, w, h = zone['xywh']
        radius = min(36, w / 6, h / 6)
        context.rectangle(left=x, top=y, width=w, height=h, radius=radius)
    context.pop()


def _drawDataDrivenBox(context, sourceImg, box, biggestFontSize=40, styling='Group', compact=False):
    """Draw one box: leader line, header label, frame, per-row symbol + number + binding text.

    Boxes with no_chrome=True (imported from a manufacturer AcroForm sheet
    whose artwork already contains frames, badges and leader lines) only get
    their row content written, no chrome drawn on top."""
    x, y = box['box_xy']
    w, h = box['box_wh']
    if w <= 0 or h <= 0:
        raise ValueError('Controller box must have positive width and height.')
    rows = box.get('rows', [])
    chrome = not box.get('no_chrome')
    # A flow layout reserves a full header even for a one-row box
    header_h = box.get('_header_h', min(40, h / 4)) if (box.get('label') and chrome) else 0
    row_heights = [(h - header_h) / max(len(rows), 1)] * max(len(rows), 1)
    if compact and chrome:
        row_heights, biggestFontSize = _dataDrivenRowHeights(
            context, sourceImg, rows, w, h - header_h, biggestFontSize)
        reserved_h, h = h, header_h + sum(row_heights)
        # The shrunk box slides inside its reserved area to the height its
        # leader runs at, so the leader leaves it straight (no small step).
        anchor = box.get('button_xy')
        if anchor:
            level = box.get('leader_via_y', anchor[1])
            if y <= level <= y + reserved_h:
                y = min(max(level - h / 2, y), y + reserved_h - h)

    # Leader line (orthogonal elbow) from the box side facing the button to the button point
    btn = box.get('button_xy') if chrome else None
    if btn:
        bx, by = btn
        context.push()
        context.fill_color = Color('transparent')
        points = _leaderPoints(x, y, w, h, bx, by, box.get('leader_via_y'))
        # Keep the stored layout and existing route. A white halo separates the
        # stronger red leader from dark hardware without changing its anchor.
        for color, width in [('white', 13), (_LEADER_COLOR, 7)]:
            context.stroke_color = Color(color)
            context.stroke_width = width
            for start, end in zip(points, points[1:]):
                context.line(start, end)
        context.pop()

    # Header bar + label
    if header_h:
        context.push()
        context.stroke_color = Color('transparent')
        context.fill_color = Color('#cfcfcf')
        context.rectangle(left=x, top=y, width=w, height=header_h)
        context.fill_color = Color('Black')
        context.font = getFontPath('Bold', 'Normal')
        context.font_size = max(1, min(26, header_h * 0.65))
        m = context.get_font_metrics(sourceImg, box['label'], multiline=False)
        if m.text_width > w - 4:
            context.font_size = max(1, context.font_size * max(1, w - 4) / m.text_width)
            m = context.get_font_metrics(sourceImg, box['label'], multiline=False)
        context.text(x=int(x + max(1, (w - m.text_width) / 2)),
                     y=int(y + header_h * 0.8), body=box['label'])
        zone = box.get('highlight')
        if zone and chrome:
            side = header_h * 0.6
            context.fill_color = Color(zone['color'])
            context.stroke_color = Color('#333333')
            context.stroke_width = 1.5
            context.rectangle(left=x + header_h * 0.3, top=y + header_h * 0.2, width=side, height=side)
        context.pop()

    # Outer frame
    if chrome:
        context.push()
        context.stroke_color = Color('Black')
        context.stroke_width = 2
        context.fill_color = Color('transparent')
        context.rectangle(left=x, top=y, width=w, height=h)
        context.pop()

    # Per-row symbol + number gutters (+ light separators)
    rows_top = y + header_h
    row_y = rows_top
    for i, row in enumerate(rows):
        ry = row_y
        rx, rw, rh = x, w, row_heights[i]
        row_y += rh
        if not chrome and row.get('field_rect'):
            fx, fy, fw, fh = row['field_rect']
            rx, ry, rw, rh = x + fx * w, y + fy * h, fw * w, fh * h
        if not chrome and not row.get('_texts'):
            continue
        row_cy = ry + rh / 2
        if i > 0 and chrome:
            context.push()
            context.stroke_color = Color('#dddddd')
            context.stroke_width = 1
            context.line((x + 1, ry), (x + w - 1, ry))
            context.pop()
        # Column layout: [symbol glyph][number][binding text]
        gutter_scale = min(1, rw / 400, rh / 54)
        sym_w = _symbolColumnWidth(row.get('symbol')) * gutter_scale if chrome else 0
        if sym_w:
            _drawControlSymbol(context, rx + 16 * gutter_scale, row_cy, row['symbol'], gutter_scale)
        col_x = rx + (16 * gutter_scale if chrome else 0) + sym_w
        if row.get('number') is not None and chrome:
            context.push()
            context.stroke_color = Color('transparent')
            context.fill_color = Color('#555555')
            context.font = getFontPath('Bold', 'Normal')
            context.font_size = max(1, 24 * gutter_scale)
            context.text(x=int(col_x), y=int(row_cy + 8 * gutter_scale), body=str(row['number']))
            context.pop()
            col_x += _numberColumnWidth(row['number']) * gutter_scale
        # Binding text (pre-resolved by createDataDrivenImage), reusing layoutText fitting
        texts = row.get('_texts') or []
        if texts:
            pad_x = min(10, rw * 0.04)
            pad_y = 6 if compact and chrome and rh >= 54 else min(6, rh * 0.1)
            tx = col_x + pad_x
            rect = {'x': tx, 'y': ry + pad_y,
                    'width': rx + rw - tx - pad_x, 'height': rh - 2 * pad_y}
            laid = layoutText(sourceImg, context, texts, rect, biggestFontSize)
            for t in laid:
                context.push()
                context.stroke_color = Color('transparent')
                context.font_size = t['Size']
                context.font = t['Style']['Font']
                context.fill_color = Color('Black') if styling == 'None' else t['Style']['Color']
                context.text(x=int(t['X']), y=int(t['Y']), body=t['Text'])
                context.pop()

    if btn:
        # Draw last so the endpoint stays distinct from this box's chrome.
        context.push()
        context.stroke_color = Color('white')
        context.stroke_width = 5
        context.fill_color = Color(_LEADER_COLOR)
        context.circle((bx, by), (bx + 15, by))
        context.pop()


# Photo-less ("flow") mappings: no controller image to point at, so the boxes
# are grouped by zone (base, grips, module...) and packed in columns on a
# blank canvas, AFTER the unbound boxes are dropped: no holes, and the card is
# only as tall as what this player actually binds.
_FLOW_MARGIN = 40
_FLOW_GAP = 24
_FLOW_TOP = 160          # below the title and the URL
_FLOW_HEADING_H = 64
_FLOW_ZONE_GAP = 40


def _flowColumnWidth(width, columns):
    return (width - 2 * _FLOW_MARGIN - (columns - 1) * _FLOW_GAP) / columns


def _flowPositions(boxes, heights, width, columns=3):
    """Place the boxes of a flow mapping.

    Zones (box['zone']) follow each other top to bottom in order of first
    appearance; inside a zone each box goes to the currently shortest column,
    in mapping order. Returns (placed, headings, height): copies of the boxes
    with box_xy/box_wh set, (text, x, baseline_y) zone headings, and the
    canvas height needed. The input boxes are not modified.
    """
    colw = _flowColumnWidth(width, columns)
    zones = []
    for box, height in zip(boxes, heights):
        zone = box.get('zone') or ''
        for name, items in zones:
            if name == zone:
                items.append((box, height))
                break
        else:
            zones.append((zone, [(box, height)]))
    placed, headings, y = [], [], _FLOW_TOP
    for zone, items in zones:
        if zone:
            headings.append((zone, _FLOW_MARGIN, y + 44))
            y += _FLOW_HEADING_H
        bottoms = [y] * columns
        for box, height in items:
            col = bottoms.index(min(bottoms))
            h = math.ceil(height)
            placed.append({**box, 'box_xy': [round(_FLOW_MARGIN + col * (colw + _FLOW_GAP)), bottoms[col]],
                           'box_wh': [math.floor(colw), h]})
            bottoms[col] += h + _FLOW_GAP
        y = max(bottoms) - _FLOW_GAP + _FLOW_ZONE_GAP
    return placed, headings, y - _FLOW_ZONE_GAP + _FLOW_MARGIN


def _buildJoyTexts(deviceIds, joyKey, deviceIndex, physicalKeys, modifiers, styling):
    """Build the coloured texts list for one Joy_* key from the uploaded bindings.

    Mirrors createHOTASImage's per-key logic so a data-driven card shows the user's
    REAL bindings (not the mapping's sample binds). Returns [{Text, Group, Style}].
    """
    texts = []
    pk = None
    for k in physicalKeys.values():
        if (k.get('Key') == normalize_input(joyKey) and int(k.get('DeviceIndex', 0)) == deviceIndex
                and k.get('Device') in deviceIds):
            pk = k
            break
    if pk is None:
        pk = {'Key': normalize_input(joyKey), 'BaseKey': joyKey, 'Binds': {}}

    # Filter before specialization deduplication, without changing shared keys.
    pk = {**pk, 'Binds': {
        modifier: {**bind, 'Controls': {
            name: control for name, control in bind.get('Controls', {}).items()
            if matches_input(joyKey, control.get('InputKey', pk.get('BaseKey', pk['Key'])))
        }} for modifier, bind in pk.get('Binds', {}).items()
    }}

    seen_modifiers = set()
    for spec, entries in modifiers.items():
        parts = spec.split('::')
        if (len(parts) != 3 or parts[0] not in deviceIds or
                parts[1] != str(deviceIndex) or not matches_input(joyKey, parts[2])):
            continue
        for keyModifier in entries:
            number = keyModifier.get('Number')
            if number in seen_modifiers:
                continue
            seen_modifiers.add(number)
            style = ModifierStyles.index(number) if styling == 'Modifier' else groupStyles.get('Modifier')
            texts.append({'Text': card_language.modifier(number), 'Group': 'Modifier', 'Style': style})

    # Unmodified bindings
    for modifier, bind in pk.get('Binds', {}).items():
        if modifier != 'Unmodified':
            continue
        for _ck, control in bind.get('Controls', {}).items():
            if isRedundantSpecialisation(control, bind):
                continue
            if styling == 'Modifier':
                style = ModifierStyles.index(0)
            elif styling == 'Category':
                style = categoryStyles.get(control.get('Category')) or categoryStyles['General']
            else:
                style = groupStyles.get(control.get('Group')) or groupStyles['General']
            texts.append({'Text': card_language.label(control), 'Group': control.get('Group'), 'Style': style})

    # Modified bindings, in modifier-number order
    for curMod in range(1, 200):
        for modifier, bind in pk.get('Binds', {}).items():
            if modifier == 'Unmodified':
                continue
            mnum = 0
            for km in modifiers.get(modifier, []):
                if km['ModifierKey'] == modifier:
                    mnum = km['Number']
                    break
            if mnum != curMod:
                continue
            for _ck, control in bind.get('Controls', {}).items():
                if isRedundantSpecialisation(control, bind):
                    continue
                if styling == 'Modifier':
                    style = ModifierStyles.index(curMod)
                    txt = card_language.label(control)
                elif styling == 'Category':
                    style = categoryStyles.get(control.get('Category')) or categoryStyles['General']
                    txt = '%s[%s]' % (card_language.label(control), curMod)
                else:
                    style = groupStyles.get(control.get('Group')) or groupStyles['General']
                    txt = '%s[%s]' % (card_language.label(control), curMod)
                texts.append({'Text': txt, 'Group': control.get('Group'), 'Style': style})
    return texts


def _reflowShownBoxes(context, sourceImg, mapping, boxes):
    """On a player's photo card, re-place the boxes this player binds so their
    leaders run straight where the unbound boxes left room (see
    layout_optimizer.reflow_shown). Keeps the boxes as they are when the
    re-placement does not fit or would add a conflict."""
    from .layout_optimizer import reflow_shown
    heights, static, small = [], [], []
    for box in boxes:
        if box.get('no_chrome'):
            return boxes
        width, reserved = box['box_wh']
        rows = box.get('rows', [])
        labelled = bool(box.get('label'))
        old_header = min(40, reserved / 4) if labelled else 0
        try:
            before, _ = _dataDrivenRowHeights(context, sourceImg, rows, width,
                                              reserved - old_header, 40)
            after, _ = _dataDrivenRowHeights(context, sourceImg, rows, width, 10 ** 6, 40)
        except ValueError:
            return boxes
        static.append(old_header + sum(before))
        # A re-placed box gets a full header, even with a single row, at the
        # new text size or at the previous one.
        heights.append((40 if labelled else 0) + sum(after))
        small.append((40 if labelled else 0) + sum(before))
    placed = reflow_shown(mapping, boxes, heights, static, small_heights=small)
    if placed is None:
        return boxes
    for box, original in zip(placed, boxes, strict=True):
        box.pop('_reflow', None)
        if box is not original and box.get('label'):
            box['_header_h'] = 40
    return placed


def createDataDrivenImage(mapping, config, public, physicalKeys=None, modifiers=None,
                          styling=None, imageDevices=None, deviceIndex=0):
    """Render a data-driven controller card from a mapping_json structure.

    If physicalKeys/modifiers are given, each row's text comes from the user's real
    bindings (matched by row['joy']); otherwise the row's sample 'binds' are used
    (editor preview). mapping = {'title','image','device_ids':[...],'boxes':[...]}.
    """
    if Drawing is None:
        raise RuntimeError("Image generation library (ImageMagick/Wand) is not installed or failed to load.")
    _init_styles()

    source = mapping['image']
    name = source if deviceIndex == 0 else '%s-%s' % (source, deviceIndex)
    filePath = config.pathWithNameAndSuffix(name, '.jpg')
    flow = mapping.get('layout') == 'flow'

    from pathlib import Path
    template_path = None
    if not flow:
        # Data-driven clean images live in the persistent volume (added at runtime via
        # the mapping editor); fall back to baked res/ for bundled images.
        candidates = [
            config.configsPath() / 'controllers' / (source + '.jpg'),
            Path(__file__).resolve().parents[1] / 'res' / (source + '.jpg'),
        ]
        template_path = next((c for c in candidates if c.exists()), None)
        if template_path is None:
            raise FileNotFoundError(f"Clean image '{source}.jpg' not found in controllers/ or res/")

    styling = styling or mapping.get('styling', 'Group')
    device_ids = imageDevices or mapping.get('device_ids') or []
    boxes = []
    for original_box in mapping.get('boxes', []):
        box = copy.deepcopy(original_box)
        # Resolve each row's coloured texts: from the user's real bindings
        # (generation) or the row's sample binds (editor preview).
        for row in box.get('rows', []):
            if physicalKeys is not None:
                row['_texts'] = (_buildJoyTexts(device_ids, row['joy'], deviceIndex,
                                               physicalKeys, modifiers or {}, styling)
                                 if row.get('joy') else [])
            else:
                row['_texts'] = [
                    {'Text': b.get('name', ''), 'Group': b.get('group', 'General'),
                     'Style': groupStyles.get(b.get('group', 'General'), groupStyles['General'])}
                    for b in (row.get('binds') or [])
                ]
        # In generation mode, drop rows the user didn't bind and skip a box
        # entirely if none of its controls are used (each user binds a different
        # subset: VR/no-VR, multiple files, with/without pedals). Editor preview
        # (physicalKeys is None) keeps every box/row so the layout stays visible.
        if physicalKeys is not None:
            kept = [r for r in box.get('rows', []) if r.get('_texts')]
            if not kept:
                continue
            if not box.get('no_chrome'):
                box = {**box, 'rows': kept}
        boxes.append(_notationRows(box, len(original_box.get('rows', []))))

    headings = []
    if flow:
        width = int(mapping['width'])
        columns = max(1, int(mapping.get('flow_columns', 3)))
        colw = _flowColumnWidth(width, columns)
        heights = []
        with Image(width=width, height=16, background=Color('white')) as probe, Drawing() as measure:
            for box in boxes:
                rows = box.get('rows', [])
                rows_h = sum(_dataDrivenRowHeights(measure, probe, rows, colw, 10 ** 6, 40)[0]) if rows else 54
                heights.append((40 if box.get('label') else 0) + rows_h)
        boxes, headings, height = _flowPositions(boxes, heights, width, columns)
        for box in boxes:
            box['_header_h'] = 40
        sourceImg = Image(width=width, height=max(height, _FLOW_TOP + _FLOW_MARGIN),
                          background=Color('white'))
    else:
        sourceImg = Image(filename=str(template_path))

    with sourceImg:
        with Drawing() as context:
            context.font = getFontPath('Regular', 'Normal')
            context.text_antialias = True
            context.font_style = 'normal'
            context.stroke_width = 0
            context.fill_color = Color('Black')
            context.fill_opacity = 1

            if mapping.get('title') and mapping.get('show_title', True):
                context.push()
                context.font = getFontPath('Black', 'Normal')
                context.font_size = 52
                context.fill_color = Color('Black')
                title_x, title_y = mapping.get('title_xy', [40, 64])
                context.text(x=int(title_x), y=int(title_y), body=mapping['title'])
                context.pop()
            # URL under the title (legacy writeUrlToDrawing uses a fixed position
            # that collides with data-driven boxes).
            context.push()
            context.stroke_color = Color('transparent')
            context.font = getFontPath('Bold', 'Normal')
            context.font_size = 30
            context.fill_color = Color(_LEADER_COLOR)
            url_x, url_y = mapping.get('url_xy', [44, 118])
            context.text(x=int(url_x), y=int(url_y),
                         body=cardUrlLine(config.refcardURL() if public else Config.webRoot()))
            context.pop()

            for text, hx, hy in headings:
                context.push()
                context.stroke_color = Color('transparent')
                context.font = getFontPath('Bold', 'Normal')
                context.font_size = 34
                context.fill_color = Color('#333333')
                context.text(x=int(hx), y=int(hy), body=text)
                context.fill_color = Color(_LEADER_COLOR)
                context.rectangle(left=hx, top=hy + 10, width=sourceImg.width - 2 * hx, height=3)
                context.pop()

            if physicalKeys is not None and not flow:
                boxes = _reflowShownBoxes(context, sourceImg, mapping, boxes)
            for box in boxes:          # under every leader and box
                _drawZone(context, box)
            for box in boxes:
                _drawDataDrivenBox(context, sourceImg, box, biggestFontSize=40, styling=styling,
                                   compact=physicalKeys is not None)

            context.draw(sourceImg)
            sourceImg.save(filename=str(filePath))
    return True

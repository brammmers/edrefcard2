"""Reading a .binds file as text, in linear time.

The transposer rewrites a player's file without touching anything else in it, so it
works on the text rather than on an XML tree. The regular expressions first used for
that read the rest of the file again for every tag left open: 60 KB of '<a>' kept a
worker busy for 18 seconds, and an upload may weigh 500 KB.
"""
import bisect
import re

_OPEN = re.compile(r'<(\w+)>')
_CLOSE = re.compile(r'</(\w+)>')

# One binding slot. Its content stops at the next slot, closed or not.
SLOT = re.compile(r'<(Primary|Secondary|Binding)\s+Device="([^"]*)"\s+Key="([^"]*)"\s*'
                  r'(?:/>|>((?:(?!</?(?:Primary|Secondary|Binding)\b).)*)</\1>)', re.S)


def blocks(xml):
    """(start, end, name, inner text) of every <Name>...</Name> element whose opening
    tag has no attribute, outermost first, without overlap: the commands of the file."""
    closings = {}
    for match in _CLOSE.finditer(xml):
        closings.setdefault(match.group(1), []).append(match.start())
    position = 0
    while True:
        opening = _OPEN.search(xml, position)
        if opening is None:
            return
        name, inner = opening.group(1), opening.end()
        ends = closings.get(name, ())
        index = bisect.bisect_left(ends, inner)
        if index == len(ends):  # never closed: its content is read on its own
            position = inner
            continue
        position = ends[index] + len(name) + 3
        yield opening.start(), position, name, xml[inner:ends[index]]


def replace_blocks(xml, change):
    """The text with the content of each block replaced by change(name, inner)."""
    out, position = [], 0
    for start, end, name, inner in blocks(xml):
        out += [xml[position:start], f'<{name}>{change(name, inner)}</{name}>']
        position = end
    return ''.join(out + [xml[position:]])

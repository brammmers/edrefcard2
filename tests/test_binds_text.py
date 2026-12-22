"""Reading .binds files as text (scripts/binds_text.py): same result as before, in linear time."""
from pathlib import Path
import re
import time
import unittest

from scripts import binds_text, transpose

BINDINGS = Path(__file__).resolve().parents[1] / 'bindings'
# The expressions replaced: right, but quadratic on tags left open.
OLD_BLOCK = re.compile(r'<(\w+)>((?:(?!</\1>).)*)</\1>', re.S)
OLD_SLOT = re.compile(r'<(Primary|Secondary|Binding)\s+Device="([^"]*)"\s+Key="([^"]*)"\s*'
                      r'(?:/>|>(.*?)</\1>)', re.S)


class BlockTests(unittest.TestCase):
    def test_real_files_read_as_before(self):
        files = sorted(BINDINGS.rglob('*.binds'))
        self.assertGreater(len(files), 5)
        for path in files:
            xml = path.read_text(encoding='utf-8', errors='replace')
            old = [(m.start(), m.end(), m.group(1), m.group(2)) for m in OLD_BLOCK.finditer(xml)]
            self.assertEqual(list(binds_text.blocks(xml)), old, path.name)
            for _start, _end, _name, inner in old:
                self.assertEqual([m.groups() for m in binds_text.SLOT.finditer(inner)],
                                 [m.groups() for m in OLD_SLOT.finditer(inner)], path.name)
            self.assertEqual(binds_text.replace_blocks(xml, lambda name, inner: inner), xml, path.name)

    def test_unclosed_and_nested_tags(self):
        self.assertEqual([b[2:] for b in binds_text.blocks('<a><b>1</b><c><a>2</a></c></b>')],
                         [('a', '<b>1</b><c><a>2'), ])
        self.assertEqual([b[2:] for b in binds_text.blocks('<x><b>1</b>')], [('b', '1')])
        self.assertEqual(list(binds_text.blocks('</a><a>')), [])

    def test_hostile_files_stay_fast(self):
        size = 500_000
        many_names = ''.join(f'<t{i}>' for i in range(60_000))
        slot = '<Primary Device="A" Key="Joy_1">'
        for body in ('<a>' * (size // 3), many_names, '<A>' + slot * (size // len(slot)) + '</A>',
                     '<A>' + slot.replace('Primary', 'Binding') + ' ' * size + '</A>'):
            started = time.perf_counter()
            transpose.controllers_in('<Root PresetName="x">' + body + '</Root>')
            self.assertLess(time.perf_counter() - started, 5, body[:20])


if __name__ == '__main__':
    unittest.main()

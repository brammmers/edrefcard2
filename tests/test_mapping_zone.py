"""Highlight of a box on a dense controller: a coloured veil over the controls the box covers.
(Not 'zone': flow cards already use that key for their headings.)
Run without web dependencies: python -m unittest discover -s tests -v."""

import ast
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('zone_test_validation', ROOT / 'www/scripts/mapping_validation.py')
validation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(validation)


def mapping(zone):
    box = {'label': 'GREEN BUTTONS B8-B13', 'box_xy': [70, 200], 'box_wh': [1000, 400],
           'button_xy': [2000, 600], 'rows': [{'joy': 'Joy_8', 'number': '8'}]}
    if zone is not None:
        box['highlight'] = zone
    return {'title': 'Panel', 'image': 'panel', 'width': 4800, 'height': 3100,
            'device_ids': ['3344425C'], 'boxes': [box]}


class ZoneValidationTests(unittest.TestCase):
    def test_no_zone_and_a_good_zone_pass(self):
        validation.validate_mapping(mapping(None))
        validation.validate_mapping(mapping({'xywh': [1800, 500, 600, 400], 'color': '#3cd04a'}))
        validation.validate_mapping(mapping({'points': [[1800, 500], [2400, 500], [2100, 900]],
                                             'color': '#3cd04a'}))

    def test_bad_zones_are_refused(self):
        bad = [
            {'xywh': [1800, 500, 600], 'color': '#3cd04a'},          # three numbers
            {'xywh': [1800, 500, 0, 400], 'color': '#3cd04a'},       # no width
            {'xywh': [4500, 500, 600, 400], 'color': '#3cd04a'},     # past the right edge
            {'xywh': [-1, 500, 600, 400], 'color': '#3cd04a'},       # outside on the left
            {'xywh': [1800, 500, 600, 400], 'color': 'green'},       # not #rrggbb
            {'xywh': [1800, 500, 600, 400]},                          # no colour
            [1800, 500, 600, 400],                                    # not an object
            {'color': '#3cd04a'},                                      # no shape
            {'xywh': [1800, 500, 600, 400], 'points': [[1, 1], [2, 2], [3, 1]], 'color': '#3cd04a'},
            {'points': [[1800, 500], [2400, 500]], 'color': '#3cd04a'},          # two points
            {'points': [[1800, 500], [2400, 500], [5000, 900]], 'color': '#3cd04a'},  # outside
        ]
        for zone in bad:
            with self.subTest(zone=zone), self.assertRaises(ValueError):
                validation.validate_mapping(mapping(zone))


class FlowZoneTests(unittest.TestCase):
    def test_a_flow_card_heading_zone_still_passes(self):
        m = mapping(None)
        m['boxes'][0]['zone'] = 'Flight'
        validation.validate_mapping(m)


class ZoneRenderingTests(unittest.TestCase):
    """The renderer needs ImageMagick: check its source instead (the real drawing is
    checked on staging and by tests/rendering_integration.py)."""

    source = (ROOT / 'www/scripts/renderer.py').read_text(encoding='utf-8')
    tree = ast.parse(source)

    def function(self, name):
        return next(n for n in ast.walk(self.tree) if isinstance(n, ast.FunctionDef) and n.name == name)

    def test_zones_are_drawn_before_every_box(self):
        body = ast.get_source_segment(self.source, self.function('createDataDrivenImage'))
        self.assertLess(body.index('_drawZone(context, box)'), body.index('_drawDataDrivenBox(context'))

    def test_zone_is_skipped_without_one_or_on_imported_artwork(self):
        body = ast.get_source_segment(self.source, self.function('_drawZone'))
        self.assertIn("box.get('highlight')", body)
        self.assertIn("box.get('no_chrome')", body)


if __name__ == '__main__':
    unittest.main()

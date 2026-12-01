"""Leader-line placement of photo cards (www/scripts/layout_optimizer.py)."""

import copy
import json
import os
import random
import re
import unittest
from pathlib import Path

from scripts import layout_optimizer as lo

ROOT = Path(__file__).resolve().parents[1]
SPACE_MAX = json.loads((ROOT / 'tests/fixtures/space_max_photo_layout.json').read_text('utf-8'))
# How the Space Max card was arranged: two columns, controls near the middle
# of the photo free to change side.
SPACE_MAX_COLUMNS = [lo.Column(40, 1080, 230, 3340), lo.Column(3680, 1080, 230, 3340)]
SPACE_MAX_FLEXIBLE = {'HAT1', 'H1', 'B1', 'SLIDER', 'START', 'MODE SELECTOR (1-5)', 'SYS',
                      'GRIP TILT', 'THROTTLE', 'SPEED LIM: ENCODER / PUSH', 'B2', 'H2',
                      'LANDING GEAR LEVER', 'TOGGLE SWITCH'}
# Conflicts left on the card by the previous, per-card script.
SPACE_MAX_PREVIOUS_CONFLICTS = 2


def box(label, xy, wh, anchor=None, via=None):
    out = {'label': label, 'box_xy': list(xy), 'box_wh': list(wh),
           'button_xy': list(anchor) if anchor else None, 'rows': [{'joy': 'Joy_1'}]}
    if via is not None:
        out['leader_via_y'] = via
    return out


def kinds(conflicts):
    return sorted((c['kind'], c['box'], c['other']) for c in conflicts)


class SegmentTests(unittest.TestCase):
    def test_crossing_needs_a_horizontal_and_a_vertical_strictly_inside(self):
        h = ((0, 100), (200, 100))
        self.assertTrue(lo.segments_cross(h, ((50, 0), (50, 300))))
        self.assertTrue(lo.segments_cross(((50, 0), (50, 300)), h))
        self.assertFalse(lo.segments_cross(h, ((0, 0), (0, 300))))       # at an end
        self.assertFalse(lo.segments_cross(h, ((50, 100), (50, 300))))   # touching
        self.assertFalse(lo.segments_cross(h, ((0, 120), (200, 120))))   # parallel
        self.assertFalse(lo.segments_cross(h, ((50, 50), (50, 50))))     # a point

    def test_parallel_leaders_closer_than_near_over_some_length(self):
        h = ((0, 100), (200, 100))
        self.assertTrue(lo.segments_too_close(h, ((50, 120), (400, 120))))
        self.assertFalse(lo.segments_too_close(h, ((50, 130), (400, 130))))   # 30 px apart
        self.assertFalse(lo.segments_too_close(h, ((195, 110), (400, 110))))  # 5 px side by side
        v = ((100, 0), (100, 200))
        self.assertTrue(lo.segments_too_close(v, ((80, 50), (80, 400))))
        self.assertFalse(lo.segments_too_close(v, ((60, 50), (60, 400))))
        self.assertFalse(lo.segments_too_close(h, ((50, 0), (50, 300))))      # perpendicular

    def test_leader_follows_the_renderer(self):
        # Anchor beside the box: straight out at the anchor height.
        segs = lo.leader_segments(box('A', (40, 100), (1000, 300), (1640, 300)))
        self.assertEqual(segs[0], ((1040, 300), (1340.0, 300)))
        self.assertEqual(len(segs), 3)
        # Anchor below the box: out of the middle, down at mid-distance.
        segs = lo.leader_segments(box('A', (40, 100), (1000, 300), (1640, 700)))
        self.assertEqual(segs[0], ((1040, 250.0), (1340.0, 250.0)))
        self.assertEqual(segs[1], ((1340.0, 250.0), (1340.0, 700)))
        # Box on the right of its control: leaves from its left side.
        segs = lo.leader_segments(box('A', (3000, 100), (1000, 300), (2000, 200)))
        self.assertEqual(segs[0][0], (3000, 200))
        # Detour: a fourth, vertical segment drops onto the control.
        segs = lo.leader_segments(box('A', (40, 100), (1000, 300), (1640, 700), via=350))
        self.assertEqual(segs[-1], ((1640, 350), (1640, 700)))

    def test_a_shrunk_box_slides_to_its_leader_height(self):
        tall = box('A', (40, 100), (1000, 300), (1640, 380))
        self.assertEqual(lo.leader_segments(tall, 104)[0][0], (1040, 380))
        # Leader height outside the box: the shrunk box stays at its top, so its
        # leader starts higher than the full box's.
        low = box('A', (40, 100), (1000, 300), (1640, 700))
        self.assertEqual(lo.leader_segments(low, 104)[0][0], (1040, 152.0))


class ConflictTests(unittest.TestCase):
    def test_crossing_leaders(self):
        boxes = [box('A', (40, 100), (1000, 104), (2000, 900)),
                 box('B', (40, 600), (1000, 104), (2400, 200))]
        self.assertIn(('crossing', 0, 1), kinds(lo.find_conflicts(boxes)))

    def test_near_parallel_leaders(self):
        boxes = [box('A', (40, 100), (1000, 104), (2000, 152)),
                 box('B', (3000, 100), (1000, 104), (1800, 170))]
        self.assertIn(('too close', 0, 1), kinds(lo.find_conflicts(boxes)))

    def test_leader_through_another_box(self):
        boxes = [box('A', (40, 100), (1000, 104), (2000, 152)),
                 box('B', (1400, 120), (300, 104))]   # no anchor: still an obstacle
        self.assertEqual(kinds(lo.find_conflicts(boxes)), [('through box', 0, 1)])

    def test_leader_over_another_control(self):
        boxes = [box('A', (40, 100), (1000, 104), (2000, 152)),
                 box('B', (40, 600), (1000, 104), (1700, 180))]
        self.assertIn(('over control', 0, 1), kinds(lo.find_conflicts(boxes)))

    def test_crossing_that_only_appears_on_a_shrunk_card(self):
        # A's anchor is below its box: its leader leaves the box at 450, or
        # at 352 / 367 when the box shrinks to one / two rows. B's vertical
        # runs from 152 to 420: only the shrunk cases cross it.
        boxes = [box('A', (40, 300), (1000, 300), (1640, 900)),
                 box('B', (40, 100), (1000, 104), (1500, 420))]
        self.assertEqual(kinds(lo.find_conflicts(boxes)), [('crossing', 0, 1)])
        self.assertEqual(lo.find_conflicts(boxes, lo.Params(shrinks=())), [])

    def test_conflicts_name_the_boxes(self):
        boxes = [box('A', (40, 100), (1000, 104), (2000, 152)),
                 box('B', (1400, 120), (300, 104))]
        self.assertEqual(lo.find_conflicts(boxes)[0]['message'],
                         'The leader of "A" runs through the box "B".')


class EngineTests(unittest.TestCase):
    """The annealer's vectorised, incremental cost must match the plain checks."""

    def setUp(self):
        self.problem = lo.build_problem(SPACE_MAX, SPACE_MAX_COLUMNS, SPACE_MAX_FLEXIBLE)
        self.layout = lo._Layout(self.problem, lo.Params())

    def random_state(self, rnd):
        orders = [[] for _ in self.problem.columns]
        for i, a in enumerate(self.problem.anchored):
            c = rnd.choice(a['allowed']) if rnd.random() < 0.3 else a['column']
            orders[c].append(i)
        for order in orders:
            order.sort(key=lambda i: self.problem.anchored[i]['py'] + rnd.uniform(-400, 400))
        via = [a['py'] + rnd.choice(lo.Params().via_steps) if rnd.random() < 0.2 else float('nan')
               for a in self.problem.anchored]
        return orders, via

    def test_vectorised_conflicts_match_the_reference(self):
        rnd = random.Random(4)
        checked = 0
        for _ in range(60):
            orders, via = self.random_state(rnd)
            if not self.layout.load(orders, via):
                continue
            placed = lo.apply_layout(SPACE_MAX, lo._placed(self.problem, self.layout))
            self.assertEqual(self.layout.conflicts, len(lo.find_conflicts(placed['boxes'])))
            checked += 1
        self.assertGreater(checked, 30)

    def test_incremental_cost_matches_a_full_evaluation(self):
        rnd = random.Random(9)
        lay, check = self.layout, lo._Layout(self.problem, lo.Params())
        lay.load(lo._initial_orders(self.problem), [float('nan')] * lay.n)
        flexible = [i for i in range(lay.n) if len(lay.allowed[i]) > 1]
        steps = (None, *lo.Params().via_steps)
        tested = 0
        while tested < 300:
            move = lo._random_move(lay, rnd, flexible, steps, self.problem.height)
            if move is None:
                continue
            proposal = lay.propose(*move)
            if proposal is None:
                continue
            check.load(move[0], move[1])
            self.assertAlmostEqual(proposal[0], check.cost, places=6)
            if rnd.random() < 0.6:
                lay.accept(move[0], move[1], *proposal)
            tested += 1


class ArrangeTests(unittest.TestCase):
    def test_space_max_no_worse_than_the_previous_script(self):
        before = copy.deepcopy(SPACE_MAX)
        result = lo.arrange(SPACE_MAX, columns=SPACE_MAX_COLUMNS, flexible=SPACE_MAX_FLEXIBLE,
                            iterations=2000, seed=1)
        self.assertEqual(SPACE_MAX, before)   # the input is left alone
        self.assertLessEqual(len(result.conflicts), SPACE_MAX_PREVIOUS_CONFLICTS)

    @unittest.skipUnless(os.environ.get('EDREFCARD_SLOW_TESTS'), 'slow: set EDREFCARD_SLOW_TESTS=1')
    def test_space_max_from_scratch(self):
        """About a minute: annealing alone, without the card's own arrangement."""
        result = lo.arrange(SPACE_MAX, columns=SPACE_MAX_COLUMNS, flexible=SPACE_MAX_FLEXIBLE,
                            iterations=150000, seed=31, from_current=False)
        self.assertLessEqual(len(result.conflicts), SPACE_MAX_PREVIOUS_CONFLICTS)

    def test_result_is_a_valid_column_layout(self):
        result = lo.arrange(SPACE_MAX, columns=SPACE_MAX_COLUMNS, flexible=SPACE_MAX_FLEXIBLE,
                            iterations=1500, seed=2, from_current=False)
        placed = lo.apply_layout(SPACE_MAX, result.boxes)
        self.assertEqual(len(result.boxes), len(SPACE_MAX['boxes']))
        by_column = {}
        for index, b in enumerate(placed['boxes']):
            x, y = b['box_xy']
            w, h = b['box_wh']
            self.assertIn(x, (40, 3680))
            self.assertEqual(h, SPACE_MAX['boxes'][index]['box_wh'][1])
            self.assertGreaterEqual(y, 230)
            self.assertLessEqual(y + h, 3340)
            via = b.get('leader_via_y')
            self.assertTrue(via is None or 0 <= via < SPACE_MAX['height'])
            if b['label'] not in SPACE_MAX_FLEXIBLE:
                self.assertEqual(x, SPACE_MAX['boxes'][index]['box_xy'][0])
            by_column.setdefault(x, []).append((y, y + h))
        for spans in by_column.values():
            spans.sort()
            for (_, end), (start, _) in zip(spans, spans[1:], strict=False):
                self.assertGreaterEqual(start - end, lo.Params().gap)
        # boxes without anchor sit at the bottom of their column
        for b in placed['boxes']:
            if not b['button_xy']:
                lowest = max(y for y, _ in by_column[b['box_xy'][0]])
                self.assertGreaterEqual(b['box_xy'][1], lowest - 300)
        self.assertEqual(len(result.conflicts), len(lo.find_conflicts(placed['boxes'])))

    def test_time_limit_is_respected(self):
        result = lo.arrange(SPACE_MAX, time_limit=1.0, restarts=2, seed=3)
        self.assertLess(result.elapsed, 2.0)
        self.assertGreater(result.iterations, 100)

    def test_detours_are_added_and_removed(self):
        mapping = copy.deepcopy(SPACE_MAX)
        placed = lo.apply_layout(mapping, {0: {'box_xy': [40, 300], 'box_wh': [1080, 134],
                                               'leader_via_y': None},
                                           2: {'box_xy': [40, 600], 'box_wh': [1080, 260],
                                               'leader_via_y': 900}})
        self.assertNotIn('leader_via_y', placed['boxes'][0])
        self.assertEqual(placed['boxes'][2]['leader_via_y'], 900)
        self.assertEqual(mapping, SPACE_MAX)


class ProblemTests(unittest.TestCase):
    def test_columns_come_from_the_boxes(self):
        columns = lo.derive_columns(SPACE_MAX)
        self.assertEqual([(c.x, c.width) for c in columns], [(40, 1080), (3680, 1080)])
        self.assertEqual(columns[0].top, 260)
        self.assertEqual(columns[0].bottom, 3324)

    def test_controls_near_the_middle_may_change_side(self):
        problem = lo.build_problem(SPACE_MAX)
        flexible = {a['label'] for a in problem.anchored if len(a['allowed']) > 1}
        self.assertIn('B1', flexible)              # x 2172, middle of the photo
        self.assertNotIn('ARMED', flexible)        # x 1296, next to the left column
        self.assertNotIn('B1-B5', flexible)        # x 3240, next to the right column

    def test_cards_without_leaders_are_refused(self):
        with self.assertRaises(ValueError):
            lo.build_problem({**SPACE_MAX, 'layout': 'flow'})
        sheet = copy.deepcopy(SPACE_MAX)
        sheet['boxes'][0]['no_chrome'] = True
        with self.assertRaises(ValueError):
            lo.build_problem(sheet)
        bare = copy.deepcopy(SPACE_MAX)
        for b in bare['boxes']:
            b['button_xy'] = None
        with self.assertRaises(ValueError):
            lo.build_problem(bare)

    def test_arrange_keeps_only_detours_that_avoid_a_conflict(self):
        result = lo.arrange(SPACE_MAX, columns=SPACE_MAX_COLUMNS, flexible=SPACE_MAX_FLEXIBLE,
                            iterations=3000, restarts=1, seed=1)
        placed = lo.apply_layout(SPACE_MAX, result.boxes)['boxes']
        count = len(lo.find_conflicts(placed))
        for i, b in enumerate(placed):
            if b.get('leader_via_y') is None:
                continue
            trial = copy.deepcopy(placed)
            del trial[i]['leader_via_y']
            self.assertGreater(len(lo.find_conflicts(trial)), count, b['label'])

    def test_leader_edge_matches_the_renderer(self):
        source = (ROOT / 'www/scripts/renderer.py').read_text('utf-8')
        value = re.search(r'^_LEADER_EDGE = (\d+)', source, re.M)
        self.assertIsNotNone(value)
        self.assertEqual(int(value.group(1)), lo.LEADER_EDGE)


def card(*boxes):
    return {'width': 3000, 'height': 2000, 'boxes': list(boxes)}


class PlayerCardTests(unittest.TestCase):
    """reflow_shown: the boxes a player binds move into the room left by the others."""

    def right_column(self):
        # Four boxes stacked in the right column, controls at 520, 600, 680 and 760:
        # on the full card only the first one can face its control.
        return card(box('A', (2000, 450), (800, 150), (1500, 520)),
                    box('B', (2000, 616), (800, 150), (1500, 600)),
                    box('C', (2000, 782), (800, 150), (1500, 680)),
                    box('D', (2000, 948), (800, 150), (1500, 760)))

    def test_a_box_alone_faces_its_control(self):
        mapping = self.right_column()
        d = mapping['boxes'][3]
        placed = lo.reflow_shown(mapping, [d], [94], [94])
        y, h = placed[0]['box_xy'][1], placed[0]['box_wh'][1]
        self.assertEqual(h, 94)
        self.assertLessEqual(y + lo.LEADER_EDGE, 760)
        self.assertGreaterEqual(y + h - lo.LEADER_EDGE, 760)
        # straight: the leader leaves the box at the control's height
        (start, _), *_ = lo.leader_segments(placed[0])
        self.assertEqual(start[1], 760)
        self.assertEqual(mapping, self.right_column())

    def test_column_keeps_its_order_without_overlap(self):
        mapping = self.right_column()
        placed = lo.reflow_shown(mapping, mapping['boxes'][1:], [94, 94, 94], [94, 94, 94])
        tops = [b['box_xy'][1] for b in placed]
        self.assertEqual(tops, sorted(tops))
        for a, b in zip(placed, placed[1:], strict=False):
            self.assertGreaterEqual(b['box_xy'][1] - (a['box_xy'][1] + a['box_wh'][1]),
                                    lo.Params().gap)
        self.assertGreaterEqual(tops[0], 450)
        self.assertLessEqual(placed[-1]['box_xy'][1] + placed[-1]['box_wh'][1], 1098)

    def test_no_room_for_bigger_text_keeps_the_previous_heights(self):
        mapping = self.right_column()
        mapping['height'] = 1100        # no empty room below the stack
        placed = lo.reflow_shown(mapping, mapping['boxes'][2:], [400, 400], [94, 94])
        self.assertEqual([b['_reflow'] for b in placed], ['static', 'static'])
        self.assertEqual([b['box_wh'][1] for b in placed], [94, 94])
        # still sliding toward their controls (680 and 760), in order
        self.assertLessEqual(placed[0]['box_xy'][1] + lo.LEADER_EDGE, 680)
        self.assertLess(placed[0]['box_xy'][1], placed[1]['box_xy'][1])

    def test_a_box_stays_in_the_stack_of_its_photo(self):
        # Two photos one above the other, a stack of boxes beside each (URSA MINOR).
        mapping = card(box('TOP', (2000, 100), (800, 150), (1500, 150)),
                       box('TOP2', (2000, 266), (800, 150), (1500, 300)),
                       box('LOW', (2000, 1500), (800, 150), (1500, 600)))
        placed = lo.reflow_shown(mapping, mapping['boxes'][1:], [94, 94], [94, 94])
        self.assertGreaterEqual(placed[1]['box_xy'][1], 1500)   # not up beside the top photo
        self.assertGreaterEqual(placed[0]['box_xy'][1], 100)    # never above the card's boxes

    def test_each_stack_gets_the_text_size_it_has_room_for(self):
        mapping = card(box('L1', (100, 400), (800, 100), (1000, 450)),
                       box('R1', (2000, 450), (800, 150), (1500, 700)),
                       box('R2', (2000, 616), (800, 150), (1500, 760)))
        mapping['height'] = 520         # the card ends under the left stack
        shown = [mapping['boxes'][0], mapping['boxes'][2]]
        placed = lo.reflow_shown(mapping, shown, [300, 94], [90, 94])
        self.assertEqual(placed[0]['_reflow'], 'static')    # 300 px do not fit in 100
        self.assertEqual(placed[0]['box_wh'][1], 90)
        self.assertEqual(placed[1]['_reflow'], 'natural')
        self.assertLessEqual(placed[1]['box_xy'][1], 760 - lo.LEADER_EDGE)

    def test_a_stack_may_grow_into_the_empty_room_below_it(self):
        # Gunfighter: the right stack needed 3 px more than the full card's stack.
        mapping = self.right_column()
        placed = lo.reflow_shown(mapping, mapping['boxes'], [200] * 4, [150] * 4)
        self.assertEqual({b['_reflow'] for b in placed}, {'natural'})
        self.assertGreaterEqual(placed[0]['box_xy'][1], 450)      # never higher
        self.assertGreater(placed[-1]['box_xy'][1] + 200, 1098)    # lower than before
        self.assertLessEqual(placed[-1]['box_xy'][1] + 200, 2000 - lo.BOTTOM_MARGIN)

    def test_bigger_text_that_bends_leaders_is_not_used(self):
        # S-TECS Standard: full-size text pushed RST off its control.
        mapping = card(box('RST', (2000, 450), (800, 100), (1500, 500)),
                       box('ENC', (2000, 566), (800, 120), (1500, 600)))
        placed = lo.reflow_shown(mapping, mapping['boxes'], [200, 200], [80, 90])
        self.assertEqual({b['_reflow'] for b in placed}, {'static'})
        for b in placed:
            self.assertEqual(lo.leader_segments(b)[0][0][1], b['button_xy'][1])   # straight

    def test_a_stack_stops_at_the_next_stack_of_its_column(self):
        mapping = card(box('A', (2000, 100), (800, 150), (1500, 900)),
                       box('B', (2000, 800), (800, 150), (1500, 900)))
        placed = lo.reflow_shown(mapping, mapping['boxes'][:1], [94], [94])
        self.assertLessEqual(placed[0]['box_xy'][1] + 94, 800 - lo.Params().gap)

    def test_a_detour_that_avoids_nothing_any_more_is_dropped(self):
        mapping = self.right_column()
        mapping['boxes'][3]['leader_via_y'] = 1200
        placed = lo.reflow_shown(mapping, [mapping['boxes'][3]], [94], [94])
        self.assertNotIn('leader_via_y', placed[0])

    def test_imported_sheets_and_flow_cards_are_left_alone(self):
        mapping = self.right_column()
        sheet = copy.deepcopy(mapping)
        sheet['boxes'][0]['no_chrome'] = True
        self.assertIsNone(lo.reflow_shown(sheet, sheet['boxes'][:1], [94], [94]))
        self.assertIsNone(lo.reflow_shown({**mapping, 'layout': 'flow'}, mapping['boxes'][:1],
                                          [94], [94]))

    def test_space_max_player_card_is_never_worse(self):
        rnd = random.Random(7)
        checks = lo.Params(shrinks=())
        anchored = [b for b in SPACE_MAX['boxes'] if b.get('button_xy')]
        for _ in range(20):
            shown = rnd.sample(anchored, rnd.randint(3, len(anchored)))
            shown.sort(key=SPACE_MAX['boxes'].index)
            heights = [min(134, b['box_wh'][1]) for b in shown]
            placed = lo.reflow_shown(SPACE_MAX, shown, heights, heights)
            if placed is None:
                continue
            before = [lo._static_shown(b, h) for b, h in zip(shown, heights, strict=True)]
            self.assertLessEqual(len(lo.find_conflicts(placed, checks)),
                                 len(lo.find_conflicts(before, checks)))


if __name__ == '__main__':
    unittest.main()

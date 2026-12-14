"""Leader lines of the photo cards never run across their own box."""
import unittest

from scripts.renderer import _leaderPoints

BOX = (100, 100, 400, 120)  # x, y, w, h


def crosses_box(points, box=BOX):
    """True when a vertical stretch of the line runs inside the box."""
    x, y, w, h = box
    for (x1, y1), (x2, y2) in zip(points, points[1:]):
        if x1 == x2 and x < x1 < x + w and min(y1, y2) < y + h and max(y1, y2) > y:
            return True
    return False


class LeaderPointTests(unittest.TestCase):
    def test_button_below_the_box_gets_a_vertical_line_from_the_bottom(self):
        points = _leaderPoints(*BOX, 180, 400)
        self.assertEqual(points, [(180, 220), (180, 400)])
        self.assertFalse(crosses_box(points))

    def test_button_above_the_box(self):
        self.assertEqual(_leaderPoints(*BOX, 450, 20), [(450, 100), (450, 20)])

    def test_button_beside_the_box_keeps_the_elbow(self):
        points = _leaderPoints(*BOX, 700, 400)
        self.assertEqual(points[0], (500, 160))
        self.assertEqual(points[-1], (700, 400))
        self.assertFalse(crosses_box(points))

    def test_button_level_with_the_box_runs_straight(self):
        points = _leaderPoints(*BOX, 700, 150)
        self.assertEqual((points[0], points[-1]), ((500, 150), (700, 150)))
        self.assertEqual({p[1] for p in points}, {150})

    def test_detour_is_kept(self):
        points = _leaderPoints(*BOX, 180, 400, via=300)
        self.assertIn(300, [p[1] for p in points])


if __name__ == '__main__':
    unittest.main()

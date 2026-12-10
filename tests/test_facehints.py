import pathlib
import sys
import unittest

sys.path[:0] = [str(pathlib.Path(__file__).resolve().parents[1] / "api")]

import facehints


class Hints(unittest.TestCase):
    def test_most_of_enough_pictures(self):
        rows = [("a", n, "g") for n in range(3)] + [("a", 9, None)]
        rows += [("b", n, "h") for n in range(2)]                       # too few
        rows += [("c", n, "i") for n in range(3)] + [("c", n, None) for n in range(10, 16)]  # a small share
        rows += [("d", 1, "j"), ("d", 1, "j"), ("d", 1, "j")]           # one picture, three faces
        self.assertEqual(facehints.hints(rows), [("a", "g", 3, 4)])


if __name__ == "__main__":
    unittest.main()

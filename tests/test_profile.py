import unittest

from defects4j_efl_instrumenter.labels import load_labels
from defects4j_efl_instrumenter.runner import PAPER_PROFILE


class PaperProfileTests(unittest.TestCase):
    def test_population(self):
        self.assertEqual({p: len(r) for p, r in PAPER_PROFILE.items()},
                         {"Chart": 26, "Closure": 133, "Lang": 65, "Math": 106, "Mockito": 38, "Time": 27})
        self.assertEqual(set(load_labels()), {(p, b) for p, r in PAPER_PROFILE.items() for b in r})


if __name__ == "__main__":
    unittest.main()

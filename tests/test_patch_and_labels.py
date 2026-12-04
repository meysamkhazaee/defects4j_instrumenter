import tempfile
import unittest
from pathlib import Path

from defects4j_efl_instrumenter.faultmap import Element, SourceIndex, build_fault, code_mask
from defects4j_efl_instrumenter.labels import BugLabels, load_labels
from defects4j_efl_instrumenter.patch import parse_patch

# fixed -> buggy, as Defects4J stores it
PATCH = """diff --git a/src/p/A.java b/src/p/A.java
--- a/src/p/A.java
+++ b/src/p/A.java
@@ -3,7 +3,6 @@ class A {
     int f(int x) {
-        if (x < 0) {
-            return 0;
-        }
+        x =
+            x - 1;
         return x;
     }
     int g() { return 1; }
@@ -20,0 +20 @@
+int extra;
"""
SOURCE = """package p;
class A {
    int f(int x) {
        x =
            x - 1;
        return x;
    }
    int g(int a,
          int b) {
        // comment
        return a
            + b;
    }
    int bare;
}
"""


class PatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "src/p").mkdir(parents=True)
        (self.root / "src/p/A.java").write_text(SOURCE)

    def tearDown(self):
        self.tmp.cleanup()

    def index(self):
        points = {"src/p/A.java": {2: [1], 4: [2], 6: [3], 11: [4]}}
        elements = {"src/p/A.java": [
            Element("class", 2, 2, 15), Element("method", 3, 3, 7), Element("stmt", 4, 5, 5), Element("stmt", 6, 6, 6),
            Element("method", 8, 9, 13), Element("stmt", 11, 12, 12), Element("bare", 14, 14, 14)]}
        return SourceIndex(self.root, ["src"], points, elements)

    def parse(self, text):
        path = self.root / "p.patch"
        path.write_text(text)
        return parse_patch(path)

    def test_direction_and_line_numbers(self):
        first, second = self.parse(PATCH)
        self.assertEqual((first.kind, [n for n, _ in first.buggy], [n for n, _ in first.fixed]),
                         ("replacement", [4, 5], [4, 5, 6]))
        self.assertEqual((second.kind, second.buggy), ("deletion", [(20, "int extra;")]))

    def test_mapping_rules(self):
        index = self.index()
        rule = lambda line: (index.map_line("src/p/A.java", line)["rule"], index.map_line("src/p/A.java", line)["points"])
        self.assertEqual(rule(4), ("exact", [2]))
        self.assertEqual(rule(5), ("statement", [2]))
        self.assertEqual(rule(12), ("statement", [4]))
        # a signature maps to the entry of its own method, never to the previous method
        self.assertEqual(rule(9), ("method_entry", [4]))
        self.assertEqual(rule(10), ("unmapped", []))
        self.assertEqual(rule(13), ("unmapped", []))
        self.assertEqual(rule(14), ("unmapped", []))

    def test_block_entry(self):
        lines = SOURCE.split("\n")
        lines[9] = "        } else {"  # line 10 opens a block whose first statement is line 11
        (self.root / "src/p/A.java").write_text("\n".join(lines))
        index = self.index()
        entry = index.map_line("src/p/A.java", 10)
        self.assertEqual((entry["rule"], entry["points"]), ("block_entry", [4]))

    def test_changed_lines(self):
        fault = build_fault(self.parse(PATCH)[:1], None, self.index())
        self.assertEqual((fault["status"], fault["fault_kind"], fault["fault_point_ids"]), ("ok", "replacement", [2]))
        self.assertEqual([e["rule"] for e in fault["locations"][0]["lines"]], ["exact", "statement"])

    def test_omission_without_labels_is_unavailable(self):
        runs = self.parse("--- a/src/p/A.java\n+++ b/src/p/A.java\n@@ -5,2 +5,1 @@\n             x - 1;\n-        check(x);\n")
        fault = build_fault(runs, None, self.index())
        self.assertEqual((fault["status"], fault["reason"]), ("unavailable", "unlabelled_insertion"))
        self.assertEqual(fault["fault_point_ids"], [])
        labels = BugLabels(omissions=[("p/A.java", 6)],
                           candidates={("p/A.java", 6): [("p/A.java", 5), ("p/A.java", 6)]})
        fault = build_fault(runs, labels, self.index())
        self.assertEqual((fault["status"], fault["fault_point_ids"], len(fault["locations"])), ("ok", [2, 3], 1))

    def test_label_with_same_text_fixes_a_wrong_hunk_header(self):
        runs = self.parse("--- a/src/p/A.java\n+++ b/src/p/A.java\n@@ -2,1 +2,1 @@\n-        return 0;\n+        return x;\n")
        fault = build_fault(runs, BugLabels(changed={("p/A.java", 6): "        return x;"}), self.index())
        self.assertEqual((fault["status"], fault["fault_point_ids"]), ("ok", [3]))
        self.assertEqual(fault["label_mismatches"][0]["type"], "patch_line_taken_from_label")

    def test_unlabelled_insertion_of_a_labelled_bug_is_not_a_location(self):
        runs = self.parse("--- a/src/p/A.java\n+++ b/src/p/A.java\n@@ -6,1 +6,1 @@\n-        return 1;\n+        return x;\n"
                          "@@ -11,1 +10,0 @@\n-        check();\n")
        fault = build_fault(runs, BugLabels(changed={("p/A.java", 6): "        return x;"}), self.index())
        self.assertEqual((fault["status"], len(fault["locations"])), ("ok", 1))
        self.assertEqual(fault["label_mismatches"][0]["type"], "insertion_not_labelled")

    def test_stale_line_is_never_shifted(self):
        runs = self.parse("--- a/src/p/A.java\n+++ b/src/p/A.java\n@@ -6,1 +6,1 @@\n-        return 0;\n+        return y;\n")
        fault = build_fault(runs, None, self.index())
        self.assertEqual((fault["status"], fault["reason"]), ("unavailable", "line_mismatch"))
        self.assertEqual(fault["label_mismatches"][0]["type"], "patch_line_differs_from_checkout")

    def test_comment_mask(self):
        self.assertEqual(code_mask('a /* x\n y */ b // c\n"//"')[0].strip(), "a")
        self.assertEqual(code_mask('a /* x\n y */ b // c\n"//"')[2], '"//"')

    def test_vendored_labels_cover_the_population(self):
        labels = load_labels()
        self.assertEqual(len(labels), 395)
        self.assertEqual(labels["Chart", 14].candidates[("org/jfree/chart/plot/XYPlot.java", 2293)][0][1], 2293)
        self.assertEqual(sorted(labels["Time", 11].changed)[0], ("org/joda/time/tz/ZoneInfoCompiler.java", 68))


if __name__ == "__main__":
    unittest.main()

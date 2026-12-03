import array
import gzip
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import toy  # noqa: E402

from defects4j_efl_instrumenter.execution import ExecOptions, run_class  # noqa: E402
from defects4j_efl_instrumenter.faultmap import build_fault  # noqa: E402
from defects4j_efl_instrumenter.oracle import judge  # noqa: E402
from defects4j_efl_instrumenter.patch import ChangeRun  # noqa: E402
from defects4j_efl_instrumenter.runner import build_index, scan_points  # noqa: E402


def ids(outcome):
    data = b"".join(outcome.trace.blocks())
    assert len(data) == outcome.trace.length * outcome.trace.width
    return list(array.array("H", data))


@unittest.skipUnless(toy.available(), "needs JDK 11, zstd and defects4j-3.0.1.zip")
class ExecutionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.meta, cls.agent = toy.make(root)
        cls.root = root
        (root / "scan").mkdir()
        cls.mapping, cls.rows = scan_points(cls.meta, cls.agent, "relevant", root / "scan")
        cls.index = build_index(cls.meta, cls.agent, cls.rows, {"src/toy/Calc.java"}, root / "scan")
        cls.counter = 0

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_test_class(self, name, traced=True, **kw):
        type(self).counter += 1
        scratch = self.root / f"run{self.counter}"
        scratch.mkdir()
        options = kw.pop("options", ExecOptions(timeout=5, min_free_bytes=0))
        extra = {"mapping": self.mapping, "n_points": len(self.rows)} if traced else {}
        return run_class(self.meta, self.agent, name, scratch, options, **extra, **kw)

    def lines(self, outcome):
        return [int(self.rows[i - 1][2]) for i in ids(outcome)]

    def test_statement_mapping(self):
        rule = lambda n: self.index.map_line("src/toy/Calc.java", n)
        line = lambda n: sorted({int(self.rows[p - 1][2]) for p in rule(n)["points"]})
        self.assertEqual((rule(13)["rule"], line(13)), ("statement", [12]))  # second line of a condition
        self.assertEqual((rule(11)["rule"], line(11)), ("method_entry", [12]))
        self.assertEqual(rule(21)["rule"] in ("exact", "statement"), True)
        self.assertEqual(rule(15)["rule"], "unmapped")
        self.assertEqual(rule(5)["rule"], "exact")  # field initialiser
        self.assertEqual((rule(33)["rule"], line(33)), ("method_entry", [34]))

    def test_statuses_and_traces(self):
        run = self.run_test_class("toy.CalcTest")
        by = {o.name.split("::")[1]: o for o in run.outcomes}
        self.assertEqual({k: v.status for k, v in by.items()},
                         {"assumed": "S", "clean": "T", "fails": "F", "hitsFault": "T", "noProductionCode": "T",
                          "text": "T", "ignored": "S"})
        self.assertEqual(ids(by["noProductionCode"]), [])
        # clinit runs once but belongs to every test that uses the class
        self.assertEqual(self.lines(by["clean"]), [4, 8, 3, 5, 12, 16])
        self.assertEqual(self.lines(by["hitsFault"])[:3], [4, 8, 3])
        self.assertEqual(by["hitsFault"].replayed, 2)
        self.assertEqual(run.agent_errors, [])

    def test_same_as_isolated(self):
        whole = {o.display: ids(o) for o in self.run_test_class("toy.CalcTest").outcomes if o.trace}
        for display in whole:
            alone = [o for o in self.run_test_class("toy.CalcTest", only=[display]).outcomes]
            self.assertEqual([o.display for o in alone], [display])
            self.assertEqual(ids(alone[0]), whole[display])

    def test_parameterized(self):
        run = self.run_test_class("toy.ParamTest")
        self.assertEqual([(o.name, o.status) for o in run.outcomes],
                         [("toy.ParamTest::abs[0]", "T"), ("toy.ParamTest::abs[1]", "F")])
        report = judge(run.outcomes, run.outcomes, ["toy.ParamTest::abs"])
        self.assertEqual([(v.included, v.official_trigger) for v in report.verdicts], [(True, False), (True, True)])
        self.assertEqual(report.mismatches, [])

    def test_hang_and_exit_do_not_lose_tests(self):
        run = self.run_test_class("toy.OldTest", options=ExecOptions(timeout=2, min_free_bytes=0))
        self.assertEqual({o.name.split("::")[1]: (o.status, o.reason) for o in run.outcomes},
                         {"testA": ("T", ""), "testB": ("T", ""), "testZ": ("T", ""),
                          "testHang": ("U", "timeout"), "testExit": ("U", "jvm_exit")})

    def test_event_cap(self):
        run = self.run_test_class("toy.CalcTest", options=ExecOptions(timeout=5, event_cap=3, min_free_bytes=0))
        text = next(o for o in run.outcomes if o.name.endswith("::text"))
        self.assertEqual((text.truncated, text.trace.length, text.events > 3), ("trace_cap", 3, True))

    def test_verdicts(self):
        plain = self.run_test_class("toy.CalcTest", traced=False).outcomes
        traced = self.run_test_class("toy.CalcTest").outcomes
        report = judge(plain, traced, ["toy.CalcTest::fails"])
        rows = {v.name.split("::")[1]: v for v in report.verdicts}
        self.assertTrue(rows["fails"].included and rows["fails"].official_trigger)
        self.assertTrue(rows["noProductionCode"].included)
        self.assertEqual(rows["ignored"].reason, "ignored")
        self.assertEqual(report.mismatches, [])
        report = judge(plain, traced, ["toy.CalcTest::clean", "toy.CalcTest::gone"])
        self.assertEqual({m["type"] for m in report.mismatches},
                         {"not_trigger_failure", "trigger_passes", "trigger_not_run"})

    def test_fixture_content(self):
        """The checked-in fixture is what the current code produces (apart from versions)."""
        run = ChangeRun("src/toy/Calc.java", 14, [(14, "            return x; // fault: should be -x")],
                        [(14, "            return -x;")])
        fault = build_fault([run], None, self.index)
        self.assertEqual(fault["status"], "ok")
        traced = self.run_test_class("toy.CalcTest").outcomes
        report = judge(self.run_test_class("toy.CalcTest", traced=False).outcomes, traced, ["toy.CalcTest::fails"])
        from defects4j_efl_instrumenter.dataset_v3 import Dataset, write_dataset
        from defects4j_efl_instrumenter.execution import covers
        fixture = Path(__file__).parent / "fixtures" / "toy_v3"
        tests, refs = [], []
        for number, v in enumerate(report.verdicts, 1):
            o = next(t for t in traced if t.key == v.outcome.key)
            flags = [l["index"] for l in fault["locations"] if any(covers(o.coverage, p) for p in l["points"])]
            tests.append({"test_id": f"T{number}", "name": v.name, "status": v.status, "included": int(v.included),
                          "cc": int(v.included and v.status == "T" and bool(flags)), "reason": v.reason,
                          "oracle": v.oracle, "official_trigger": int(v.official_trigger),
                          "locations": ",".join(map(str, flags))})
            refs.append(o.trace if v.included else None)
        out = fixture if os.environ.get("EFL_WRITE_FIXTURE") else self.root / "fixture"
        out.parent.mkdir(parents=True, exist_ok=True)
        write_dataset(out, manifest={"status": "ok", "instrumenter": {"name": "defects4j_instrumenter"},
                                     "toolchain": {}, "selection": "relevant", "granularity": "bytecode_line_entry",
                                     "labels": {"status": fault["status"]}, "completeness": {}, "oracle": {},
                                     "benchmark": {"name": "toy", "version": "1", "project": "Toy", "bug": "1",
                                                   "subproject": ""}},
                      tests=tests, refs=refs, source_map=self.rows, fault=fault, verify=Dataset)
        old, new = Dataset(fixture).manifest["files"], Dataset(out).manifest["files"]
        self.assertEqual({k: v["sha256"] for k, v in old.items()}, {k: v["sha256"] for k, v in new.items()})


if __name__ == "__main__":
    unittest.main()

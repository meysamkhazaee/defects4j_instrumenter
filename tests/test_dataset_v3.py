import gzip
import hashlib
import json
import random
import shutil
import struct
import tempfile
import unittest
from pathlib import Path

from defects4j_efl_instrumenter.dataset_v3 import Dataset, DatasetError, MemoryTrace, TraceRef, write_dataset

FIXTURE = Path(__file__).parent / "fixtures" / "toy_v3"
MANIFEST = {"status": "ok", "instrumenter": {}, "toolchain": {}, "selection": "all", "granularity": "line",
            "labels": {"status": "ok"}, "completeness": {}, "oracle": {},
            "benchmark": {"name": "toy", "version": "", "project": "p", "bug": "1", "subproject": ""}}


def build(destination, traces, n_points, fault_points=(1,), statuses=None):
    width = 2 if n_points < 65536 else 4
    raw = destination.parent / "raw.gz"
    refs, tests, offset = [], [], 0
    with raw.open("wb") as stream:
        for number, ids in enumerate(traces):
            status = statuses[number] if statuses else "T"
            data = struct.pack(f"<{len(ids)}{'H' if width == 2 else 'I'}", *ids)
            member = gzip.compress(data)
            stream.write(member)
            refs.append(TraceRef(raw, offset, len(member), len(ids), hashlib.sha256(data).hexdigest(), width))
            offset += len(member)
            hit = bool(set(ids) & set(fault_points))
            tests.append({"test_id": f"T{number + 1}", "name": f"A::t{number}", "status": status,
                          "cc": int(status == "T" and hit), "included": 1, "reason": "", "oracle": "T/T",
                          "official_trigger": 0, "locations": "0" if hit else ""})
    tests.append({"test_id": "X", "name": "A::skipped", "status": "S", "cc": 0, "included": 0, "reason": "ignored",
                  "oracle": "S/S", "official_trigger": 0, "locations": ""})
    refs.append(None)
    fault = {"status": "ok", "reason": "", "fault_kind": "replacement", "fault_point_ids": sorted(fault_points),
             "locations": [{"index": 0, "status": "mapped", "points": sorted(fault_points)}]}
    return write_dataset(destination, manifest=dict(MANIFEST), tests=tests, refs=refs, fault=fault, verify=Dataset,
                         source_map=[[i + 1, "A.java", i + 1, 0, "A#m()V", "line"] for i in range(n_points)])


class DatasetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "data"

    def tearDown(self):
        self.tmp.cleanup()

    def round_trip(self, traces, n_points, **kw):
        build(self.out, traces, n_points, **kw)
        data = Dataset(self.out)
        self.assertEqual([list(t) for _, t in data.expanded()], [list(t) for t in traces])
        return data

    def test_random(self):
        rng = random.Random(1)
        traces = [[rng.randint(1, 50) for _ in range(rng.randint(0, 400))] for _ in range(60)]
        self.round_trip(traces + traces[:10], 50)

    def test_edges(self):
        data = self.round_trip([[], [1], [1], []], 1, statuses=["T", "T", "F", "T"])
        self.assertEqual((len(data.lengths), data.manifest["counts"]["cc"]), (2, 1))
        self.assertEqual(self.round_trip([], 1).manifest["counts"]["included"], 0)
        self.round_trip([[7] * 3_000_000], 9)

    def test_id_width(self):
        self.assertEqual(self.round_trip([[65535]], 65535).width, 2)
        self.assertEqual(self.round_trip([[65536]], 65536).width, 4)

    def test_memory_trace(self):
        trace = MemoryTrace([1, 2, 1], 2)
        row = {"test_id": "T1", "name": "a", "status": "F", "cc": -1, "included": 1, "reason": "", "oracle": "",
               "official_trigger": 0, "locations": ""}
        fault = {"status": "unavailable", "reason": "unlabelled", "fault_kind": "none", "fault_point_ids": [],
                 "locations": []}
        write_dataset(self.out, manifest={**MANIFEST, "labels": {"status": "unavailable"}}, tests=[row], refs=[trace],
                      source_map=[[1, "a.c", 1, 0, "f", "x"], [2, "a.c", 2, 0, "f", "x"]], fault=fault, verify=Dataset)
        data = Dataset(self.out)
        self.assertEqual((list(data.trace(0)), data.manifest["counts"]["cc"]), ([1, 2, 1], None))

    def test_damage_is_detected(self):
        for name in ("traces.bin.zst", "tests.tsv.zst", "source_map.tsv.zst", "fault.json"):
            shutil.rmtree(self.out, ignore_errors=True)
            build(self.out, [[1, 2], [2]], 3)
            path = self.out / name
            path.write_bytes(path.read_bytes()[:-1])
            with self.assertRaises(DatasetError):
                Dataset(self.out)
        for change in ({"format": "efl-dataset-v2"}, {"traces": {"encoding": "varint"}}):
            shutil.rmtree(self.out, ignore_errors=True)
            build(self.out, [[1, 2], [2]], 3)
            path = self.out / "manifest.json"
            path.write_text(json.dumps({**json.loads(path.read_text()), **change}))
            with self.assertRaises(DatasetError):
                Dataset(self.out)

    def test_checked_in_fixture(self):
        data = Dataset(FIXTURE)
        rows = {t.name.split("::")[1]: t for t in data.tests}
        self.assertEqual((rows["fails"].status, rows["hitsFault"].cc, rows["clean"].cc), ("F", 1, 0))
        self.assertEqual(rows["ignored"].included, False)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Compare whole-class traces with one-JVM-per-test traces of one bug.

usage: compare_isolated.py <defects4j executable> <work dir> <Project> <bug> [tests per bug]
The checkout must exist in <work dir>/checkouts (--keep-checkouts).
"""
import array
import os
import random
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from defects4j_efl_instrumenter.agent import ensure_agent
from defects4j_efl_instrumenter.commands import configure_java_home
from defects4j_efl_instrumenter.dataset_v3 import id_width
from defects4j_efl_instrumenter.execution import ExecOptions, covers, run_class
from defects4j_efl_instrumenter.metadata import collect_metadata
from defects4j_efl_instrumenter.progress import ConsoleReporter
from defects4j_efl_instrumenter.runner import fault_of, scan_points

executable, work, project, bug = Path(sys.argv[1]), Path(sys.argv[2]).resolve(), sys.argv[3], int(sys.argv[4])
limit = int(sys.argv[5]) if len(sys.argv) > 5 else 30
configure_java_home(None)
agent = ensure_agent(executable, work, reporter=ConsoleReporter())
meta = collect_metadata(executable, project, bug, work / "checkouts" / project / f"v{bug}")
scratch = work / "scratch" / f"isolated-{project}-{bug}"
shutil.rmtree(scratch, ignore_errors=True)
scratch.mkdir(parents=True)
mapping, rows = scan_points(meta, agent, "relevant", scratch)
fault = fault_of(executable, meta, agent, rows, scratch)
common = {"mapping": mapping, "width": id_width(len(rows)), "n_points": len(rows)}
whole = []
for number, name in enumerate(sorted({*meta.tests_relevant_classes, *(t.split("::")[0] for t in meta.tests_trigger_methods)})):
    (scratch / f"w{number}").mkdir()
    whole += [o for o in run_class(meta, agent, name, scratch / f"w{number}", ExecOptions(), **common).outcomes
              if o.trace and o.status in "TF"]
triggers = set(meta.tests_trigger_methods)
rng = random.Random(0)
sample = [o for o in whole if o.name in triggers]
rest = [o for o in whole if o.name not in triggers]
sample += rng.sample(rest, min(len(rest), max(0, limit - len(sample))))
flags = lambda o: [any(covers(o.coverage, p) for p in l["points"]) for l in fault["locations"]]
read = lambda o: array.array("H" if common["width"] == 2 else "I", b"".join(o.trace.blocks()))
same = status = setdiff = flagdiff = replay = 0
for number, o in enumerate(sample):
    (scratch / f"i{number}").mkdir()
    alone = [a for a in run_class(meta, agent, o.run_class, scratch / f"i{number}", ExecOptions(), only=[o.display],
                                  **common).outcomes if a.display == o.display]
    if not alone or alone[0].trace is None:
        print("isolated run has no trace:", o.name)
        status += 1
        continue
    a = alone[0]
    replay += o.replayed > 0
    status += a.status != o.status
    flagdiff += flags(a) != flags(o)
    if a.trace.sha256 == o.trace.sha256:
        same += 1
        continue
    x, y = set(read(a)), set(read(o))
    setdiff += x != y
    print(f"differs {o.name}: len isolated {a.trace.length} whole {o.trace.length}, "
          f"points only isolated {len(x - y)} only whole {len(y - x)}, status {a.status}/{o.status}, "
          f"fault flags equal {flags(a) == flags(o)}")
print(f"{project}-{bug}: tests {len(sample)} identical {same} coverage_differs {setdiff} status_differs {status} "
      f"fault_flags_differ {flagdiff} with_replay {replay}")
shutil.rmtree(scratch, ignore_errors=True)

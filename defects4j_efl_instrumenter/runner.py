from __future__ import annotations

import concurrent.futures
import json
import os
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from . import __version__
from .agent import ensure_agent, source_digest
from .commands import d4j, query_bug_ids, run_command
from .dataset_v3 import FORMAT, Dataset, id_width, write_dataset
from .execution import ClassRun, ExecOptions, Outcome, covers, run_class
from .faultmap import Element, SourceIndex, build_fault
from .labels import load_labels
from .metadata import collect_metadata
from .models import AgentBuild, BugRef, VersionMetadata
from .oracle import judge
from .patch import parse_patch
from .progress import ConsoleReporter, LogLevel

# The Defects4J v1.2 population used by TriCoCo and EVANS.
PAPER_PROFILE: dict[str, range] = {
    "Chart": range(1, 27),
    "Closure": range(1, 134),
    "Lang": range(1, 66),
    "Math": range(1, 107),
    "Mockito": range(1, 39),
    "Time": range(1, 28),
}
PROFILES = ("d4j-v1.2", "scd4fl-2024")


@dataclass
class Options:
    test_selection: str = "relevant"  # relevant | all | trigger (classes that contain a trigger test)
    instrument_scope: str = "relevant"  # relevant | modified | all
    execution: ExecOptions = field(default_factory=ExecOptions)
    keep_checkouts: bool = False
    keep_raw_traces: bool = False
    cache_mode: str = "reuse"
    # complete in-memory check of the written dataset up to this many unique events
    verify_events: int = 50_000_000


def discover_projects(executable: Path) -> list[str]:
    completed = d4j(executable, ["pids"])
    return sorted(line.strip() for line in completed.stdout.splitlines() if line.strip())


def profile_bugs(executable: Path) -> tuple[list[BugRef], list[BugRef]]:
    """(usable, deprecated in the installed Defects4J) bugs of the paper population."""
    usable: list[BugRef] = []
    missing: list[BugRef] = []
    for project, values in PAPER_PROFILE.items():
        active = set(query_bug_ids(executable, project, False))
        for value in values:
            (usable if value in active else missing).append(BugRef(project, value))
    return usable, missing


def resolve_bugs(
    executable: Path,
    *,
    projects: set[str] | None,
    bug_ids: set[int] | None,
    include_deprecated: bool,
    profile: str | None,
) -> list[BugRef]:
    chosen = {p.lower() for p in projects} if projects else None
    if profile:
        usable, missing = profile_bugs(executable)
        refs = sorted(usable + missing, key=lambda b: (b.project, b.bug_id)) if include_deprecated else usable
    else:
        refs = [BugRef(p, v) for p in discover_projects(executable)
                if not chosen or p.lower() in chosen
                for v in query_bug_ids(executable, p, include_deprecated)]
    return [b for b in refs if (not chosen or b.project.lower() in chosen) and (not bug_ids or b.bug_id in bug_ids)]


def result_root(work: Path, bug: BugRef, selection: str) -> Path:
    return work / "results" / "defects4j" / bug.project / f"v{bug.bug_id}" / selection


def _checkout(executable: Path, bug: BugRef, destination: Path, reporter: ConsoleReporter) -> None:
    marker = destination / ".efl_compiled"
    if marker.is_file():
        return
    if destination.exists():
        shutil.rmtree(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    reporter.log(LogLevel.INFO, f"[CHECKOUT] {bug.key}")
    d4j(executable, ["checkout", "-p", bug.project, "-v", f"{bug.bug_id}b", "-w", str(destination)], timeout=1800)
    reporter.log(LogLevel.INFO, f"[COMPILE] {bug.key}")
    d4j(executable, ["compile", "-w", str(destination)], timeout=3600)
    marker.write_text("ok\n", encoding="utf-8")


def _missing_test_classes(meta: VersionMetadata, classes: list[str]) -> list[str]:
    return [c for c in classes
            if not any((d / (c.replace(".", "/") + ".class")).is_file() for d in meta.test_class_dirs)]


def _ensure_test_classes(executable: Path, meta: VersionMetadata, classes: list[str], reporter: ConsoleReporter) -> None:
    """`defects4j export -p cp.test` runs the compile target again; in Mockito 12-38 (Ant build.xml) that
    deletes the compiled tests. Recompile once if a selected test class has no class file; fail otherwise."""
    if not _missing_test_classes(meta, classes):
        return
    reporter.log(LogLevel.INFO, f"[RECOMPILE] {meta.project}-{meta.bug_id}: test classes missing after export")
    d4j(executable, ["compile", "-w", str(meta.root)], timeout=3600)
    missing = _missing_test_classes(meta, classes)
    if missing:
        raise RuntimeError(f"{len(missing)} selected test classes have no class file, e.g. {missing[:3]}")


def _write_lines(path: Path, values: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{value}\n" for value in values), encoding="utf-8")


def _relative(path: Path, root: Path) -> str:
    value = path.resolve().relative_to(root.resolve()).as_posix()
    return "" if value == "." else value


def scan_points(meta: VersionMetadata, agent: AgentBuild, scope: str, scratch: Path) -> tuple[Path, list[list[Any]]]:
    """Enumerate the points of the instrumented classes; returns mapping file and source map rows."""
    selected = {"all": [], "modified": meta.classes_modified,
                "relevant": sorted({*meta.classes_relevant, *meta.classes_modified})}[scope]
    bins, names, roots = scratch / "bins.txt", scratch / "classes.txt", scratch / "sources.txt"
    mapping, table = scratch / "mapping.tsv", scratch / "source_map.tsv"
    _write_lines(bins, meta.class_dirs)
    _write_lines(names, selected)
    _write_lines(roots, (f"{d}\t{_relative(d, meta.root)}" for d in meta.source_dirs))
    run_command(["java", *agent.java_options, "-cp", str(agent.jar), "org.efl.defects4j.tools.ClassScanner",
                 str(bins), str(names) if selected else "-", str(roots), str(mapping), str(table)])
    rows = [line.split("\t") for line in table.read_text(encoding="utf-8").split("\n")[1:-1]]
    if not rows:
        raise RuntimeError("no points: none of the selected classes has line numbers")
    return mapping, rows


def build_index(meta: VersionMetadata, agent: AgentBuild, rows: list[list[Any]], files: set[str],
                scratch: Path) -> SourceIndex:
    points: dict[str, dict[int, list[int]]] = {}
    for row in rows:
        if row[1] in files:
            points.setdefault(row[1], {}).setdefault(int(row[2]), []).append(int(row[0]))
    listing, output = scratch / "parse.txt", scratch / "statements.tsv"
    existing = sorted(f for f in files if (meta.root / f).is_file())
    _write_lines(listing, (meta.root / f for f in existing))
    run_command(["java", *agent.java_options, "-cp", str(agent.jar), "org.efl.defects4j.tools.StatementScanner",
                 str(listing), str(output)])
    elements: dict[str, list[Element]] = {}
    prefix = str(meta.root) + "/"
    for line in output.read_text(encoding="utf-8").splitlines():
        file, kind, first, last, body = line.split("\t")
        elements.setdefault(file.removeprefix(prefix), []).append(Element(kind, int(first), int(last), int(body)))
    return SourceIndex(meta.root, [_relative(d, meta.root) for d in meta.source_dirs], points, elements)


def fault_of(executable: Path, meta: VersionMetadata, agent: AgentBuild, rows: list[list[Any]],
             scratch: Path) -> dict[str, Any]:
    root = executable.parents[2]
    runs = parse_patch(root / "framework" / "projects" / meta.project / "patches" / f"{meta.bug_id}.src.patch")
    runs = [r for r in runs if r.file.endswith(".java")]
    labels = load_labels().get((meta.project, meta.bug_id))
    files = {r.file for r in runs}
    if labels:
        source_dirs = [_relative(d, meta.root) for d in meta.source_dirs]
        names = {f for f, _ in [*labels.changed, *labels.omissions, *(c for v in labels.candidates.values() for c in v)]}
        for name in names:
            files |= {c for c in [name, *(f"{d}/{name}" for d in source_dirs)] if (meta.root / c).is_file()}
    return build_fault(runs, labels, build_index(meta, agent, rows, files, scratch))


def _toolchain() -> dict[str, str]:
    java = subprocess.run(["java", "-version"], text=True, stderr=subprocess.PIPE, check=False).stderr.splitlines()
    zstd = subprocess.run(["zstd", "--version"], text=True, stdout=subprocess.PIPE, check=False).stdout.strip()
    return {"java": java[0] if java else "", "zstd": zstd}


def _fingerprint(options: Options, code: str) -> dict[str, Any]:
    execution = asdict(options.execution)
    return {"code_sha256": code, "instrument_scope": options.instrument_scope,
            "event_cap": execution["event_cap"], "timeout": execution["timeout"],
            "byte_limit": execution["byte_limit"], "max_heap": execution["max_heap"]}


def _cached(output: Path, fingerprint: dict[str, Any]) -> bool:
    try:
        manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return (manifest.get("format") == FORMAT and manifest.get("options") == fingerprint
            and all((output / name).stat().st_size == entry["bytes"] if (output / name).is_file() else False
                    for name, entry in manifest["files"].items()))


def _run_all(meta, agent, classes, scratch, options, bug, reporter, *, mapping=None, width=2, n_points=0):
    runs: dict[str, ClassRun] = {}
    used = 0
    label = "traced" if mapping else "plain"
    for number, name in enumerate(classes, 1):
        target = scratch / label / f"c{number}"
        target.mkdir(parents=True)
        runs[name] = run_class(meta, agent, name, target, options.execution, mapping=mapping, width=width,
                               n_points=n_points, byte_budget=options.execution.byte_limit - used if mapping else None)
        if mapping:
            used += sum(p.stat().st_size for p in target.glob("jvm*/trace.bin.gz"))
        reporter.progress(number, len(classes), label=f"{bug.key} {label}", detail=name)
    return runs


def instrument_bug(executable: Path, work: Path, bug: BugRef, agent: AgentBuild, options: Options,
                   reporter: ConsoleReporter) -> Path:
    output = result_root(work, bug, options.test_selection)
    code = source_digest()
    fingerprint = _fingerprint(options, code)
    if options.cache_mode == "reuse" and _cached(output, fingerprint):
        reporter.log(LogLevel.INFO, f"[CACHE HIT] {bug.key}")
        return output
    started = time.monotonic()
    times: dict[str, float] = {}

    def lap(name: str) -> None:
        times[name] = round(time.monotonic() - started - sum(times.values()), 2)

    checkout = work / "checkouts" / bug.project / f"v{bug.bug_id}"
    scratch = work / "scratch" / bug.project / f"v{bug.bug_id}"
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        _checkout(executable, bug, checkout, reporter)
        lap("checkout_compile")
        meta = collect_metadata(executable, bug.project, bug.bug_id, checkout)
        trigger_classes = [t.split("::")[0] for t in meta.tests_trigger_methods]
        classes = {"relevant": meta.tests_relevant_classes, "all": meta.tests_all_classes,
                   "trigger": []}[options.test_selection]
        classes = sorted({*classes, *trigger_classes})
        _ensure_test_classes(executable, meta, classes, reporter)
        mapping, rows = scan_points(meta, agent, options.instrument_scope, scratch)
        fault = fault_of(executable, meta, agent, rows, scratch)
        lap("metadata_and_mapping")
        width = id_width(len(rows))
        plain = _run_all(meta, agent, classes, scratch, options, bug, reporter)
        lap("plain_run")
        traced = _run_all(meta, agent, classes, scratch, options, bug, reporter, mapping=mapping, width=width,
                          n_points=len(rows))
        lap("traced_run")
        errors = [e for run in traced.values() for e in run.agent_errors]
        if any(e.startswith(("failed to instrument", "trace writer")) for e in errors):
            raise RuntimeError(f"agent errors: {errors[:5]}")

        plain_list = [o for run in plain.values() for o in run.outcomes]
        traced_list = [o for run in traced.values() for o in run.outcomes]
        report = judge(plain_list, traced_list, meta.tests_trigger_methods)
        traced_by_key = {o.key: o for o in traced_list}
        available = fault["status"] != "unavailable"
        tests, refs = [], []
        for number, verdict in enumerate(report.verdicts, 1):
            run: Outcome | None = traced_by_key.get(verdict.outcome.key)
            flags = [l["index"] for l in fault["locations"]
                     if run is not None and any(covers(run.coverage, p) for p in l["points"])]
            cc = -1 if not available else int(verdict.included and verdict.status == "T" and bool(flags))
            tests.append({"test_id": f"T{number}", "name": verdict.name, "status": verdict.status, "cc": cc,
                          "included": int(verdict.included), "reason": verdict.reason, "oracle": verdict.oracle,
                          "official_trigger": int(verdict.official_trigger),
                          "locations": ",".join(map(str, flags))})
            refs.append(run.trace if verdict.included and run else None)
        excluded: dict[str, int] = {}
        for verdict in report.verdicts:
            if not verdict.included:
                excluded[verdict.reason] = excluded.get(verdict.reason, 0) + 1
        outside = {p for run in traced.values() for bits in run.outside_coverage
                   for p in fault["fault_point_ids"] if covers(bits, p)}
        failing_flags = sorted({i for t in tests if t["status"] == "F" and t["included"]
                                for i in map(int, filter(None, t["locations"].split(",")))})
        included_f = sum(1 for t in tests if t["included"] and t["status"] == "F")
        empty = sum(1 for r in refs if r is not None and r.length == 0)
        manifest = {
            "instrumenter": {"name": "defects4j_instrumenter", "version": __version__, "code_sha256": code},
            "benchmark": {"name": "defects4j", "version": "3.0.1", "project": bug.project, "bug": str(bug.bug_id),
                          "subproject": ""},
            "toolchain": _toolchain(),
            "options": fingerprint,
            "selection": options.test_selection,
            "granularity": "bytecode_line_entry",
            "instrument_scope": options.instrument_scope,
            "status": "ok" if included_f else "no_failing_test",
            "labels": {"status": fault["status"], "reason": fault["reason"], "fault_kind": fault["fault_kind"],
                       "cc_definition": "passing test that executes a point of at least one fault location"},
            "completeness": {
                "truncated": sum(1 for o in traced_list if o.truncated != "-"),
                "cap": options.execution.event_cap, "byte_limit": options.execution.byte_limit,
                "excluded_by_reason": dict(sorted(excluded.items())), "empty_traces_included": empty,
            },
            "oracle": {
                "source": "junit_whole_class_run_without_agent", "trigger_set": meta.tests_trigger_methods,
                "failing_set": report.failing, "mismatches": report.mismatches,
                "class_failures": {n: r.class_failures for n, r in plain.items() if r.class_failures},
            },
            "execution": {
                "test_classes": len(classes), "jvms": sum(r.jvms for r in [*plain.values(), *traced.values()]),
                "events_outside_tests": sum(r.outside_events for r in traced.values()),
                "fault_points_executed_outside_tests": sorted(outside),
                "replayed_initialiser_events": sum(o.replayed for o in traced_list),
                "fault_locations_executed_by_failing_tests": failing_flags,
                "agent_notes": errors[:20],
            },
        }
        small = sum(r.length for r in refs if r is not None) <= options.verify_events
        payload = write_dataset(output, manifest=manifest, tests=tests, refs=refs, source_map=rows, fault=fault,
                                verify=Dataset if small else None)
        lap("write")
        log = work / "logs" / f"{bug.project}-{bug.bug_id}.{options.test_selection}.json"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(json.dumps({
            "bug": bug.key, "seconds": round(time.monotonic() - started, 2), "phases": times,
            "raw_trace_bytes": sum(p.stat().st_size for p in scratch.glob("traced/*/jvm*/trace.bin.gz")),
            "dataset_bytes": sum(p.stat().st_size for p in output.iterdir()), "counts": payload["counts"],
            "tests": [[o.name, o.status, o.reason, o.millis, o.exception, o.message[:200]] for o in plain_list],
            "traced": [[o.name, o.status, o.millis, o.events, o.replayed] for o in traced_list],
        }, indent=0) + "\n", encoding="utf-8")
        reporter.log(LogLevel.INFO, f"[INSTRUMENTED] {bug.key}: {json.dumps(payload['counts'])}")
        return output
    finally:
        if not options.keep_raw_traces:
            shutil.rmtree(scratch, ignore_errors=True)
        if not options.keep_checkouts:
            shutil.rmtree(checkout, ignore_errors=True)


def _available_memory_bytes() -> int | None:
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def resolve_instrument_jobs(jobs: int) -> tuple[int, str]:
    """Bugs processed concurrently. Test classes of one bug share a checkout and stay sequential."""
    if jobs < 0:
        raise ValueError("instrument jobs must be >= 0 (0 means auto)")
    if jobs > 0:
        return jobs, f"explicit={jobs}"
    cpu_count = os.cpu_count() or 1
    memory = _available_memory_bytes()
    memory_workers = 4 if memory is None else max(1, memory // (3 * 1024**3))
    return max(1, min(8, cpu_count // 2, memory_workers)), f"auto cpu={cpu_count}, memory={memory}, cap=8"


def instrument_suite(
    executable: Path,
    work: Path,
    bugs: list[BugRef],
    options: Options,
    *,
    jobs: int = 4,
    rebuild_agent: bool = False,
    reporter: ConsoleReporter | None = None,
) -> list[Path]:
    if not bugs:
        raise RuntimeError("No Defects4J bugs matched the selection")
    reporter = reporter or ConsoleReporter()
    work = work.expanduser().resolve()
    work.mkdir(parents=True, exist_ok=True)
    agent = ensure_agent(executable, work, reporter=reporter, rebuild=rebuild_agent)
    workers, detail = resolve_instrument_jobs(jobs)
    reporter.log(LogLevel.INFO, f"Defects4J instrumentation: bugs={len(bugs)}, jobs={workers} ({detail})")
    completed: list[Path] = []
    failures: list[str] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {executor.submit(instrument_bug, executable, work, bug, agent, options, reporter): bug for bug in bugs}
        for done, future in enumerate(concurrent.futures.as_completed(futures), 1):
            bug = futures[future]
            try:
                completed.append(future.result())
            except Exception as exc:  # one broken bug must not stop the suite; it is reported at the end
                failures.append(f"{bug.key}: {type(exc).__name__}: {exc}")
                reporter.log(LogLevel.ERROR, failures[-1])
            reporter.progress(done, len(bugs), label="Defects4J bugs", detail=bug.key)
    listing = work / "instrumentation_failures.txt"
    if failures:
        listing.write_text("\n".join(failures) + "\n", encoding="utf-8")
        raise RuntimeError("Defects4J instrumentation failed:\n" + "\n".join(failures))
    listing.unlink(missing_ok=True)
    return sorted(completed)


def inspect_results(work_or_results: Path) -> list[dict[str, object]]:
    root = work_or_results.expanduser().resolve()
    payload: list[dict[str, object]] = []
    for path in sorted(root.rglob("manifest.json")):
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if manifest.get("format") == FORMAT and not path.parent.name.endswith(".tmp"):
            payload.append({"directory": str(path.parent), "bug": manifest["benchmark"], "status": manifest["status"],
                            "labels": manifest["labels"]["status"], "counts": manifest["counts"]})
    return payload

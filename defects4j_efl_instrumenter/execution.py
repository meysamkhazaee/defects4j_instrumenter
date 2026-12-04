"""Runs test classes, one JVM per class, with per-test time limits and resume after a killed JVM."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from .commands import kill_tree
from .dataset_v3 import TraceRef
from .models import AgentBuild, VersionMetadata

_DISPLAY = re.compile(r"^(.*)\(([\w.$]+)\)$", re.S)


def display_to_name(display: str) -> str:
    """JUnit ``method(Class)`` -> Defects4J ``Class::method`` (parameter index kept)."""
    match = _DISPLAY.match(display)
    return f"{match[2]}::{match[1]}" if match else display


@dataclass
class Outcome:
    run_class: str
    display: str
    occurrence: int
    status: str = "U"  # T, F, U, S
    reason: str = ""
    exception: str = "-"
    message: str = "-"
    millis: int = 0
    jvm: int = 0
    trace: TraceRef | None = None
    truncated: str = "-"
    events: int = 0
    replayed: int = 0
    coverage: bytes = b""

    @property
    def key(self) -> tuple[str, str, int]:
        return self.run_class, self.display, self.occurrence

    @property
    def name(self) -> str:
        base = display_to_name(self.display)
        if self.occurrence > 1:
            base += f"#{self.occurrence}"
        return base


@dataclass
class ClassRun:
    outcomes: list[Outcome] = field(default_factory=list)
    class_failures: list[str] = field(default_factory=list)
    agent_errors: list[str] = field(default_factory=list)
    outside_events: int = 0
    outside_coverage: list[bytes] = field(default_factory=list)
    jvms: int = 0
    seconds: float = 0.0


@dataclass
class ExecOptions:
    timeout: float = 300.0
    max_heap: str = "4g"
    event_cap: int = 0
    byte_limit: int = 4 << 30
    min_free_bytes: int = 10 << 30


def _environment() -> dict[str, str]:
    env = os.environ.copy()
    for name in ("JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "JDK_JAVA_OPTIONS", "CLASSPATH", "DISPLAY"):
        env.pop(name, None)
    env["TZ"] = "America/Los_Angeles"  # as Defects4J does
    return env


def run_class(
    meta: VersionMetadata,
    agent: AgentBuild,
    test_class: str,
    scratch: Path,
    options: ExecOptions,
    *,
    mapping: Path | None = None,
    width: int = 2,
    n_points: int = 0,
    byte_budget: int | None = None,
    only: list[str] | None = None,
) -> ClassRun:
    """Run one class; with ``mapping`` the agent traces it. Tests after a killed test run in a new JVM."""
    result = ClassRun()
    done: dict[str, None] = {}
    planned: dict[str, int] | None = None
    started = time.monotonic()
    attempt = 0
    while True:
        attempt += 1
        if shutil.disk_usage(scratch.parent).free < options.min_free_bytes:
            raise RuntimeError("free disk space is below the limit")
        directory = scratch / f"jvm{attempt}"
        directory.mkdir(parents=True)
        before = len(result.outcomes)
        left = None if byte_budget is None else max(1, byte_budget - sum(
            p.stat().st_size for p in scratch.glob("jvm*/trace.bin.gz")))
        plan, killed = _one_jvm(meta, agent, test_class, directory, options, result, mapping, width, n_points,
                                left, only, list(done))
        result.jvms += 1
        if planned is None:
            planned = {}
            for name in plan:
                planned[name] = planned.get(name, 0) + 1
        for outcome in result.outcomes[before:]:
            outcome.jvm = attempt
            done[outcome.display] = None
        remaining = [name for name in planned if name not in done and (only is None or name in only)]
        if not killed or not remaining or len(result.outcomes) == before:
            seen: dict[str, int] = {}
            for outcome in result.outcomes:
                seen[outcome.display] = seen.get(outcome.display, 0) + 1
            for name, count in planned.items():
                if only is not None and name not in only:
                    continue
                for number in range(seen.get(name, 0) + 1, count + 1):
                    reason = "class_setup_failure" if result.class_failures else "not_run"
                    result.outcomes.append(Outcome(test_class, name, number, "U", reason, jvm=attempt))
            break
    result.seconds = time.monotonic() - started
    return result


def _one_jvm(meta, agent, test_class, directory, options, result, mapping, width, n_points, byte_limit, only, skip):
    events = directory / "events.tsv"
    command = [f"{os.environ['JAVA_HOME']}/bin/java" if os.environ.get("JAVA_HOME") else "java", *agent.java_options,
               f"-Xmx{options.max_heap}", "-XX:+UseSerialGC", "-XX:-UsePerfData", "-XX:ErrorFile=/dev/null",
               "-Djava.awt.headless=true", "-Dfile.encoding=UTF-8", "-Duser.language=en", "-Duser.country=US"]
    if mapping is not None:
        properties = directory / "agent.properties"
        properties.write_text(f"mapping={mapping}\noutput_dir={directory}\nevent_cap={options.event_cap}\n"
                              f"byte_limit={byte_limit or 0}\n", encoding="utf-8")
        command.append(f"-javaagent:{agent.jar}={properties}")
    skip_file = only_file = "-"
    if skip:
        skip_file = str(directory / "skip.txt")
        Path(skip_file).write_text("\n".join(skip) + "\n", encoding="utf-8")
    if only is not None:
        only_file = str(directory / "only.txt")
        Path(only_file).write_text("\n".join(only) + "\n", encoding="utf-8")
    # Defects4J runs tests inside Ant, whose JUnit 4.12 is loaded parent-first for every project; do the same
    junit = [str(agent.junit)] if agent.junit else []
    command += ["-cp", os.pathsep.join([*junit, meta.cp_test, str(agent.jar)]),
                "org.efl.defects4j.tools.TestRunner", test_class, str(events), skip_file, only_file]
    plan: list[str] = []
    open_test: tuple[Outcome, int] | None = None
    by_index: dict[int, Outcome] = {}
    finished = False
    kill_reason = ""
    with (directory / "stderr.txt").open("wb") as stderr:
        process = subprocess.Popen(command, cwd=meta.root, env=_environment(), stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=stderr, start_new_session=True)
        try:
            offset, rest, last = 0, b"", time.monotonic()
            pause = 0.01
            while True:
                ended = process.poll() is not None
                if events.is_file():
                    with events.open("rb") as stream:
                        stream.seek(offset)
                        data = stream.read()
                    offset += len(data)
                    *lines, rest = (rest + data).split(b"\n")
                    for raw in lines:
                        parts = raw.decode("utf-8", "replace").split("\t")
                        kind = parts[0]
                        last = time.monotonic()
                        if kind == "P":
                            plan.append(parts[1])
                        elif kind == "S":
                            outcome = Outcome(test_class, parts[3], int(parts[2]))
                            open_test = (outcome, int(parts[1]))
                        elif kind == "E" and open_test:
                            outcome, number = open_test
                            outcome.status, outcome.millis = parts[2], int(parts[3])
                            outcome.exception, outcome.message = parts[4], parts[5]
                            if outcome.status == "S":
                                outcome.reason = "assumption"
                            by_index[number] = outcome
                            result.outcomes.append(outcome)
                            open_test = None
                        elif kind == "I":
                            result.outcomes.append(Outcome(test_class, parts[1], 1, "S", "ignored"))
                        elif kind == "C":
                            result.class_failures.append("\t".join(parts[1:]))
                        elif kind == "Z":
                            finished = True
                        elif kind == "X":
                            result.class_failures.append("runner: " + parts[1])
                            finished = True
                if ended:
                    break
                if time.monotonic() - last > options.timeout:
                    kill_reason = "timeout"
                    break
                time.sleep(pause)
                pause = min(0.2, pause * 1.5)
        finally:
            kill_tree(process)
    if open_test:
        outcome = open_test[0]
        outcome.status, outcome.reason = "U", kill_reason or "jvm_exit"
        result.outcomes.append(outcome)
    elif not finished and kill_reason:
        result.class_failures.append("runner: " + kill_reason)
    if mapping is not None:
        _read_traces(directory, by_index, result, width, n_points)
    if not plan and not result.outcomes and not finished:
        tail = (directory / "stderr.txt").read_bytes()[-2000:].decode("utf-8", "replace")
        raise RuntimeError(f"test JVM for {test_class} did not start (exit {process.returncode}): {tail}")
    return plan, not finished


def _read_traces(directory: Path, by_index: dict[int, Outcome], result: ClassRun, width: int, n_points: int) -> None:
    log = directory / "agent.log"
    if log.is_file():
        for line in log.read_text(encoding="utf-8").splitlines():
            kind, _, value = line.partition("\t")
            if kind == "error":
                result.agent_errors.append(value)
            elif kind == "outside_events":
                result.outside_events += int(value)
    outside = directory / "outside.bin"
    if outside.is_file():
        result.outside_coverage.append(outside.read_bytes())
    index = directory / "index.tsv"
    if not index.is_file():
        return
    size = (n_points + 1 + 7) // 8
    coverage = (directory / "coverage.bin").read_bytes()
    rows = [r.split("\t") for r in index.read_text(encoding="utf-8").split("\n")[:-1]]
    for number, row in enumerate(rows):
        outcome = by_index.get(int(row[0]))
        bits = coverage[number * size:(number + 1) * size]
        if outcome is None or len(bits) != size:
            continue
        outcome.events, outcome.replayed, outcome.truncated = int(row[3]), int(row[5]), row[6]
        outcome.coverage = bits
        outcome.trace = TraceRef(directory / "trace.bin.gz", int(row[1]), int(row[2]), int(row[4]), row[7], width)


def covers(bits: bytes, point: int) -> bool:
    return bool(bits) and bool(bits[point >> 3] >> (point & 7) & 1)

from __future__ import annotations

import fcntl
import hashlib
import sys
from pathlib import Path

from .commands import run_command
from .models import AgentBuild
from .progress import ConsoleReporter, LogLevel


def agent_source_root() -> Path:
    return Path(__file__).resolve().parents[1] / "java-agent"


def junit_jar(executable: Path) -> Path:
    jars = sorted((executable.parents[2] / "framework" / "projects" / "lib").glob("junit-4*.jar"))
    if not jars:
        raise RuntimeError("no JUnit 4 jar in framework/projects/lib")
    return jars[0]


def source_digest() -> str:
    """Hash of the code that determines the data: Python package and Java sources."""
    digest = hashlib.sha256()
    package = Path(__file__).resolve().parent
    root = agent_source_root()
    for path in [*sorted(package.glob("*.py")), package / "labels" / "fld.tsv",
                 root / "build.py", *sorted((root / "src").rglob("*.java"))]:
        digest.update(path.name.encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def ensure_agent(executable: Path, work: Path, *, reporter: ConsoleReporter, rebuild: bool = False) -> AgentBuild:
    """Build the agent into the work directory, once per source state."""
    root = agent_source_root()
    digest = hashlib.sha256(b"".join(p.read_bytes() for p in [root / "build.py", *sorted((root / "src").rglob("*.java"))]))
    build = work / "agent" / digest.hexdigest()[:16]
    build.parent.mkdir(parents=True, exist_ok=True)
    marker = build / "complete"
    with (build.parent / "lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if rebuild or not marker.is_file():
            run_command([sys.executable, str(root / "build.py"), "--junit-jar", str(junit_jar(executable)),
                         "--build-dir", str(build)],
                        cwd=root, reporter=reporter, description="Building Defects4J EFL Java agent")
            marker.write_text("ok\n")
    jar = build / "defects4j-efl-agent.jar"
    reporter.log(LogLevel.INFO, f"Defects4J Java agent: {jar}")
    return AgentBuild(jar=jar, junit=junit_jar(executable))

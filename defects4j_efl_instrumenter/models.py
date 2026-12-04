from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class BugRef:
    project: str
    bug_id: int

    @property
    def key(self) -> str:
        return f"{self.project}/v{self.bug_id}"


@dataclass(frozen=True)
class AgentBuild:
    jar: Path
    junit: Path | None = None

    @property
    def java_options(self) -> list[str]:
        return ["--add-exports=java.base/jdk.internal.org.objectweb.asm=ALL-UNNAMED"]


@dataclass
class VersionMetadata:
    project: str
    bug_id: int
    root: Path
    source_dirs: list[Path] = field(default_factory=list)
    class_dirs: list[Path] = field(default_factory=list)
    test_source_dirs: list[Path] = field(default_factory=list)
    test_class_dirs: list[Path] = field(default_factory=list)
    classes_modified: list[str] = field(default_factory=list)
    classes_relevant: list[str] = field(default_factory=list)
    tests_all_classes: list[str] = field(default_factory=list)
    tests_relevant_classes: list[str] = field(default_factory=list)
    tests_trigger_methods: list[str] = field(default_factory=list)
    cp_compile: str = ""
    cp_test: str = ""

"""Defects4J minimised source patches (stored in the fixed -> buggy direction)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass
class ChangeRun:
    """One maximal run of changed lines. ``position`` is the buggy line before which fixed lines are inserted."""

    file: str
    position: int
    buggy: list[tuple[int, str]] = field(default_factory=list)
    fixed: list[tuple[int, str]] = field(default_factory=list)

    @property
    def kind(self) -> str:
        if not self.buggy:
            return "insertion"
        return "replacement" if self.fixed else "deletion"


def parse_patch(path: Path) -> list[ChangeRun]:
    """Return the changes as seen from the buggy version: ``deletion`` lines exist only in the buggy version."""
    runs: list[ChangeRun] = []
    file = ""
    current: ChangeRun | None = None
    left = right = old = new = 0
    for line in path.read_text(encoding="latin-1").split("\n"):
        line = line.rstrip("\r")
        if not left and not right:
            if line.startswith("+++ "):
                file = re.sub(r"^b/", "", line[4:].split("\t")[0].strip())
                continue
            match = _HUNK.match(line)
            if match:
                old, new = int(match[1]), int(match[3])
                left = int(match[2] or 1)
                right = int(match[4] or 1)
                # a count of 0 names the line before the change
                old += match[2] == "0"
                new += match[4] == "0"
                current = None
            continue
        mark, text = line[:1], line[1:]
        if mark == "\\":
            continue
        if mark in ("+", "-"):
            if current is None:
                current = ChangeRun(file, new)
                runs.append(current)
            if mark == "+":
                current.buggy.append((new, text))
                new, right = new + 1, right - 1
            else:
                current.fixed.append((old, text))
                old, left = old + 1, left - 1
        else:
            current = None
            old, new, left, right = old + 1, new + 1, left - 1, right - 1
    return runs

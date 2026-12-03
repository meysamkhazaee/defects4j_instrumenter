"""Manually labelled faulty lines and omission candidates (fault-localization-data, see labels/PROVENANCE.txt)."""
from __future__ import annotations

import functools
from dataclasses import dataclass, field
from pathlib import Path

OMISSION = "FAULT_OF_OMISSION"
LABEL_FILE = Path(__file__).resolve().parent / "labels" / "fld.tsv"
Key = tuple[str, int]


@dataclass
class BugLabels:
    changed: dict[Key, str] = field(default_factory=dict)
    omissions: list[Key] = field(default_factory=list)
    candidates: dict[Key, list[Key]] = field(default_factory=dict)
    unrankable: set[Key] = field(default_factory=set)


def _unescape(value: str) -> str:
    return value.replace("\\\\", "\0").replace("\\t", "\t").replace("\0", "\\")


@functools.lru_cache(maxsize=1)
def load_labels() -> dict[tuple[str, int], BugLabels]:
    result: dict[tuple[str, int], BugLabels] = {}
    with LABEL_FILE.open(encoding="utf-8") as stream:
        next(stream)
        for row in stream:
            project, bug, kind, file, line, value = row.rstrip("\n").split("\t")
            labels = result.setdefault((project, int(bug)), BugLabels())
            key = (file, int(line))
            if kind == "line":
                if value == OMISSION:
                    labels.omissions.append(key)
                else:
                    labels.changed[key] = _unescape(value)
            elif kind == "candidate":
                target, number = value.rsplit("#", 1)
                labels.candidates.setdefault(key, []).append((target, int(number)))
            else:
                labels.unrankable.add(key)
    return result

"""Fault locations of one bug: changed runs of the patch plus labelled omissions, mapped to points.

Only static inputs are used (patch, labels, buggy source, class files): no coverage and no test outcome.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .labels import BugLabels, Key
from .patch import ChangeRun

_STRUCTURAL = re.compile(r"^(?:[{}()\[\];,\s]|\b(?:else|try|finally|do)\b)*$")
_IMPORT = re.compile(r"^\s*(?:import|package)\b")
# a line that only opens a block or a switch case: "} else {", "do {", "try {", "finally {", "case X:", "default:"
_OPENER = re.compile(r"^\s*\}?\s*(?:(?:else|do|try|finally)\s*\{|(?:case\b.*|default\s*):)\s*$")


@dataclass(frozen=True)
class Element:
    kind: str
    first: int
    last: int
    body_last: int


def code_mask(text: str) -> list[str]:
    """Source lines with comments blanked (strings kept)."""
    out, i, n, state = [], 0, len(text), ""
    while i < n:
        two, ch = text[i:i + 2], text[i]
        if state == "":
            if two == "//":
                state = "//"
                i += 2
                continue
            if two == "/*":
                state = "/*"
                i += 2
                continue
            if ch in "\"'":
                state = ch
            out.append(ch)
        elif state == "//":
            if ch == "\n":
                state = ""
                out.append(ch)
        elif state == "/*":
            if two == "*/":
                state = ""
                i += 2
                out.append(" ")
                continue
            if ch == "\n":
                out.append(ch)
        else:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == state or ch == "\n":
                state = ""
        i += 1
    return "".join(out).split("\n")


class SourceIndex:
    """Points and statement ranges of the buggy sources, keyed by path relative to the checkout."""

    def __init__(self, root: Path, source_dirs: list[str], points: dict[str, dict[int, list[int]]],
                 elements: dict[str, list[Element]]):
        self.root, self.source_dirs, self.points, self.elements = root, source_dirs, points, elements
        self._lines: dict[str, list[str]] = {}
        self._code: dict[str, list[str]] = {}

    def resolve(self, file: str) -> str | None:
        """Full relative path of a path that may lack the source directory."""
        for candidate in [file, *(f"{d}/{file}" if d else file for d in self.source_dirs)]:
            if (self.root / candidate).is_file():
                return candidate
        return None

    def lines(self, file: str) -> list[str]:
        if file not in self._lines:
            text = (self.root / file).read_text(encoding="latin-1").replace("\r\n", "\n").replace("\r", "\n")
            self._lines[file] = text.split("\n")
            self._code[file] = code_mask(text)
        return self._lines[file]

    def text(self, file: str, line: int) -> str | None:
        lines = self.lines(file)
        return lines[line - 1] if 1 <= line <= len(lines) else None

    def is_code(self, file: str, line: int) -> bool:
        self.lines(file)
        value = self._code[file][line - 1] if line <= len(self._code[file]) else ""
        return bool(value.strip()) and not _IMPORT.match(value) and not _STRUCTURAL.match(value)

    def is_opener(self, file: str, line: int) -> bool:
        self.lines(file)
        code = self._code[file]
        return line <= len(code) and bool(_OPENER.match(code[line - 1]))

    def _block_entry(self, file: str, line: int) -> dict[str, Any]:
        """First statement of the block or case group that the line opens, inside the same method."""
        points = self.points.get(file) or {}
        code = self._code[file]
        elements = self.elements.get(file, [])
        methods = [e for e in elements if e.kind in ("method", "init", "lambda") and e.first <= line <= e.body_last]
        if not points or not methods:
            return {"line": line, "rule": "unmapped", "reason": "no_statement", "points": []}
        method = min(methods, key=lambda e: e.body_last - e.first)
        depth = 0
        for number in range(line + 1, method.body_last + 1):
            first = [e for e in elements if e.first == number and e.kind in ("stmt", "local", "header")]
            if first:
                last = max(e.last for e in first)
                ids = sorted({p for n in range(number, last + 1) for p in points.get(n, [])})
                if not ids:
                    return {"line": line, "rule": "unmapped", "reason": "compile_time_constant_or_no_bytecode",
                            "points": []}
                return {"line": line, "rule": "block_entry", "range": [number, last], "points": ids}
            depth += code[number - 1].count("{") - code[number - 1].count("}")
            if depth < 0:  # the block closed before any statement
                break
        return {"line": line, "rule": "unmapped", "reason": "empty_block", "points": []}

    def map_line(self, file: str, line: int) -> dict[str, Any]:
        """Map one line. Rules: exact, statement, method_entry, unmapped (with reason)."""
        points = self.points.get(file)
        if points and line in points:
            return {"line": line, "rule": "exact", "points": sorted(points[line])}
        if self.is_opener(file, line):
            return self._block_entry(file, line)
        if not self.is_code(file, line):
            return {"line": line, "rule": "unmapped", "reason": "no_code", "points": []}
        if not points:
            return {"line": line, "rule": "unmapped", "reason": "class_not_instrumented", "points": []}
        elements = [e for e in self.elements.get(file, ()) if e.first <= line <= e.last]
        if not elements:
            return {"line": line, "rule": "unmapped", "reason": "no_statement", "points": []}
        element = min(elements, key=lambda e: (e.last - e.first, -e.first))
        if element.kind in ("bare", "class"):
            return {"line": line, "rule": "unmapped", "reason": "declaration_without_code", "points": []}
        last = element.body_last if element.kind in ("method", "init", "lambda") else element.last
        # code of methods declared inside this element is not part of it
        nested = [e for e in self.elements[file]
                  if e.kind in ("method", "lambda", "init") and e != element
                  and element.first <= e.first and e.body_last <= last and e.body_last > e.first]
        inside = sorted(n for n in points
                        if element.first <= n <= last and not any(e.first <= n <= e.body_last for e in nested))
        if element.kind in ("method", "init", "lambda"):
            inside = inside[:1]
            rule = "method_entry"
        else:
            rule = "statement"
        ids = sorted({p for n in inside for p in points[n]})
        if not ids:
            reason = "compile_time_constant_or_no_bytecode" if rule == "statement" else "no_body"
            return {"line": line, "rule": "unmapped", "reason": reason, "points": []}
        return {"line": line, "rule": rule, "range": [inside[0], inside[-1]], "points": ids}


def _span(values: list[tuple[int, str]]) -> list[int] | None:
    return [values[0][0], values[-1][0]] if values else None


def _finish(location: dict[str, Any], has_code: bool) -> dict[str, Any]:
    points = sorted({p for entry in location["lines"] for p in entry["points"]})
    location["points"] = points
    if "status" not in location:
        location["status"] = "mapped" if points else ("unmapped" if has_code else "no_code")
        if not points and has_code:
            location["reason"] = ",".join(sorted({e["reason"] for e in location["lines"] if e.get("reason")})) or "no_points"
    return location


def build_fault(runs: list[ChangeRun], labels: BugLabels | None, index: SourceIndex) -> dict[str, Any]:
    locations: list[dict[str, Any]] = []
    mismatches: list[dict[str, Any]] = []
    changed_seen: set[Key] = set()
    candidates: dict[Key, list[Key]] = {}
    unrankable: set[Key] = set()
    labelled: dict[Key, str] = {}
    if labels:
        labelled = {((index.resolve(f) or f), n): t for (f, n), t in labels.changed.items()}
        for (file, line), targets in labels.candidates.items():
            resolved = index.resolve(file) or file
            candidates[(resolved, line)] = [(index.resolve(f) or f, n) for f, n in targets]
        unrankable = {(index.resolve(f) or f, n) for f, n in labels.unrankable}

    def mapped_candidates(key: Key) -> list[dict[str, Any]]:
        result = []
        for file, line in sorted(set(candidates.get(key, ()))):
            if not (index.root / file).is_file() or index.text(file, line) is None:
                mismatches.append({"type": "candidate_line_missing", "file": file, "line": line})
                continue
            code = index._code[file][line - 1]
            if not code.strip():
                mismatches.append({"type": "candidate_line_blank_or_comment", "file": file, "line": line})
            result.append({"file": file, **index.map_line(file, line)})
        return result

    insertions: list[ChangeRun] = []
    for run in runs:
        file = run.file
        if run.kind == "insertion":
            insertions.append(run)
            continue
        lines, has_code = [], False
        if not (index.root / file).is_file():
            mismatches.append({"type": "patch_file_missing", "file": file})
            continue
        stale = False
        for number, text in run.buggy:
            changed_seen.add((file, number))
            local = index.text(file, number)
            if local is None or local.rstrip() != text.rstrip():
                # the labels may name the same text at the right line (a wrong hunk header in the patch)
                moved = [n for (f, n), t in labelled.items() if f == file and t.strip() == text.strip()
                         and (index.text(file, n) or "").rstrip() == text.rstrip() and (f, n) not in changed_seen]
                if len(moved) != 1:
                    mismatches.append({"type": "patch_line_differs_from_checkout", "file": file, "line": number})
                    stale = True
                    continue
                mismatches.append({"type": "patch_line_taken_from_label", "file": file, "patch_line": number,
                                   "line": moved[0]})
                number = moved[0]
                changed_seen.add((file, number))
            has_code |= index.is_code(file, number) or index.is_opener(file, number)
            entry = index.map_line(file, number)
            if not entry["points"] and (file, number) in candidates:
                extra = mapped_candidates((file, number))
                points = sorted({p for e in extra for p in e["points"]})
                if points:
                    entry = {"line": number, "rule": "fld_candidate", "points": points,
                             "candidates": [[e["file"], e["line"]] for e in extra]}
            if (file, number) in unrankable:
                entry["fld_unrankable"] = True
            lines.append(entry)
        numbers = [e["line"] for e in lines] or [n for n, _ in run.buggy]
        location = {"file": file, "kind": run.kind, "buggy_lines": [min(numbers), max(numbers)],
                    "fixed_lines": _span(run.fixed), "lines": lines}
        if stale:
            location.update(status="unavailable", reason="line_mismatch")
            for entry in lines:
                entry["points"] = []
        locations.append(_finish(location, has_code))

    unmatched = list(insertions)
    for file, line in labels.omissions if labels else ():
        resolved = index.resolve(file)
        if resolved is None:
            mismatches.append({"type": "label_file_missing", "file": file, "line": line})
            locations.append(_finish({"file": file, "kind": "omission", "label_line": line, "buggy_lines": None,
                                      "fixed_lines": None, "lines": [], "status": "unavailable",
                                      "reason": "line_mismatch"}, True))
            continue
        near = sorted((r for r in unmatched if r.file == resolved and abs(r.position - line) <= 3),
                      key=lambda r: abs(r.position - line))
        run = near[0] if near else None
        if run:
            unmatched.remove(run)
        inside_run = any(r.file == resolved and r.fixed and r.buggy
                         and r.buggy[0][0] - 1 <= line <= r.buggy[-1][0] + 1 for r in runs)
        if (run is None and not inside_run) or (run is not None and run.position != line):
            mismatches.append({"type": "omission_position_differs", "file": resolved, "label_line": line,
                               "patch_line": run.position if run else None})
        location: dict[str, Any] = {"file": resolved, "kind": "omission", "label_line": line, "buggy_lines": None,
                                    "fixed_lines": _span(run.fixed) if run else None, "lines": []}
        if (resolved, line) in unrankable:
            location["fld_unrankable"] = True
        if (resolved, line) in candidates:
            location["lines"] = mapped_candidates((resolved, line))
        else:
            location.update(status="unavailable", reason="no_candidate_lines")
        locations.append(_finish(location, True))
    for run in unmatched:
        if labels:
            # the manual labels list every omission they consider part of the fault
            mismatches.append({"type": "insertion_not_labelled", "file": run.file, "line": run.position,
                               "fixed_lines": _span(run.fixed)})
            continue
        text = "\n".join(t for _, t in run.fixed)
        code = [t for t in code_mask(text) if t.strip() and not _IMPORT.match(t)
                and not _STRUCTURAL.match(t) and not t.strip().startswith("*")]
        location = {"file": run.file, "kind": "omission", "buggy_lines": None, "insertion_line": run.position,
                    "fixed_lines": _span(run.fixed), "lines": []}
        if code:
            location.update(status="unavailable", reason="unlabelled_insertion")
        locations.append(_finish(location, False))

    if labels:
        ours = changed_seen
        theirs = labelled
        for (file, number), text in sorted(theirs.items()):
            if (file, number) not in ours:
                mismatches.append({"type": "label_line_not_in_patch", "file": file, "line": number})
            elif (index.text(file, number) or "").strip() != text.strip():
                mismatches.append({"type": "label_text_differs", "file": file, "line": number})
        for file, number in sorted(ours - set(theirs)):
            if index.is_code(file, number):
                mismatches.append({"type": "patch_line_not_labelled", "file": file, "line": number})

    for number, location in enumerate(locations):
        location["index"] = number
    relevant = [l for l in locations if l["status"] != "no_code"]
    mapped = [l for l in relevant if l["status"] == "mapped"]
    if not mapped:
        status = "unavailable"
        reason = "no_fault_location" if not relevant else \
            ";".join(sorted({l.get("reason", l["status"]) for l in relevant}))
    elif len(mapped) < len(relevant):
        status, reason = "partial", ";".join(sorted({l.get("reason", l["status"]) for l in relevant if l not in mapped}))
    else:
        status, reason = "ok", ""
    kinds = sorted({l["kind"] for l in relevant})
    return {
        "status": status, "reason": reason,
        "fault_kind": kinds[0] if len(kinds) == 1 else ("mixed" if kinds else "none"),
        "label_source": "patch+fault-localization-data" if labels else "patch",
        "fault_point_ids": sorted({p for l in mapped for p in l["points"]}),
        "label_mismatches": mismatches, "locations": locations,
    }

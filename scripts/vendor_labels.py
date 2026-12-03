#!/usr/bin/env python3
"""Rebuild defects4j_efl_instrumenter/labels/fld.tsv from a checkout of fault-localization-data.

usage: vendor_labels.py <checkout>/analysis/pipeline-scripts/buggy-lines <output.tsv>
"""
import sys
from pathlib import Path

PROJECTS = {"Chart": 26, "Closure": 133, "Lang": 65, "Math": 106, "Mockito": 38, "Time": 27}

source, output = Path(sys.argv[1]), Path(sys.argv[2])
rows = ["project\tbug\tkind\tfile\tline\tvalue"]
for project, count in PROJECTS.items():
    for bug in range(1, count + 1):
        for suffix, kind in (("buggy.lines", "line"), ("candidates", "candidate"), ("unrankable.lines", "unrankable")):
            path = source / f"{project}-{bug}.{suffix}"
            if not path.is_file():
                continue
            for text in path.read_text(encoding="latin-1").split("\n"):
                text = text.rstrip("\r")
                if not text.strip():
                    continue
                if kind == "candidate":
                    key, value = text.strip().split(",", 1)
                    file, line = key.split("#")
                else:
                    file, line, value = text.split("#", 2)
                value = value.replace("\\", "\\\\").replace("\t", "\\t")
                rows.append(f"{project}\t{bug}\t{kind}\t{file}\t{line}\t{value}")
output.write_text("\n".join(rows) + "\n", encoding="utf-8")
print(len(rows) - 1, "rows")

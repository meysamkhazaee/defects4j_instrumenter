#!/usr/bin/env python3
"""Shortcut for `python -m defects4j_efl_instrumenter instrument` with ./output as the default work directory."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from defects4j_efl_instrumenter.cli import main  # noqa: E402

if __name__ == "__main__":
    arguments = sys.argv[1:]
    if "--version" not in arguments and not any(a == "--work" or a.startswith("--work=") for a in arguments):
        arguments = ["--work", str(ROOT / "output"), *arguments]
    raise SystemExit(main(arguments if "--version" in arguments else ["instrument", *arguments]))

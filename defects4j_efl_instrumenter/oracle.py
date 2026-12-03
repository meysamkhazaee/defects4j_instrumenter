"""Test statuses, comparison with the official trigger set, and inclusion decisions."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .execution import Outcome, display_to_name

# Errors that say the environment, not the program logic, is broken. ExceptionInInitializerError and
# "Could not initialize class" come from program code and stay ordinary failures.
_INFRA = {
    "java.lang.NoClassDefFoundError", "java.lang.VerifyError", "java.lang.ClassFormatError",
    "java.lang.UnsupportedClassVersionError", "java.lang.NoSuchMethodError", "java.lang.NoSuchFieldError",
    "java.lang.AbstractMethodError", "java.lang.IncompatibleClassChangeError", "java.lang.IllegalAccessError",
    "java.lang.UnsatisfiedLinkError", "java.lang.OutOfMemoryError", "java.lang.BootstrapMethodError",
}
_PARAMETER = re.compile(r"\[.*\]$", re.S)


def base_name(name: str) -> str:
    """Class::method without parameter index and occurrence suffix."""
    return _PARAMETER.sub("", re.sub(r"#\d+$", "", name))


@dataclass
class Verdict:
    outcome: Outcome
    name: str
    status: str
    included: bool
    reason: str
    oracle: str
    official_trigger: bool


@dataclass
class OracleReport:
    verdicts: list[Verdict] = field(default_factory=list)
    mismatches: list[dict[str, Any]] = field(default_factory=list)
    failing: list[str] = field(default_factory=list)


def _infrastructure(outcome: Outcome) -> bool:
    return outcome.exception in _INFRA and not (
        outcome.exception == "java.lang.NoClassDefFoundError" and outcome.message.startswith("Could not initialize"))


def judge(plain: list[Outcome], traced: list[Outcome], triggers: list[str]) -> OracleReport:
    """``plain`` (no agent) decides the status; the traced run must agree, otherwise the test is excluded."""
    report = OracleReport()
    traced_by_key = {o.key: o for o in traced}
    trigger_set = set(triggers)
    used: dict[str, int] = {}
    hit: set[str] = set()
    for outcome in plain:
        name = outcome.name
        if name in used:  # the same test reached through two test classes (JUnit 3 suites)
            name += f"@{outcome.run_class}"
        used[name] = used.get(name, 0) + 1
        if used[name] > 1:
            name += f"~{used[name]}"
        exact = display_to_name(outcome.display)
        base = base_name(exact)
        status, reason = outcome.status, outcome.reason
        matched = next((t for t in (exact, base) if t in trigger_set), None)
        if matched is None and base.split("::")[0] in trigger_set:
            matched = base.split("::")[0]  # official entry names a whole class
        # a case of a parameterised method counts as the trigger only if it fails
        official = matched is not None and (status == "F" or matched == exact)
        method = exact.split("::")[-1]
        if status == "F" and not official:
            if method in ("initializationError",) or method.startswith("warning"):
                status, reason = "U", "initialization_error"
            elif _infrastructure(outcome):
                status, reason = "U", "infrastructure:" + outcome.exception
        traced_outcome = traced_by_key.get(outcome.key)
        letter = traced_outcome.status if traced_outcome else "-"
        oracle = f"{outcome.status}/{letter}"
        if status == "F":
            report.failing.append(name)
            if matched:
                hit.add(matched)
        if status in ("S", "U"):
            included = False
        elif status == "F" and not official:
            included, reason = False, "not_trigger_failure"
            report.mismatches.append({"type": reason, "test": name, "exception": outcome.exception,
                                      "message": outcome.message[:200]})
        elif status == "T" and official:
            included, reason = False, "trigger_passes"
        elif traced_outcome is None or traced_outcome.status != outcome.status:
            detail = traced_outcome.reason if traced_outcome and traced_outcome.reason else ""
            included, reason = False, f"trace_status_mismatch:{detail}" if detail else "trace_status_mismatch"
            report.mismatches.append({"type": "trace_status_mismatch", "test": name, "oracle": oracle,
                                      "exception": traced_outcome.exception if traced_outcome else "-"})
        elif traced_outcome.trace is None:
            included, reason = False, "trace_missing"
        elif traced_outcome.truncated != "-":
            included, reason = False, traced_outcome.truncated
        else:
            included = True
        if not included and not reason:
            reason = "unknown"
        report.verdicts.append(Verdict(outcome, name, status, included, "" if included else reason, oracle, official))
    for trigger in triggers:
        if trigger not in hit:
            seen = any(base_name(display_to_name(o.display)) == trigger for o in plain)
            report.mismatches.append({"type": "trigger_passes" if seen else "trigger_not_run", "test": trigger})
    return report

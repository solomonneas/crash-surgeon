#!/usr/bin/env python3
"""Acceptance checks for completed, faulted, and timed-out ZealOS experiments."""
from pathlib import Path

from temple import EXPECTED_VECTORS, REPORTS, TRIGGERS, execute_transaction


CASES = (
    ("completed", "I64 temple_answer=40+2;", 30, "COMPLETED"),
    ("fault", TRIGGERS["ud"], 30, "FAULT"),
    ("timeout", "while(TRUE){}", 2, "TIMEOUT"),
)


def run_case(name: str, code: str, timeout: float, expected_outcome: str) -> None:
    result = execute_transaction(
        code,
        f"experiment-{name}",
        REPORTS,
        timeout=timeout,
        completion_required=True,
        source_kind="acceptance",
    )
    required = {
        "outcome": result.get("outcome") == expected_outcome,
        "snapshot rollback": result.get("rolled_back") is True,
        "running guest": result.get("alive") is True,
        "recovery token": result.get("alive_verified") is True,
    }
    if expected_outcome == "COMPLETED":
        required["completion token"] = result.get("done_verified") is True
    else:
        debugcon = Path(result["debugcon_log"]).read_bytes()
        required["queued completion token discarded"] = (
            result.get("done_verified") is False and
            (result["done_token"] + "\n").encode() not in debugcon)
    if expected_outcome == "FAULT":
        required["#UD vector"] = result.get("vector") == EXPECTED_VECTORS["ud"]
    if expected_outcome == "TIMEOUT":
        required["pre-rollback QMP state"] = bool(result.get("timeout_qmp_status"))
    evidence_paths = {
        "JSON report": result.get("json_report"),
        "Markdown report": result.get("markdown_report"),
        "before-rollback screenshot": result.get("before_screenshot"),
        "recovery screenshot": result.get("alive_screenshot"),
        "debugcon log": result.get("debugcon_log"),
    }
    failures = [name for name, passed in required.items() if not passed]
    failures += [name for name, path in evidence_paths.items()
                 if not path or not Path(path).is_file()]
    if failures:
        raise RuntimeError(
            f"ZealOS {name} experiment acceptance failed: " + ", ".join(failures))
    print(f"PASS ZealOS {name} experiment rollback acceptance")


def main() -> int:
    for case in CASES:
        run_case(*case)
    print(f"PASS ZealOS experiment transaction acceptance ({len(CASES)}/{len(CASES)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

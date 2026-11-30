#!/usr/bin/env python3
"""Acceptance check for a completed, rolled-back ZealOS experiment."""
from pathlib import Path

from temple import REPORTS, execute_transaction


CODE = "I64 temple_answer=40+2;"


def main() -> int:
    result = execute_transaction(
        CODE,
        "experiment",
        REPORTS,
        timeout=30,
        completion_required=True,
        source_kind="acceptance",
    )
    required = {
        "outcome": result.get("outcome") == "COMPLETED",
        "snapshot rollback": result.get("rolled_back") is True,
        "running guest": result.get("alive") is True,
        "completion token": result.get("done_verified") is True,
        "recovery token": result.get("alive_verified") is True,
    }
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
        raise RuntimeError("ZealOS experiment acceptance failed: " + ", ".join(failures))
    print("PASS ZealOS completed experiment rollback acceptance (1/1)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

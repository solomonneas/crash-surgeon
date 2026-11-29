#!/usr/bin/env python3
"""Acceptance run: catch, restore and re-check two ZealOS exceptions."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import temple  # noqa: E402

EXPECTED = {"de": 0, "ud": 6, "gp": 13}
failures = []
for trigger, vector in EXPECTED.items():
    try:
        result = temple.run(trigger, temple.REPORTS)
        if result["vector"] != vector:
            failures.append(f"{trigger}: vector {result['vector']} != {vector}")
        if not result["rolled_back"]:
            failures.append(f"{trigger}: snapshot was not restored")
        if not result["alive"]:
            failures.append(f"{trigger}: QEMU did not report the guest running after restore")
        if not result["alive_verified"]:
            failures.append(f"{trigger}: unique alive token was not found in debugcon")
        if not Path(result["fault_screenshot"]).is_file():
            failures.append(f"{trigger}: missing fault screenshot")
        if not Path(result["alive_screenshot"]).is_file():
            failures.append(f"{trigger}: missing alive screenshot")
        if not Path(result["debugcon_log"]).is_file():
            failures.append(f"{trigger}: missing debugcon log")
        print(("PASS " if not failures else "FAIL ") + trigger)
    except Exception as exc:
        failures.append(f"{trigger}: {type(exc).__name__}: {exc}")
        print(f"FAIL {trigger}: {type(exc).__name__}: {exc}")

if failures:
    print("\n".join(failures), file=sys.stderr)
    sys.exit(1)
print(f"PASS ZealOS exception rollback acceptance ({len(EXPECTED)}/{len(EXPECTED)})")

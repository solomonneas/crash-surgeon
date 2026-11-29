#!/usr/bin/env python3
"""M1 acceptance: run the surgeon on every trigger and check each report."""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import surgeon  # noqa: E402

EXPECT = {
    "pf": dict(hook="page_fault_oops", func="crash_pf", mnemonic="mov", verdict="PATCH_CANDIDATE",
               preempt_count=0, fault_address=0),
    "de": dict(hook="die", func="crash_de", mnemonic="div", verdict="PATCH_CANDIDATE",
               preempt_count=0, message="divide error"),
    "ud": dict(hook="die", func="crash_ud", mnemonic="ud2", verdict="PATCH_CANDIDATE",
               preempt_count=0, message="invalid opcode"),
    "danger": dict(hook="page_fault_oops", func="crash_danger", mnemonic="mov", verdict="HALT_FOR_DUMP",
                   preempt_count=1, fault_address=0),
    "extable": dict(verdict="NO_FATAL_FAULT"),
}

fail = 0
with tempfile.TemporaryDirectory() as tmp:
    for trig, exp in EXPECT.items():
        out = Path(tmp) / trig
        surgeon.main(["--trigger", trig, "--out", str(out)])
        rep = json.loads(next(out.glob("*.json")).read_text())
        errs = []
        if rep["verdict"] != exp["verdict"]:
            errs.append(f"verdict {rep['verdict']} != {exp['verdict']}")
        if "hook" in exp and rep["hook"] != exp["hook"]:
            errs.append(f"hook {rep['hook']}")
        if "func" in exp and (rep["symbol"] or "").split(" ")[0] != exp["func"]:
            errs.append(f"symbol {rep['symbol']}")
        if "mnemonic" in exp and not rep["disasm"][0].split(": ", 1)[1].startswith(exp["mnemonic"]):
            errs.append(f"insn {rep['disasm'][0]}")
        if "preempt_count" in exp and rep["context"].get("preempt_count") != exp["preempt_count"]:
            errs.append(f"preempt_count {rep['context'].get('preempt_count')}")
        if "fault_address" in exp and rep["fault_address"] != exp["fault_address"]:
            errs.append(f"fault_address {rep['fault_address']}")
        if "message" in exp and rep["message"] != exp["message"]:
            errs.append(f"message {rep['message']}")
        if any("SURVIVED" in l for l in rep["serial_tail"]):
            errs.append("guest claims SURVIVED but M1 never patches")
        print(("PASS " if not errs else "FAIL ") + trig + ("" if not errs else ": " + "; ".join(errs)))
        fail |= bool(errs)
sys.exit(fail)

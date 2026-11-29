#!/usr/bin/env python3
"""M1-M3 acceptance: run the surgeon on every trigger and check each report.

Pass 1 is observe-only (M1 + M2). Pass 2 runs with --patch (M3): pf/de/ud must
survive and keep running, danger must be frozen with its dump kept.
"""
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
        if "func" in exp:  # M2: dump + drgn evidence
            d = rep.get("drgn") or {}
            bt = d.get("backtrace") or ["<none>"]
            if not bt[0].startswith(exp["func"] + " "):
                errs.append(f"drgn frame0 {bt[0]}")
            if any(f.startswith("0x") for f in bt):
                errs.append("backtrace has unresolved frames")
            locks = {l["name"]: l["locked"] for l in d.get("module_locks", [])}
            if locks.get("crash_lock") != (trig == "danger"):
                errs.append(f"crash_lock state {locks.get('crash_lock')}")
            if not (d.get("dmesg_tail") or [""])[-1].endswith(f"crash_mod: trigger {trig}"):
                errs.append("dump dmesg does not end at the trigger")
            if Path(rep["dump"].get("path", "/nonexistent")).exists():
                errs.append("dump not cleaned up")
        if any("SURVIVED" in l for l in rep["serial_tail"]):
            errs.append("guest claims SURVIVED but M1 never patches")
        print(("PASS " if not errs else "FAIL ") + trig + ("" if not errs else ": " + "; ".join(errs)))
        fail |= bool(errs)
M3 = {"pf": "SURVIVED", "de": "SURVIVED", "ud": "SURVIVED", "danger": "HALTED",
      "extable": None}
with tempfile.TemporaryDirectory() as tmp:
    for trig, want in M3.items():
        out = Path(tmp) / ("m3-" + trig)
        surgeon.main(["--trigger", trig, "--patch", "--out", str(out)])
        rep = json.loads(next(out.glob("*.json")).read_text())
        errs = []
        if rep["outcome"] != want:
            errs.append(f"outcome {rep['outcome']} != {want}")
        if want == "SURVIVED":
            sg = rep["surgery"]
            if sg.get("after") != rep["patch_bytes"] or sg.get("resume_rip") != rep["regs"]["ip"]:
                errs.append(f"surgery record {sg}")
        if want == "HALTED":
            dump = Path(rep["dump"].get("path", "/nonexistent"))
            if not dump.exists():
                errs.append("halted guest lost its dump")
            dump.unlink(missing_ok=True)
            if any("SURVIVED" in l for l in rep["serial_tail"]):
                errs.append("danger was resumed")
        print(("PASS " if not errs else "FAIL ") + "m3 " + trig + ("" if not errs else ": " + "; ".join(errs)))
        fail |= bool(errs)
sys.exit(fail)

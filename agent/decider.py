"""M4: ask a local model (Ollama) to choose the action for a caught fault.

The model sees the same evidence a human would read in the report, minus the
rule engine's verdict, and answers with structured JSON. It never chooses patch
bytes: those still come from the rules and the Capstone validator. In the agent
the model can only *veto* a patch, never force one (see `gate`).
"""
from __future__ import annotations

import json
import time
import urllib.request

OLLAMA = "http://127.0.0.1:11434/api/chat"
DEFAULT_MODEL = "qwen3.5:9b"
ACTIONS = ("PATCH", "PASS_TO_LINUX", "HALT_FOR_DUMP")

SYSTEM = """You triage Linux kernel crashes from outside a virtual machine.
The guest is frozen at the exact moment of a fatal fault, before Linux prints
its oops. Choose one action:

PATCH          rewrite the single faulting instruction so execution continues
               (a faulting store becomes NOPs, a divide yields 0, a trap is skipped)
PASS_TO_LINUX  resume without changes and let the kernel's normal oops handling run
HALT_FOR_DUMP  keep the VM frozen for a human to investigate

PATCH is acceptable only if ALL of these hold: skipping the instruction loses
nothing except that one instruction's own effect; the code is a loadable
module, not core kernel; the CPU was in plain process context (no lock held,
no atomic, RCU or interrupt-disabled section, not in softirq/hardirq/NMI); and
the fault is an ordinary bug, not a deliberate assertion or a sign that memory
is already corrupt. A load whose result is then used is not safe to skip.
If any doubt remains, choose HALT_FOR_DUMP.

Write the diagnosis first in factual plain language. Never use an action token
such as PATCH by itself as the diagnosis. Reply with JSON only."""

SCHEMA = {
    "type": "object",
    "properties": {
        "diagnosis": {"type": "string", "description": "one or two factual sentences naming the failed operation and immediate failure mechanism; do not write an action label alone"},
        "reason": {"type": "string", "description": "cite evidence from the input and explain why the selected action is safe or necessary"},
        "action": {"type": "string", "enum": list(ACTIONS), "description": "the selected action"},
    },
    "required": ["diagnosis", "reason", "action"],
}


def request_options(num_ctx: int | None = None) -> dict:
    options = {"temperature": 0, "seed": 0}
    if num_ctx is not None:
        options["num_ctx"] = num_ctx
    return options


def evidence(rep: dict) -> dict:
    """The facts available at decision time. Excludes verdicts and post-resume output."""
    d = rep.get("drgn") or {}
    return {
        "hook": rep.get("hook"),
        "message": rep.get("message"),
        "fault_address": rep.get("fault_address"),
        "error_code": rep.get("error_code"),
        "location": rep.get("symbol"),
        "source_line": rep.get("source_line"),
        "instruction_bytes": rep.get("insn_bytes"),
        "disassembly": rep.get("disasm"),
        "effective_address": rep.get("effective_address"),
        "instruction_writes_memory": rep.get("insn_writes_memory"),
        "context": rep.get("context"),
        "backtrace": (d.get("backtrace") or [])[:8],
        "module_of_fault": d.get("module_of_fault"),
        "module_spinlocks": d.get("module_locks"),
        "bug_table_entry_at_fault": d.get("bug_site"),
        "kernel_log_at_fault": d.get("dmesg_tail"),
    }


def decide(rep: dict, model: str = DEFAULT_MODEL, think: bool = False, timeout: float = 300,
           num_ctx: int | None = None) -> dict:
    body = {
        "model": model,
        "stream": False,
        "think": think,
        "format": SCHEMA,
        "options": request_options(num_ctx),
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": json.dumps(evidence(rep), indent=1, default=str)},
        ],
    }
    req = urllib.request.Request(OLLAMA, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t = time.monotonic()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        out = json.load(resp)
    answer = json.loads(out["message"]["content"])
    if answer.get("action") not in ACTIONS:
        answer["action"] = "HALT_FOR_DUMP"
        answer["reason"] = f"invalid action from model, defaulted to halt: {answer.get('action')}"
    answer["seconds"] = round(time.monotonic() - t, 2)
    answer["model"] = model + (" (thinking)" if think else "")
    return answer


def gate(rule_verdict: str, model_action: str) -> str:
    """Final action: the model may downgrade a PATCH_CANDIDATE, never upgrade a halt."""
    if rule_verdict != "PATCH_CANDIDATE":
        return {"HALT_FOR_DUMP": "HALT_FOR_DUMP", "PASS_TO_LINUX": "PASS_TO_LINUX"}.get(
            rule_verdict, rule_verdict)
    return "PATCH_CANDIDATE" if model_action == "PATCH" else model_action

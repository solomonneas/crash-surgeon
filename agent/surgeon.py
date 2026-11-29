#!/usr/bin/env python3
"""crash-surgeon M1: catch a fatal kernel fault over the GDB stub and report it.

The agent boots the guest paused, sets hardware breakpoints on the kernel's
fatal paths, lets it run, and when one fires it collects evidence:

  * the saved pt_regs of the faulting context (not the handler's frame)
  * the faulting instruction, decoded with Capstone, plus its effective address
  * symbol and source line (module symbols via the kernel's lx-symbols script)
  * context flags: preempt_count, IRQ/softirq/NMI bits, interrupt flag, CPL
  * a heuristic scan of the faulting stack for return addresses

It then applies deterministic triage rules and writes a Markdown report plus a
JSON sidecar. M1 never modifies the guest: the verdict is advisory, and the
guest is resumed so Linux's own oops lands in the serial log for comparison.

Usage:
  .venv/bin/python agent/surgeon.py --trigger pf
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import random
import re
import socket
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_MEM, X86_OP_REG
from pygdbmi.gdbcontroller import GdbController

ROOT = Path(__file__).resolve().parent.parent
VMLINUX = ROOT / "build/kernel/vmlinux"
GDB_HELPERS = ROOT / "build/kernel/vmlinux-gdb.py"
MODULE_DIR = ROOT / "guest/crash_mod"
REPORT_DIR = ROOT / "build/reports"

# Fatal paths and which argument register holds struct pt_regs *.
# Verified on Linux 6.18.65 (see README). x86 has 4 debug registers.
HOOKS = {
    "page_fault_oops": "$rdi",  # page_fault_oops(regs, error_code, address)
    "die": "$rsi",              # die(str, regs, err)
    "panic": None,              # report only, no pt_regs
}

PT_REGS_FIELDS = ["ip", "sp", "flags", "cs", "ss", "ax", "bx", "cx", "dx", "si",
                  "di", "bp", "r8", "r9", "r10", "r11", "r12", "r13", "r14", "r15"]

# include/linux/preempt.h masks, x86 PREEMPT_NEED_RESCHED is the inverted top bit.
PREEMPT_MASK = 0x000000FF
SOFTIRQ_MASK = 0x0000FF00
HARDIRQ_MASK = 0x000F0000
NMI_MASK = 0x00F00000
PREEMPT_NEED_RESCHED = 0x80000000
X86_EFLAGS_IF = 1 << 9
KERNEL_CS = 0x10
MODULES_START = 0xFFFFFFFFA0000000


class GdbError(RuntimeError):
    pass


class Gdb:
    """Thin synchronous wrapper over gdb's MI interface."""

    def __init__(self, vmlinux: Path, cwd: Path):
        self.ctl = GdbController(
            command=["gdb", "--nx", "--quiet", "--interpreter=mi3", str(vmlinux)],
            time_to_check_for_additional_output_sec=0.05,
        )
        # lx-symbols scans the current directory as well; keep it small.
        self.cli(f"cd {cwd}")

    def _mi(self, cmd: str, timeout: float = 30) -> list[dict]:
        out = self.ctl.write(cmd, timeout_sec=timeout, raise_error_on_timeout=False)
        deadline = time.monotonic() + timeout
        while not any(r["type"] == "result" for r in out):
            if time.monotonic() > deadline:
                raise GdbError(f"timeout waiting for result of {cmd!r}")
            out += self.ctl.get_gdb_response(timeout_sec=0.5, raise_error_on_timeout=False)
        for r in out:
            if r["type"] == "result" and r["message"] == "error":
                raise GdbError(f"{cmd}: {r['payload'].get('msg')}")
        return out

    def cli(self, command: str, timeout: float = 30) -> str:
        esc = command.replace("\\", "\\\\").replace('"', '\\"')
        out = self._mi(f'-interpreter-exec console "{esc}"', timeout)
        return "".join(r["payload"] for r in out if r["type"] == "console").strip()

    def eval(self, expr: str) -> str:
        esc = expr.replace('"', '\\"')
        out = self._mi(f'-data-evaluate-expression "{esc}"')
        return next(r["payload"]["value"] for r in out if r["type"] == "result")

    def eval_int(self, expr: str) -> int:
        v = self.eval(f"(unsigned long)({expr})")
        return int(v.split()[0], 0)

    def read(self, addr: int, n: int) -> bytes:
        out = self._mi(f"-data-read-memory-bytes {addr:#x} {n}")
        res = next(r for r in out if r["type"] == "result")
        return bytes.fromhex(res["payload"]["memory"][0]["contents"])

    def run_until_stop(self, alive, timeout: float) -> dict | None:
        """Continue and wait for a *stopped record. None if the guest went away."""
        self._mi("-exec-continue")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for r in self.ctl.get_gdb_response(timeout_sec=0.5, raise_error_on_timeout=False):
                if r["type"] == "notify" and r["message"] == "stopped":
                    return r["payload"]
            if not alive():
                return None
        raise GdbError("timeout waiting for the guest to stop")

    def close(self):
        try:
            self.ctl.exit()
        except Exception:
            pass


@dataclass
class Report:
    trigger: str | None
    hook: str | None = None
    message: str | None = None
    regs: dict = field(default_factory=dict)
    fault_address: int | None = None
    error_code: int | None = None
    symbol: str | None = None
    source_line: str | None = None
    insn_bytes: str | None = None
    disasm: list = field(default_factory=list)
    effective_address: str | None = None
    insn_writes_memory: bool | None = None
    context: dict = field(default_factory=dict)
    stack_scan: list = field(default_factory=list)
    verdict: str | None = None
    reasons: list = field(default_factory=list)
    suggested_patch: str | None = None
    serial_tail: list = field(default_factory=list)
    timings: dict = field(default_factory=dict)


def free_port() -> int:
    for _ in range(50):
        p = random.randint(20000, 40000)
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", p)) != 0:
                return p
    raise RuntimeError("no free port")


def wait_port(port: int, timeout: float = 10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.1)
    raise RuntimeError(f"gdb stub on :{port} never came up")


def decode(gdb: Gdb, rep: Report, ip: int, regs: dict):
    code = gdb.read(ip, 32)
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    insns = list(md.disasm(code, ip, count=4))
    if not insns:
        rep.reasons.append("faulting bytes did not decode")
        return None
    first = insns[0]
    rep.insn_bytes = first.bytes.hex(" ")
    rep.disasm = [f"{i.address:#x}: {i.mnemonic} {i.op_str}".rstrip() for i in insns]
    rep.insn_writes_memory = False
    for op in first.operands:
        if op.type == X86_OP_MEM:
            base = first.reg_name(op.mem.base) if op.mem.base else None
            idx = first.reg_name(op.mem.index) if op.mem.index else None
            ea = op.mem.disp
            parts = []
            for name, scale in ((base, 1), (idx, op.mem.scale)):
                if name and name in regs:
                    ea += regs[name] * scale
                    parts.append(f"{name}={regs[name]:#x}")
                elif name:
                    parts = None
                    break
            if parts is not None:
                rep.effective_address = f"{ea & (2**64 - 1):#x} ({', '.join(parts) or 'absolute'})"
            if op.access & 2:  # CS_AC_WRITE
                rep.insn_writes_memory = True
    return first


def triage(rep: Report, first) -> None:
    """Deterministic rules. Advisory only in M1: nothing is written to the guest."""
    ctx = rep.context
    halt = []
    if rep.regs.get("cs") != f"{KERNEL_CS:#x}":
        rep.verdict = "PASS_TO_LINUX"
        rep.reasons.append("fault is not in kernel mode")
        return
    if ctx.get("preempt_count", 0):
        halt.append(f"preempt_count={ctx['preempt_count']} (lock held or preemption disabled)")
    for flag in ("in_hardirq", "in_softirq", "in_nmi"):
        if ctx.get(flag):
            halt.append(f"{flag}")
    if not ctx.get("irqs_enabled_at_fault", True):
        halt.append("interrupts were disabled at the fault")
    if not ctx.get("in_module"):
        halt.append("fault is in core kernel text, out of scope for patching")
    if first is None:
        halt.append("instruction did not decode")
    if halt:
        rep.verdict = "HALT_FOR_DUMP"
        rep.reasons += halt
        return
    m = first.mnemonic
    size = first.size
    if rep.hook == "page_fault_oops" and rep.insn_writes_memory:
        rep.suggested_patch = f"{size} x 0x90 (skip the faulting store)"
    elif m in ("div", "idiv"):
        pad = size - 2
        rep.suggested_patch = "31 c0 (xor eax,eax)" + (f" + {pad} x 0x90" if pad > 0 else "") + \
            " (quotient becomes 0)"
    elif m == "ud2":
        rep.suggested_patch = "90 90 (skip ud2)"
    if rep.suggested_patch:
        rep.verdict = "PATCH_CANDIDATE"
        rep.reasons.append("module text, task context, preemption enabled, simple single instruction")
    else:
        rep.verdict = "HALT_FOR_DUMP"
        rep.reasons.append(f"no safe rule for {m}")


def collect(gdb: Gdb, rep: Report, stop: dict):
    frame = stop.get("frame", {})
    rep.hook = frame.get("func")
    reg_expr = HOOKS.get(rep.hook)
    if rep.hook == "die":
        rep.message = gdb.eval("(char *)$rdi").split(" ", 1)[-1].strip('"')
    elif rep.hook == "page_fault_oops":
        rep.error_code = gdb.eval_int("$rsi")
        rep.fault_address = gdb.eval_int("$rdx")
        rep.message = "page fault in kernel mode"
    if reg_expr is None:
        rep.reasons.append("panic hook: no pt_regs available")
        rep.verdict = "HALT_FOR_DUMP"
        return

    gdb.cli(f"set $r = (struct pt_regs *){reg_expr}")
    regs = {f: gdb.eval_int(f"$r->{f}") for f in PT_REGS_FIELDS}
    rep.regs = {k: f"{v:#x}" for k, v in regs.items()}
    ip = regs["ip"]

    # Module symbols: walks the guest's module list and loads matching .ko files.
    gdb.cli(f"source {GDB_HELPERS}", timeout=60)
    gdb.cli(f"lx-symbols {MODULE_DIR}", timeout=60)
    rep.symbol = gdb.cli(f"info symbol {ip:#x}").splitlines()[0].split(" in section")[0]
    rep.source_line = gdb.cli(f"info line *{ip:#x}").split(" starts at")[0]

    cap_regs = {"r" + k if k in ("ax", "bx", "cx", "dx", "si", "di", "bp", "sp") else k: v
                for k, v in regs.items()}
    cap_regs.update({"rip": ip, "rsp": regs["sp"]})
    first = decode(gdb, rep, ip, cap_regs)

    raw_pc = gdb.eval_int("$lx_per_cpu(__preempt_count)") & 0xFFFFFFFF
    pc = raw_pc & ~PREEMPT_NEED_RESCHED
    rep.context = {
        "cs": f"{regs['cs']:#x}",
        "cpl": regs["cs"] & 3,
        "irqs_enabled_at_fault": bool(regs["flags"] & X86_EFLAGS_IF),
        "preempt_count_raw": f"{raw_pc:#x}",
        "preempt_count": pc & PREEMPT_MASK,
        "in_softirq": bool(pc & SOFTIRQ_MASK),
        "in_hardirq": bool(pc & HARDIRQ_MASK),
        "in_nmi": bool(pc & NMI_MASK),
        "in_module": ip >= MODULES_START,
        "task": gdb.eval("$lx_current().comm").split(",")[0].strip('"'),
        "pid": gdb.eval_int("$lx_current().pid"),
    }

    # Heuristic: words on the faulting stack that point into kernel text.
    stack = gdb.read(regs["sp"], 8 * 24)
    for off in range(0, len(stack), 8):
        word = int.from_bytes(stack[off:off + 8], "little")
        if word >= 0xFFFFFFFF80000000:
            sym = gdb.cli(f"info symbol {word:#x}")
            if sym and not sym.startswith("No symbol"):
                rep.stack_scan.append(f"sp+{off:#04x}: {word:#x} {sym.split(' in section')[0]}")

    triage(rep, first)


def render(rep: Report) -> str:
    L = [f"# Crash report: {rep.trigger or 'unknown'}", ""]
    L.append(f"- **Verdict (advisory, nothing applied):** `{rep.verdict}`")
    for r in rep.reasons:
        L.append(f"  - {r}")
    if rep.suggested_patch:
        L.append(f"- **Suggested patch:** {rep.suggested_patch}")
    L += ["", "## Fault", ""]
    L.append(f"- Hook: `{rep.hook}`" + (f", message: {rep.message}" if rep.message else ""))
    if rep.fault_address is not None:
        L.append(f"- Fault address: `{rep.fault_address:#x}`, error code `{rep.error_code:#x}`")
    L.append(f"- Location: `{rep.symbol}`")
    L.append(f"- Source: {rep.source_line}")
    if rep.insn_bytes:
        L.append(f"- Instruction bytes: `{rep.insn_bytes}`")
    if rep.effective_address:
        L.append(f"- Effective address: `{rep.effective_address}`, writes memory: {rep.insn_writes_memory}")
    if rep.disasm:
        L += ["", "```", *rep.disasm, "```"]
    if rep.context:
        L += ["", "## Context", "", "| Field | Value |", "|---|---|"]
        L += [f"| {k} | `{v}` |" for k, v in rep.context.items()]
    if rep.regs:
        L += ["", "## Saved registers (pt_regs)", "", "```"]
        items = list(rep.regs.items())
        for i in range(0, len(items), 4):
            L.append("  ".join(f"{k:>5}={v:<18}" for k, v in items[i:i + 4]).rstrip())
        L.append("```")
    if rep.stack_scan:
        L += ["", "## Stack scan (heuristic, like the `?` lines in an oops)", "", "```",
              *rep.stack_scan, "```"]
    if rep.serial_tail:
        L += ["", "## What Linux printed after resume", "", "```", *rep.serial_tail, "```"]
    L += ["", "## Timings", ""] + [f"- {k}: {v:.2f}s" for k, v in rep.timings.items()]
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--trigger", required=True, help="pf, de, ud, extable or danger")
    ap.add_argument("--timeout", type=float, default=60)
    ap.add_argument("--out", type=Path, default=REPORT_DIR)
    args = ap.parse_args(argv)

    args.out.mkdir(parents=True, exist_ok=True)
    (ROOT / "build/logs").mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    serial_log = ROOT / f"build/logs/surgeon-{args.trigger}-{stamp}.serial.log"
    port = free_port()
    env = dict(os.environ, GDB_PORT=str(port), PAUSED="1",
               QMP_SOCK=str(ROOT / f"build/qmp-surgeon-{port}.sock"),
               CMDLINE_EXTRA=f"cs.test={args.trigger}")
    rep = Report(trigger=args.trigger)
    t0 = time.monotonic()
    with open(serial_log, "w") as log:
        qemu = subprocess.Popen([str(ROOT / "scripts/run-qemu.sh")], env=env,
                                stdout=log, stderr=subprocess.STDOUT)
    gdb = None
    try:
        wait_port(port)
        gdb = Gdb(VMLINUX, MODULE_DIR)
        gdb.cli(f"target remote 127.0.0.1:{port}")
        for hook in HOOKS:
            gdb.cli(f"hbreak {hook}")
        stop = gdb.run_until_stop(lambda: qemu.poll() is None, args.timeout)
        rep.timings["boot_to_fault"] = time.monotonic() - t0
        if stop is None or stop.get("reason") != "breakpoint-hit":
            rep.verdict = "NO_FATAL_FAULT"
            rep.reasons.append("guest finished without reaching a fatal path")
        else:
            t1 = time.monotonic()
            collect(gdb, rep, stop)
            rep.timings["triage"] = time.monotonic() - t1
            # M1 is observe-only: drop breakpoints and let Linux handle its own oops.
            gdb.cli("delete")
            gdb.cli("detach")
    finally:
        if gdb:
            gdb.close()
        try:
            qemu.wait(timeout=30)
        except subprocess.TimeoutExpired:
            qemu.kill()
            qemu.wait()

    serial = serial_log.read_text(errors="replace").splitlines()
    seen = set()
    for line in serial:
        line = line.rstrip("\r")
        if re.search(r"BUG:|Oops|RIP: 0010|crash_mod:|^cs: ", line) and line not in seen:
            seen.add(line)
            rep.serial_tail.append(line)
    base = args.out / f"{stamp}-{args.trigger}"
    base.with_suffix(".md").write_text(render(rep))
    base.with_suffix(".json").write_text(json.dumps(asdict(rep), indent=2, default=str))
    print(f"{args.trigger}: {rep.verdict} -> {base.with_suffix('.md')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

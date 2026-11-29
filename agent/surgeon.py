#!/usr/bin/env python3
"""crash-surgeon M1: catch a fatal kernel fault over the GDB stub and report it.

The agent boots the guest paused, sets hardware breakpoints on the kernel's
fatal paths, lets it run, and when one fires it collects evidence:

  * the saved pt_regs of the faulting context (not the handler's frame)
  * the faulting instruction, decoded with Capstone, plus its effective address
  * symbol and source line (module symbols via the kernel's lx-symbols script)
  * context flags: preempt_count, IRQ/softirq/NMI bits, interrupt flag, CPL
  * a heuristic scan of the faulting stack for return addresses

M2 adds a full guest memory dump over QMP while the vCPUs are still stopped,
then opens it with drgn for a real backtrace of the faulting context, held
spinlocks in the faulting module, task states and the kernel log.

It then applies deterministic triage rules and writes a Markdown report plus a
JSON sidecar. M1 never modifies the guest: the verdict is advisory, and the
guest is resumed so Linux's own oops lands in the serial log for comparison.

Usage:
  .venv/bin/python agent/surgeon.py --trigger pf
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import json
import os
import random
import re
import socket
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_MEM, X86_OP_REG
import drgn
from drgn import Object
from drgn.helpers.linux.module import address_to_module, module_address_regions
from drgn.helpers.linux.pid import for_each_task
from drgn.helpers.linux.printk import get_dmesg
from pygdbmi.gdbcontroller import GdbController
from qemu.qmp.legacy import QEMUMonitorProtocol

ROOT = Path(__file__).resolve().parent.parent
VMLINUX = ROOT / "build/kernel/vmlinux"
GDB_HELPERS = ROOT / "build/kernel/vmlinux-gdb.py"
MODULE_DIR = ROOT / "guest/crash_mod"
DUMP_DIR = ROOT / "build/dumps"
REPORT_DIR = ROOT / "build/reports"

# Fatal paths and which argument register holds struct pt_regs *.
# Verified on Linux 6.18.65 (see README). x86 has 4 debug registers.
HOOKS = {
    "page_fault_oops": "$rdi",  # page_fault_oops(regs, error_code, address)
    "die": "$rsi",              # die(str, regs, err)
    "die_addr": "$rsi",         # die_addr(str, regs, err, gp_addr): #GP, e.g. non-canonical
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
    patch_bytes: str | None = None
    surgery: dict = field(default_factory=dict)
    outcome: str | None = None
    model: dict = field(default_factory=dict)
    dump: dict = field(default_factory=dict)
    drgn: dict = field(default_factory=dict)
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
    site = rep.drgn.get("bug_site")
    if site:
        halt.append(f"faulting address is a BUG() assertion at {site['file']}:{site['line']}")
    for lock in rep.drgn.get("module_locks", []):
        if lock["locked"]:
            halt.append(f"drgn: spinlock {lock['name']} is held")
    if first is None:
        halt.append("instruction did not decode")
    if halt:
        rep.verdict = "HALT_FOR_DUMP"
        rep.reasons += halt
        return
    m = first.mnemonic
    size = first.size
    patch = None
    if rep.hook == "page_fault_oops" and rep.insn_writes_memory:
        patch = b"\x90" * size
        rep.suggested_patch = f"{size} x 0x90 (skip the faulting store)"
    elif m in ("div", "idiv"):
        patch = b"\x31\xc0" + b"\x90" * (size - 2)
        rep.suggested_patch = "31 c0 (xor eax,eax)" + (f" + {size - 2} x 0x90" if size > 2 else "") + \
            " (quotient becomes 0)"
    elif m == "ud2":
        patch = b"\x90\x90"
        rep.suggested_patch = "90 90 (skip ud2)"
    if patch is not None:
        # Validator: same length as the faulting instruction, and it must decode
        # into instructions that end exactly on that boundary with no branches.
        md = Cs(CS_ARCH_X86, CS_MODE_64)
        decoded = list(md.disasm(patch, 0))
        ok = (len(patch) == size and sum(i.size for i in decoded) == size
              and all(i.mnemonic in ("nop", "xor") for i in decoded))
        if not ok:
            rep.reasons.append("patch failed validation")
            rep.suggested_patch = None
        else:
            rep.patch_bytes = patch.hex(" ")
    if rep.suggested_patch:
        rep.verdict = "PATCH_CANDIDATE"
        rep.reasons.append("module text, task context, preemption enabled, simple single instruction")
    else:
        rep.verdict = "HALT_FOR_DUMP"
        rep.reasons.append(f"no safe rule for {m}")


def collect(gdb: Gdb, rep: Report, stop: dict, module_dir: Path, gdb_helpers: Path):
    frame = stop.get("frame", {})
    rep.hook = frame.get("func")
    reg_expr = HOOKS.get(rep.hook)
    if rep.hook in ("die", "die_addr"):
        rep.message = gdb.eval("(char *)$rdi").split(" ", 1)[-1].strip('"')
        if rep.hook == "die_addr":
            rep.fault_address = gdb.eval_int("$rcx")
            rep.error_code = gdb.eval_int("$rdx")
    elif rep.hook == "page_fault_oops":
        rep.error_code = gdb.eval_int("$rsi")
        rep.fault_address = gdb.eval_int("$rdx")
        rep.message = "page fault in kernel mode"
    if reg_expr is None:
        rep.reasons.append("panic hook: no pt_regs available")
        rep.verdict = "HALT_FOR_DUMP"
        return None, None

    regs_addr = gdb.eval_int(reg_expr)
    gdb.cli(f"set $r = (struct pt_regs *){regs_addr:#x}")
    regs = {f: gdb.eval_int(f"$r->{f}") for f in PT_REGS_FIELDS}
    rep.regs = {k: f"{v:#x}" for k, v in regs.items()}
    ip = regs["ip"]

    # Module symbols: walks the guest's module list and loads matching .ko files.
    gdb.cli(f"source {gdb_helpers}", timeout=60)
    gdb.cli(f"lx-symbols {module_dir}", timeout=60)
    rep.symbol = gdb.cli(f"info symbol {ip:#x}").splitlines()[0].split(" in section")[0]
    rep.source_line = gdb.cli(f"info line *{ip:#x}").split(" starts at")[0]

    cap_regs = {"r" + k if k in ("ax", "bx", "cx", "dx", "si", "di", "bp", "sp") else k: v
                for k, v in regs.items()}
    cap_regs.update({"rip": ip, "rsp": regs["sp"]})
    first = decode(gdb, rep, ip, cap_regs)

    try:
        raw_pc = gdb.eval_int("$lx_per_cpu(__preempt_count)")
        preempt_source = "__preempt_count"
    except GdbError:
        # Ubuntu 6.8 stores the counter in x86's per-cpu hot structure.
        raw_pc = gdb.eval_int("$lx_per_cpu(pcpu_hot).preempt_count")
        preempt_source = "pcpu_hot.preempt_count"
    raw_pc &= 0xFFFFFFFF
    pc = raw_pc & ~PREEMPT_NEED_RESCHED
    try:
        task_name = gdb.eval("$lx_current().comm")
        task_pid = gdb.eval_int("$lx_current().pid")
    except GdbError:
        task_name = gdb.eval("$lx_per_cpu(pcpu_hot).current_task->comm")
        task_pid = gdb.eval_int("$lx_per_cpu(pcpu_hot).current_task->pid")
    rep.context = {
        "cs": f"{regs['cs']:#x}",
        "cpl": regs["cs"] & 3,
        "irqs_enabled_at_fault": bool(regs["flags"] & X86_EFLAGS_IF),
        "preempt_count_raw": f"{raw_pc:#x}",
        "preempt_count": pc & PREEMPT_MASK,
        "preempt_count_source": preempt_source,
        "in_softirq": bool(pc & SOFTIRQ_MASK),
        "in_hardirq": bool(pc & HARDIRQ_MASK),
        "in_nmi": bool(pc & NMI_MASK),
        "in_module": ip >= MODULES_START,
        "task": task_name.split(",")[0].strip('"'),
        "pid": task_pid,
    }

    # Heuristic: words on the faulting stack that point into kernel text.
    stack = gdb.read(regs["sp"], 8 * 24)
    for off in range(0, len(stack), 8):
        word = int.from_bytes(stack[off:off + 8], "little")
        if word >= 0xFFFFFFFF80000000:
            sym = gdb.cli(f"info symbol {word:#x}")
            if sym and not sym.startswith("No symbol"):
                rep.stack_scan.append(f"sp+{off:#04x}: {word:#x} {sym.split(' in section')[0]}")

    return first, regs_addr


def short_path(path: str) -> str:
    for marker in ("/third_party/", "/guest/"):
        if marker in path:
            return path.split(marker, 1)[1]
    return path


def dump_guest(rep: Report, qmp_path: str, dest: Path, remote_path: str | None = None) -> bool:
    """Write guest RAM plus per-CPU register notes to an ELF core over QMP."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()  # QEMU refuses to overwrite an existing file
    t = time.monotonic()
    mon = QEMUMonitorProtocol(qmp_path)
    try:
        mon.connect()
        status = mon.cmd("query-status")
        target = remote_path or str(dest)
        mon.cmd("dump-guest-memory", paging=False, protocol=f"file:{target}")
    except Exception as e:  # report, do not abort triage
        rep.reasons.append(f"memory dump failed: {e}")
        if remote_path:
            subprocess.run(["ssh", "proxmox-host", "rm", "-f", "--", remote_path],
                           check=False, timeout=30, capture_output=True, text=True)
        return False
    finally:
        mon.close()
    if remote_path:
        compressed_dest = dest.with_suffix(dest.suffix + ".gz")
        try:
            with compressed_dest.open("wb") as compressed:
                transfer = subprocess.run(["ssh", "proxmox-host", "gzip", "-1", "-c", "--",
                                           remote_path], stdout=compressed, stderr=subprocess.PIPE,
                                          timeout=600, check=False)
            if transfer.returncode:
                detail = transfer.stderr.decode(errors="replace").strip()
                raise RuntimeError(detail or f"ssh gzip exited {transfer.returncode}")
            with gzip.open(compressed_dest, "rb") as source, dest.open("wb") as output:
                shutil.copyfileobj(source, output)
        except (OSError, subprocess.SubprocessError, RuntimeError) as e:
            rep.reasons.append(f"memory dump copy from proxmox-host failed: {e}")
            return False
        finally:
            compressed_dest.unlink(missing_ok=True)
            subprocess.run(["ssh", "proxmox-host", "rm", "-f", "--", remote_path],
                           check=False, timeout=30, capture_output=True, text=True)
    rep.dump = {"path": str(dest), "size_mib": dest.stat().st_size // 2**20,
                "seconds": round(time.monotonic() - t, 2), "vm_status": status.get("status")}
    return True


def lock_state(obj: Object) -> bool | None:
    """True if a spinlock_t / raw_spinlock_t is held (x86 qspinlock: any bit set)."""
    name = obj.type_.type_name()
    if name.endswith("raw_spinlock_t"):
        return obj.raw_lock.val.counter.value_() != 0
    if name.endswith("spinlock_t"):
        return obj.rlock.raw_lock.val.counter.value_() != 0
    return None


def bug_site(prog, mod, ip: int) -> dict | None:
    """Is ip a BUG()/WARN() site in this module's __bug_table? (relative pointers, x86-64)"""
    table = mod.bug_table
    for i in range(mod.num_bugs.value_()):
        entry = table[i]
        disp_addr = entry.bug_addr_disp.address_
        if disp_addr + entry.bug_addr_disp.value_() == ip:
            file_addr = entry.file_disp.address_ + entry.file_disp.value_()
            return {"file": prog.read(file_addr, 64).split(b"\0")[0].decode(errors="replace"),
                    "line": entry.line.value_(), "flags": entry.flags.value_()}
    return None


def analyze_dump(rep: Report, dump: Path, regs_addr: int, ip: int, vmlinux: Path,
                 module_dir: Path) -> None:
    prog = drgn.Program()
    prog.set_core_dump(str(dump))
    prog.load_debug_info([str(vmlinux), *map(str, module_dir.glob("*.ko"))])
    out: dict = {}

    frames = []
    for frame in prog.stack_trace(Object(prog, "struct pt_regs *", value=regs_addr)):
        if frame.pc < 0xFFFF800000000000:  # unwound past the syscall entry into user space
            break
        try:
            file, line, _ = frame.source()
            where = f"{short_path(file)}:{line}"
        except LookupError:
            where = f"{frame.pc:#x}"
        frames.append(f"{frame.name} ({where})")
    out["backtrace"] = frames

    # Spinlocks among the globals of whichever module contains the fault.
    locks = []
    mod = address_to_module(prog, ip) if ip >= MODULES_START else None
    if mod:
        regions = module_address_regions(mod)
        for sym in prog.symbols():
            if sym.kind != drgn.SymbolKind.OBJECT or \
                    not any(start <= sym.address < start + size for start, size in regions):
                continue
            try:
                obj = prog.object(sym.name)
                held = lock_state(obj)
            except (LookupError, AttributeError, drgn.FaultError):
                continue
            if held is not None:
                locks.append({"name": sym.name, "type": obj.type_.type_name(), "locked": held})
        out["module_of_fault"] = mod.name.string_().decode()
        out["bug_site"] = bug_site(prog, mod, ip)
    out["module_locks"] = locks

    states = {}
    blocked = []
    for task in for_each_task(prog):
        st = task.__state.value_()
        # TASK_UNINTERRUPTIBLE (0x2) without TASK_NOLOAD (0x400) is a real D state.
        key = "running" if st == 0 else ("D" if st & 0x2 and not st & 0x400 else "sleeping")
        states[key] = states.get(key, 0) + 1
        if key == "D":
            blocked.append(f"{task.pid.value_()} {task.comm.string_().decode()}")
    out["task_states"] = states
    out["blocked_tasks"] = blocked
    out["dmesg_tail"] = get_dmesg(prog).decode(errors="replace").splitlines()[-6:]
    rep.drgn = out


# pt_regs field -> gdb register name. cs/ss are unchanged for a CPL0 -> CPL0 return.
RESTORE = {"ax": "rax", "bx": "rbx", "cx": "rcx", "dx": "rdx", "si": "rsi", "di": "rdi",
           "bp": "rbp", "r8": "r8", "r9": "r9", "r10": "r10", "r11": "r11", "r12": "r12",
           "r13": "r13", "r14": "r14", "r15": "r15", "sp": "rsp", "flags": "eflags", "ip": "rip"}


def operate(gdb: Gdb, rep: Report) -> None:
    """M3: patch the faulting bytes, then return to the faulting context.

    The CPU is parked in page_fault_oops()/die() on the exception stack frame.
    Copying the saved pt_regs back into the vCPU is the same thing the iret at
    the end of a normal exception would do, minus the kernel's bookkeeping in
    between. That is safe here only because triage already proved: kernel to
    kernel (CPL0 -> CPL0, so no swapgs or stack switch), task context, no
    locks, and the fault path itself took no locks before reaching the hook.
    """
    ip = int(rep.regs["ip"], 16)
    patch = bytes.fromhex(rep.patch_bytes)
    before = gdb.read(ip, len(patch))
    # The stub writes guest physical memory directly, so read-only text is no obstacle.
    gdb._mi(f"-data-write-memory-bytes {ip:#x} {patch.hex()}")
    after = gdb.read(ip, len(patch))
    if after != patch:
        raise GdbError(f"patch readback mismatch: {after.hex()}")
    for field_, reg in RESTORE.items():
        gdb.cli(f"set ${reg} = {rep.regs[field_]}")
    landed = gdb.eval_int("$rip")
    rep.surgery = {
        "address": f"{ip:#x}",
        "before": before.hex(" "),
        "after": after.hex(" "),
        "registers_restored": len(RESTORE),
        "resume_rip": f"{landed:#x}",
        "resume_rsp": f"{gdb.eval_int('$rsp'):#x}",
    }


def render(rep: Report) -> str:
    L = [f"# Crash report: {rep.trigger or 'unknown'}", ""]
    applied = "patch applied, see Surgery" if rep.surgery else "advisory, nothing applied"
    L.append(f"- **Verdict ({applied}):** `{rep.verdict}`")
    for r in rep.reasons:
        L.append(f"  - {r}")
    if rep.suggested_patch:
        L.append(f"- **Suggested patch:** {rep.suggested_patch}")
    if rep.surgery:
        sg = rep.surgery
        L += ["", "## Surgery", "", f"- **Outcome:** `{rep.outcome}`",
              f"- Patched `{sg['address']}`: `{sg['before']}` -> `{sg['after']}` (read back and verified)",
              f"- Restored {sg['registers_restored']} registers from pt_regs, resumed at rip "
              f"`{sg['resume_rip']}`, rsp `{sg['resume_rsp']}`"]
    elif rep.outcome:
        L += ["", f"- **Outcome:** `{rep.outcome}`"]
    if rep.model.get("action"):
        L += ["", f"## Model opinion ({rep.model['model']}, {rep.model['seconds']}s)", "",
              f"- Proposed action: `{rep.model['action']}` (can only veto a patch, never force one)",
              f"- Diagnosis: {rep.model['diagnosis']}", f"- Reason: {rep.model['reason']}"]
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
    if rep.drgn:
        d = rep.drgn
        L += ["", "## Faulting-context backtrace (drgn, from pt_regs)", "", "```",
              *[f"#{i:<2} {f}" for i, f in enumerate(d.get("backtrace", []))], "```"]
        if d.get("module_locks") is not None:
            L += ["", f"## Spinlocks in `{d.get('module_of_fault', '?')}`", ""]
            L += [f"- `{l['name']}` ({l['type']}): **{'HELD' if l['locked'] else 'free'}**"
                  for l in d["module_locks"]] or ["- none found"]
        L += ["", "## Tasks", "", f"- States: {d.get('task_states')}",
              f"- Uninterruptible (D state, often benign kworkers): "
              f"{', '.join(d.get('blocked_tasks') or []) or 'none'}"]
        L += ["", "## Kernel log at the fault (from the dump)", "", "```", *d.get("dmesg_tail", []), "```"]
    if rep.dump:
        L += ["", f"Memory dump: `{rep.dump['path']}` ({rep.dump['size_mib']} MiB in "
              f"{rep.dump['seconds']}s, VM status `{rep.dump['vm_status']}`)"
              + ("" if Path(rep.dump["path"]).exists() else ", deleted after analysis")]
    if rep.serial_tail:
        L += ["", "## What Linux printed after resume", "", "```", *rep.serial_tail, "```"]
    L += ["", "## Timings", ""] + [f"- {k}: {v:.2f}s" for k, v in rep.timings.items()]
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--trigger", required=True, help="pf, de, ud, extable or danger")
    ap.add_argument("--timeout", type=float, default=60)
    ap.add_argument("--out", type=Path, default=REPORT_DIR)
    ap.add_argument("--no-dump", action="store_true", help="skip the QMP dump and drgn (M1 behaviour)")
    ap.add_argument("--keep-dump", action="store_true", help="keep the vmcore (about guest RAM size)")
    ap.add_argument("--decider", choices=["rules", "model"], default="rules",
                    help="model: a local Ollama model may veto a patch and writes a diagnosis")
    ap.add_argument("--model", default=None, help="Ollama model tag (default: decider.DEFAULT_MODEL)")
    ap.add_argument("--patch", action="store_true",
                    help="M3: apply PATCH_CANDIDATE fixes live and resume; freeze on HALT_FOR_DUMP")
    ap.add_argument("--attach", action="store_true",
                    help="attach to an already-running QEMU guest; never launch QEMU")
    ap.add_argument("--gdb", help="GDB stub endpoint HOST:PORT (required with --attach)")
    ap.add_argument("--qmp", help="local QMP socket path, usually forwarded over SSH (required with --attach)")
    ap.add_argument("--vmlinux", type=Path, default=VMLINUX, help="matching uncompressed debug vmlinux")
    ap.add_argument("--module-dir", type=Path, default=MODULE_DIR,
                    help="directory containing the matching crash_mod.ko")
    args = ap.parse_args(argv)

    if args.attach and (not args.gdb or not args.qmp):
        ap.error("--attach requires --gdb HOST:PORT and --qmp SOCKET")
    if args.attach and args.patch:
        ap.error("--patch is disabled in --attach mode")
    args.vmlinux = Path(os.path.abspath(args.vmlinux))
    args.module_dir = args.module_dir.resolve()
    args.out = args.out.resolve()

    args.out.mkdir(parents=True, exist_ok=True)
    (ROOT / "build/logs").mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    serial_log = ROOT / f"build/logs/surgeon-{args.trigger}-{stamp}.serial.log"
    port = free_port() if not args.attach else None
    qmp_sock = Path(args.qmp) if args.attach else ROOT / f"build/qmp-surgeon-{port}.sock"
    dump_path = DUMP_DIR / f"{stamp}-{args.trigger}.vmcore"
    remote_dump = f"/var/tmp/crash-surgeon-{os.getpid()}-{stamp}-{args.trigger}.vmcore" if args.attach else None
    rep = Report(trigger=args.trigger)
    t0 = time.monotonic()
    qemu = None
    if not args.attach:
        env = dict(os.environ, GDB_PORT=str(port), PAUSED="1", QMP_SOCK=str(qmp_sock),
                   CMDLINE_EXTRA=f"cs.test={args.trigger}" + (" cs.again=1" if args.patch else ""))
        with open(serial_log, "w") as log:
            qemu = subprocess.Popen([str(ROOT / "scripts/run-qemu.sh")], env=env,
                                    stdout=log, stderr=subprocess.STDOUT)
    gdb = None
    try:
        if not args.attach:
            wait_port(port)
        gdb = Gdb(args.vmlinux, args.module_dir)
        endpoint = args.gdb if args.attach else f"127.0.0.1:{port}"
        gdb.cli(f"target remote {endpoint}")
        for hook in HOOKS:
            gdb.cli(f"hbreak {hook}")
        stop = gdb.run_until_stop(lambda: qemu is None or qemu.poll() is None, args.timeout)
        rep.timings["boot_to_fault"] = time.monotonic() - t0
        if stop is None or stop.get("reason") != "breakpoint-hit":
            rep.verdict = "NO_FATAL_FAULT"
            rep.reasons.append("guest finished without reaching a fatal path")
        else:
            t1 = time.monotonic()
            helper_path = ROOT / "agent/gdb_helpers.py" if args.attach else GDB_HELPERS
            first, regs_addr = collect(gdb, rep, stop, args.module_dir, helper_path)
            rep.timings["gdb_evidence"] = time.monotonic() - t1
            if regs_addr is not None:
                # The vCPUs are still halted by the stub, so the dump is the
                # exact machine state at the fault, before Linux reacts.
                if not args.no_dump and dump_guest(rep, str(qmp_sock), dump_path, remote_dump):
                    t2 = time.monotonic()
                    try:
                        analyze_dump(rep, dump_path, regs_addr, int(rep.regs["ip"], 16),
                                     args.vmlinux, args.module_dir)
                    except Exception as e:
                        rep.reasons.append(f"drgn analysis failed: {e}")
                    rep.timings["dump_and_drgn"] = time.monotonic() - t2
                triage(rep, first)
                if args.decider == "model":
                    import decider  # local import: only needed with --decider model
                    t4 = time.monotonic()
                    try:
                        ans = decider.decide(asdict(rep), model=args.model or decider.DEFAULT_MODEL)
                        rep.model = ans
                        final = decider.gate(rep.verdict, ans["action"])
                        if final != rep.verdict:
                            rep.reasons.append(f"model vetoed the patch: {ans['reason']}")
                            rep.verdict = final
                    except Exception as e:  # no model, no veto: rules stand, say so
                        rep.model = {"error": str(e)}
                        rep.reasons.append(f"model unavailable, rules verdict stands: {e}")
                    rep.timings["model"] = time.monotonic() - t4
            if args.patch and rep.verdict == "PATCH_CANDIDATE":
                t3 = time.monotonic()
                operate(gdb, rep)
                rep.timings["surgery"] = time.monotonic() - t3
                # Keep the breakpoints armed: a second fault means the patch failed.
                again = gdb.run_until_stop(lambda: qemu is None or qemu.poll() is None, args.timeout)
                if again is not None and again.get("reason") == "breakpoint-hit":
                    rep.outcome = "REFAULTED"
                    rep.reasons.append(f"faulted again in {again.get('frame', {}).get('func')}")
                    gdb.cli("delete")
                    gdb.cli("detach")
            elif args.patch and rep.verdict == "HALT_FOR_DUMP":
                # Freeze for a human: keep the dump, never resume this guest.
                rep.outcome = "HALTED"
                args.keep_dump = True
                qemu.kill()
            else:
                # Observe-only: drop breakpoints and let Linux handle its own oops.
                gdb.cli("delete")
                gdb.cli("detach")
    finally:
        if gdb:
            gdb.close()
        if qemu is not None:
            try:
                qemu.wait(timeout=30)
            except subprocess.TimeoutExpired:
                qemu.kill()
                qemu.wait()
        if not args.attach:
            qmp_sock.unlink(missing_ok=True)
        if not args.keep_dump:
            dump_path.unlink(missing_ok=True)

    serial = serial_log.read_text(errors="replace").splitlines() if not args.attach else []
    seen = set()
    for line in serial:
        line = line.rstrip("\r")
        if re.search(r"BUG:|Oops|WARNING:|RIP: 0010|crash_mod:|^cs: ", line) and line not in seen:
            seen.add(line)
            rep.serial_tail.append(line)
    base = args.out / f"{stamp}-{args.trigger}"
    if rep.surgery and rep.outcome is None:
        survived = any("SURVIVED" in l for l in rep.serial_tail)
        clean_exit = any(re.search(r"child exit=0 ", l) for l in rep.serial_tail)
        second_ok = any(l.startswith("cs: second trigger exit=0") for l in rep.serial_tail)
        healthy = any(l.startswith("cs: healthy") for l in rep.serial_tail)
        oopsed_after = any("Oops" in l for l in rep.serial_tail)
        rep.outcome = ("SURVIVED" if survived and clean_exit and second_ok and healthy
                       and not oopsed_after else "DIED")
    base.with_suffix(".md").write_text(render(rep))
    base.with_suffix(".json").write_text(json.dumps(asdict(rep), indent=2, default=str))
    print(f"{args.trigger}: {rep.verdict}" + (f" / {rep.outcome}" if rep.outcome else "")
          + f" -> {base.with_suffix('.md')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

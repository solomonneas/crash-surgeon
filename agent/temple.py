#!/usr/bin/env python3
"""Run a ZealOS guest, catch CPU exceptions outside it, and roll back."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import random
import re
import socket
import string
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs

ROOT = Path(__file__).resolve().parent.parent
ISO = ROOT / "build/temple/isos/zealos-publicdomain-bios-2026-11-24.iso"
DISK = ROOT / "build/temple/disk.qcow2"
REPORTS = ROOT / "build/reports/temple"
SNAPSHOT = "temple-pre-fault"
MAX_EXPERIMENT_CHARS = 512
SUPPORTED_TEXT_CHARS = frozenset(string.ascii_letters + string.digits + " =;,()*/+.-_<>\"{}:")
VECTORS = {0: "#DE divide error", 6: "#UD invalid opcode",
           13: "#GP general protection", 14: "#PF page fault"}
TRIGGERS = {
    "de": "I64 temple_zero=0; 10/temple_zero;",
    "ud": "U0 temple_ud(){asm{DU8 0x0F,0x0B; } };temple_ud();",
    "gp": "*0x0000800000000000(U8 *)=1;",
}
EXPECTED_VECTORS = {"de": 0, "ud": 6, "gp": 13}
COMPLETION_DRAIN_SECONDS = 0.25


def normalize_experiment_code(code: str) -> str:
    if not code or not code.strip():
        raise ValueError("experiment code is empty")
    if "\n" in code or "\r" in code:
        raise ValueError("experiment code must be one line")
    if len(code) > MAX_EXPERIMENT_CHARS:
        raise ValueError(f"experiment code must be at most {MAX_EXPERIMENT_CHARS} characters")
    unsupported = sorted(set(code) - SUPPORTED_TEXT_CHARS)
    if unsupported:
        display = ", ".join(ascii(char) for char in unsupported)
        raise ValueError(f"experiment code contains unsupported keyboard characters: {display}")
    return code


def validate_experiment_timeout(value: float) -> float:
    if not 1 <= value <= 300:
        raise ValueError("experiment timeout must be 1 through 300 seconds")
    return value


class QMP:
    def __init__(self, path: Path):
        self.sock = socket.socket(socket.AF_UNIX)
        deadline = time.monotonic() + 30
        while True:
            try:
                self.sock.connect(str(path))
                self.sock.settimeout(60)
                break
            except (FileNotFoundError, ConnectionRefusedError):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.1)
        self.file = self.sock.makefile("rwb", buffering=0)
        self.file.readline()  # QMP greeting
        self.execute("qmp_capabilities")

    def execute(self, name: str, arguments: dict | None = None):
        payload = {"execute": name}
        if arguments:
            payload["arguments"] = arguments
        self.file.write(json.dumps(payload).encode() + b"\n")
        while True:
            result = json.loads(self.file.readline())
            if "event" in result:
                continue
            if "error" in result:
                raise RuntimeError(f"QMP {name}: {result['error']}")
            return result.get("return")

    def hmp(self, command: str) -> str:
        return self.execute("human-monitor-command", {"command-line": command})

    def key(self, key: str):
        parts = key.split("-")
        modifiers = {"shift", "ctrl", "alt", "meta"}
        if len(parts) > 1 and all(part in modifiers for part in parts[:-1]):
            keys = [{"type": "qcode", "data": part} for part in parts]
        else:
            keys = [{"type": "qcode", "data": key}]
        self.execute("send-key", {"keys": keys, "hold-time": 50})

    def text(self, value: str, interval: float = 0.2):
        """Send ASCII text as individual QMP keyboard events."""
        for char in value:
            if char == "\n":
                self.key("ret")
            elif char == " ":
                self.key("spc")
            elif char.isalpha() and char.isupper():
                self.execute("send-key", {"keys": [{"type": "qcode", "data": "shift"},
                                                     {"type": "qcode", "data": char.lower()}],
                                          "hold-time": 100})
            elif char in "=;,()*/+.-_<>\"{}:":
                self.key({"=": "equal", ";": "semicolon", ",": "comma", "(": "shift-9", ")": "shift-0",
                          "*": "shift-8", "/": "slash", "+": "shift-equal", ".": "dot",
                          "-": "minus", "_": "shift-minus", "<": "shift-comma",
                          ">": "shift-dot", "\"": "shift-apostrophe",
                          "{": "shift-bracket_left", "}": "shift-bracket_right",
                          ":": "shift-semicolon"}[char])
            else:
                self.key(char)
            time.sleep(interval)

    def screenshot(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.execute("screendump", {"filename": str(path), "format": "png"})
        except RuntimeError:
            ppm = path.with_suffix(".ppm")
            self.execute("screendump", {"filename": str(ppm)})
            from PIL import Image
            Image.open(ppm).save(path)
            ppm.unlink(missing_ok=True)

    def close(self):
        self.file.close()
        self.sock.close()


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_for_screen(qmp: QMP, pattern: str, out: Path, timeout: float = 180,
                    console_only: bool = False) -> str:
    deadline = time.monotonic() + timeout
    last = ""
    while time.monotonic() < deadline:
        qmp.screenshot(out)
        source = out
        if console_only:
            crops = [out.with_name(out.stem + f"-console-{i}.png") for i in (1, 2)]
            for crop, geometry in zip(crops, ("520x320+0+150", "520x168+0+600")):
                subprocess.run(["convert", str(out), "-crop", geometry, "+repage", str(crop)],
                               check=True, capture_output=True)
            texts = []
            for crop in crops:
                probe = subprocess.run(["tesseract", str(crop), "stdout", "--psm", "6"], text=True,
                                       capture_output=True, timeout=15)
                texts.append(probe.stdout)
            last = "\n".join(texts)
        else:
            probe = subprocess.run(["tesseract", str(source), "stdout"], text=True,
                                   capture_output=True, timeout=15)
            last = probe.stdout
        if re.search(pattern, last, re.I | re.S):
            return last
        time.sleep(2)
    raise TimeoutError(f"screen did not match {pattern!r}; last OCR: {last[-500:]!r}")


def qemu_command(disk: Path, qmp_path: Path, gdb_port: int, iso: bool,
                 boot_cd: bool = True, debugcon: Path | None = None) -> list[str]:
    args = ["qemu-system-x86_64", "-machine", "q35,accel=kvm",
            "-cpu", "host", "-smp", "2", "-m", "2G", "-vga", "std", "-display", "none",
            "-drive", f"if=none,id=hd,file={disk},format=qcow2",
            "-device", "ide-hd,drive=hd,bus=ide.0", "-rtc", "base=localtime",
            "-nic", "user,model=pcnet", "-monitor", "none",
            "-qmp", f"unix:{qmp_path},server=on,wait=off", "-gdb", f"tcp:127.0.0.1:{gdb_port}"]
    if debugcon:
        args += ["-debugcon", f"file:{debugcon}", "-global", "isa-debugcon.iobase=0xe9"]
    if iso:
        args += ["-cdrom", str(ISO), "-boot", "order=" + ("d" if boot_cd else "c")]
    return args


def install() -> None:
    if not ISO.exists():
        raise FileNotFoundError(f"run make temple-fetch first: {ISO}")
    DISK.parent.mkdir(parents=True, exist_ok=True)
    if DISK.exists():
        print(f"ZealOS disk already exists: {DISK}")
        return
    subprocess.run(["qemu-img", "create", "-f", "qcow2", str(DISK), "8G"], check=True)
    with tempfile.TemporaryDirectory(prefix="temple-install-") as temp:
        qmp_path = Path(temp) / "qmp.sock"
        port = free_port()
        proc = subprocess.Popen(qemu_command(DISK, qmp_path, port, True),
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        qmp = QMP(qmp_path)
        try:
            shot = ROOT / "build/temple/installer-screen.png"
            wait_for_screen(qmp, r"press (any )?key|zealos", shot, console_only=True)
            qmp.key("spc")
            wait_for_screen(qmp, r"onto hard drive", shot, console_only=True)
            qmp.text("Y\n")
            wait_for_screen(qmp, r"installing.{0,180}machine",
                            shot, console_only=True)
            qmp.text("Y\n")
            wait_for_screen(qmp, r"existing install", shot, console_only=True)
            qmp.text("I\n")
            wait_for_screen(qmp, r"reboot now", shot, timeout=300, console_only=True)
            qmp.text("Y\n")
            wait_for_screen(qmp, r"ZealOS Boot Loader|Selection:", shot, timeout=180)
        finally:
            qmp.close()
            proc.terminate()
            proc.wait(timeout=15)
    print(f"Installed ZealOS to {DISK}")


def gdb_stop(gdb) -> dict:
    values = gdb._mi("-data-list-register-values x")
    regs = {}
    for row in values:
        if row.get("type") == "result":
            for item in row["payload"].get("register-values", []):
                name_row = gdb._mi(f"-data-list-register-names {item['number']}")
                names = next(r["payload"]["register-names"] for r in name_row if r["type"] == "result")
                name = names[0] if isinstance(names, list) else names
                if name:
                    regs[name] = int(item["value"], 0)
    return regs


def handler_map(gdb, qmp: QMP) -> dict[int, int]:
    text = qmp.hmp("info registers")
    match = re.search(r"IDT=\s*([0-9a-fA-F]+)\s+([0-9a-fA-F]+)", text)
    if not match:
        raise RuntimeError(f"cannot parse IDTR from QEMU: {text}")
    base = int(match.group(1), 16)
    handlers = {}
    for vector in VECTORS:
        desc = gdb.read(base + vector * 16, 16)
        offset = int.from_bytes(desc[0:2], "little")
        offset |= int.from_bytes(desc[6:8], "little") << 16
        offset |= int.from_bytes(desc[8:12], "little") << 32
        if offset:
            handlers[vector] = offset
    if len(handlers) != 4:
        raise RuntimeError(f"incomplete IDT vector set at {base:#x}: {handlers}")
    return handlers


def regs_from_gdb(gdb) -> dict[str, int]:
    out = {}
    names = ("rax", "rbx", "rcx", "rdx", "rsi", "rdi", "rbp", "rsp", "r8", "r9",
             "r10", "r11", "r12", "r13", "r14", "r15", "rip", "eflags", "cs", "ss")
    for name in names:
        try:
            out[name] = gdb.eval_int(f"${name}")
        except Exception:
            pass
    return out


def checked_hmp(qmp: QMP, command: str) -> str:
    response = qmp.hmp(command) or ""
    if response.strip():
        raise RuntimeError(f"HMP {command!r} failed: {response.strip()}")
    return response


def restore_transaction_snapshot(gdb, qmp: QMP, outcome: str):
    if outcome != "FAULT":
        gdb.close()
        gdb = None
    checked_hmp(qmp, f"loadvm {SNAPSHOT}")
    if gdb:
        gdb.cli("detach")
    return gdb


def classify_observation(rows: list[dict], debugcon: bytes,
                         done_token: bytes) -> tuple[str | None, dict | None]:
    for row in rows:
        if (row.get("type") == "notify" and row.get("message") == "stopped" and
                row.get("payload", {}).get("reason") == "breakpoint-hit"):
            return "FAULT", row["payload"]
    if done_token and done_token in debugcon:
        return "COMPLETED", None
    return None, None


def debugcon_bytes(path: Path) -> bytes:
    return path.read_bytes() if path.exists() else b""


def debugcon_command(name: str, token: bytes) -> str:
    if not token.endswith(b"\n") or b"\n" in token[:-1]:
        raise ValueError("debugcon token must have one trailing newline")
    text = token[:-1].decode("ascii")
    return (f"U0 {name}(U8 *s){{while(*s)OutU8(0xE9,*s++);"
            f"OutU8(0xE9,10);}};{name}(\"{text}\");")


def emit_debugcon_token(qmp: QMP, token: bytes, interval: float = 0.2) -> None:
    qmp.text(debugcon_command("temple_alive", token) + "\n", interval=interval)


def wait_for_transaction_outcome(gdb, proc, debugcon_path: Path,
                                 done_token: bytes, timeout: float) -> tuple[str, dict | None, float]:
    started = time.monotonic()
    deadline = started + timeout
    while time.monotonic() < deadline:
        rows = gdb.ctl.get_gdb_response(timeout_sec=0.1, raise_error_on_timeout=False)
        outcome, stop = classify_observation(rows, debugcon_bytes(debugcon_path), done_token)
        if outcome == "FAULT":
            return outcome, stop, time.monotonic() - started
        if outcome == "COMPLETED":
            drain_deadline = min(deadline, time.monotonic() + COMPLETION_DRAIN_SECONDS)
            while time.monotonic() < drain_deadline:
                rows = gdb.ctl.get_gdb_response(
                    timeout_sec=0.05, raise_error_on_timeout=False)
                delayed, delayed_stop = classify_observation(rows, b"", b"")
                if delayed == "FAULT":
                    return delayed, delayed_stop, time.monotonic() - started
                if proc.poll() is not None:
                    raise RuntimeError(
                        f"QEMU exited during the experiment with status {proc.returncode}")
            return outcome, stop, time.monotonic() - started
        if proc.poll() is not None:
            raise RuntimeError(f"QEMU exited during the experiment with status {proc.returncode}")
    return "TIMEOUT", None, time.monotonic() - started


def wait_for_token(path: Path, token: bytes, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if token in debugcon_bytes(path):
            return True
        time.sleep(0.1)
    return token in debugcon_bytes(path)


def report_fault(gdb, qmp: QMP, vector: int, handler: int, base: Path) -> dict:
    regs = regs_from_gdb(gdb)
    handler_rsp = regs.get("rsp", 0)
    has_error = vector in (13, 14)
    frame = gdb.read(handler_rsp, 40)
    error_code = int.from_bytes(frame[:8], "little") if has_error else 0
    fault_rip = int.from_bytes(frame[8:16] if has_error else frame[:8], "little")
    code = gdb.read(fault_rip, 16)
    dis = Cs(CS_ARCH_X86, CS_MODE_64)
    instructions = [{"address": ins.address, "bytes": ins.bytes.hex(), "mnemonic": ins.mnemonic,
                     "op_str": ins.op_str} for ins in dis.disasm(code, fault_rip, count=4)]
    qmp.screenshot(base.with_suffix(".fault.png"))
    return {"vector": vector, "vector_name": VECTORS[vector], "error_code": error_code,
            "handler_rip": handler, "fault_rip": fault_rip, "handler_rsp": handler_rsp,
            "registers": {k: f"0x{v:x}" for k, v in regs.items()}, "instruction_bytes": code.hex(),
            "disassembly": instructions, "fault_screenshot": str(base.with_suffix(".fault.png"))}


def render_transaction_report(evidence: dict) -> str:
    outcome = evidence["outcome"]
    timings = evidence.get("timings", {})
    lines = [f"# ZealOS transaction: {outcome}", "",
             f"- Source: `{evidence['source_kind']}`",
             f"- Code SHA-256: `{evidence['code_sha256']}`",
             f"- Timeout: `{evidence['timeout_seconds']}s`",
             f"- Snapshot restored: `{evidence['rolled_back']}`",
             f"- Completion token verified: `{evidence.get('done_verified', False)}`",
             f"- Recovery token verified: `{evidence.get('alive_verified', False)}`",
             f"- Debugcon log: `{evidence['debugcon_log']}`",
             f"- Before-rollback screenshot: `{evidence.get('before_screenshot')}`",
             f"- Recovery screenshot: `{evidence.get('alive_screenshot')}`", "",
             "## Submitted code", "", "```c", evidence["code"], "```", "",
             "## Timings", "",
             f"- Keyboard injection: `{timings.get('keyboard_injection', 0):.2f}s`",
             f"- Execution: `{timings.get('execution', 0):.2f}s`"]
    errors = evidence.get("errors", {})
    if errors:
        lines += ["", "## Errors", ""]
        lines += [f"- {phase}: `{message}`" for phase, message in errors.items()]
    if outcome == "FAULT" and "vector" in evidence:
        lines += ["", "## Fault", "",
                  f"- Vector: `{evidence['vector']}` ({evidence['vector_name']})",
                  f"- Fault RIP: `0x{evidence['fault_rip']:x}`",
                  f"- Fault screenshot: `{evidence['fault_screenshot']}`", "",
                  "### Registers", "", "```json",
                  json.dumps(evidence["registers"], indent=2), "```", "",
                  "### Faulting instruction", "", "```",
                  evidence["instruction_bytes"]]
        lines += [f"0x{item['address']:x}: {item['bytes']}  {item['mnemonic']} {item['op_str']}".rstrip()
                  for item in evidence["disassembly"]]
        lines += ["```"]
    elif outcome == "TIMEOUT":
        lines += ["", "## Timeout", "",
                  "No completion marker or selected CPU exception was observed before the timeout.", "",
                  f"- Pre-rollback QMP state: `{json.dumps(evidence.get('timeout_qmp_status'))}`",
                  f"- Timeout screenshot: `{evidence.get('timeout_screenshot')}`"]
    return "\n".join(lines) + "\n"


def write_transaction_reports(base: Path, evidence: dict) -> None:
    evidence["json_report"] = str(base.with_suffix(".json"))
    evidence["markdown_report"] = str(base.with_suffix(".md"))
    base.with_suffix(".json").write_text(json.dumps(evidence, indent=2) + "\n")
    base.with_suffix(".md").write_text(render_transaction_report(evidence))


def execute_transaction(code: str, label: str, out: Path, *, timeout: float,
                        completion_required: bool, source_kind: str) -> dict:
    if not DISK.exists():
        raise FileNotFoundError(f"run make temple-install first: {DISK}")
    out.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    base = out / f"{stamp}-{label}"
    with tempfile.TemporaryDirectory(prefix="temple-run-") as temp:
        qmp_path = Path(temp) / "qmp.sock"
        debugcon_path = out / f"{stamp}-{label}.debugcon.log"
        nonce = f"{random.getrandbits(32):08X}"
        done_token = f"DONE{nonce}\n".encode()
        alive_token = f"OK{nonce}\n"
        gdb_port = free_port()
        proc = subprocess.Popen(qemu_command(DISK, qmp_path, gdb_port, True, boot_cd=False,
                                             debugcon=debugcon_path),
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        qmp = QMP(qmp_path)
        gdb = None
        try:
            boot = Path(temp) / "boot.png"
            print("Waiting for the ZealOS boot screen", flush=True)
            initial = wait_for_screen(qmp, r"Zeal[O0]S", boot, 180)
            if "Selection:" not in initial:
                qmp.key("spc")
            print("Waiting for the disk boot menu", flush=True)
            wait_for_screen(qmp, r"Selection:", boot, 180)
            qmp.key("1")
            print("Waiting for the installed ZealOS shell", flush=True)
            wait_for_screen(qmp, r"Zeal[O0]S.{0,8}U2", boot, 180)
            qmp.key("spc")
            wait_for_screen(qmp, r"Quick Start", boot, 180)
            print("Reading the IDT and setting exception breakpoints", flush=True)
            from surgeon import Gdb
            gdb = Gdb(Path("/dev/null"), ROOT)
            gdb.cli(f"target remote 127.0.0.1:{gdb_port}")
            handlers = handler_map(gdb, qmp)
            print("IDT handlers: " + ", ".join(f"#{v}={address:#x}" for v, address in handlers.items()),
                  flush=True)
            print("Preparing console and exception breakpoints", flush=True)
            for vector, address in handlers.items():
                gdb.cli(f"hbreak *{address:#x}")
            # Put keyboard focus on the shell and close its completion window.
            gdb._mi("-exec-continue")
            qmp.key("spc")
            time.sleep(1)
            qmp.key("alt-shift-a")
            time.sleep(0.5)
            print("Saving pre-transaction snapshot", flush=True)
            evidence = {
                "label": label,
                "source_kind": source_kind,
                "code": code,
                "code_sha256": hashlib.sha256(code.encode()).hexdigest(),
                "timeout_seconds": timeout,
                "timings": {"keyboard_injection": 0.0, "execution": 0.0},
                "outcome": "ERROR",
                "done_verified": False,
                "done_token": done_token.decode().rstrip(),
                "breakpoints": {str(k): f"0x{v:x}" for k, v in handlers.items()},
                "snapshot": SNAPSHOT,
                "rolled_back": False,
                "alive": False,
                "alive_verified": False,
                "debugcon_log": str(debugcon_path),
                "before_screenshot": None,
                "alive_screenshot": None,
                "errors": {},
            }
            if source_kind == "fixed-trigger":
                evidence.update({"trigger": label, "trigger_code": code})
            snapshot_saved = False
            failures = {}
            try:
                checked_hmp(qmp, f"savevm {SNAPSHOT}")
                snapshot_saved = True
                injection_started = time.monotonic()
                transaction_input = code
                if completion_required:
                    transaction_input += ";" + debugcon_command("temple_done", done_token)
                qmp.text(transaction_input + "\n")
                evidence["timings"]["keyboard_injection"] = time.monotonic() - injection_started
                print(f"Waiting for {label} transaction outcome", flush=True)
                outcome, stop, execution_seconds = wait_for_transaction_outcome(
                    gdb, proc, debugcon_path,
                    done_token if completion_required else b"", timeout)
                evidence["outcome"] = outcome
                evidence["timings"]["execution"] = execution_seconds
                evidence["done_verified"] = (
                    outcome == "COMPLETED" and done_token in debugcon_bytes(debugcon_path))
                if outcome == "FAULT":
                    if not stop or stop.get("reason") != "breakpoint-hit":
                        raise RuntimeError(f"guest did not stop at an exception handler: {stop}")
                    handler_rip = regs_from_gdb(gdb).get("rip")
                    vector = next((v for v, addr in handlers.items() if addr == handler_rip), None)
                    if vector is None:
                        vector = next((v for v, addr in handlers.items()
                                       if addr == (handler_rip & ~0xF)), None)
                    if vector is None:
                        raise RuntimeError(f"stopped at {handler_rip!r}, not one of {handlers}")
                    evidence.update(report_fault(gdb, qmp, vector, handlers[vector], base))
                    evidence["before_screenshot"] = evidence["fault_screenshot"]
                else:
                    if outcome == "TIMEOUT":
                        evidence["timeout_qmp_status"] = qmp.execute("query-status")
                    suffix = ".completed.png" if outcome == "COMPLETED" else ".timeout.png"
                    before_path = base.with_suffix(suffix)
                    evidence["before_screenshot"] = str(before_path)
                    if outcome == "TIMEOUT":
                        evidence["timeout_screenshot"] = str(before_path)
                    qmp.screenshot(before_path)
            except Exception as exc:
                failures["primary"] = exc
                evidence["errors"]["primary"] = f"{type(exc).__name__}: {exc}"
            finally:
                try:
                    write_transaction_reports(base, evidence)
                except Exception as exc:
                    failures["evidence"] = exc
                    evidence["errors"]["evidence"] = f"{type(exc).__name__}: {exc}"
                if snapshot_saved:
                    try:
                        gdb = restore_transaction_snapshot(gdb, qmp, evidence["outcome"])
                        evidence["rolled_back"] = True
                    except Exception as exc:
                        failures["rollback"] = exc
                        evidence["errors"]["rollback"] = f"{type(exc).__name__}: {exc}"
                if evidence["rolled_back"]:
                    try:
                        time.sleep(2)
                        vm_status = qmp.execute("query-status")
                        if vm_status.get("status") != "running":
                            qmp.execute("cont")
                        emit_debugcon_token(qmp, alive_token.encode(), interval=0.5)
                        alive_path = base.with_suffix(".alive.png")
                        evidence["alive_screenshot"] = str(alive_path)
                        output_verified = wait_for_token(
                            debugcon_path, alive_token.encode(), 15)
                        time.sleep(2)
                        vm_status = qmp.execute("query-status")
                        qmp.screenshot(alive_path)
                        evidence.update({
                            "alive": vm_status.get("status") == "running",
                            "alive_verified": output_verified,
                            "alive_token": alive_token.rstrip(),
                            "alive_qmp_status": vm_status,
                        })
                        if not evidence["alive"] or not evidence["alive_verified"]:
                            raise RuntimeError(
                                f"guest did not recover after rollback: {vm_status}")
                    except Exception as exc:
                        failures["recovery"] = exc
                        evidence["errors"]["recovery"] = f"{type(exc).__name__}: {exc}"
                write_transaction_reports(base, evidence)
            if failures:
                details = "; ".join(
                    f"{phase}: {type(exc).__name__}: {exc}"
                    for phase, exc in failures.items())
                raise RuntimeError(details) from next(iter(failures.values()))
            print(
                f"{label}: {evidence['outcome'].lower()} / rolled back / alive -> "
                f"{base.with_suffix('.md')}")
            return evidence
        finally:
            if gdb:
                gdb.close()
            qmp.close()
            proc.terminate()
            proc.wait(timeout=15)


def run(trigger: str, out: Path) -> dict:
    if trigger not in TRIGGERS:
        raise ValueError(f"unknown trigger {trigger!r}")
    result = execute_transaction(
        TRIGGERS[trigger], trigger, out, timeout=45,
        completion_required=False, source_kind="fixed-trigger")
    if result["outcome"] != "FAULT":
        raise RuntimeError(f"expected {trigger} to fault, got {result['outcome']}")
    expected = EXPECTED_VECTORS[trigger]
    if result["vector"] != expected:
        raise RuntimeError(f"{trigger}: vector {result['vector']} != {expected}")
    return result


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("install", "run", "experiment"))
    parser.add_argument("--trigger", choices=TRIGGERS, default="de")
    parser.add_argument("--out", type=Path, default=REPORTS)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--code", help="one-line HolyC snippet for experiment mode")
    source.add_argument("--code-file", type=Path, help="UTF-8 HolyC source file for experiment mode")
    parser.add_argument("--timeout", type=float, default=30,
                        help="experiment execution timeout in seconds (1 through 300)")
    args = parser.parse_args(argv)
    if args.mode == "experiment" and args.code is None and args.code_file is None:
        parser.error("experiment requires exactly one of --code or --code-file")
    if args.mode != "experiment" and (args.code is not None or args.code_file is not None):
        parser.error("--code and --code-file are only valid in experiment mode")
    try:
        validate_experiment_timeout(args.timeout)
    except ValueError as exc:
        parser.error(str(exc))
    return args


def load_experiment_source(args) -> tuple[str, str]:
    if args.code is not None:
        return normalize_experiment_code(args.code), "inline"
    try:
        code = args.code_file.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"experiment source must be UTF-8: {args.code_file}") from exc
    return normalize_experiment_code(code), "file"


def main(argv=None) -> int:
    args = parse_args(argv)
    if args.mode == "install":
        install()
    elif args.mode == "run":
        run(args.trigger, args.out)
    else:
        code, source_kind = load_experiment_source(args)
        result = execute_transaction(
            code, "experiment", args.out, timeout=args.timeout,
            completion_required=True, source_kind=source_kind)
        print(f"{result['outcome']} -> {result['markdown_report']}")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.exit(main())

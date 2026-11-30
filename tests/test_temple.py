import contextlib
import io
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from agent import temple


class ExperimentInputTests(unittest.TestCase):
    def test_accepts_supported_one_line_code(self):
        code = 'U0 answer(){I64 value=40+2;};answer();'

        self.assertEqual(temple.normalize_experiment_code(code), code)

    def test_rejects_empty_code(self):
        with self.assertRaisesRegex(ValueError, "empty"):
            temple.normalize_experiment_code("")

    def test_rejects_embedded_newline(self):
        with self.assertRaisesRegex(ValueError, "one line"):
            temple.normalize_experiment_code("I64 value=1;\nvalue++;")

    def test_rejects_code_over_512_characters(self):
        with self.assertRaisesRegex(ValueError, "512"):
            temple.normalize_experiment_code("a" * 513)

    def test_rejects_non_ascii_code(self):
        with self.assertRaisesRegex(ValueError, "unsupported"):
            temple.normalize_experiment_code("I64 café=1;")

    def test_rejects_unsupported_keyboard_punctuation(self):
        with self.assertRaisesRegex(ValueError, "unsupported"):
            temple.normalize_experiment_code("I64 values[1];")


class ExperimentTimeoutTests(unittest.TestCase):
    def test_accepts_timeout_bounds_and_default(self):
        for value in (1, 30, 300):
            with self.subTest(value=value):
                self.assertEqual(temple.validate_experiment_timeout(value), value)

    def test_rejects_timeout_below_minimum(self):
        with self.assertRaisesRegex(ValueError, "1 through 300"):
            temple.validate_experiment_timeout(0)

    def test_rejects_timeout_above_maximum(self):
        with self.assertRaisesRegex(ValueError, "1 through 300"):
            temple.validate_experiment_timeout(301)


class ObservationTests(unittest.TestCase):
    def test_returns_no_outcome_without_a_stop_or_marker(self):
        self.assertEqual(temple.classify_observation([], b"", b"DONE123\n"), (None, None))

    def test_completion_marker_classifies_completed(self):
        self.assertEqual(
            temple.classify_observation([], b"noise\nDONE123\n", b"DONE123\n"),
            ("COMPLETED", None),
        )

    def test_breakpoint_stop_classifies_fault(self):
        stop = {"reason": "breakpoint-hit", "frame": {"addr": "0x1234"}}
        rows = [{"type": "notify", "message": "stopped", "payload": stop}]

        self.assertEqual(temple.classify_observation(rows, b"", b"DONE123\n"), ("FAULT", stop))

    def test_fault_wins_when_marker_and_stop_arrive_together(self):
        stop = {"reason": "breakpoint-hit"}
        rows = [{"type": "notify", "message": "stopped", "payload": stop}]

        self.assertEqual(
            temple.classify_observation(rows, b"DONE123\n", b"DONE123\n"),
            ("FAULT", stop),
        )

    def test_delayed_breakpoint_wins_over_completion_marker(self):
        stop = {"reason": "breakpoint-hit", "frame": {"addr": "0x1234"}}
        gdb = mock.Mock()
        gdb.ctl.get_gdb_response.side_effect = [
            [],
            [{"type": "notify", "message": "stopped", "payload": stop}],
        ]
        proc = mock.Mock()
        proc.poll.return_value = None

        with mock.patch.object(temple, "debugcon_bytes", return_value=b"DONE123\n"):
            outcome = temple.wait_for_transaction_outcome(
                gdb, proc, Path("/tmp/debugcon"), b"DONE123\n", 1)

        self.assertEqual(outcome[0:2], ("FAULT", stop))


class SnapshotCommandTests(unittest.TestCase):
    def test_checked_hmp_rejects_textual_error(self):
        qmp = mock.Mock()
        qmp.hmp.return_value = "Snapshot 'missing' does not exist"

        with self.assertRaisesRegex(RuntimeError, "loadvm"):
            temple.checked_hmp(qmp, "loadvm temple-pre-fault")

    def test_checked_hmp_accepts_empty_success(self):
        qmp = mock.Mock()
        qmp.hmp.return_value = ""

        self.assertEqual(temple.checked_hmp(qmp, "savevm temple-pre-fault"), "")

    def test_debugcon_token_is_emitted_as_one_bounded_shell_command(self):
        qmp = mock.Mock()

        temple.emit_debugcon_token(qmp, b"OK\n", interval=0.3)

        qmp.text.assert_called_once()
        command = qmp.text.call_args.args[0]
        self.assertLess(len(command), 160)
        self.assertIn('"OK"', command)
        self.assertEqual(command.count("\n"), 1)
        self.assertEqual(qmp.text.call_args.kwargs, {"interval": 0.3})

    def test_completion_marker_command_stays_below_editor_limit(self):
        command = temple.debugcon_command("temple_done", b"DONE1234ABCD\n")

        self.assertLess(len(command), 160)
        self.assertIn('"DONE1234ABCD"', command)
        self.assertIn("while", command)


class SnapshotRestoreTests(unittest.TestCase):
    def test_completed_transaction_detaches_before_restore(self):
        calls = []
        gdb = mock.Mock()
        gdb.close.side_effect = lambda: calls.append("close")
        qmp = mock.Mock()
        qmp.hmp.side_effect = lambda command: calls.append(command)

        remaining_gdb = temple.restore_transaction_snapshot(gdb, qmp, "COMPLETED")

        self.assertIsNone(remaining_gdb)
        self.assertEqual(calls, ["close", f"loadvm {temple.SNAPSHOT}"])
        gdb.cli.assert_not_called()

    def test_fault_transaction_restores_while_stopped_then_detaches(self):
        calls = []
        gdb = mock.Mock()
        gdb.cli.side_effect = lambda command: calls.append(command)
        qmp = mock.Mock()
        qmp.hmp.side_effect = lambda command: calls.append(command)

        remaining_gdb = temple.restore_transaction_snapshot(gdb, qmp, "FAULT")

        self.assertIs(remaining_gdb, gdb)
        self.assertEqual(calls, [f"loadvm {temple.SNAPSHOT}", "detach"])
        gdb.close.assert_not_called()

    def test_restore_rejects_hmp_error_text(self):
        gdb = mock.Mock()
        qmp = mock.Mock()
        qmp.hmp.return_value = "Snapshot 'temple-pre-fault' does not exist"

        with self.assertRaisesRegex(RuntimeError, "loadvm"):
            temple.restore_transaction_snapshot(gdb, qmp, "FAULT")


class TransactionFailureTests(unittest.TestCase):
    def execute_with_mocks(self, root, *, outcome="COMPLETED", screenshot_error=None,
                           recovery_text_error=None, hmp_responses=None,
                           report_write_side_effect=None):
        disk = root / "disk.qcow2"
        disk.touch()
        out = root / "reports"
        qmp = mock.Mock()
        self.last_qmp = qmp
        if hmp_responses is None:
            qmp.hmp.return_value = ""
        else:
            qmp.hmp.side_effect = hmp_responses
        if screenshot_error:
            qmp.screenshot.side_effect = [screenshot_error, None]
        qmp.execute.return_value = {"status": "running"}
        if recovery_text_error:
            qmp.text.side_effect = [None, recovery_text_error]
        proc = mock.Mock()
        proc.poll.return_value = None
        gdb = mock.Mock()
        fake_surgeon = types.SimpleNamespace(Gdb=mock.Mock(return_value=gdb))
        patches = [
            mock.patch.object(temple, "DISK", disk),
            mock.patch.object(temple.subprocess, "Popen", return_value=proc),
            mock.patch.object(temple, "QMP", return_value=qmp),
            mock.patch.object(temple, "wait_for_screen", return_value="Selection: ZealOS U2 Quick Start"),
            mock.patch.object(temple, "handler_map", return_value={0: 0x100, 6: 0x600,
                                                                   13: 0x1300, 14: 0x1400}),
            mock.patch.object(temple, "wait_for_transaction_outcome",
                              return_value=(outcome, None, 0.25)),
            mock.patch.object(temple, "wait_for_token", return_value=True),
            mock.patch.object(temple, "debugcon_bytes", return_value=b""),
            mock.patch.object(temple.time, "sleep"),
            mock.patch.dict(sys.modules, {"surgeon": fake_surgeon}),
        ]
        if report_write_side_effect is not None:
            patches.append(mock.patch.object(
                temple, "write_transaction_reports",
                side_effect=report_write_side_effect))
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            result = temple.execute_transaction(
                "I64 answer=40+2;", "experiment", out, timeout=30,
                completion_required=True, source_kind="test")
        return result, qmp, out

    def test_capture_failure_still_restores_and_writes_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaisesRegex(RuntimeError, "capture failed"):
                self.execute_with_mocks(root, screenshot_error=RuntimeError("capture failed"))

            reports = list((root / "reports").glob("*.json"))
            self.assertEqual(len(reports), 1)
            evidence = json.loads(reports[0].read_text())
            self.assertTrue(evidence["rolled_back"])
            self.assertIn("capture failed", evidence["errors"]["primary"])

    def test_recovery_injection_failure_is_recorded(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaisesRegex(RuntimeError, "recovery injection failed"):
                self.execute_with_mocks(
                    root, recovery_text_error=RuntimeError("recovery injection failed"))

            reports = list((root / "reports").glob("*.json"))
            self.assertEqual(len(reports), 1)
            evidence = json.loads(reports[0].read_text())
            self.assertTrue(evidence["rolled_back"])
            self.assertIn("recovery injection failed", evidence["errors"]["recovery"])

    def test_save_failure_is_recorded_without_claiming_rollback(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaisesRegex(RuntimeError, "savevm"):
                self.execute_with_mocks(root, hmp_responses=["save failed"])

            evidence = json.loads(next((root / "reports").glob("*.json")).read_text())
            self.assertFalse(evidence["rolled_back"])
            self.assertIn("savevm", evidence["errors"]["primary"])

    def test_restore_failure_is_recorded_without_claiming_rollback(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaisesRegex(RuntimeError, "loadvm"):
                self.execute_with_mocks(root, hmp_responses=["", "restore failed"])

            evidence = json.loads(next((root / "reports").glob("*.json")).read_text())
            self.assertFalse(evidence["rolled_back"])
            self.assertIn("loadvm", evidence["errors"]["rollback"])

    def test_timeout_records_pre_restore_qmp_status(self):
        with tempfile.TemporaryDirectory() as temp:
            result, qmp, _ = self.execute_with_mocks(Path(temp), outcome="TIMEOUT")

        self.assertEqual(result["timeout_qmp_status"], {"status": "running"})

    def test_provisional_report_failure_does_not_skip_rollback(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(RuntimeError, "disk full"):
                self.execute_with_mocks(
                    Path(temp), report_write_side_effect=[OSError("disk full"), None])

        self.assertEqual(
            [call.args[0] for call in self.last_qmp.hmp.call_args_list],
            [f"savevm {temple.SNAPSHOT}", f"loadvm {temple.SNAPSHOT}"],
        )

    def test_snippet_and_completion_marker_are_injected_before_one_enter(self):
        with tempfile.TemporaryDirectory() as temp:
            _, qmp, _ = self.execute_with_mocks(Path(temp))

        injected = [call.args[0] for call in qmp.text.call_args_list]
        self.assertEqual(len(injected), 2)
        self.assertTrue(injected[0].startswith("I64 answer=40+2;;"))
        self.assertIn("temple_done", injected[0])
        self.assertEqual(injected[0].count("\n"), 1)
        self.assertIn("temple_alive", injected[1])
        self.assertLess(len(injected[1]), 160)
        self.assertEqual(injected[1].count("\n"), 1)


class TransactionReportTests(unittest.TestCase):
    def evidence(self, outcome):
        return {
            "outcome": outcome,
            "source_kind": "inline",
            "code": "I64 answer=40+2;",
            "code_sha256": "abc123",
            "timeout_seconds": 30,
            "timings": {"keyboard_injection": 1.25, "execution": 0.5},
            "snapshot": temple.SNAPSHOT,
            "rolled_back": True,
            "done_verified": outcome == "COMPLETED",
            "alive_verified": True,
            "debugcon_log": "/tmp/debugcon.log",
            "before_screenshot": "/tmp/before.png",
            "alive_screenshot": "/tmp/alive.png",
        }

    def test_completed_report_contains_transaction_evidence(self):
        report = temple.render_transaction_report(self.evidence("COMPLETED"))

        self.assertIn("# ZealOS transaction: COMPLETED", report)
        self.assertIn("abc123", report)
        self.assertIn("Keyboard injection: `1.25s`", report)
        self.assertIn("Snapshot restored: `True`", report)
        self.assertIn("Recovery token verified: `True`", report)

    def test_fault_report_contains_exception_evidence(self):
        evidence = self.evidence("FAULT")
        evidence.update({
            "vector": 6,
            "vector_name": "#UD invalid opcode",
            "fault_rip": 0x1234,
            "instruction_bytes": "0f0b",
            "disassembly": [{"address": 0x1234, "bytes": "0f0b", "mnemonic": "ud2", "op_str": ""}],
            "registers": {"rip": "0x1234"},
            "fault_screenshot": "/tmp/fault.png",
        })

        report = temple.render_transaction_report(evidence)

        self.assertIn("# ZealOS transaction: FAULT", report)
        self.assertIn("Vector: `6` (#UD invalid opcode)", report)
        self.assertIn("0x1234: 0f0b  ud2", report)

    def test_timeout_report_describes_missing_observations(self):
        evidence = self.evidence("TIMEOUT")
        evidence["timeout_screenshot"] = "/tmp/timeout.png"

        report = temple.render_transaction_report(evidence)

        self.assertIn("# ZealOS transaction: TIMEOUT", report)
        self.assertIn("No completion marker or selected CPU exception was observed", report)
        self.assertNotIn("hung", report.lower())


class FixedTriggerTransactionTests(unittest.TestCase):
    def transaction_result(self, outcome="FAULT", vector=0):
        return {"outcome": outcome, "vector": vector, "rolled_back": True,
                "alive": True, "alive_verified": True}

    def test_run_uses_shared_transaction_engine(self):
        result = self.transaction_result()
        out = Path("/tmp/temple-test")
        with mock.patch.object(temple, "execute_transaction", return_value=result) as execute:
            actual = temple.run("de", out)

        self.assertIs(actual, result)
        execute.assert_called_once_with(
            temple.TRIGGERS["de"], "de", out, timeout=45,
            completion_required=False, source_kind="fixed-trigger",
        )

    def test_run_rejects_non_fault_outcome(self):
        result = self.transaction_result(outcome="COMPLETED")
        with mock.patch.object(temple, "execute_transaction", return_value=result):
            with self.assertRaisesRegex(RuntimeError, "expected de to fault"):
                temple.run("de", Path("/tmp/temple-test"))

    def test_run_rejects_wrong_fault_vector(self):
        result = self.transaction_result(vector=6)
        with mock.patch.object(temple, "execute_transaction", return_value=result):
            with self.assertRaisesRegex(RuntimeError, "vector 6 != 0"):
                temple.run("de", Path("/tmp/temple-test"))


class ExperimentCliTests(unittest.TestCase):
    def parse_error(self, argv):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as raised:
                temple.parse_args(argv)
        self.assertEqual(raised.exception.code, 2)

    def test_inline_code_source(self):
        args = temple.parse_args(["experiment", "--code", "I64 answer=40+2;"])

        self.assertEqual(
            temple.load_experiment_source(args),
            ("I64 answer=40+2;", "inline"),
        )

    def test_file_code_source(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "example.HC"
            source.write_text("I64 answer=40+2;", encoding="utf-8")
            args = temple.parse_args(["experiment", "--code-file", str(source)])

            self.assertEqual(
                temple.load_experiment_source(args),
                ("I64 answer=40+2;", "file"),
            )

    def test_experiment_requires_one_code_source(self):
        self.parse_error(["experiment"])

    def test_experiment_rejects_both_code_sources(self):
        self.parse_error(["experiment", "--code", "I64 a=1;", "--code-file", "example.HC"])

    def test_file_source_must_be_utf8(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "bad.HC"
            source.write_bytes(b"\xff")
            args = temple.parse_args(["experiment", "--code-file", str(source)])

            with self.assertRaisesRegex(ValueError, "UTF-8"):
                temple.load_experiment_source(args)

    def test_timeout_must_be_within_bounds(self):
        self.parse_error(["experiment", "--code", "I64 a=1;", "--timeout", "0"])
        self.parse_error(["experiment", "--code", "I64 a=1;", "--timeout", "301"])

    def test_main_runs_experiment_and_prints_classification(self):
        result = {"outcome": "COMPLETED", "markdown_report": "/tmp/report.md",
                  "rolled_back": True, "alive_verified": True}
        stdout = io.StringIO()
        with mock.patch.object(temple, "execute_transaction", return_value=result) as execute:
            with contextlib.redirect_stdout(stdout):
                status = temple.main(["experiment", "--code", "I64 answer=40+2;"])

        self.assertEqual(status, 0)
        execute.assert_called_once_with(
            "I64 answer=40+2;", "experiment", temple.REPORTS, timeout=30,
            completion_required=True, source_kind="inline",
        )
        self.assertIn("COMPLETED", stdout.getvalue())
        self.assertIn("/tmp/report.md", stdout.getvalue())

if __name__ == "__main__":
    unittest.main()

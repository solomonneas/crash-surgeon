import contextlib
import io
import tempfile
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

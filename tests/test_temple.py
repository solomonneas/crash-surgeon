import unittest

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


if __name__ == "__main__":
    unittest.main()

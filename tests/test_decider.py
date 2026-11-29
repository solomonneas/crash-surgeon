import unittest

from agent import decider
from agent import eval as eval_module


class RequestOptionsTests(unittest.TestCase):
    def test_default_model_uses_bakeoff_winner(self):
        self.assertEqual(decider.DEFAULT_MODEL, "qwen3.5:9b")

    def test_requested_context_is_sent_with_deterministic_sampling(self):
        self.assertEqual(
            decider.request_options(8192),
            {"temperature": 0, "seed": 0, "num_ctx": 8192},
        )

    def test_default_context_is_left_to_ollama(self):
        self.assertEqual(decider.request_options(None), {"temperature": 0, "seed": 0})

    def test_eval_context_allows_room_for_thinking_output(self):
        self.assertEqual(eval_module.context_for(False), 8192)
        self.assertEqual(eval_module.context_for(True), 16384)


if __name__ == "__main__":
    unittest.main()

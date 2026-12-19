import os
import unittest
from unittest.mock import patch

from app.grading.four_worker import reasoning_options
from app.llm.config import LLMError, load_settings


class GradingEffortTests(unittest.TestCase):
    @patch("app.llm.config.dotenv_values", return_value={})
    def test_grading_effort_is_explicit_and_independent(self, _):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(
                reasoning_options(load_settings()),
                {"reasoning_effort": "high", "thinking": {"type": "enabled"}},
            )
            os.environ["VIBEEVAL_GRADING_REASONING_EFFORT"] = "none"
            self.assertEqual(
                reasoning_options(load_settings()), {"thinking": {"type": "disabled"}}
            )
            os.environ["VIBEEVAL_GRADING_REASONING_EFFORT"] = "invalid"
            with self.assertRaises(LLMError):
                load_settings()

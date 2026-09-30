"""Regression tests for the SQL test entry point; standard library only."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "run_sql_tests.py"


class CommandLineTests(unittest.TestCase):
    def test_help_describes_the_isolated_test_command(self):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--help"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--negative-controls", result.stdout)
        self.assertIn("--container", result.stdout)


class CompletionTests(unittest.TestCase):
    def test_reads_the_single_positive_completion_count(self):
        spec = importlib.util.spec_from_file_location("sql_runner", SCRIPT)
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        self.assertEqual(runner.completion_count("noise\nHS_SQL_TESTS_COMPLETE:24\n"), 24)

    def test_rejects_missing_zero_duplicate_or_malformed_completion(self):
        spec = importlib.util.spec_from_file_location("sql_runner", SCRIPT)
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        for output in (
            "PASS\n", "HS_SQL_TESTS_COMPLETE:0\n", "HS_SQL_TESTS_COMPLETE:abc\n",
            "HS_SQL_TESTS_COMPLETE:2\nHS_SQL_TESTS_COMPLETE:2\n",
            "HS_SQL_TESTS_COMPLETE:2\nHS_SQL_TESTS_COMPLETE:0\n",
        ):
            with self.subTest(output=output), self.assertRaises(ValueError):
                runner.completion_count(output)


if __name__ == "__main__":
    unittest.main()

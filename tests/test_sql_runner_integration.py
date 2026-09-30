"""End-to-end runner regressions. Opt in with HS_SQL_INTEGRATION=1."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SENTINEL = "SELECT pg_temp.assert_true(TRUE, 'assertion_helper_accepts_true');"


@unittest.skipUnless(os.environ.get("HS_SQL_INTEGRATION") == "1", "requires a running test PostgreSQL container")
class SqlRunnerIntegrationTests(unittest.TestCase):
    def run_sql(self, *arguments):
        command = [sys.executable, str(ROOT / "scripts" / "run_sql_tests.py")]
        container = os.environ.get("HS_SQL_CONTAINER")
        if container:
            command += ["--container", container]
        result = subprocess.run(command + list(arguments), cwd=ROOT, capture_output=True, text=True, timeout=180)
        self.assertIn("Temporary database removed: hs_sql_", result.stdout, result.stderr)
        return result

    def run_modified(self, change):
        source = (ROOT / "tests" / "smoke_test.sql").read_text(encoding="utf-8")
        scratch = Path.home() / ".cache" / "home_shopper-tests"
        scratch.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="hs_sql_", dir=scratch) as temporary:
            sql = Path(temporary) / "probe.sql"
            sql.write_text(change(source), encoding="utf-8")
            return self.run_sql("--sql-file", str(sql))

    def test_baseline_and_negative_controls(self):
        result = self.run_sql("--negative-controls")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r"SQL suite: [1-9][0-9]* assertions passed")
        self.assertIn("Negative control FALSE: rejected", result.stdout)
        self.assertIn("Negative control NULL: rejected", result.stdout)

    def test_false_assertion_returns_nonzero(self):
        result = self.run_modified(lambda sql: sql.replace(SENTINEL, SENTINEL.replace("(TRUE,", "(FALSE,")))
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("assertion_helper_accepts_true", result.stderr)

    def test_null_assertion_returns_nonzero(self):
        result = self.run_modified(lambda sql: sql.replace(SENTINEL, SENTINEL.replace("(TRUE,", "(NULL,")))
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("assertion_helper_accepts_true", result.stderr)

    def test_incomplete_suite_returns_nonzero(self):
        result = self.run_modified(lambda sql: re.sub(r"^.*HS_SQL_TESTS_COMPLETE:.*$", "", sql, flags=re.MULTILINE))
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("completion count", result.stderr)

    def test_constraint_name_violation_returns_nonzero(self):
        result = self.run_modified(lambda sql: 'ALTER TABLE users RENAME CONSTRAINT pk_users TO invalid_users_pk;\n' + sql)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("schema_constraints_follow_named_convention", result.stderr)

    def test_disabled_null_brand_uniqueness_returns_nonzero(self):
        result = self.run_modified(lambda sql: 'ALTER TABLE products DROP CONSTRAINT uk_products_name_brand;\n' + sql)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("R2_duplicate_product_with_null_brand_rejected", result.stderr)

    def test_sql_error_returns_nonzero(self):
        result = self.run_modified(lambda sql: sql + "\nSELECT 1 / 0;\n")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("division by zero", result.stderr)


if __name__ == "__main__":
    unittest.main()

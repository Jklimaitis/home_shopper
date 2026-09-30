"""Run SQL assertions against a disposable PostgreSQL database."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
SENTINEL = "SELECT pg_temp.assert_true(TRUE, 'assertion_helper_accepts_true');"


def completion_count(output):
    lines = [line for line in output.splitlines() if line.startswith("HS_SQL_TESTS_COMPLETE:")]
    if len(lines) != 1 or not re.fullmatch(r"HS_SQL_TESTS_COMPLETE:[1-9][0-9]*", lines[0]):
        raise ValueError("Expected exactly one positive SQL completion count")
    return int(lines[0].split(":")[1])


def negative_control(sql, value):
    if value not in ("FALSE", "NULL") or sql.count(SENTINEL) != 1:
        raise ValueError("A negative control requires one known helper assertion and FALSE or NULL")
    return sql.replace(SENTINEL, SENTINEL.replace("(TRUE,", f"({value},"))


class Postgres:
    def __init__(self, container):
        self.docker = os.environ.get("DOCKER_BIN", "docker")
        self.container = container
        if not container:
            result = self.command(["compose", "ps", "-q", "postgres"])
            containers = result.stdout.split()
            if len(containers) != 1:
                raise ValueError("Start the Compose postgres service with docker compose up -d --wait")
            self.container = containers[0]

    def command(self, arguments, sql=None, check=True):
        result = subprocess.run(
            [self.docker, *arguments], cwd=ROOT, input=sql,
            text=True, capture_output=True, timeout=120, check=False,
        )
        if check and result.returncode:
            raise RuntimeError(result.stderr.strip() or result.stdout.strip() or "Docker command failed")
        return result

    def sql(self, database, sql, check=True):
        # Credentials stay inside the container; SQL is passed over stdin.
        return self.command([
            "exec", "-i", self.container, "sh", "-c",
            'exec psql -X -A -t -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$1"',
            "hs-sql-runner", database,
        ], sql=sql, check=check)

    def verify_empty(self, database):
        self.sql(database, """
DO $$
DECLARE table_name text; row_count bigint;
BEGIN
  FOR table_name IN
    SELECT tablename FROM pg_tables WHERE schemaname = 'public'
  LOOP
    EXECUTE format('SELECT count(*) FROM public.%I', table_name) INTO row_count;
    IF row_count <> 0 THEN
      RAISE EXCEPTION 'Test transaction left rows in %', table_name;
    END IF;
  END LOOP;
END $$;
""")


def run_suite(postgres, sql, negative_controls=False):
    database = "hs_sql_" + uuid.uuid4().hex
    created = False
    try:
        postgres.sql("postgres", f'CREATE DATABASE "{database}";')
        created = True
        for path in sorted((ROOT / "db").glob("[0-9][0-9][0-9]_*.sql")):
            postgres.sql(database, path.read_text(encoding="utf-8"))
        result = postgres.sql(database, sql)
        count = completion_count(result.stdout)
        postgres.verify_empty(database)
        print(f"SQL suite: {count} assertions passed; transaction rollback verified", flush=True)
        if negative_controls:
            for value in ("FALSE", "NULL"):
                result = postgres.sql(database, negative_control(sql, value), check=False)
                if result.returncode == 0 or "assertion_helper_accepts_true" not in result.stderr:
                    raise RuntimeError(f"Negative control {value} did not fail at the intended SQL assertion")
                print(f"Negative control {value}: rejected (psql exit {result.returncode})", flush=True)
                postgres.verify_empty(database)
    finally:
        if created:
            postgres.sql("postgres", f'DROP DATABASE "{database}" WITH (FORCE);')
            result = postgres.sql("postgres", f"SELECT count(*) FROM pg_database WHERE datname = '{database}';")
            if result.stdout.strip() != "0":
                raise RuntimeError(f"Temporary database cleanup was not confirmed: {database}")
            print(f"Temporary database removed: {database}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--container", help="Use this PostgreSQL container instead of Compose")
    parser.add_argument("--negative-controls", action="store_true", help="Prove FALSE and NULL assertions fail")
    parser.add_argument("--sql-file", type=Path, default=ROOT / "tests" / "smoke_test.sql", help="SQL suite to execute (default: tests/smoke_test.sql)")
    args = parser.parse_args()
    try:
        sql = args.sql_file.read_text(encoding="utf-8")
        run_suite(Postgres(args.container), sql, args.negative_controls)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(f"SQL tests failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

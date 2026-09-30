# home_shopper

A supermarket price-monitoring project built around a shared product catalogue and prices expressed in comparable units. This repository currently contains the PostgreSQL schema, SQL smoke tests, Python test tooling, and a development database setup. The API, receipt parser, product matcher, background worker, dashboard, and message delivery are not implemented.

## Why this model exists

Receipts make product comparison difficult because descriptions, sale units, and available identifiers vary. The schema represents those differences; it does not yet resolve them automatically.

1. **Different descriptions:** `CARNE MOIDA COMBO 1kg` and `MOIDA COMBO 1KG` illustrate descriptions that may refer to the same product. Text normalization alone does not establish equivalence. `synonyms` stores word-to-word expansions, while `presentations` maps full descriptions to products and conversion factors. Applying those mappings through a matcher is future work.
2. **Different sale units:** R$ 59.88 for a box of 12 corresponds to R$ 4.99 per unit, not R$ 5.49. The `line_items` trigger computes `base_price = unit_price / factor_base`, using the product's base unit (`UN`, `G`, or `ML`). Comparisons still require the same canonical product and compatible units; line discounts do not enter this formula.
3. **Incomplete identifiers:** The source NFC-e HTML samples did not expose an EAN for their 42 line items. That does not establish whether the physical products have barcodes. Store-internal codes are capture metadata, not cross-store identifiers. The schema enforces `UNIQUE NULLS NOT DISTINCT (name, brand)` for products, plus an optional unique EAN; sizes and conversion factors belong to presentations. It does not enforce a normalized `name + brand + size` identity.

## Current scope

The bootstrap schema on PostgreSQL 16 contains:

```text
14 tables · 5 views · 48 indexes · 7 distinct triggers · 4 enums
```

The 14 rows reported by `information_schema.triggers` count trigger events, not distinct triggers. Index totals include indexes created for primary-key and unique constraints.

The database provides staging records, receipt-total checks, derived base prices, presentation/product foreign keys, per-user receipt-key uniqueness, comparison views, and audit records. SQL smoke tests exercise database behavior, while Python tests cover the test tooling; neither establishes API authentication or a complete shopping workflow. The SQL runner uses failures and process exit codes as its gate, rather than counting `PASS` messages. A passing run is evidence for the assertions exercised, not a claim that the model or privacy design is complete.

There is no implemented process that promotes reviewed receipts, populates `price_refs`, or delivers alerts. Status fields and `reviewed` flags support a planned review workflow, but the database does not require human review before inserting purchase data. Likewise, `user_id` columns scope records without providing authorization: application access checks and row-level security policies are absent.

## Run the database tests

Use Python 3.12 or later, Git, and Docker Compose v2 or later from the same environment. The Python tooling uses the standard library; no package installation or host `psql` client is required.

On Windows, use Ubuntu in WSL with Docker Desktop integration for that distribution. Enable it in Docker Desktop under Settings → Resources → WSL Integration, then check `docker compose version` from Ubuntu. This uses Docker Desktop's existing engine; do not install an additional Docker Engine in Ubuntu. Integration is a prerequisite, not something the repository enables or assumes is already configured.

Clone the repository and prepare deployment settings:

```bash
git clone https://github.com/Jklimaitis/home_shopper.git
cd home_shopper
cp .env.example .env
```

Set `DB_PASSWORD` in your local `.env` before starting PostgreSQL. Keep that file out of Git. Compose consumes `DB_USER`, `DB_NAME`, and `DB_PASSWORD`; the database password must be nonempty. This setup is for development, not production security hardening.

Start the database, then run the Python tests and SQL suite from the repository root:

```bash
docker compose up -d --wait
python -m unittest discover -s tests -p 'test_*.py' -v
python scripts/run_sql_tests.py
python scripts/run_sql_tests.py --negative-controls
```

Use `python3` instead of `python` if that is your Python 3.12+ executable. The `postgres` Compose service runs `postgres:16-alpine`, keeps development data in a named volume, and publishes no host port. It has no fixed container name, so it need not replace another PostgreSQL container.

The default Python discovery command runs the unit tests and skips Docker integration tests. To run the full runner regression suite, as CI does:

```bash
HS_SQL_INTEGRATION=1 python -m unittest discover -s tests -p 'test_*.py' -v
```

These regressions verify that the runner returns nonzero for `FALSE`, `NULL`, SQL errors, missing completion, invalid constraint names, and deliberately disabled product uniqueness. Every probe uses its own disposable database.

The runner discovers the Compose service, creates a randomly named temporary database, applies `db/*.sql` in order, and runs `tests/smoke_test.sql`. It cleans up only that temporary database; it does not bootstrap or modify the persistent development database. SQL assertions fail with errors, and `psql` uses `ON_ERROR_STOP=1`. The negative controls execute deliberately failing SQL-helper assertions with both `FALSE` and `NULL` and require a nonzero exit for each.

For an existing isolated PostgreSQL container, bypass Compose discovery with an explicit container identifier:

```bash
python scripts/run_sql_tests.py --container your_container_id
python scripts/run_sql_tests.py --container your_container_id --negative-controls
```

Set `DOCKER_BIN` to the Docker executable path if it is not available as `docker`. This selects the client executable, not a separate engine. The selected container must provide `psql` and a role allowed to create and drop the temporary test database. Avoid using a production container for tests.

### Bootstrap a persistent development database

Apply the schema manually only if you need persistent development data. These scripts are a one-time bootstrap, not migrations; rerunning them against an initialized database can fail. The SQL runner does not perform this step for you.

In Bash, stop on the first failed schema file:

```bash
set -e
for f in db/*.sql; do
  docker compose exec -T postgres sh -c \
    'exec psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1' \
    < "$f"
done
```

Stop the development service with `docker compose down`; this preserves the named volume. `docker compose down -v` deletes that volume and its data, so use it only when you intend to discard the database.

## Naming conventions

SQL identifiers use lowercase English `snake_case`, and table names are plural. Constraints use these prefixes:

- `pk_<table>` for primary keys
- `fk_<child>_<parent>` for foreign keys
- `uk_<table>_<columns>` for unique constraints
- `ck_<table>_<rule>` for checks

Standalone unique indexes use `uq_`, such as `uq_products_ean`. The SQL suite asserts constraint naming; CI runs the sensitive-data pattern guard and uses the same Compose service and SQL runner. It does not infer success from log-message counts.

## Receipt data and privacy limits

Treat NFC-e (Nota Fiscal de Consumidor Eletrônica) access keys and receipt URLs as sensitive purchase data. Public tax-authority queries may expose receipt contents and, depending on the receipt, consumer identifiers. Keep real receipts and per-user access keys outside this repository and outside deployment configuration.

Fixtures use synthetic identifiers, including zeros that preserve identifier widths. Review descriptions, URLs, metadata, and attachments as well as numeric identifiers before sharing data. Run the guard from the repository root:

```bash
python scripts/guard_dados_sensiveis.py
python scripts/guard_dados_sensiveis.py --staged
```

The guard is a heuristic numeric-pattern scanner, not a de-identification guarantee. It can flag contiguous access-key, CPF, and CNPJ patterns, but it skips binary files and does not cover formatted CPF values or every kind of personal data. `--staged` selects staged paths; it reads their working-tree contents. CI runs the guard; no local pre-commit hook is installed by this repository. Ignore rules do not remove already tracked data or clean Git history.

Deleting a user cascades to purchase records, but `audit_log` copies full note and item rows into `before_data` and `after_data`. Those JSON snapshots can retain access keys and user associations after deletion. `data_erasure_requests` also retains the email and user identifier without a foreign key. These are known retention and security limitations, not evidence of compliance with Brazil's LGPD (Lei Geral de Proteção de Dados).

Use `.env` for deployment secrets, not dynamic per-user receipt keys. Reading a shopper's public NFC-e QR code does not require obtaining each merchant's secret CSC. Before public release, review fixtures, Git history, privacy controls, and licensing rather than relying on the guard or `.gitignore` alone.

## Documentation and unresolved decisions

[`docs/ERD.md`](docs/ERD.md) describes schema relationships and their limits. `docs/DECISIONS.md` is the planned ADR location; the file and its decisions do not exist yet.

Decisions still needed include:

- Product identity, normalization, matcher precedence, and ambiguity handling
- Review and consolidation rules, including the intended receipt-to-note cardinality
- Price aggregation across presentations and treatment of discounts
- Application authorization or row-level security, audit access, retention, and erasure of retained identifiers
- Deployment-secret handling, receipt storage, and the migration strategy beyond the bootstrap

The planned application pipeline is:

```text
FastAPI → PostgreSQL → Celery → PostgreSQL → dashboard / communication
```

API authentication, queue configuration, uploads, observability, and alert delivery remain future work. Optional settings in `.env.example` do not activate those components.

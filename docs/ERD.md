# ERD: home_shopper

This diagram describes the PostgreSQL 16 bootstrap schema in `db/001_schema.sql` through `db/004_indexes_views.sql`: 14 tables, 5 views, 48 indexes, 7 distinct triggers, and 4 enums. `information_schema.triggers` reports 14 event rows, not 14 distinct triggers. The index total includes indexes created by constraints.

Solid relationships represent foreign keys. Dotted user/audit relationships are logical associations with no foreign key; their identifiers can outlive the user. Optional endpoints reflect nullable references, and a parent need not have child rows. Constraints use `pk_`, `fk_`, `uk_`, and `ck_`; standalone unique indexes use `uq_`.

```mermaid
erDiagram
    %% ---------- STRONG ENTITIES ----------
    users {
        uuid      id PK
        text      name
        text      email UK
        timestamptz created_at
        timestamptz updated_at
    }

    stores {
        uuid      id PK
        text      name
        char14    cnpj UK
        char7     ibge_code "IBGE municipality"
        text      trade_name
        timestamptz created_at
    }

    categories {
        uuid      id PK
        text      name UK
        uuid      parent_id FK "self-ref: subcategory"
    }

    %% ---------- CATALOGUE ----------
    products {
        uuid      id PK
        text      name
        uuid      category_id FK
        text      brand "nullable"
        text      ean UK "nullable, partial unique index"
        enum      base_unit "UN, G, ML -- smallest unit only"
        timestamptz created_at
        timestamptz updated_at
    }

    synonyms {
        uuid      id PK
        text      term "word to expand"
        text      expands_to "canonical word"
        text      scope "nullable = global"
        timestamptz created_at
    }

    presentations {
        uuid      id PK
        uuid      product_id FK
        text      sale_unit "UN, CX, KG, PC as printed"
        numeric   factor_base "base units per sale_unit"
        text      description_raw "as printed on the receipt"
        text      description_norm "supplied text, not DB-normalized"
        text      match_key "generated"
        uuid      store_id FK "null = global wording"
        timestamptz created_at
    }

    %% ---------- STAGING ----------
    staging_receipts {
        uuid      id PK
        uuid      user_id FK
        enum      source "MANUAL, QRCODE, SEFAZ, OCR, IMPORT"
        text      source_ref "access key, SEFAZ url"
        text      source_ref_norm "generated"
        uuid      store_id FK
        enum      status "PENDING, IN_REVIEW, DONE, DISCARDED"
        text      file_path "path only, never a BLOB"
        numeric   total_gross "receipt: Total"
        numeric   discount_total "receipt: Discount"
        numeric   amount_paid "receipt: Amount paid"
        numeric   total_computed "sum of lines, by trigger"
        integer   divergence_cents "checksum"
        text      error_message
        integer   attempts
        timestamptz created_at
        timestamptz updated_at
    }

    staging_lines {
        uuid      id PK
        uuid      receipt_id FK
        smallint  line_no
        text      description_raw
        text      store_code "store-internal code, capture metadata"
        text      sale_unit
        numeric   quantity
        numeric   unit_price
        numeric   discount_line
        numeric   line_total
        uuid      product_id FK "null = unmatched"
        uuid      presentation_id FK
        enum      match_source "BARCODE, DESCRIPTION, ALIAS, MANUAL, NONE"
        text      match_note "matching metadata, matcher planned"
        boolean   reviewed
        boolean   discarded
        timestamptz created_at
    }

    %% ---------- PURCHASE DATA (REVIEW WORKFLOW PLANNED) ----------
    purchase_notes {
        uuid      id PK
        uuid      user_id FK
        uuid      store_id FK
        uuid      staging_receipt_id FK
        char44    access_key "partial unique: idempotency"
        date      purchase_date
        numeric   amount_paid
        text      payment_method
        timestamptz created_at
    }

    line_items {
        uuid      id PK
        uuid      note_id FK
        uuid      product_id FK
        uuid      presentation_id FK
        smallint  line_no
        numeric   unit_price
        numeric   quantity
        numeric   discount_line
        numeric   line_total
        numeric   base_price "per base_unit, by trigger"
        enum      base_unit "derived by trigger"
        timestamptz created_at
    }

    %% ---------- ANALYTICS ----------
    price_refs {
        uuid      id PK
        uuid      user_id FK
        uuid      product_id FK
        uuid      store_id FK
        date      ref_date
        numeric   base_price
        enum      base_unit
        numeric   min_30d
        numeric   max_30d
        numeric   var_pct_30d
        timestamptz updated_at
    }

    price_alerts {
        uuid      id PK
        uuid      user_id FK
        uuid      product_id FK
        uuid      price_ref_id FK "ON DELETE SET NULL"
        text      alert_type "PRICE_DROP, PRICE_RISE, BEST_PRICE"
        numeric   var_pct
        text      message
        boolean   read
        timestamptz created_at
    }

    %% ---------- LGPD / AUDIT ----------
    data_erasure_requests {
        uuid      id PK
        uuid      user_id "no FK: must outlive the DELETE"
        text      email
        integer   notes_removed
        integer   items_removed
        timestamptz requested_at
        timestamptz executed_at
        text      reason
    }

    audit_log {
        bigserial id PK
        uuid      user_id "no FK: actor metadata"
        text      table_name
        text      operation
        uuid      record_id
        jsonb     before_data
        jsonb     after_data
        timestamptz occurred_at
    }

    %% ---------- RELATIONSHIPS ----------
    users ||--o{ purchase_notes : "makes"
    users ||--o{ staging_receipts : "submits"
    users ||--o{ price_refs : "observes"
    users ||--o{ price_alerts : "receives"
    users |o..o{ audit_log : "logical actor, no FK"
    users |o..o{ data_erasure_requests : "logical requester, no FK"

    stores ||--o{ purchase_notes : "issues"
    stores |o--o{ staging_receipts : "identified in"
    stores |o--o{ presentations : "has own wording for"
    stores ||--o{ price_refs : "price observed at"

    categories |o--o{ categories : "contains"
    categories |o--o{ products : "classifies"

    products ||--o{ presentations : "sold as"
    products ||--o{ line_items : "bought"
    products |o--o{ staging_lines : "matched in"
    products ||--o{ price_refs : "monitored"
    products ||--o{ price_alerts : "alerts about"

    presentations ||--o{ line_items : "unit charged"
    presentations |o--o{ staging_lines : "unit observed"

    staging_receipts ||--o{ staging_lines : "raw lines"
    staging_receipts |o--o{ purchase_notes : "optional source, not unique"

    purchase_notes ||--o{ line_items : "contains"
    price_refs |o--o{ price_alerts : "optional reference"
```

## Product descriptions and conversion factors

`products` is the shared catalogue. Its enforced identity is `UNIQUE NULLS NOT DISTINCT (name, brand)`, not a normalized name/brand/size tuple. The optional EAN has a separate partial unique index. Presentation factors describe sizes and sale units; product identity and ambiguity handling still need a decision.

`presentations` links a full receipt description to a product, sale unit, and positive `factor_base`. Store-specific descriptions can coexist with global descriptions (`store_id IS NULL`). `synonyms` stores word-to-word expansions, not full-description product aliases. There is no implemented matcher that applies synonyms or selects a presentation.

`description_norm` is supplied by the caller. The generated `match_key` lowercases it and replaces runs of non-ASCII alphanumeric characters with spaces; it does not perform synonym expansion or establish semantic equivalence. `store_code` stays in `staging_lines` as store-local capture metadata, not a cross-store identifier.

The source NFC-e HTML samples did not expose EAN values for 42 line items. This observation does not imply that those physical products lack barcodes.

## Base prices and analytical records

`tr_line_items_base_price` derives `base_unit` from the product and computes `base_price = round(unit_price / factor_base, 8)`. It rejects an unresolved product/presentation pair. The composite foreign key also requires each trusted line's presentation to belong to its product. Compare prices only for the same canonical product and compatible base units (`UN`, `G`, or `ML`); a common unit does not make different products equivalent.

The formula uses `unit_price`, not `line_total` or `discount_line`. Discount treatment and aggregation across mixed presentations remain open decisions. `v_price_aggregation` currently weights base prices by the recorded sale quantity, not by quantity converted to base units.

`purchase_notes` and `price_refs` have no direct foreign key. The aggregation view joins notes and items to produce reference-price candidates; a future job must populate `price_refs`. No implemented worker computes rolling statistics or creates and delivers alerts. A `price_alerts` row is not proof that a message was delivered.

The five views are `v_price_aggregation`, `v_current_prices`, `v_best_price`, `v_monthly_spend`, and `v_review_queue`. `compare_baskets(user, as_of, window_days)` is a SQL function, not a sixth view.

## Staging and planned human review

The intended application workflow is staging, matching, human review, then purchase-data consolidation. The schema stores statuses and review flags, but it does not enforce that every inserted purchase note has been reviewed. Receipt parsing, matching, and promotion into purchase records are not implemented.

A staging receipt can have zero or many staging lines. `purchase_notes.staging_receipt_id` is nullable and has no unique constraint, so one staging receipt can be referenced by zero or many purchase notes. A purchase note can also have zero items; a minimum of one item is not enforced.

`ON DELETE SET NULL` on `purchase_notes.staging_receipt_id` keeps the purchase note while clearing its reference when the staging receipt is deleted. It does not preserve the deleted staging receipt or its cascaded staging lines.

## Constraints and implementation limits

These rules describe what the current database enforces and where application behavior is still required:

| Point | Enforced behavior or limit |
|---|---|
| `line_items.presentation_id` is `NOT NULL` | The base-price trigger and composite FK require a presentation belonging to the product. |
| `uq_purchase_notes_access_key` | Partial uniqueness on `(user_id, access_key)` when the key is not null; this is per-user receipt idempotency, not a complete ingestion/retry process. |
| `uq_staging_receipts_source` | Partial uniqueness on `(user_id, source, source_ref_norm)` for nonempty source references. |
| `uq_products_ean` | Partial uniqueness for non-null EAN values; null is allowed, but physical barcode availability cannot be inferred from a receipt. |
| `uk_products_name_brand` | `NULLS NOT DISTINCT` prevents duplicates with the same name and null brand; normalization is not part of this constraint. |
| `uk_presentations_product_key_store` | Uniqueness is scoped to the product, generated key, and store; the same description key can still belong to different products. |
| Nullable product/presentation references in staging | Unmatched lines are allowed. The composite FK checks the pair when both identifiers are non-null; it does not implement matching or review. |
| `user_id` on staging, notes, references, and alerts | Record scoping only. Application authorization and row-level security policies are not implemented. |
| `price_alerts.price_ref_id` uses `ON DELETE SET NULL` | Deleting a price reference preserves its alert row with a null reference; delivery status and retry guarantees are not implemented. |
| `audit_log.user_id` has no FK | Actor metadata comes from the session setting `app.user_id`; it is not authenticated by the database and may remain after user deletion. |
| `data_erasure_requests.user_id` has no FK | The request row can outlive the user, retaining the user identifier and email. |

## Privacy and retention still need decisions

The audit triggers store full purchase-note and line-item rows in `before_data` and `after_data`. Deleting a user cascades through business records but can leave access keys, purchase details, and user associations in audit JSON. Erasure-request records retain email addresses and user identifiers as well.

These retained records require decisions about minimization, access controls, retention periods, and erasure. Successful cascade-deletion tests do not certify LGPD compliance. The sensitive-data guard is a heuristic numeric scanner; it cannot establish that a fixture or repository history is de-identified.

ADRs are planned for `docs/DECISIONS.md`; that file does not exist yet. Product identity, review/consolidation cardinality, aggregation and discount semantics, tenant authorization, audit retention, receipt storage, and migration strategy remain unresolved. This documentation does not change the schema or implement those policies.

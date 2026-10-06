# price_refs batch — `line_items` → `price_refs`

Card: **TASK-DM-019**. Contract: **ADR-0003 §5**. Migration: **`db/007_price_refs_sample_count.sql`**.
Writer: **`scripts/load_price_refs.py`**.

`price_refs` is populated by a job, not by a trigger (ADR-0003 §5). Until this batch
existed nothing wrote it, so `v_current_prices`, `v_best_price` and `v_monthly_spend` —
the three views the comparison panel reads — returned zero rows (technical validation
2026-10-05, finding **A-1**). This document records the job's contract and the proof that
it holds, run on a **disposable** base. The canonical database was **not** touched.

---

## 1. Where the data comes from and what is written

| | |
|---|---|
| Source | `v_price_aggregation` — one row per `(user_id, product_id, store_id, ref_date, base_unit)` |
| Price | `weighted_price` = `sum(base_price·quantity)/sum(quantity)` — quantity-**weighted** (ADR-0003 §5) |
| Target key | `uk_price_refs_user_product_store_date (user_id, product_id, store_id, ref_date)` |
| Conflict | `ON CONFLICT ON CONSTRAINT uk_price_refs_user_product_store_date DO UPDATE` |
| Re-run | true no-op — the `DO UPDATE` carries a `WHERE … IS DISTINCT FROM` guard, so an unchanged row is not rewritten and `updated_at` does not move |

### The 30-day window is relative to `ref_date`, never to `current_date`

For a row at `ref_date = R`, `min_30d`/`max_30d` are the min/max of the weighted price
over **`(R − 30 days, R]`** for the same `(user_id, product_id, store_id, base_unit)`.
`base_unit` is part of the join: a `min()` across `0,0299 in G` and `29,9 in KG` would
compare different scales (ADR-0003 §1; the enum has no `KG`/`L` for exactly this reason).

`ref_date` spans **2025-09-18 … 2026-09-25**. A `current_date` window would leave
`min_30d`/`max_30d` empty for nearly every row — silently, with no error. Measured: of the
480 rows, **411** belong to a key with no observation in `(current_date−30, current_date]`
and would have been left NULL by a `current_date` window.

### `samples_30d` — the count the alert minimum needs

`samples_30d` is the number of aggregated (day) price points the window held — the number
of values `min_30d`/`max_30d` were taken over. ADR-0003 requires a **minimum** number of
samples before those columns may drive an alert ("alertar sobre uma única compra é ficção")
and leaves the number as a product decision (**TASK-SPEC-D5**). The batch does **not**
decide the number; it records the count (new column, `db/007`) so the threshold can be
applied at alert time. Without it the threshold is undecidable, because the window is
relative to `ref_date` and cannot be recomputed from `price_refs` once the row is stored.

### `var_pct_30d` is left NULL, deliberately

ADR-0003 does **not** define the formula. The two candidate readings disagree in sign and
meaning — amplitude `(max−min)/min·100` (always ≥ 0) versus the newest price against the
oldest in the window (signed). The panel needs a **signed** direction (PRD: "variação
sempre com seta" ↓/↑), which amplitude cannot express; the trend reading could, but which
endpoint counts as "the previous price" is a business definition the ADR never states. It
is the same family as the minimum-sample number: a product decision. The batch therefore
writes **NULL — never 0**: no variation is asserted, so nothing false is stored. Resolving
it is a one-line change where `NULL::numeric` sits in the batch SQL.

---

## 2. Evidence — disposable base, real data

Container `hs-t019` (`postgres:16-alpine`), created for this card and discarded afterwards.
Schema applied as `db/001 … db/007` in order; data is the **real** 15 notes / 573 lines,
loaded by `scripts/load_receipts.py` from the private sources.

```
line_items           = 573      (matches the canonical base)
v_price_aggregation  = 480 rows · 384 products · 7 stores · 14 dates · 2025-09-18 … 2026-09-25
key collisions in (user_id, product_id, store_id, ref_date) = 0
price_refs before    = 0
```

### Populate

```
$ python3 scripts/load_price_refs.py | docker exec -i hs-t019 psql -U home_shopper -d home_shopper
INSERT 0 480
```

### Idempotency — the second run changes nothing

```
$ python3 scripts/load_price_refs.py | docker exec -i hs-t019 psql …
INSERT 0 0                       # no row inserted, no row updated

count = 480, sum(base_price) = 3898.19281667
table checksum (all batch-owned columns) after run 1 = af4f8c74a4364ab26001dee330c82d1c
                                        after run 2 = af4f8c74a4364ab26001dee330c82d1c
updated_at: distinct values across 480 rows = 1 (the run-1 timestamp)
```

The tag `INSERT 0 0`, the identical checksum and the single `updated_at` together prove the
re-run rewrote **zero** rows.

### The three panel views return rows

```
v_current_prices  = 393
v_best_price      =   8     (products the user bought in more than one store)
v_monthly_spend   =  11
```

### Window proof — concrete cases

**`mexerica morgot kg` (G)** — two observations 22 days apart:

| ref_date | base_price | min_30d | max_30d | samples_30d |
|---|---|---|---|---|
| 2025-11-16 | 0.00899000 | 0.00899000 | 0.00899000 | 1 |
| 2025-12-08 | 0.00999000 | 0.00899000 | 0.00999000 | 2 |

The later row's window `(2025-11-08, 2025-12-08]` sees the 11-16 observation; the earlier
row's window `(2025-10-17, 2025-11-16]` sees only itself. Direction of time respected.

**`abacate avocado kg` (G)** — two observations **184 days** apart (2025-12-08 and
2026-06-10). The later row's `samples_30d = 1`, `min_30d = max_30d = 0.00199000` — the
2025-12-08 price (0.00999) is **outside** the 30-day window, so it is correctly excluded.
This proves the window is a true 30-day window, not "all history".

**Full-table cross-check.** Recomputing every window by a different mechanism — a window
frame `RANGE BETWEEN INTERVAL '29 days' PRECEDING AND CURRENT ROW` — and comparing all 480
rows: `min_bad = 0`, `max_bad = 0`, `n_bad = 0`, `base_price ≠ weighted_price = 0`.

Other invariants over all 480 rows: `min_30d`/`max_30d` never NULL; `min_30d ≤ max_30d`
always; `base_price` always inside `[min_30d, max_30d]`; `var_pct_30d` NULL in all 480.

`samples_30d` distribution: `1 → 445`, `2 → 30`, `3 → 5`. So 35 rows rest on ≥ 2
observations; whether 2 is enough to alert is the open product decision.

### Fresh rebuild and domain tests

`db/*.sql` in order on a clean base: OK. `tests/smoke_test.sql`: no `FAIL`, no `ERROR`,
39 PASS. `scripts/guard_dados_sensiveis.py`: OK. `python -m unittest discover -s tests`:
53 OK.

---

## 3. What is left open

- **Minimum number of samples** before `min_30d`/`max_30d` drive an alert → TASK-SPEC-D5.
  The batch now records `samples_30d` so this can be applied without re-deriving anything.
- **`var_pct_30d` formula** (amplitude vs signed trend) → product decision; the column
  stays NULL until it is made.
- The canonical database has **not** been migrated or populated. `db/007` and the batch run
  there only on Jonas's go.

## 4. How to run

```bash
python3 scripts/load_price_refs.py                       # all users
python3 scripts/load_price_refs.py --user-id <uuid>      # one user
python3 scripts/load_price_refs.py | docker compose exec -T db \
    psql -U home_shopper -d home_shopper -v ON_ERROR_STOP=1
```

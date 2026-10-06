# price_refs batch — `line_items` → `price_refs`

Card: **TASK-DM-019** (the batch), **TASK-DM-035** (the window leaves the table).
Contract: **ADR-0003 §5**. Migrations: **`db/013`** (the count), **`db/014`** (D9, the two
honest variation columns), **`db/016`** (D10, the window as a query). Writer:
**`scripts/load_price_refs.py`**.

`price_refs` is populated by a job, not by a trigger (ADR-0003 §5). Until this batch
existed nothing wrote it, so `v_current_prices`, `v_best_price` and `v_monthly_spend` —
the three views the comparison panel reads — returned zero rows (technical validation
2026-10-05, finding **A-1**). This document records the job's contract and the proof that
it holds, run on a **disposable** base. The canonical database was **not** touched.

**Decision D10 (Jonas, 2026-10-05) changed what the batch writes.** The 7/30/90/180/365-day
presets are a SCREEN FILTER, so `price_refs` no longer carries a column per preset:
`min_30d`, `max_30d`, `var_pct_30d`, `samples_30d` and `price_spread_pct` were dropped by
`db/016`, and the window is computed on read by `v_price_window` and `price_window()` (§3).

---

## 1. Where the data comes from and what is written

| | |
|---|---|
| Source | `v_price_aggregation` — one row per `(user_id, product_id, store_id, ref_date, base_unit)` |
| Price | `weighted_price` = `sum(base_price·quantity)/sum(quantity)` — quantity-**weighted** (ADR-0003 §5) |
| Target key | `uk_price_refs_user_product_store_date (user_id, product_id, store_id, ref_date)` |
| Written | `base_price`, `base_unit`, **`price_change_pct`**, `updated_at` |
| NOT written | anything that depends on a window preset — there is no such column left (D10) |
| Conflict | `ON CONFLICT ON CONSTRAINT uk_price_refs_user_product_store_date DO UPDATE` |
| Re-run | true no-op — the `DO UPDATE` carries a `WHERE … IS DISTINCT FROM` guard over exactly the three values the batch owns, so an unchanged row is not rewritten and `updated_at` does not move |

### The window is a QUERY now, and the batch does not compute one

Until `db/016` the batch carried a `LATERAL` that computed `min_30d` / `max_30d` /
`samples_30d` over `(R − 30 days, R]` for each row. Those columns are gone, and with them the
only producer that could go stale: the batch knows one preset, the view knows all of them,
and two producers of the same number is how the two come to disagree. The window arithmetic
itself did not change — it moved to `v_price_window` / `price_window()` (§3), where it is the
caller's parameter.

`base_unit` is still written, and it is still part of the key the window partitions by: a
`min()` across `0,0299 in G` and `29,9 in KG` would compare different scales (ADR-0003 §1;
the enum has no `KG`/`L` for exactly this reason).

### `price_change_pct` — written here, and NOT a window (decision D9)

The one derived value that stays is the signed change against the **immediately previous**
observation of the same `(user_id, product_id, store_id, base_unit)` — a `LAG` ordered by
`ref_date`, not a window. It answers "did this price move since we last saw it", which is
true whatever preset the screen asks for, and it is the MVP badge (TASK-DM-020 P2).

NULL is the honest value and the only honest value when there is nothing to compare against:
no previous observation, or a previous price of 0. A signed change of exactly **0** would
mean "the price is identical", which is NOT a variation, and `ck_price_refs_change_finite`
forbids it — so an unchanged price is written as NULL, never 0. Measured on the 480 real
rows: 87 rows have a previous observation, and **45** of them end non-NULL (the other 42 had
an unchanged price).

Before `db/016` the batch wrote no change at all — only `db/014`'s one-shot backfill filled
the column, so it went stale on the next run. It is now maintained by the job that owns the
row.

### `var_pct_30d` no longer exists

`db/002` created it with no formula and no producer, and `db/014` (D9) replaced the
single undefined percentage with two named ones. `db/016` drops the dead column.

---

## 2. Evidence — the DM-019 batch (historical, `db/013`)

⚠️ The columns named in this section — `min_30d`, `max_30d`, `samples_30d`, `var_pct_30d` —
**no longer exist**: `db/016` dropped them. The section is kept as the record of how the
batch was proved when it wrote them, and it is still the source of the 30-day window
arithmetic that `db/016` reproduces bit for bit (§3).

Container `hs-t019` (`postgres:16-alpine`), created for that card and discarded afterwards.
Schema applied as `db/001 … db/013` in order; data is the **real** 15 notes / 573 lines,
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

### Fresh rebuild and domain tests (as of that card)

`db/*.sql` in order on a clean base: OK. `tests/smoke_test.sql`: no `FAIL`, no `ERROR`,
39 PASS. `scripts/guard_dados_sensiveis.py`: OK. `python -m unittest discover -s tests`:
53 OK.

---

## 3. Evidence — the window leaves the table (TASK-DM-035, `db/016`)

Container `hs-dm035` (`postgres:16-alpine`), disposable. The chain `db/001 … db/016` was
applied **twice**: to a clean database (what the CI does) and to a clone of the canonical
data restored from `pg_dump` (480 `price_refs`, 573 `line_items`, 384 products, 7 stores).
Both applied clean; `db/016` reports 0 unnamed constraints and, on the empty base, skips its
data-dependent assertions with a NOTICE (a self-check that demands rows fails a good schema —
the lesson of `db/014`/TASK-DM-033).

### The new batch writes, and is idempotent

```
run 1  INSERT 0 0        (the 480 rows already held the right values)
run 2  INSERT 0 0        updated_at did not move on any row
```

`INSERT 0 0` twice is only meaningful together with the proof that the batch *can* write:
two rows were perturbed by hand (`price_change_pct = 999.00`, and another set to NULL) and the
next run repaired both — `INSERT 0 3`, back to 45 non-NULL, **0** rows left at 999.00.

The batch's output was compared **row by row against the canonical** (never written to) after
`db/014`'s backfill, joined on `id`:

```
base_price | price_change_pct   canonical md5 6f96c868edb532adcd39cc600c272051
                                clone     md5 6f96c868edb532adcd39cc600c272051   diff 0
price_change_pct alone          both md5 5e97f7de31390ba1ba60a76ad0c430d4       diff 0
```

### The 30-day columns and the view agree bit for bit

`v_price_window` at preset 30, joined to the **canonical's live** `min_30d` / `max_30d` /
`samples_30d` on `(user_id, product_id, store_id, ref_date)`:

```
canonical columns md5 85e571f19db2f3df37314b89353744c4
view 30 days      md5 85e571f19db2f3df37314b89353744c4
480 rows compared, 0 differences
```

### The five presets, measured (480 real rows, 393 pairs)

Per **observation** × preset (`v_price_window`; every preset returns all 480 rows):

| preset | rows | products | rows with ≥ 2 observations | rows with < 2 |
|---|---|---|---|---|
| 7 | 480 | 384 | 0 | 480 |
| 30 | 480 | 384 | **35** | 445 |
| 90 | 480 | 384 | 45 | 435 |
| 180 | 480 | 384 | 64 | 416 |
| 365 | 480 | 384 | 87 | 393 |

Per **pair** (`price_window()`), window ending at the user's last observation (2026-09-25):

| preset | pairs | pairs with ≥ 2 obs | pairs with exactly 1 | pairs with **no** obs in the window |
|---|---|---|---|---|
| 7 | 393 | 0 | 37 | 356 |
| 30 | 393 | 0 | 37 | 356 |
| 90 | 393 | **0** | 37 | **356** |
| 180 | 393 | 24 | 180 | 189 |
| 365 | 393 | 53 | 319 | 21 |

**The card's three numbers mix two readings, and that matters.** The briefing for this card
states "30 dias = 35, 90 dias = 0, 365 dias = 53". Reading it as one table:

- **35** is the count of ROWS whose own 30-day window held ≥ 2 observations (the column
  reading, top table, preset 30). As a pair count it is **0**.
- **0** is the count of PAIRS with ≥ 2 observations in the 90 days ending at the last
  observation (bottom table, preset 90) — confirmed.
- **53** is the pair count at 365 days (bottom table) — confirmed.

So 90 days is 0 **as pairs**, and the reason is visible in the new column: **356 of the 393
pairs have no observation at all in the last 90 days**, because the base has a gap — the 37
observations inside the last 90 days all fall within a week of 2026-09-25. Two denominators,
two questions; the screen needs the second one.

### NULL is not 0 — measured

Across the 2,400 rows of `v_price_window` (480 × 5):

```
coverage OK           =  231 rows   spread present 231, of which 120 are exactly 0.00
coverage INSUFFICIENT = 2169 rows   spread present   0
rows with samples < 2 and a non-NULL spread = 0
pairs with more than one base_unit in the window = 0
```

The 120 zeros are honest: two observations of the SAME price. "It did not vary" is a claim
the data supports. What the view never does is put a 0 where nothing is measurable — with
fewer than two observations the value is NULL, and `coverage` says why.

### Plan — what the group key does, and does not, buy

Real base (480 rows): `v_price_window` at preset 30 is served by
`Index Scan using idx_price_refs_lookup … loops=480` (one range scan per observation), 1.3 ms;
`price_window(user, 365)` returns 393 rows in 3.9 ms. At this size the plan is not the point.

The point needs volume, so it was measured on 358,400 rows for ONE user (400 products × 8
stores × 112 dates) **built inside the real schema** (`db/001…016`), inserted in `ref_date`
order — the order `scripts/load_price_refs.py` writes — `EXPLAIN (ANALYZE)`, 1-day window
(3,200 of the 358,400 rows kept), best of 3:

| group key | default settings | with the index order forced |
|---|---|---|
| `(product_id, store_id)` | `Parallel Seq Scan` → `Sort` 127 kB → `Partial/Finalize GroupAggregate`, **10.9 ms** | `GroupAggregate` ← `Incremental Sort` 27 kB (Presorted Key: product_id) ← `Index Scan using idx_price_refs_user_product`, **2.7 ms** |
| `(store_id, product_id)` | same shape, **11.4 ms** | `GroupAggregate` ← `Sort` 322 kB ← same index, **3.0 ms** |
| `(product_id, store_id, base_unit)` | same shape, **10.8 ms** | `GroupAggregate` ← `Incremental Sort` 27 kB ← same index, **2.4 ms** |

Every cell is the best of 3 in one session on the same 358,400 rows; "forced" = `enable_seqscan =
off, enable_bitmapscan = off`. Under default settings the three key orders are indistinguishable
(10.8–11.4 ms).

**What the measurement supports.** The pair key repeats the leading order of both indexes on
the table — `idx_price_refs_user_product (user_id, product_id, ref_date DESC)` and
`idx_price_refs_lookup (user_id, product_id, store_id, ref_date DESC)` — so an ordered index
scan feeds the aggregate with `product_id` already sorted: `GroupAggregate`, never
`HashAggregate`, and no sort of the whole window. Reversing the key to `(store_id,
product_id)` throws that away and sorts the entire window: 322 kB against 27 kB in 100 groups.
`base_unit` is in neither index and costs nothing extra — the second key column needs the
incremental sort either way.

**What it does not support: that the planner picks that plan.** With default settings the
1-day window keeps 3,200 of the 358,400 rows and the planner runs a `Parallel Seq Scan` →
`Sort` 127 kB → `GroupAggregate` (10.9 ms) — the same shape, and the same time within noise,
for the reversed key (11.4 ms) and the `base_unit` key (10.8 ms); `product_id` alone plans the
same way (13.2 ms, single run). At this selectivity the key order buys nothing. Turning
parallelism off (`SET max_parallel_workers_per_gather = 0`) makes it take the index path — the
"forced" plan above, 2.7 ms best of 3 (the first, cold run is 5.1 ms).
`idx_price_refs_lookup` itself shows up only when **both** key columns are constrained — the
product-detail query plans as `Index Scan using idx_price_refs_lookup`, 0.05 ms — because a
pure date window carries no `store_id` predicate, and `store_id` is that index's third column.

`db/016` groups by `(product_id, store_id)` and takes the window's unit with `min(base_unit)`,
exposing `unit_count` so a pair that ever held two units shows up instead of being silently
aggregated (measured: 0 such pairs).

**The condition, measured too.** Widening the window stops the streaming even with the index
forced: 30 days (48,000 rows) plans as `HashAggregate`, 17.5 ms (best of 3). And at this volume
the aggregate is not where `price_window()` spends its time: at 1 day the whole call is 60.3 ms,
of which 51 ms is the `pairs` CTE (`SELECT DISTINCT product_id, store_id` for the user — a
`Seq Scan` + `HashAggregate` over all 358,400 rows, the price of returning pairs with **no**
observation in the window); at 365 days it is 463 ms with the sort spilling to disk (23 MB).
The query shape is what `db/016` fixes; which plan wins is the planner's, and it depends on
how much of the user's history the window covers — and, for the pair shape, on how many pairs
the user has.

---

## 4. What is left open

- **Minimum number of samples** before a window may drive an alert → TASK-SPEC-D5. The count
  is no longer a column: it is `v_price_window.samples` / `price_window().samples` for the
  window being asked about, and `db/016` fixes the one rule that is not a product decision —
  fewer than two observations means NO variation (NULL), never 0.
- **The canonical database has not been migrated.** `db/014` is applied there; `db/016` is
  **not**, and it drops columns: applying it needs Jonas's go, on a backup, the way TASK-DM-032
  was applied.
- `price_window()` takes the window as a parameter; a preset list is a VALUES entry in
  `v_price_window`. When a preset stops being a screen filter and starts being a product
  decision, the list is the one place to change.

## 5. How to run

```bash
python3 scripts/load_price_refs.py                       # all users
python3 scripts/load_price_refs.py --user-id <uuid>      # one user
python3 scripts/load_price_refs.py | docker compose exec -T db \
    psql -U home_shopper -d home_shopper -v ON_ERROR_STOP=1
```

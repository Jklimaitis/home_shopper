#!/usr/bin/env python3
"""Provas da camada de comunicacao (D5) -- alertas in-app.

Duas camadas, como no resto do repositorio:

  * unitarios -- `plan`, `classify`, `dedup_key`, `is_notifiable` nao tocam no
    banco;
  * integracao -- exigem um banco descartavel `hs_ingest_test_*` com `db/*.sql`
    aplicado em ordem (mesma cadeia da CI). Sem o DSN, so os unitarios rodam.

O fixture sintetico e o menor que prova as tres condicoes do §6.1:

    p1 @ 2026-06-01  10,00   primeira observacao (sem var_pct)
    p1 @ 2026-06-15   8,50   -15% com 2 amostras  -> NAO notifica (minimo 3)
    p1 @ 2026-06-29   7,00   -17,65% com 3 amostras -> notifica

    p1 na loja B @ 2026-06-20  8,00  -> par fresco (9 d), para o mercado/cobertura

Nenhum teste usa dado real, e o titular sintetico e apagado no fim (CASCADE
leva price_refs e price_alerts).
"""
from __future__ import annotations

import os
import sys
import unittest
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import psycopg2  # noqa: E402

from services.alerts import (  # noqa: E402
    ALERT_DROP,
    ALERT_RISE,
    Movement,
    classify,
    dedup_key,
    is_notifiable,
    plan,
)

DSN_ENV = "HS_INGEST_TEST_DSN"
DB_PREFIX = "hs_ingest_test_"

USER_ID = uuid.UUID("aaaaaaaa-0000-4000-8000-000000000023")
STORE_A = uuid.UUID("bbbbbbbb-0000-4000-8000-0000000000a1")
STORE_B = uuid.UUID("bbbbbbbb-0000-4000-8000-0000000000b1")
PRODUCT = uuid.UUID("cccccccc-0000-4000-8000-0000000000c1")


def movement(
    *,
    ref_date=date(2026, 6, 29),
    prev_date=date(2026, 6, 15),
    gap_days=14,
    var_pct=Decimal("-17.65"),
    samples=3,
    product_id=PRODUCT,
    name="ARROZ SINTETICO 1KG",
) -> Movement:
    return Movement(
        price_ref_id=uuid.uuid4(),
        product_id=product_id,
        product_name=name,
        store_id=STORE_A,
        store_name="Mercado Sintetico",
        ref_date=ref_date,
        prev_date=prev_date,
        base_price=Decimal("7.00"),
        prev_price=Decimal("8.50"),
        gap_days=gap_days,
        var_pct=var_pct,
        samples_30d=samples,
    )


class ThresholdTests(unittest.TestCase):
    def test_drop_rise_and_noise(self):
        self.assertEqual(classify(Decimal("-10")), ALERT_DROP)
        self.assertEqual(classify(Decimal("-10.01")), ALERT_DROP)
        self.assertIsNone(classify(Decimal("-9.99")))
        self.assertIsNone(classify(Decimal("0")))
        self.assertIsNone(classify(Decimal("9.99")))
        self.assertEqual(classify(Decimal("10")), ALERT_RISE)
        self.assertEqual(classify(Decimal("10.01")), ALERT_RISE)

    def test_none_is_not_stable(self):
        """Sem base de comparacao nao e 'estavel' -- e ausencia (§2.2)."""
        self.assertIsNone(classify(None))


class DedupKeyTests(unittest.TestCase):
    def test_key_carries_user_product_type_and_iso_week(self):
        key = dedup_key(USER_ID, PRODUCT, ALERT_DROP, date(2026, 6, 29))
        self.assertIn(str(USER_ID), key)
        self.assertIn(str(PRODUCT), key)
        self.assertIn(ALERT_DROP, key)
        self.assertTrue(key.endswith("-W27"))

    def test_same_week_any_day_is_the_same_key(self):
        monday = date(2026, 6, 29)
        sunday = date(2026, 7, 5)
        self.assertEqual(
            dedup_key(USER_ID, PRODUCT, ALERT_DROP, monday),
            dedup_key(USER_ID, PRODUCT, ALERT_DROP, sunday),
        )

    def test_next_week_is_a_new_key(self):
        self.assertNotEqual(
            dedup_key(USER_ID, PRODUCT, ALERT_DROP, date(2026, 6, 29)),
            dedup_key(USER_ID, PRODUCT, ALERT_DROP, date(2026, 7, 6)),
        )

    def test_two_users_do_not_collide(self):
        self.assertNotEqual(
            dedup_key(USER_ID, PRODUCT, ALERT_DROP, date(2026, 6, 29)),
            dedup_key(uuid.uuid4(), PRODUCT, ALERT_DROP, date(2026, 6, 29)),
        )


class NotifiableTests(unittest.TestCase):
    def test_a_movement_without_variation_is_not_notifiable(self):
        self.assertFalse(is_notifiable(movement(var_pct=None)))

    def test_needs_three_samples(self):
        self.assertFalse(is_notifiable(movement(samples=2)))
        self.assertTrue(is_notifiable(movement(samples=3)))

    def test_needs_a_valid_gap(self):
        self.assertFalse(is_notifiable(movement(gap_days=31)))
        self.assertTrue(is_notifiable(movement(gap_days=30)))

    def test_needs_the_threshold(self):
        self.assertFalse(is_notifiable(movement(var_pct=Decimal("-9.99"))))
        self.assertTrue(is_notifiable(movement(var_pct=Decimal("-10"))))


class PlanTests(unittest.TestCase):
    NOW = datetime(2026, 6, 30, 12, 0, tzinfo=timezone.utc)

    def test_one_alert_per_day_is_the_digest(self):
        a = movement(product_id=PRODUCT, name="A")
        b = movement(product_id=uuid.uuid4(), name="B", var_pct=Decimal("-12"))
        result = plan([a, b], user_id=USER_ID, now=self.NOW)
        self.assertEqual(len(result.planned), 1)
        self.assertEqual(len(result.deferred), 1)

    def test_same_pair_within_seven_days_is_silenced(self):
        recent = [(None, PRODUCT, ALERT_DROP, self.NOW - timedelta(days=3))]
        result = plan([movement()], user_id=USER_ID, now=self.NOW, recent_alerts=recent)
        self.assertEqual(result.planned, ())
        self.assertEqual(result.deferred, ())

    def test_same_pair_after_seven_days_is_allowed(self):
        recent = [(None, PRODUCT, ALERT_DROP, self.NOW - timedelta(days=8))]
        result = plan([movement()], user_id=USER_ID, now=self.NOW, recent_alerts=recent)
        self.assertEqual(len(result.planned), 1)

    def test_existing_dedup_key_blocks_rerun(self):
        key = dedup_key(USER_ID, PRODUCT, ALERT_DROP, date(2026, 6, 29))
        recent = [(key, PRODUCT, ALERT_DROP, self.NOW - timedelta(days=2))]
        result = plan([movement()], user_id=USER_ID, now=self.NOW, recent_alerts=recent)
        self.assertEqual(result.planned, ())

    def test_yesterday_does_not_block_todays_digest(self):
        recent = [(None, uuid.uuid4(), ALERT_DROP, self.NOW - timedelta(days=1))]
        result = plan([movement()], user_id=USER_ID, now=self.NOW, recent_alerts=recent)
        self.assertEqual(len(result.planned), 1)

    def test_movement_below_minimum_samples_is_not_even_considered(self):
        result = plan([movement(samples=2)], user_id=USER_ID, now=self.NOW)
        self.assertEqual(result.considered, 0)
        self.assertEqual(result.planned, ())

    def test_recent_alerts_without_key_are_still_read(self):
        # Forma antiga (product_id, alert_type, created_at), sem dedup_key.
        recent = [(PRODUCT, ALERT_DROP, self.NOW - timedelta(days=3))]
        result = plan([movement()], user_id=USER_ID, now=self.NOW, recent_alerts=recent)
        self.assertEqual(result.planned, ())
        self.assertEqual(result.deferred, ())


class RaiseAllTests(unittest.TestCase):
    """`raise_all` percorre os titulares presentes em `price_refs`."""

    def test_raise_all_returns_one_evaluation_per_user(self):
        from unittest import mock

        from services import alerts

        class _Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def execute(self, sql, params=None):
                self.sql = sql

            def fetchall(self):
                return [("u-1",), ("u-2",)]

        class _Conn:
            def cursor(self):
                return _Cursor()

        with mock.patch.object(alerts, "raise_alerts", return_value={"planned": []}) as chamada:
            resultado = alerts.raise_all(
                _Conn(), as_of=date(2026, 6, 29),
                now=datetime(2026, 6, 30, 12, tzinfo=timezone.utc), dry_run=True,
            )
        self.assertEqual(resultado, [{"planned": []}, {"planned": []}])
        self.assertEqual([c.args[1] for c in chamada.call_args_list], ["u-1", "u-2"])
        self.assertTrue(all(c.kwargs["dry_run"] is True for c in chamada.call_args_list))


class IntegrationBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ.get(DSN_ENV)
        if not cls.dsn:
            raise unittest.SkipTest(f"Integration requires disposable {DSN_ENV}")
        cls.conn = psycopg2.connect(cls.dsn)
        with cls.conn.cursor() as cur:
            cur.execute("SELECT current_database()")
            db = cur.fetchone()[0]
        if not db.startswith(DB_PREFIX):
            cls.conn.close()
            raise RuntimeError(f"Refusing integration writes outside {DB_PREFIX}*")
        cls.conn.rollback()
        cls._seed()

    @classmethod
    def tearDownClass(cls):
        with cls.conn:
            with cls.conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id = %s", (str(USER_ID),))
        cls.conn.close()

    @classmethod
    def _seed(cls):
        with cls.conn:
            with cls.conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO users (id, email, name)
                    VALUES (%s, %s, 'Titular Sintetico')
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (str(USER_ID), f"alerts-{USER_ID.hex}@example.invalid"),
                )
                cur.execute(
                    """
                    INSERT INTO stores (id, name, cnpj, ibge_code)
                    VALUES (%s, 'Mercado Sintetico A', '99111111000191', '3550308'),
                           (%s, 'Mercado Sintetico B', '99222222000192', '3550308')
                    ON CONFLICT (cnpj) DO NOTHING
                    """,
                    (str(STORE_A), str(STORE_B)),
                )
                cur.execute(
                    """
                    INSERT INTO products (id, name, base_unit)
                    VALUES (%s, 'ARROZ SINTETICO 1KG', 'G')
                    ON CONFLICT (name, brand) DO NOTHING
                    """,
                    (str(PRODUCT),),
                )
                cur.execute(
                    """
                    INSERT INTO price_refs (user_id, product_id, store_id, ref_date, base_price, base_unit)
                    VALUES
                      (%s, %s, %s, '2026-06-01', 10.00, 'G'),
                      (%s, %s, %s, '2026-06-15',  8.50, 'G'),
                      (%s, %s, %s, '2026-06-29',  7.00, 'G'),
                      (%s, %s, %s, '2026-06-20',  8.00, 'G')
                    ON CONFLICT (user_id, product_id, store_id, ref_date) DO NOTHING
                    """,
                    (
                        str(USER_ID), str(PRODUCT), str(STORE_A),
                        str(USER_ID), str(PRODUCT), str(STORE_A),
                        str(USER_ID), str(PRODUCT), str(STORE_A),
                        str(USER_ID), str(PRODUCT), str(STORE_B),
                    ),
                )
                cur.execute("DELETE FROM price_alerts WHERE user_id = %s", (str(USER_ID),))


class MovementViewTests(IntegrationBase):
    def test_movement_carries_gap_variation_and_samples(self):
        from services.alerts import fetch_movements

        rows = fetch_movements(self.conn, USER_ID, as_of=date(2026, 6, 29))
        # a de 06-15 tem 2 amostras na janela -> nao entra; a de 06-29 tem 3
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row.ref_date, date(2026, 6, 29))
        self.assertEqual(row.prev_date, date(2026, 6, 15))
        self.assertEqual(row.gap_days, 14)
        self.assertEqual(row.samples_30d, 3)
        self.assertEqual(row.var_pct, Decimal("-17.65"))

    def test_first_observation_has_no_variation(self):
        with self.conn.cursor() as cur:
            cur.execute(
                """
                SELECT var_pct, gap_days FROM v_price_movements
                 WHERE user_id = %s AND product_id = %s AND store_id = %s
                   AND ref_date = '2026-06-01'
                """,
                (str(USER_ID), str(PRODUCT), str(STORE_A)),
            )
            var_pct, gap_days = cur.fetchone()
        self.assertIsNone(var_pct)
        self.assertIsNone(gap_days)


class CoverageViewTests(IntegrationBase):
    def test_coverage_counts_observed_comparable_and_fresh(self):
        with self.conn.cursor() as cur:
            cur.execute(
                """
                SELECT observed_products, comparable_products, fresh_comparable_products,
                       coverage_ratio, coverage_state
                  FROM v_comparison_coverage WHERE user_id = %s
                """,
                (str(USER_ID),),
            )
            observed, comparable, fresh, ratio, state = cur.fetchone()
        self.assertEqual(observed, 1)
        self.assertEqual(comparable, 1)
        self.assertEqual(fresh, 1)
        self.assertEqual(ratio, Decimal("1.0000"))
        self.assertEqual(state, "INSUFFICIENT")

    def test_market_summary_requires_three_fresh_products(self):
        with self.conn.cursor() as cur:
            cur.execute(
                """
                SELECT shared_products, fresh_shared_products, eligible
                  FROM v_market_summary WHERE user_id = %s AND store_id = %s
                """,
                (str(USER_ID), str(STORE_A)),
            )
            shared, fresh, eligible = cur.fetchone()
        self.assertEqual(shared, 1)
        self.assertEqual(fresh, 1)
        self.assertFalse(eligible)

    def test_new_views_apply_the_callers_policies(self):
        """security_invoker: view de titular nao roda como o dono da tabela."""
        with self.conn.cursor() as cur:
            cur.execute(
                """
                SELECT relname FROM pg_class
                 WHERE relname IN ('v_price_movements','v_market_summary','v_comparison_coverage')
                   AND 'security_invoker=true' = ANY(reloptions)
                """
            )
            rows = {r[0] for r in cur.fetchall()}
        self.assertEqual(
            rows,
            {"v_price_movements", "v_market_summary", "v_comparison_coverage"},
        )


class RaiseAlertsTests(IntegrationBase):
    def setUp(self):
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("DELETE FROM price_alerts WHERE user_id = %s", (str(USER_ID),))

    def test_dry_run_writes_nothing(self):
        from services.alerts import raise_alerts

        result = raise_alerts(
            self.conn, USER_ID, as_of=date(2026, 6, 29),
            now=datetime(2026, 6, 30, 12, tzinfo=timezone.utc), dry_run=True,
        )
        self.assertEqual(len(result["planned"]), 1)
        self.assertEqual(result["inserted"], [])
        with self.conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM price_alerts WHERE user_id = %s", (str(USER_ID),))
            self.assertEqual(cur.fetchone()[0], 0)

    def test_one_alert_is_written_with_channel_and_key(self):
        from services.alerts import raise_alerts

        result = raise_alerts(
            self.conn, USER_ID, as_of=date(2026, 6, 29),
            now=datetime(2026, 6, 30, 12, tzinfo=timezone.utc),
        )
        self.assertEqual(len(result["inserted"]), 1)
        with self.conn.cursor() as cur:
            cur.execute(
                """
                SELECT alert_type, var_pct, channel, dedup_key, delivered_at IS NOT NULL, message
                  FROM price_alerts WHERE user_id = %s
                """,
                (str(USER_ID),),
            )
            alert_type, var_pct, channel, key, delivered, message = cur.fetchone()
        self.assertEqual(alert_type, ALERT_DROP)
        self.assertEqual(var_pct, Decimal("-17.65"))
        self.assertEqual(channel, "in_app")
        self.assertTrue(key.endswith("-W27"))
        self.assertTrue(delivered)
        self.assertIn("caiu", message)

    def test_rerun_same_day_writes_nothing(self):
        from services.alerts import raise_alerts

        now = datetime(2026, 6, 30, 12, tzinfo=timezone.utc)
        first = raise_alerts(self.conn, USER_ID, as_of=date(2026, 6, 29), now=now)
        second = raise_alerts(self.conn, USER_ID, as_of=date(2026, 6, 29), now=now)
        self.assertEqual(len(first["inserted"]), 1)
        self.assertEqual(second["inserted"], [])
        self.assertEqual(second["planned"], [])

    def test_rerun_in_the_same_iso_week_writes_nothing(self):
        from services.alerts import raise_alerts

        raise_alerts(
            self.conn, USER_ID, as_of=date(2026, 6, 29),
            now=datetime(2026, 6, 30, 12, tzinfo=timezone.utc),
        )
        again = raise_alerts(
            self.conn, USER_ID, as_of=date(2026, 6, 29),
            now=datetime(2026, 7, 3, 12, tzinfo=timezone.utc),  # sexta, mesma semana ISO
        )
        self.assertEqual(again["inserted"], [])

    def test_a_new_week_with_a_new_drop_writes_a_new_alert(self):
        from services.alerts import raise_alerts

        raise_alerts(
            self.conn, USER_ID, as_of=date(2026, 6, 29),
            now=datetime(2026, 6, 30, 12, tzinfo=timezone.utc),
        )
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO price_refs (user_id, product_id, store_id, ref_date, base_price, base_unit)
                    VALUES (%s, %s, %s, '2026-07-06', 5.50, 'G')
                    ON CONFLICT (user_id, product_id, store_id, ref_date) DO NOTHING
                    """,
                    (str(USER_ID), str(PRODUCT), str(STORE_A)),
                )
        result = raise_alerts(
            self.conn, USER_ID, as_of=date(2026, 7, 6),
            now=datetime(2026, 7, 8, 12, tzinfo=timezone.utc),  # 8 dias depois: fora do silencio de 7 d
        )
        self.assertEqual(len(result["inserted"]), 1)

    def test_naive_now_is_refused_before_reading_anything(self):
        from services.alerts import raise_alerts

        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            raise_alerts(self.conn, USER_ID, as_of=date(2026, 6, 29),
                         now=datetime(2026, 6, 30, 12, 0))

    def test_commit_false_rolls_back_what_was_inserted(self):
        from services.alerts import raise_alerts

        result = raise_alerts(
            self.conn, USER_ID, as_of=date(2026, 6, 29),
            now=datetime(2026, 6, 30, 12, tzinfo=timezone.utc), commit=False,
        )
        self.assertEqual(len(result["inserted"]), 1)
        self.conn.rollback()
        with self.conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM price_alerts WHERE user_id = %s", (str(USER_ID),))
            self.assertEqual(cur.fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()

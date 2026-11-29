"""Schema da família de produtos (`db/033`): integridade, não comportamento de API.

O que cada bloco prova:

* o rótulo é único por categoria sem diferenciar caixa -- duas famílias "Leite
  integral" na mesma categoria seriam a mesma família;
* produto de OUTRA categoria não entra (FK composta família+categoria) e produto
  sem categoria não entra (CHECK explícito, porque FK composta com NULL não é
  verificada);
* eixo só existe se a categoria declarou (FK para `category_attributes`), e cada
  eixo tem um valor só -- texto OU booleano;
* `v_family_incoherent_members` aponta membro com atributo ausente, divergente,
  categoria trocada ou produto fundido, e fica vazia quando o membro honra o
  snapshot;
* apagar a família desfaz o vínculo e preserva o produto (e a categoria dele).

Banco descartável apenas: `HS_INGEST_TEST_DSN`, o mesmo das outras classes de
integração. Dados sintéticos, com token único por teste.
"""
import os
import unittest
import uuid

import psycopg2
from psycopg2.extras import RealDictCursor

DSN_ENV = "HS_INGEST_TEST_DSN"


class FamilySchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ.get(DSN_ENV)
        if not cls.dsn:
            raise unittest.SkipTest(f"Integration requires disposable {DSN_ENV}")
        conn = psycopg2.connect(cls.dsn)
        with conn.cursor() as cur:
            cur.execute("SELECT current_database()")
            name = cur.fetchone()[0]
        conn.close()
        if not name.startswith("hs_ingest_test_"):
            raise unittest.SkipTest(f"DSN não é de banco descartável ({name})")

    # ── fixtures ─────────────────────────────────────────────────────────────

    def setUp(self):
        self.token = uuid.uuid4().hex[:8].upper()
        self.conn = psycopg2.connect(self.dsn, cursor_factory=RealDictCursor)
        self.category_id = str(uuid.uuid4())
        self.other_category_id = str(uuid.uuid4())
        self.family_id = str(uuid.uuid4())
        self.product_a = str(uuid.uuid4())
        self.product_b = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO categories (id, name) VALUES (%s, %s), (%s, %s)",
                    (
                        self.category_id, f"Laticínios teste {self.token}",
                        self.other_category_id, f"Outra teste {self.token}",
                    ),
                )
                cur.execute(
                    "INSERT INTO category_attributes (category_id, attribute, value_kind) "
                    "VALUES (%s, 'product_type', 'TEXT'), (%s, 'lactose_free', 'BOOLEAN')",
                    (self.category_id, self.category_id),
                )
                cur.execute(
                    "INSERT INTO product_family (id, category_id, label) VALUES (%s, %s, %s)",
                    (self.family_id, self.category_id, f"Leite integral {self.token}"),
                )
                cur.execute(
                    "INSERT INTO product_family_attribute "
                    "(family_id, category_id, attribute, value_text) "
                    "VALUES (%s, %s, 'product_type', 'leite')",
                    (self.family_id, self.category_id),
                )
                cur.execute(
                    "INSERT INTO products (id, name, category_id, base_unit) "
                    "VALUES (%s, %s, %s, 'ML'), (%s, %s, %s, 'ML')",
                    (
                        self.product_a, f"LEITE A {self.token}", self.category_id,
                        self.product_b, f"LEITE B {self.token}", self.category_id,
                    ),
                )

    def tearDown(self):
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("DELETE FROM products WHERE id = ANY(%s::uuid[])",
                            ([self.product_a, self.product_b],))
                cur.execute("DELETE FROM product_family WHERE id = %s", (self.family_id,))
                cur.execute("DELETE FROM category_attributes WHERE category_id = ANY(%s::uuid[])",
                            ([self.category_id],))
                cur.execute("DELETE FROM categories WHERE id = ANY(%s::uuid[])",
                            ([self.category_id, self.other_category_id],))
        self.conn.close()

    # ── rótulo ───────────────────────────────────────────────────────────────

    def test_label_is_unique_per_category_ignoring_case_and_spaces(self):
        with self.assertRaises(psycopg2.errors.UniqueViolation) as ctx:
            with self.conn:
                with self.conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO product_family (category_id, label) VALUES (%s, %s)",
                        (self.category_id, f"  leite INTEGRAL {self.token}  "),
                    )
        self.assertIn("uk_product_family_label_per_category", str(ctx.exception))

    def test_the_same_label_may_exist_in_another_category(self):
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO product_family (category_id, label) VALUES (%s, %s)",
                    (self.other_category_id, f"Leite integral {self.token}"),
                )
                cur.execute("DELETE FROM product_family WHERE category_id = %s",
                            (self.other_category_id,))

    def test_blank_label_is_refused(self):
        with self.assertRaises(psycopg2.errors.CheckViolation):
            with self.conn:
                with self.conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO product_family (category_id, label) VALUES (%s, '   ')",
                        (self.category_id,),
                    )

    # ── eixos da família ─────────────────────────────────────────────────────

    def test_family_cannot_declare_an_axis_the_category_never_declared(self):
        with self.assertRaises(psycopg2.errors.ForeignKeyViolation) as ctx:
            with self.conn:
                with self.conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO product_family_attribute "
                        "(family_id, category_id, attribute, value_text) "
                        "VALUES (%s, %s, 'fat_content', 'integral')",
                        (self.family_id, self.category_id),
                    )
        self.assertIn("fk_product_family_attribute_category_attribute", str(ctx.exception))

    def test_an_axis_has_exactly_one_value(self):
        for values in ("NULL, NULL", "'leite', TRUE"):
            with self.assertRaises(psycopg2.errors.CheckViolation):
                with self.conn:
                    with self.conn.cursor() as cur:
                        cur.execute(
                            "INSERT INTO product_family_attribute "
                            "(family_id, category_id, attribute, value_text, value_boolean) "
                            f"VALUES (%s, %s, 'lactose_free', {values})",
                            (self.family_id, self.category_id),
                        )

    def test_the_same_axis_cannot_be_declared_twice_in_a_family(self):
        with self.assertRaises(psycopg2.errors.UniqueViolation):
            with self.conn:
                with self.conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO product_family_attribute "
                        "(family_id, category_id, attribute, value_text) "
                        "VALUES (%s, %s, 'product_type', 'queijo')",
                        (self.family_id, self.category_id),
                    )

    # ── vínculo produto -> família ───────────────────────────────────────────

    def test_a_product_of_another_category_cannot_join_the_family(self):
        with self.assertRaises(psycopg2.errors.ForeignKeyViolation) as ctx:
            with self.conn:
                with self.conn.cursor() as cur:
                    cur.execute("UPDATE products SET family_id = %s WHERE id = %s",
                                (self.family_id, self.product_a))
                    cur.execute("UPDATE products SET category_id = %s WHERE id = %s",
                                (self.other_category_id, self.product_a))
        self.assertIn("fk_products_family", str(ctx.exception))

    def test_a_product_without_category_cannot_join_any_family(self):
        orphan = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO products (id, name, category_id, base_unit) "
                    "VALUES (%s, %s, NULL, 'ML')",
                    (orphan, f"SEM CATEGORIA {self.token}"),
                )
        try:
            with self.assertRaises(psycopg2.errors.CheckViolation) as ctx:
                with self.conn:
                    with self.conn.cursor() as cur:
                        cur.execute("UPDATE products SET family_id = %s WHERE id = %s",
                                    (self.family_id, orphan))
            self.assertIn("ck_products_family_requires_category", str(ctx.exception))
        finally:
            with self.conn:
                with self.conn.cursor() as cur:
                    cur.execute("DELETE FROM products WHERE id = %s", (orphan,))

    def test_deleting_the_family_keeps_the_product_and_clears_only_the_link(self):
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("UPDATE products SET family_id = %s WHERE id = %s",
                            (self.family_id, self.product_a))
                cur.execute("DELETE FROM product_family WHERE id = %s", (self.family_id,))
                cur.execute("SELECT family_id, category_id FROM products WHERE id = %s",
                            (self.product_a,))
                row = cur.fetchone()
        self.assertIsNone(row["family_id"])
        self.assertEqual(str(row["category_id"]), self.category_id)

    # ── inconformidade ───────────────────────────────────────────────────────

    def _incoherent(self):
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT product_id, reason FROM v_family_incoherent_members "
                "WHERE family_id = %s ORDER BY product_id",
                (self.family_id,),
            )
            return cur.fetchall()

    def test_a_member_without_the_axis_is_incoherent(self):
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("UPDATE products SET family_id = %s WHERE id = %s",
                            (self.family_id, self.product_a))
        rows = self._incoherent()
        self.assertEqual([str(row["product_id"]) for row in rows], [self.product_a])
        self.assertIn("product_type", rows[0]["reason"])

    def test_a_member_with_the_same_axis_is_coherent(self):
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("UPDATE products SET family_id = %s WHERE id = %s",
                            (self.family_id, self.product_b))
                cur.execute(
                    "INSERT INTO product_attributes (product_id, category_id, attribute, value_text) "
                    "VALUES (%s, %s, 'product_type', 'leite')",
                    (self.product_b, self.category_id),
                )
        self.assertEqual(self._incoherent(), [])

    def test_a_divergent_axis_is_incoherent(self):
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("UPDATE products SET family_id = %s WHERE id = %s",
                            (self.family_id, self.product_b))
                cur.execute(
                    "INSERT INTO product_attributes (product_id, category_id, attribute, value_text) "
                    "VALUES (%s, %s, 'product_type', 'queijo')",
                    (self.product_b, self.category_id),
                )
        rows = self._incoherent()
        self.assertEqual([str(row["product_id"]) for row in rows], [self.product_b])

    def test_a_merged_product_inside_a_family_is_incoherent(self):
        survivor = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO products (id, name, category_id, base_unit) "
                    "VALUES (%s, %s, %s, 'ML')",
                    (survivor, f"LEITE C {self.token}", self.category_id),
                )
                cur.execute("UPDATE products SET family_id = %s WHERE id = %s",
                            (self.family_id, self.product_b))
                cur.execute(
                    "INSERT INTO product_attributes (product_id, category_id, attribute, value_text) "
                    "VALUES (%s, %s, 'product_type', 'leite')",
                    (self.product_b, self.category_id),
                )
                cur.execute(
                    "UPDATE products SET merged_into = %s, merged_at = now() WHERE id = %s",
                    (survivor, self.product_b),
                )
        try:
            rows = self._incoherent()
            self.assertEqual([str(row["product_id"]) for row in rows], [self.product_b])
            self.assertIn("fundido", rows[0]["reason"])
        finally:
            with self.conn:
                with self.conn.cursor() as cur:
                    # `merged_into` aponta para o sobrevivente: limpar antes de
                    # apagar, senão a FK `fk_products_merged_into` segura a linha.
                    cur.execute(
                        "UPDATE products SET merged_into = NULL, merged_at = NULL WHERE id = %s",
                        (self.product_b,),
                    )
                    cur.execute("DELETE FROM products WHERE id = %s", (survivor,))


if __name__ == "__main__":
    unittest.main()

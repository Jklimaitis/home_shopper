"""Aplicação de pedido de catálogo — o serviço que a tela de admin usa.

O que cada bloco prova:

* aplicar cria produto + apresentação + eixos, fecha o pedido como APPROVED e
  **religa a linha** (NO_MATCH → CONFIRMED) — sem isso a nota nunca consolida;
* a base e o fator saem do CONTEÚDO: 200 g vendido por UN é base G com fator
  200, não base UN com fator 200;
* recusar não cria produto e não mexe na linha;
* produto repetido (mesmo nome e marca) é recusado ANTES de qualquer escrita;
* eixo que a categoria não declara é recusado antes de qualquer escrita;
* nota já consolidada não é religada por acidente — só com decisão explícita.

Integração contra banco descartável (`HS_INGEST_TEST_DSN`), como o resto da
suíte de staging: o SQL exercitado é o mesmo que roda em produção.
"""
import os
import unittest
import uuid
from datetime import date
from decimal import Decimal

import psycopg2
import psycopg2.extras

from services.catalog_curation import (
    apply_product_request,
    link_existing_product,
    open_requests,
    reject_request,
)

DSN_ENV = "HS_INGEST_TEST_DSN"
DB_PREFIX = "hs_ingest_test_"

USER_ID = "00000000-0000-4000-8000-00000000c001"
STORE_ID = "00000000-0000-4000-8000-00000000c002"
CATEGORY_ID = "00000000-0000-4000-8000-00000000c003"
OTHER_PRODUCT = "00000000-0000-4000-8000-00000000c004"
OTHER_PRESENTATION = "00000000-0000-4000-8000-00000000c005"


def _curation(**overrides) -> dict:
    base = {
        "nome": "biscoito salgado cassini 200g",
        "marca": "Cassini",
        "categoria": "Sintetica Curadoria",
        "eixos": {"product_type": "biscoito", "variant": "salgado"},
        "apresentacao": {
            "sale_unit": "UN",
            "content_kind": "FIXED",
            "content_quantity": "200",
            "content_unit": "G",
            "multipack_quantity": None,
        },
        "allow_consolidated": False,
    }
    base.update(overrides)
    return base


class NormalizationTests(unittest.TestCase):
    """Nome e marca são dado comparável: a grafia não pode depender do dedo."""

    def test_name_gets_lowercase_single_space_and_unit_spacing(self):
        from services.catalog_curation import normalize_name
        self.assertEqual(normalize_name("  COBERTURA   Garoto AO LEITE 500G "),
                         "cobertura garoto ao leite 500 g")
        self.assertEqual(normalize_name("Leite Integral 1L"), "leite integral 1 l")
        self.assertEqual(normalize_name("Pacote 2 X 200g"), "pacote 2 x 200 g")

    def test_brand_is_lowercase_with_single_space(self):
        """Uma regra só: caixa não depende de quem digitou nem de heurística."""
        from services.catalog_curation import normalize_brand
        self.assertEqual(normalize_brand("  VALDA "), "valda")
        self.assertEqual(normalize_brand("Valda"), "valda")
        self.assertEqual(normalize_brand("M. DIAS  BRANCO"), "m. dias branco")
        self.assertEqual(normalize_brand("   "), None)

class CatalogCurationIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ.get(DSN_ENV)
        if not cls.dsn:
            raise unittest.SkipTest(f"Integration requires disposable {DSN_ENV}")
        conn = psycopg2.connect(cls.dsn)
        with conn.cursor() as cur:
            cur.execute("SELECT current_database()")
            db = cur.fetchone()[0]
        if not db.startswith(DB_PREFIX):
            conn.close()
            raise RuntimeError(f"Refusing writes outside {DB_PREFIX}*")
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO stores (id, name, cnpj, ibge_code) "
                    "VALUES (%s, 'Synthetic Curadoria', '98765432000111', '3550308') "
                    "ON CONFLICT (id) DO NOTHING",
                    (STORE_ID,),
                )
                cur.execute(
                    "INSERT INTO categories (id, name) VALUES (%s, 'Sintetica Curadoria') "
                    "ON CONFLICT (id) DO NOTHING",
                    (CATEGORY_ID,),
                )
                cur.execute(
                    "INSERT INTO category_attributes (category_id, attribute, value_kind) "
                    "VALUES (%s, 'product_type', 'TEXT'), (%s, 'variant', 'TEXT'), "
                    "       (%s, 'lactose_free', 'BOOLEAN') "
                    "ON CONFLICT (category_id, attribute) DO NOTHING",
                    (CATEGORY_ID, CATEGORY_ID, CATEGORY_ID),
                )
                cur.execute(
                    "INSERT INTO products (id, name, category_id, base_unit) "
                    "VALUES (%s, 'produto que ja existe', %s, 'UN') "
                    "ON CONFLICT (id) DO NOTHING",
                    (OTHER_PRODUCT, CATEGORY_ID),
                )
                cur.execute(
                    "INSERT INTO presentations (id, product_id, factor_base, sale_unit_recognized, "
                    "  content_kind, content_quantity, content_unit, multipack_quantity) "
                    "VALUES (%s, %s, 1, 'UN', 'FIXED', 1, 'UN', NULL) "
                    "ON CONFLICT (id) DO NOTHING",
                    (OTHER_PRESENTATION, OTHER_PRODUCT),
                )
        conn.close()

    def setUp(self):
        self.conn = psycopg2.connect(self.dsn)
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("INSERT INTO users (id, name, email) VALUES (%s,%s,%s)",
                            (USER_ID, "Curador", f"curador-{uuid.uuid4().hex}@example.invalid"))

    def tearDown(self):
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("DELETE FROM catalog_write_requests WHERE requested_by = %s", (USER_ID,))
                cur.execute("DELETE FROM users WHERE id = %s", (USER_ID,))
                cur.execute("DELETE FROM products WHERE name IN "
                            "('biscoito salgado cassini 200 g', 'biscoito integral sem lactose', "
                            "'biscoito cassini marca teste', 'pipoca yoki 100g natural sem sal')")
        self.conn.close()

    # -- fixtures ------------------------------------------------------------

    def _receipt(self, status="IN_REVIEW"):
        rid = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO staging_receipts (id, user_id, source, source_ref, store_id, "
                    "  status, issued_at, total_gross, discount_total, amount_paid) "
                    "VALUES (%s, %s, 'IMPORT', %s, %s, %s, %s, 7.90, 0, 7.90)",
                    (rid, USER_ID, f"curadoria-{uuid.uuid4().hex}", STORE_ID, status, date(2026, 10, 31)),
                )
        return rid

    def _no_match_line(self, receipt_id):
        lid = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO staging_lines (id, receipt_id, line_no, description_raw, "
                    "  sale_unit, quantity, unit_price, discount_line, line_total, "
                    "  match_source, match_note, reviewed, review_state, discarded) "
                    "VALUES (%s, %s, 1, 'BISC SALG CASSINI 200G', 'UN', 1, 7.90, 0, 7.90, "
                    "        'NONE', 'sem correspondencia', TRUE, 'NO_MATCH', FALSE)",
                    (lid, receipt_id),
                )
        return lid

    def _request(self, receipt_id, line_id, name="BISC SALG CASSINI 200G"):
        req = str(uuid.uuid4())
        payload = {
            "name": name,
            "sale_unit": "UN",
            "store_name": "Synthetic Curadoria",
            "staging_line_id": line_id,
            "staging_receipt_id": receipt_id,
        }
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO catalog_write_requests (id, requested_by, requested_by_email, "
                    "  kind, payload, status) VALUES (%s, %s, %s, 'PRODUCT', %s::jsonb, 'OPEN')",
                    (req, USER_ID, "curador@example.invalid", psycopg2.extras.Json(payload)),
                )
        return req

    def _line_state(self, line_id):
        with self.conn.cursor() as cur:
            cur.execute("SELECT review_state::text, product_id::text, presentation_id::text "
                        "  FROM staging_lines WHERE id = %s", (line_id,))
            return cur.fetchone()

    def _request_status(self, request_id):
        with self.conn.cursor() as cur:
            cur.execute("SELECT status, reviewed_by::text, review_note "
                        "  FROM catalog_write_requests WHERE id = %s", (request_id,))
            return cur.fetchone()

    # -- aplicar -------------------------------------------------------------

    def test_apply_creates_product_and_relinks_the_line(self):
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)

        resultado = apply_product_request(self.conn, request, _curation(), actor_user_id=USER_ID)

        self.assertTrue(resultado["relinked"], resultado["note"])
        with self.conn.cursor() as cur:
            cur.execute("SELECT p.base_unit, pr.factor_base, pr.content_quantity, pr.content_unit, "
                        "       pr.sale_unit_recognized, p.brand, p.brand_status, p.category_id::text "
                        "  FROM products p JOIN presentations pr ON pr.product_id = p.id "
                        " WHERE p.id = %s", (resultado["product_id"],))
            base_unit, factor, quantidade, unidade, sale_unit, marca, status, categoria = cur.fetchone()
        # O fator vem do CONTEÚDO: 200 g vendido por UN é base G com fator 200.
        self.assertEqual((base_unit, unidade, sale_unit), ("G", "G", "UN"))
        self.assertEqual((Decimal(factor), Decimal(quantidade)), (Decimal(200), Decimal(200)))
        self.assertEqual((marca, status), ("cassini", "com_marca"))
        self.assertEqual(categoria, CATEGORY_ID)

        with self.conn.cursor() as cur:
            cur.execute("SELECT attribute, value_text, value_boolean FROM product_attributes "
                        " WHERE product_id = %s ORDER BY attribute", (resultado["product_id"],))
            eixos = cur.fetchall()
        self.assertEqual(eixos, [("product_type", "biscoito", None), ("variant", "salgado", None)])

        self.assertEqual(self._request_status(request)[0], "APPROVED")
        estado, produto, apresentacao = self._line_state(line)
        self.assertEqual(estado, "CONFIRMED")
        self.assertEqual(produto, resultado["product_id"])
        self.assertEqual(apresentacao, resultado["presentation_id"])

    def test_boolean_axis_is_written_as_boolean(self):
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)
        curadoria = _curation(nome="biscoito integral sem lactose",
                              eixos={"product_type": "biscoito", "lactose_free": "false"})
        resultado = apply_product_request(self.conn, request, curadoria, actor_user_id=USER_ID)
        with self.conn.cursor() as cur:
            cur.execute("SELECT attribute, value_boolean, value_text FROM product_attributes "
                        " WHERE product_id = %s ORDER BY attribute", (resultado["product_id"],))
            linhas = cur.fetchall()
        self.assertIn(("lactose_free", False, None), linhas)

    def test_duplicate_product_is_refused_before_writing(self):
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)
        curadoria = _curation(nome="PRODUTO QUE JA EXISTE", marca=None)

        with self.assertRaises(ValueError) as ctx:
            apply_product_request(self.conn, request, curadoria, actor_user_id=USER_ID)
        self.assertIn("produto ja existe", str(ctx.exception))
        # Nada foi escrito: o pedido continua aberto e a linha segue NO_MATCH.
        self.assertEqual(self._request_status(request)[0], "OPEN")
        self.assertEqual(self._line_state(line)[0], "NO_MATCH")

    def test_axis_the_category_does_not_declare_is_refused(self):
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)
        curadoria = _curation(eixos={"product_type": "biscoito", "fat_content": "integral"})
        with self.assertRaises(ValueError) as ctx:
            apply_product_request(self.conn, request, curadoria, actor_user_id=USER_ID)
        self.assertIn("nao declarados", str(ctx.exception))
        self.assertEqual(self._request_status(request)[0], "OPEN")

    def test_consolidated_receipt_is_not_relinked_by_default(self):
        receipt = self._receipt(status="DONE")
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)
        resultado = apply_product_request(self.conn, request, _curation(), actor_user_id=USER_ID)
        self.assertFalse(resultado["relinked"])
        self.assertIn("NAO religada", resultado["note"])
        self.assertEqual(self._line_state(line)[0], "NO_MATCH")
        # O produto existe: a criação nunca fica pela metade.
        with self.conn.cursor() as cur:
            cur.execute("SELECT 1 FROM presentations WHERE product_id = %s",
                        (resultado["product_id"],))
            self.assertIsNotNone(cur.fetchone())

    def test_update_rewrites_name_brand_axes_and_measure(self):
        """Editar é reescrever os cinco campos — não só o nome."""
        from services.catalog_curation import update_product_curation

        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)
        criado = apply_product_request(self.conn, request, _curation(), actor_user_id=USER_ID)

        atualizado = update_product_curation(
            self.conn, criado["product_id"],
            _curation(nome="cobertura de chocolate garoto ao leite 500 g", marca="GAROTO",
                      eixos={"product_type": "cobertura de chocolate", "lactose_free": "true"},
                      apresentacao={"sale_unit": "UN", "content_kind": "FIXED",
                                    "content_quantity": "500", "content_unit": "G",
                                    "multipack_quantity": None}),
            actor_user_id=USER_ID,
        )
        self.assertEqual(atualizado["name"], "cobertura de chocolate garoto ao leite 500 g")
        self.assertEqual(atualizado["brand"], "garoto")

        with self.conn.cursor() as cur:
            cur.execute("SELECT name, brand, brand_status, base_unit FROM products WHERE id = %s",
                        (criado["product_id"],))
            nome, marca, status, base = cur.fetchone()
            cur.execute("SELECT factor_base, content_quantity, content_unit::text "
                        "  FROM presentations WHERE product_id = %s", (criado["product_id"],))
            fator, qtd, unidade = cur.fetchone()
            cur.execute("SELECT attribute, coalesce(value_text, value_boolean::text) "
                        "  FROM product_attributes WHERE product_id = %s ORDER BY attribute",
                        (criado["product_id"],))
            eixos = cur.fetchall()
        self.assertEqual((nome, marca, status, base),
                         ("cobertura de chocolate garoto ao leite 500 g", "garoto", "com_marca", "G"))
        self.assertEqual((float(fator), float(qtd), unidade), (500.0, 500.0, "G"))
        # os eixos antigos foram substituídos, não somados
        self.assertEqual(eixos, [("lactose_free", "true"),
                                 ("product_type", "cobertura de chocolate")])

    def test_axis_values_are_lowercase_on_write(self):
        """`Bala` e `bala` não podem virar duas famílias."""
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)
        resultado = apply_product_request(
            self.conn, request,
            _curation(eixos={"product_type": "Biscoito", "variant": "SALGADO"}),
            actor_user_id=USER_ID)
        with self.conn.cursor() as cur:
            cur.execute("SELECT attribute, value_text FROM product_attributes "
                        " WHERE product_id = %s ORDER BY attribute", (resultado["product_id"],))
            self.assertEqual(cur.fetchall(),
                             [("product_type", "biscoito"), ("variant", "salgado")])

    def test_brand_is_stored_lowercase_even_when_typed_mixed(self):
        """`Cassini` e `cassini` viram a mesma string no banco."""
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("UPDATE products SET brand = 'Cassini' WHERE id = %s", (OTHER_PRODUCT,))
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)
        resultado = apply_product_request(
            self.conn, request,
            _curation(nome="biscoito cassini marca teste", marca="cassini"),
            actor_user_id=USER_ID)
        with self.conn.cursor() as cur:
            cur.execute("SELECT brand FROM products WHERE id = %s", (resultado["product_id"],))
            self.assertEqual(cur.fetchone()[0], "cassini")
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("UPDATE products SET brand = NULL WHERE id = %s", (OTHER_PRODUCT,))

    def test_apply_works_with_the_api_cursor_factory(self):
        """A rota real conecta com `RealDictCursor`; `row[0]` ali é `KeyError: 0`.

        Este teste existe porque a suíte passou inteira com o cursor de tuplas e
        a primeira curadoria de verdade na tela devolveu 500 no fio. Simular a
        fábrica da API é o único arranjo em que o defeito aparece no teste.
        """
        from psycopg2.extras import RealDictCursor

        api_conn = psycopg2.connect(self.dsn, cursor_factory=RealDictCursor)
        self.addCleanup(api_conn.close)
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)
        # O conteúdo tem de casar com a medida que o cupom declara (200 G na
        # descrição): apresentação de 100 G é recusada pelo próprio domínio, e
        # aqui o alvo do teste é o cursor, não a medida.
        curadoria = _curation()
        resultado = apply_product_request(api_conn, request, curadoria, actor_user_id=USER_ID)
        self.assertTrue(resultado["relinked"], resultado["note"])
        self.assertEqual(self._line_state(line)[0], "CONFIRMED")

    # -- recusar e vincular --------------------------------------------------

    def test_reject_closes_the_request_without_touching_the_line(self):
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)
        reject_request(self.conn, request, actor_user_id=USER_ID, note="nao e produto de mercado")
        status, reviewer, note = self._request_status(request)
        self.assertEqual((status, reviewer), ("REJECTED", USER_ID))
        self.assertIn("nao e produto de mercado", note)
        self.assertEqual(self._line_state(line)[0], "NO_MATCH")

    def test_link_existing_requires_the_pair_to_belong_together(self):
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)
        outro_produto = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("INSERT INTO products (id, name, category_id, base_unit) "
                            "VALUES (%s, 'PRODUTO SEM APRESENTACAO', %s, 'UN')",
                            (outro_produto, CATEGORY_ID))
        try:
            with self.assertRaises(ValueError):
                link_existing_product(self.conn, request, product_id=outro_produto,
                                      presentation_id=OTHER_PRESENTATION, actor_user_id=USER_ID)
            self.assertEqual(self._request_status(request)[0], "OPEN")
        finally:
            with self.conn:
                with self.conn.cursor() as cur:
                    cur.execute("DELETE FROM products WHERE id = %s", (outro_produto,))

    def test_link_existing_relinks_the_original_line(self):
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)
        resultado = link_existing_product(
            self.conn, request, product_id=OTHER_PRODUCT,
            presentation_id=OTHER_PRESENTATION, actor_user_id=USER_ID,
        )
        self.assertTrue(resultado["relinked"])
        estado, produto, apresentacao = self._line_state(line)
        self.assertEqual((estado, produto, apresentacao),
                         ("CONFIRMED", OTHER_PRODUCT, OTHER_PRESENTATION))
        self.assertEqual(self._request_status(request)[0], "APPROVED")

    # -- leitura -------------------------------------------------------------

    def test_open_requests_carry_the_line_context(self):
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)
        pedidos = open_requests(self.conn)
        encontrado = next(p for p in pedidos if p["request_id"] == request)
        self.assertEqual(encontrado["raw_name"], "BISC SALG CASSINI 200G")
        self.assertEqual(encontrado["store_name"], "Synthetic Curadoria")
        self.assertEqual(encontrado["line_no"], 1)
        self.assertEqual(encontrado["review_state"], "NO_MATCH")
        self.assertEqual(encontrado["receipt_status"], "IN_REVIEW")
        # Nenhum dado pessoal sai na leitura da fila.
        self.assertNotIn("requested_by_email", encontrado)


if __name__ == "__main__":
    unittest.main()

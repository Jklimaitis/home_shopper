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
    decided_requests,
    link_existing_product,
    list_categories,
    open_requests,
    reject_request,
    rename_product,
    update_product_curation,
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
                            "'biscoito cassini marca teste', 'pipoca yoki 100g natural sem sal', "
                            "'cobertura de chocolate garoto ao leite 500 g', "
                            "'biscoito cassini renomeado 200 g', 'produto com preco consolidado', "
                            "'produto com duas apresentacoes', 'produto sem apresentacao', "
                            "'biscoito variavel por peso')")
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

    def _request(self, receipt_id, line_id, name="BISC SALG CASSINI 200G", kind="PRODUCT"):
        req = str(uuid.uuid4())
        payload = {
            "name": name,
            "sale_unit": "UN",
            "store_name": "Synthetic Curadoria",
            "staging_receipt_id": receipt_id,
        }
        # Pedido sem linha de origem é caso real (a curadoria às vezes só quer o
        # produto no catálogo): a chave simplesmente não existe no payload.
        if line_id is not None:
            payload["staging_line_id"] = line_id
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO catalog_write_requests (id, requested_by, requested_by_email, "
                    "  kind, payload, status) VALUES (%s, %s, %s, %s, %s::jsonb, 'OPEN')",
                    (req, USER_ID, "curador@example.invalid", kind,
                     psycopg2.extras.Json(payload)),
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

    # -- tela de admin: categorias, decisões e correção ------------------------

    def test_list_categories_returns_declared_axes_and_existing_values(self):
        """O formulário não inventa: o que a categoria não declara não é oferecido,
        e o valor já usado no catálogo é sugerido em vez de redigitado."""
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)
        apply_product_request(self.conn, request, _curation(), actor_user_id=USER_ID)

        categorias = {c["name"]: c for c in list_categories(self.conn)}
        eixos = {e["attribute"]: e for e in categorias["Sintetica Curadoria"]["eixos"]}
        self.assertEqual(sorted(eixos), ["lactose_free", "product_type", "variant"])
        self.assertEqual(eixos["lactose_free"]["kind"], "BOOLEAN")
        self.assertEqual(eixos["product_type"]["kind"], "TEXT")
        self.assertIn("biscoito", eixos["product_type"]["valores"])

    def test_category_without_declared_axes_still_appears(self):
        """Categoria crua (sem eixo) não pode sumir da lista do formulário."""
        vazia = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("INSERT INTO categories (id, name) VALUES (%s, 'Sintetica Sem Eixo')",
                            (vazia,))
        try:
            categorias = {c["id"]: c for c in list_categories(self.conn)}
            self.assertEqual(categorias[vazia]["eixos"], [])
        finally:
            with self.conn:
                with self.conn.cursor() as cur:
                    cur.execute("DELETE FROM categories WHERE id = %s", (vazia,))

    def test_decided_requests_show_the_product_that_stayed(self):
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)
        criado = apply_product_request(self.conn, request, _curation(), actor_user_id=USER_ID)

        decididos = decided_requests(self.conn, receipt)
        alvo = next(d for d in decididos if d["request_id"] == request)
        self.assertEqual(alvo["status"], "APPROVED")
        self.assertEqual(alvo["product_id"], criado["product_id"])
        self.assertEqual(alvo["product_name"], "biscoito salgado cassini 200 g")
        self.assertEqual(alvo["base_unit"], "G")
        self.assertEqual(alvo["line_no"], 1)
        self.assertIn("product_type=biscoito", alvo["eixos"])
        # A lista é por nota: outra nota não devolve nada.
        self.assertEqual(decided_requests(self.conn, str(uuid.uuid4())), [])

    def test_rename_product_changes_name_and_brand_but_not_the_measure(self):
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)
        criado = apply_product_request(self.conn, request, _curation(), actor_user_id=USER_ID)

        resultado = rename_product(self.conn, criado["product_id"],
                                   nome="Biscoito Cassini Renomeado 200G", marca="CASSINI",
                                   actor_user_id=USER_ID)
        self.assertEqual(resultado["name"], "biscoito cassini renomeado 200 g")
        self.assertEqual(resultado["brand"], "cassini")
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT p.brand_status, p.base_unit, pr.factor_base, pr.content_quantity, "
                "       (SELECT count(*) FROM product_attributes pa WHERE pa.product_id = p.id) "
                "  FROM products p JOIN presentations pr ON pr.product_id = p.id "
                " WHERE p.id = %s", (criado["product_id"],))
            status, base, fator, quantidade, eixos = cur.fetchone()
        self.assertEqual((status, base, float(fator), float(quantidade), eixos),
                         ("com_marca", "G", 200.0, 200.0, 2))

    def test_rename_product_refuses_blank_name_unknown_product_and_duplicate(self):
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)
        criado = apply_product_request(self.conn, request, _curation(), actor_user_id=USER_ID)

        with self.assertRaises(ValueError) as ctx:
            rename_product(self.conn, criado["product_id"], nome="   ", marca=None,
                           actor_user_id=USER_ID)
        self.assertIn("nome canonico obrigatorio", str(ctx.exception))

        with self.assertRaises(ValueError) as ctx:
            rename_product(self.conn, str(uuid.uuid4()), nome="qualquer nome", marca=None,
                           actor_user_id=USER_ID)
        self.assertIn("produto nao encontrado", str(ctx.exception))

        with self.assertRaises(ValueError) as ctx:
            rename_product(self.conn, criado["product_id"], nome="PRODUTO QUE JA EXISTE",
                           marca=None, actor_user_id=USER_ID)
        self.assertIn("ja existe produto", str(ctx.exception))

        with self.conn.cursor() as cur:
            cur.execute("SELECT name FROM products WHERE id = %s", (criado["product_id"],))
            self.assertEqual(cur.fetchone()[0], "biscoito salgado cassini 200 g")

    def test_update_refuses_measure_change_when_price_is_already_consolidated(self):
        """`base_price` não é recalculado por UPDATE: mudar a medida com preço
        gravado deixaria o histórico mentindo."""
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)
        criado = apply_product_request(self.conn, request, _curation(), actor_user_id=USER_ID)

        note = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                # `purchase_notes` é auditada: o trigger exige a identidade local.
                cur.execute("SELECT set_config('app.user_id', %s, true)", (USER_ID,))
                cur.execute(
                    "INSERT INTO purchase_notes (id, user_id, store_id, staging_receipt_id, "
                    "  purchase_date, amount_paid) VALUES (%s, %s, %s, %s, '2026-10-01', 7.90)",
                    (note, USER_ID, STORE_ID, receipt),
                )
                cur.execute(
                    "INSERT INTO line_items (note_id, product_id, presentation_id, line_no, "
                    "  unit_price, quantity, discount_line, line_total) "
                    "VALUES (%s, %s, %s, 1, 7.90, 1, 0, 7.90)",
                    (note, criado["product_id"], criado["presentation_id"]),
                )
        try:
            with self.assertRaises(ValueError) as ctx:
                update_product_curation(self.conn, criado["product_id"], _curation(),
                                        actor_user_id=USER_ID)
            self.assertIn("recomputar base_price", str(ctx.exception))
        finally:
            with self.conn:
                with self.conn.cursor() as cur:
                    cur.execute("SELECT set_config('app.user_id', %s, true)", (USER_ID,))
                    cur.execute("DELETE FROM purchase_notes WHERE id = %s", (note,))

    def test_update_refuses_a_product_with_more_than_one_presentation(self):
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)
        criado = apply_product_request(self.conn, request, _curation(), actor_user_id=USER_ID)
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO presentations (product_id, factor_base, content_kind, "
                    "  content_quantity, content_unit, sale_unit_recognized) "
                    "VALUES (%s, 100, 'FIXED', 100, 'G', 'UN')", (criado["product_id"],))
        try:
            with self.assertRaises(ValueError) as ctx:
                update_product_curation(self.conn, criado["product_id"], _curation(),
                                        actor_user_id=USER_ID)
            self.assertIn("2 apresentacoes", str(ctx.exception))
        finally:
            with self.conn:
                with self.conn.cursor() as cur:
                    cur.execute("DELETE FROM presentations WHERE product_id = %s "
                                "  AND content_quantity = 100", (criado["product_id"],))

    def test_update_creates_the_presentation_when_the_product_has_none(self):
        produto = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("INSERT INTO products (id, name, category_id, base_unit) "
                            "VALUES (%s, 'produto sem apresentacao', %s, 'UN')",
                            (produto, CATEGORY_ID))
        resultado = update_product_curation(
            self.conn, produto,
            _curation(nome="produto sem apresentacao",
                      apresentacao={"sale_unit": "UN", "content_kind": "FIXED",
                                    "content_quantity": "200", "content_unit": "G",
                                    "multipack_quantity": None}),
            actor_user_id=USER_ID,
        )
        self.assertEqual(resultado["name"], "produto sem apresentacao")
        with self.conn.cursor() as cur:
            cur.execute("SELECT base_unit FROM products WHERE id = %s", (produto,))
            base = cur.fetchone()[0]
            cur.execute("SELECT factor_base, content_quantity, content_unit::text "
                        "  FROM presentations WHERE product_id = %s", (produto,))
            fator, quantidade, unidade = cur.fetchone()
        self.assertEqual((base, float(fator), float(quantidade), unidade),
                         ("G", 200.0, 200.0, "G"))

    def test_update_refuses_an_unknown_product(self):
        with self.assertRaises(ValueError) as ctx:
            update_product_curation(self.conn, str(uuid.uuid4()), _curation(),
                                    actor_user_id=USER_ID)
        self.assertIn("produto nao encontrado", str(ctx.exception))

    # -- validação antes da escrita -------------------------------------------

    def test_presentation_rules_are_refused_before_any_write(self):
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)
        base = {"sale_unit": "UN", "content_kind": "FIXED", "content_quantity": "200",
                "content_unit": "G", "multipack_quantity": None}
        casos = (
            ({"sale_unit": "XPTO"}, "unidade de venda nao reconhecida"),
            ({"content_kind": "APROXIMADO"}, "tipo de conteudo invalido"),
            ({"content_quantity": None}, "exige content_quantity"),
            ({"content_quantity": "0"}, "precisa ser positivo"),
            ({"content_unit": "L"}, "unidade de conteudo invalida"),
            ({"multipack_quantity": 1}, "multipack_quantity precisa ser maior que 1"),
        )
        for override, esperado in casos:
            with self.subTest(esperado=esperado):
                with self.assertRaises(ValueError) as ctx:
                    apply_product_request(self.conn, request,
                                          _curation(apresentacao={**base, **override}),
                                          actor_user_id=USER_ID)
                self.assertIn(esperado, str(ctx.exception))
        self.assertEqual(self._request_status(request)[0], "OPEN")

    def test_missing_name_or_unknown_category_is_refused(self):
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)

        with self.assertRaises(ValueError) as ctx:
            apply_product_request(self.conn, request, _curation(nome="   "), actor_user_id=USER_ID)
        self.assertIn("nome canonico obrigatorio", str(ctx.exception))

        with self.assertRaises(ValueError) as ctx:
            apply_product_request(self.conn, request, _curation(categoria="  "),
                                  actor_user_id=USER_ID)
        self.assertIn("categoria obrigatoria", str(ctx.exception))

        with self.assertRaises(ValueError) as ctx:
            apply_product_request(self.conn, request,
                                  _curation(categoria="Categoria Que Nao Existe"),
                                  actor_user_id=USER_ID)
        self.assertIn("categoria inexistente", str(ctx.exception))
        self.assertEqual(self._request_status(request)[0], "OPEN")

    def test_variable_content_has_no_quantity_and_is_measured_in_units(self):
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)
        resultado = apply_product_request(
            self.conn, request,
            _curation(nome="biscoito variavel por peso",
                      apresentacao={"sale_unit": "KG", "content_kind": "VARIABLE",
                                    "content_quantity": "999", "content_unit": "G",
                                    "multipack_quantity": None}),
            actor_user_id=USER_ID,
        )
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT p.base_unit, pr.factor_base, pr.content_quantity, "
                "       pr.content_unit::text, pr.sale_unit_recognized::text "
                "  FROM products p JOIN presentations pr ON pr.product_id = p.id "
                " WHERE p.id = %s", (resultado["product_id"],))
            base, fator, quantidade, unidade, venda = cur.fetchone()
        self.assertEqual((base, float(fator), quantidade, unidade, venda),
                         ("UN", 1.0, None, None, "KG"))

    def test_apply_refuses_a_request_of_another_kind(self):
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line, kind="SYNONYM")

        with self.assertRaises(ValueError) as ctx:
            apply_product_request(self.conn, request, _curation(), actor_user_id=USER_ID)
        self.assertIn("nao e criacao de produto", str(ctx.exception))

        with self.assertRaises(ValueError) as ctx:
            link_existing_product(self.conn, request, product_id=OTHER_PRODUCT,
                                  presentation_id=OTHER_PRESENTATION, actor_user_id=USER_ID)
        self.assertIn("nao e criacao de produto", str(ctx.exception))
        self.assertEqual(self._request_status(request)[0], "OPEN")

    def test_apply_refuses_an_already_decided_request(self):
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)
        apply_product_request(self.conn, request, _curation(), actor_user_id=USER_ID)

        with self.assertRaises(ValueError) as ctx:
            apply_product_request(self.conn, request,
                                  _curation(nome="outro biscoito qualquer 200 g"),
                                  actor_user_id=USER_ID)
        self.assertIn("pedido ja decidido", str(ctx.exception))

    def test_apply_refuses_an_unknown_request(self):
        with self.assertRaises(ValueError) as ctx:
            apply_product_request(self.conn, str(uuid.uuid4()), _curation(),
                                  actor_user_id=USER_ID)
        self.assertIn("pedido de catalogo nao encontrado", str(ctx.exception))

    def test_rename_and_update_refuse_a_product_already_merged(self):
        """Produto fundido (`merged_into`) nao se edita: o product_merge tambem recusa."""
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)
        criado = apply_product_request(self.conn, request, _curation(), actor_user_id=USER_ID)
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("UPDATE products SET merged_into = %s, merged_at = now() "
                            " WHERE id = %s", (OTHER_PRODUCT, criado["product_id"]))

        with self.assertRaises(ValueError) as ctx:
            rename_product(self.conn, criado["product_id"], nome="novo nome qualquer",
                           marca=None, actor_user_id=USER_ID)
        self.assertIn("produto ja fundido", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            update_product_curation(self.conn, criado["product_id"],
                                    _curation(nome="outro nome qualquer 200 g"),
                                    actor_user_id=USER_ID)
        self.assertIn("produto ja fundido", str(ctx.exception))
        with self.conn.cursor() as cur:
            cur.execute("SELECT name FROM products WHERE id = %s", (criado["product_id"],))
            self.assertEqual(cur.fetchone()[0], "biscoito salgado cassini 200 g")

    def test_request_without_origin_line_creates_the_product_and_says_so(self):
        receipt = self._receipt()
        request = self._request(receipt, None)
        resultado = apply_product_request(self.conn, request, _curation(), actor_user_id=USER_ID)
        self.assertFalse(resultado["relinked"])
        self.assertIn("pedido sem linha de origem", resultado["note"])

    def test_request_pointing_to_a_vanished_line_still_creates_the_product(self):
        receipt = self._receipt()
        request = self._request(receipt, str(uuid.uuid4()))
        resultado = apply_product_request(self.conn, request, _curation(), actor_user_id=USER_ID)
        self.assertFalse(resultado["relinked"])
        self.assertIn("linha de origem nao existe mais", resultado["note"])

    def test_link_existing_refuses_a_request_already_decided(self):
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)
        link_existing_product(self.conn, request, product_id=OTHER_PRODUCT,
                              presentation_id=OTHER_PRESENTATION, actor_user_id=USER_ID)

        with self.assertRaises(ValueError) as ctx:
            link_existing_product(self.conn, request, product_id=OTHER_PRODUCT,
                                  presentation_id=OTHER_PRESENTATION, actor_user_id=USER_ID)
        self.assertIn("pedido ja decidido", str(ctx.exception))

    def test_reject_requires_a_reason_and_an_open_request(self):
        receipt = self._receipt()
        line = self._no_match_line(receipt)
        request = self._request(receipt, line)

        with self.assertRaises(ValueError) as ctx:
            reject_request(self.conn, request, actor_user_id=USER_ID, note="   ")
        self.assertIn("motivo da recusa", str(ctx.exception))

        reject_request(self.conn, request, actor_user_id=USER_ID, note="duplicado")
        with self.assertRaises(ValueError) as ctx:
            reject_request(self.conn, request, actor_user_id=USER_ID, note="de novo")
        self.assertIn("pedido ja decidido", str(ctx.exception))
        self.assertEqual(self._line_state(line)[0], "NO_MATCH")


class IdQueNaoEUuidTests(unittest.TestCase):
    """Id de path que nao e UUID e "nao encontrado", nao `InvalidTextRepresentation` (500).

    Sem banco: a recusa tem de vir ANTES de qualquer SQL, entao cursor e
    conexao falsos que explodem se tocados.
    """

    class Intocavel:
        def __getattr__(self, nome):
            raise AssertionError(f"tocou no banco ({nome}) com id invalido")

    def test_request_row_refuses_a_non_uuid_before_the_query(self):
        from services.catalog_curation import _request_row

        with self.assertRaises(ValueError) as ctx:
            _request_row(self.Intocavel(), "nao-e-uuid")
        self.assertIn("pedido de catalogo nao encontrado", str(ctx.exception))

    def test_rename_product_refuses_a_non_uuid_before_the_query(self):
        with self.assertRaises(ValueError) as ctx:
            rename_product(self.Intocavel(), "'; drop table products;--", nome="nome valido",
                           marca=None, actor_user_id=USER_ID)
        self.assertIn("produto nao encontrado", str(ctx.exception))

    def test_update_product_curation_refuses_a_non_uuid_before_the_query(self):
        with self.assertRaises(ValueError) as ctx:
            update_product_curation(self.Intocavel(), "123", _curation(),
                                    actor_user_id=USER_ID)
        self.assertIn("produto nao encontrado", str(ctx.exception))

    def test_a_real_uuid_is_accepted_by_request_row(self):
        from services.catalog_curation import _request_row

        class Cursor:
            consultas = []

            def execute(self, sql, params):
                self.consultas.append(params)

            def fetchone(self):
                return None

        alvo = str(uuid.uuid4())
        with self.assertRaises(ValueError):
            _request_row(Cursor(), alvo.upper())
        self.assertEqual(Cursor.consultas, [(alvo,)])


class CloseRequestGuardTests(unittest.TestCase):
    """A decisão pode ser tomada por outra pessoa entre a leitura e a escrita.

    `_request_row` leu `OPEN` com `FOR UPDATE`; se mesmo assim o UPDATE não
    fechar nenhuma linha, nada foi escrito e o chamador precisa saber — o
    contrário seria criar o produto e deixar o pedido aberto para outra pessoa
    decidir de novo. Cursor falso porque o caso é a corrida, não o SQL.
    """

    def test_close_request_refuses_when_the_update_touches_no_row(self):
        from services.catalog_curation import _close_request

        class CursorQueNaoFecha:
            rowcount = 0

            def execute(self, *args, **kwargs):
                return None

        with self.assertRaises(ValueError) as ctx:
            _close_request(CursorQueNaoFecha(), "req", USER_ID, "nota")
        self.assertIn("pedido nao estava aberto", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()

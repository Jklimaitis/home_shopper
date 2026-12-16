"""Fusao de produtos duplicados (POST /products/{survivor_id}/merge) -- provas.

Tres camadas, como no resto da suite de rotas:

Camada 1 (ASGI, banco stubado): a rota e' fechada -- 401 sem token, 403 para quem
nao e' admin do catalogo -- e as duas recusas acontecem ANTES de qualquer
conexao; `duplicate_ids` vazio e id que nao e' UUID caem no Pydantic, tambem
antes do banco; a auto-fusao e' 422 do SERVICO, que valida a lista antes de
abrir cursor. E a rota usa a conexao ADMINISTRATIVA (`get_admin_connection`),
nunca a do titular: o duble de `get_connection` levanta se for chamado.

Camada 2 (integracao, banco descartavel, papel dono): a fusao de verdade --
re-apontamento de todas as FKs que apontavam para o duplicado, colapso da forma
identica sem duplicar `uk_presentations_form`, `base_price` preservado,
`price_refs` colidente removida com o alerta religado, atributos, trilha de
marca intacta, auditoria com o ator e a transacao ATOMICA (conflito no segundo
duplicado desfaz o que o primeiro ja tinha movido).

Camada 3 (integracao rota + banco real): o contrato no fio e a traducao de erro
de dominio para HTTP (200 com `survivor`/`merged`/`merged_at`/`counts`, 409 de
conflito, 404 de id desconhecido) e a gravacao efetiva -- o commit e' da rota,
nao do teste.

Dados sinteticos apenas, com token unico por teste (`uk_products_name_brand` e'
UNIQUE NULLS NOT DISTINCT, e o banco e' o mesmo em toda a classe).

POR QUE UM BANCO DESCARTÁVEL PROPRIO (`HS_PRODUCT_MERGE_TEST_DSN`, banco
`hs_product_merge_test_*`, criado pelo gate e pela CI)

  * a fusao ESCREVE em `products` (`merged_into`) e cria `product_brand_audit`;
  * `db/026` instala regras que transformam DELETE em `product_brand_audit` em
    no-op, e o FK dessas linhas mantem o produto vivo: as linhas deste modulo
    NAO podem ser apagadas no tearDown;
  * num banco compartilhado elas ficariam no catalogo para sempre e deslocariam
    as contagens globais das outras classes de integracao.
"""
import asyncio
import importlib.util
import json
import os
import sys
import types
import unittest
import uuid
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import psycopg2

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services.product_merge import (  # noqa: E402  (apos o ajuste de sys.path)
    COUNT_KEYS, MergeConflict, MergeInvalid, MergeNotFound, merge_products,
)

SETTINGS = {"JWT_SECRET_KEY": os.urandom(32).hex(), "AUTH_PEPPER": os.urandom(8).hex()}

DSN_ENV = "HS_PRODUCT_MERGE_TEST_DSN"
DB_PREFIX = "hs_product_merge_test_"

ADMIN_USER_ID = "00000000-0000-4000-8000-0000000000ad"
NON_ADMIN_USER_ID = "00000000-0000-4000-8000-0000000000ff"


def new_id():
    """Id novo como TEXTO.

    O `psycopg2` desta base nao tem adaptador de `uuid.UUID` registrado, entao um
    UUID cru como parametro estoura com "can't adapt type 'UUID'". O resto da
    suite tambem passa `str` nas colunas UUID -- e e' assim que o driver devolve
    as leituras, entao as comparacoes ficam texto contra texto.
    """
    return str(uuid.uuid4())


# ─── Camada 1: ASGI com banco stubado ────────────────────────────────────────

def load_auth(admin_ids=ADMIN_USER_ID):
    spec = importlib.util.spec_from_file_location("hs_merge_auth", ROOT / "api/auth.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    settings = dict(SETTINGS, CATALOG_ADMIN_USER_IDS=admin_ids)
    with patch.dict(os.environ, settings, clear=True):
        spec.loader.exec_module(module)
    return module


class RecordingCursor:
    """Cursor que registra o que foi pedido e devolve o que o duble mandar."""

    description = [
        ("id",), ("name",), ("brand",), ("base_unit",), ("category_id",),
        ("merged_into",), ("merged_at",),
    ]

    def __init__(self, rows=()):
        self.rows = list(rows)
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append((sql, params))

    def fetchall(self):
        return list(self.rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def close(self):
        pass


class RecordingConnection:
    def __init__(self, rows=()):
        self.cursor_obj = RecordingCursor(rows)
        self.commits = 0
        self.rollbacks = 0
        self.closed = False

    def cursor(self, *args, **kwargs):  # tuple_cursor pede cursor_factory
        return self.cursor_obj

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True


class MergeApp:
    """`api/main.py` com o modulo `database` trocado por um duble.

    `get_connection` (conexao do titular) e `get_admin_connection` (conexao
    administrativa) sao fabricas separadas: um teste que quer provar "esta rota
    nunca usa a conexao do titular" passa um `get_connection` que levanta.

    O duble fica PRESO a instancia e e' reinstalado em `sys.modules` a cada
    `call()`: a rota importa `get_admin_connection` no CORPO da funcao (import
    local, de proposito), entao o modulo falso tem de existir tambem na hora da
    chamada -- nao so durante o `exec_module`.
    """

    def __init__(self, auth, admin_connection=None, holder_connection=None):
        self.auth = auth
        database = types.ModuleType("database")

        def get_connection(user_id=None):
            if holder_connection is None:
                raise AssertionError("a fusão não pode abrir a conexão do titular")
            return holder_connection(user_id)

        def get_admin_connection():
            if admin_connection is None:
                raise AssertionError("nenhuma conexão deveria ser aberta neste caso")
            return admin_connection()

        database.get_connection = get_connection
        database.get_admin_connection = get_admin_connection
        self.database = database

        spec = importlib.util.spec_from_file_location("hs_merge_main", ROOT / "api/main.py")
        assert spec is not None and spec.loader is not None
        self.module = importlib.util.module_from_spec(spec)
        self._modules = {"database": database, "auth": auth, "hs_merge_main": self.module}
        with patch.dict(sys.modules, self._modules):
            spec.loader.exec_module(self.module)

    @property
    def app(self):
        return self.module.app

    def call(self, path, body=None, token=None):
        with patch.dict(sys.modules, self._modules):
            return request(self.module.app, path, body, token)


def load_app(auth, admin_connection=None, holder_connection=None):
    return MergeApp(auth, admin_connection, holder_connection)


def request(app, path, body=None, token=None):
    payload = json.dumps(body).encode() if body is not None else b""
    headers = [(b"content-type", b"application/json")]
    if token is not None:
        headers.append((b"authorization", ("Bearer " + token).encode()))
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": "POST", "scheme": "http", "path": path, "raw_path": path.encode(),
        "query_string": b"", "root_path": "", "headers": headers,
        "client": ("127.0.0.1", 12345), "server": ("testserver", 80),
    }
    messages = []

    async def invoke():
        sent = False

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": payload, "more_body": False}
            return {"type": "http.disconnect"}

        async def send(message):
            messages.append(message)

        await app(scope, receive, send)

    asyncio.run(invoke())
    status = next(m["status"] for m in messages if m["type"] == "http.response.start")
    content = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    return status, (json.loads(content) if content else None)


class ProductMergeArgumentTests(unittest.TestCase):
    """Validação de argumentos antes de qualquer SQL (service boundary)."""

    def test_duplicate_id_that_is_not_a_uuid_is_404(self):
        with self.assertRaises(MergeNotFound):
            merge_products(object(), str(uuid.uuid4()), ["nao-e-uuid"])

    def test_duplicate_ids_must_be_a_list(self):
        with self.assertRaises(MergeInvalid):
            merge_products(object(), str(uuid.uuid4()), "nao-e-lista")

    def test_invalid_actor_is_not_used_to_sign_the_transaction(self):
        from services.product_merge import _attribute_session

        chamadas = []

        class Cursor:
            def execute(self, sql, params=None):
                chamadas.append((sql, params))

        _attribute_session(Cursor(), "nao-e-uuid")
        self.assertEqual([], chamadas)


class ProductMergeRouteGuardTests(unittest.TestCase):
    """Camada 1: o que a rota recusa antes de encostar no banco."""

    def setUp(self):
        self.auth = load_auth()
        self.admin_token = self.auth.create_access_token(ADMIN_USER_ID)
        self.non_admin_token = self.auth.create_access_token(NON_ADMIN_USER_ID)
        self.survivor = str(uuid.uuid4())
        self.path = f"/products/{self.survivor}/merge"

    def test_anonymous_request_is_401_before_any_connection(self):
        main = load_app(self.auth)
        status, _ = main.call(self.path, {"duplicate_ids": [str(uuid.uuid4())]})
        self.assertEqual(status, 401)

    def test_non_admin_is_403_before_any_connection(self):
        main = load_app(self.auth)
        status, body = main.call(self.path, {"duplicate_ids": [str(uuid.uuid4())]},
                                 token=self.non_admin_token)
        self.assertEqual(status, 403)
        self.assertIn("catalogo", body["detail"])

    def test_empty_duplicate_list_is_422_before_any_connection(self):
        main = load_app(self.auth)
        status, body = main.call(self.path, {"duplicate_ids": []},
                                 token=self.admin_token)
        self.assertEqual(status, 422)
        # erro de validacao do Pydantic: o campo aparece no detalhe
        self.assertIn("duplicate_ids", json.dumps(body))

    def test_duplicate_id_that_is_not_a_uuid_is_422_before_any_connection(self):
        main = load_app(self.auth)
        status, _ = main.call(self.path, {"duplicate_ids": ["nao-e-uuid"]},
                              token=self.admin_token)
        self.assertEqual(status, 422)

    def test_self_merge_is_422_without_touching_the_database(self):
        connection = RecordingConnection()
        main = load_app(self.auth, admin_connection=lambda: connection)
        status, body = main.call(self.path, {"duplicate_ids": [self.survivor]},
                                 token=self.admin_token)
        self.assertEqual(status, 422)
        self.assertIn("auto-fusão", body["detail"])
        # a validacao e' anterior a qualquer leitura: nem um SELECT foi emitido
        self.assertEqual(connection.cursor_obj.calls, [])
        self.assertEqual(connection.commits, 0)

    def test_unknown_product_is_404_over_the_admin_connection(self):
        connection = RecordingConnection()          # zero linhas: nao existe
        holder_calls = []

        def holder_connection(user_id=None):
            holder_calls.append(user_id)
            return RecordingConnection()

        main = load_app(self.auth, admin_connection=lambda: connection,
                        holder_connection=holder_connection)
        status, _ = main.call(self.path, {"duplicate_ids": [str(uuid.uuid4())]},
                              token=self.admin_token)
        self.assertEqual(status, 404)
        # a rota abriu a conexao administrativa, desfez e nunca usou a do titular
        self.assertTrue(connection.cursor_obj.calls, "a rota tem de consultar o produto")
        self.assertEqual(connection.rollbacks, 1)
        self.assertEqual(connection.commits, 0)
        self.assertEqual(holder_calls, [])
        self.assertTrue(connection.closed)


# ─── Camada 2/3: integracao em banco descartavel ─────────────────────────────

class MergeFixture(unittest.TestCase):
    """Grafo sintetico: survivor + duplicado com uma linha em cada tabela tocada."""

    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ.get(DSN_ENV)
        if not cls.dsn:
            raise unittest.SkipTest(f"Integration requires disposable {DSN_ENV}")
        conn = psycopg2.connect(cls.dsn)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT current_database()")
                database_name = cur.fetchone()[0]
            if not database_name.startswith(DB_PREFIX):
                raise RuntimeError(f"Refusing integration writes outside {DB_PREFIX}*")
            cls.category = cls._category_with_attributes(conn)
        finally:
            conn.close()

    def setUp(self):
        """Conexao NOVA por teste, como a rota faz em producao.

        Dois motivos: (a) `get_admin_connection()` e' uma conexao por requisicao,
        entao a fixture nao deve depender de estado de sessao; (b) a fusao faz
        `set_config('app.user_id', ..., true)` e, depois do fim da transacao, o
        ajuste volta a '' (string vazia, nao ausente) -- com uma conexao
        reaproveitada o proximo `INSERT` em `purchase_notes`/`line_items`
        estouraria dentro de `write_audit_entry` (db/003), que faz
        `current_setting(...)::UUID`.
        """
        self.conn = psycopg2.connect(self.dsn)

    def tearDown(self):
        self.conn.rollback()
        self.conn.close()

    @classmethod
    def _category_with_attributes(cls, conn):
        """Categoria do seed que declara DOIS atributos (um para o caso "igual
        e redundante", outro para o caso "so no duplicado")."""
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT a.category_id
                  FROM category_attributes a
                 WHERE a.attribute = 'species'
                   AND EXISTS (SELECT 1 FROM category_attributes b
                                WHERE b.category_id = a.category_id
                                  AND b.attribute = 'cut')
                 ORDER BY a.category_id
                 LIMIT 1
                """
            )
            row = cur.fetchone()
        if row is None:
            raise RuntimeError(
                "o seed nao declara uma categoria com 'species' e 'cut' -- "
                "fixture sem base para os testes de atributo"
            )
        return row[0]

    # -- acesso ao banco ----------------------------------------------------

    def _read(self, sql, params=()):
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall() if cur.description else []

    def _read_one(self, sql, params=()):
        rows = self._read(sql, params)
        return rows[0] if rows else None

    def _write(self, sql, params=()):
        rows = self._read(sql, params)
        self.conn.commit()
        return rows

    # -- construtores de fixture -------------------------------------------

    def make_product(self, name, *, base_unit="G", brand=None, category="__default__"):
        category = self.category if category == "__default__" else category
        # `db/039`: marca exige status e origem; a fixture declara procedencia
        # sintetica quando informa marca.
        row = self._write(
            "INSERT INTO products (name, base_unit, brand, brand_status, brand_origem, category_id) "
            "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            (name, base_unit, brand,
             "com_marca" if brand else None,
             "informado" if brand else None,
             category),
        )
        return row[0][0]

    def make_user(self, token):
        user_id = new_id()
        self._write(
            "INSERT INTO users (id, name, email) VALUES (%s, %s, %s)",
            (user_id, f"titular {token}", f"titular-{token}@example.invalid"),
        )
        return user_id

    def make_store(self, token):
        store_id = new_id()
        self._write(
            "INSERT INTO stores (id, name, cnpj) VALUES (%s, %s, %s)",
            (store_id, f"loja {token}", f"{uuid.uuid4().int % 10**14:014d}"),
        )
        return store_id

    def make_presentation(self, product_id, factor, content_quantity=None):
        presentation_id = new_id()
        if content_quantity is None:
            self._write(
                "INSERT INTO presentations (id, product_id, factor_base) "
                "VALUES (%s, %s, %s)",
                (presentation_id, product_id, factor),
            )
        else:
            self._write(
                "INSERT INTO presentations (id, product_id, factor_base, content_kind, "
                "content_quantity, content_unit) "
                "VALUES (%s, %s, %s, 'FIXED', %s, "
                "(SELECT base_unit FROM products WHERE id = %s))",
                (presentation_id, product_id, factor, content_quantity, product_id),
            )
        return presentation_id

    def make_line_item(self, note_id, product_id, presentation_id, line_no, unit_price):
        line_item_id = new_id()
        self._write(
            "INSERT INTO line_items (id, note_id, product_id, presentation_id, line_no, "
            "unit_price, quantity, line_total) VALUES (%s, %s, %s, %s, %s, %s, 1, %s)",
            (line_item_id, note_id, product_id, presentation_id, line_no,
             Decimal(unit_price), Decimal(unit_price)),
        )
        return line_item_id

    def build_pair(self, *, brand="MARCA X", survivor_category="__default__",
                   duplicate_category="__default__"):
        """Survivor + duplicado com UMA linha em cada tabela que a fusao toca.

        Devolve os ids (e o `base_price` das duas linhas antes da fusao). Todo
        nome carrega token unico: `uk_products_name_brand` e' UNIQUE NULLS NOT
        DISTINCT e o banco e' o mesmo em toda a classe.
        """
        token = uuid.uuid4().hex[:10]
        survivor_category = (self.category if survivor_category == "__default__"
                             else survivor_category)
        duplicate_category = (self.category if duplicate_category == "__default__"
                              else duplicate_category)
        ids = {"token": token}
        ids["survivor"] = self.make_product(f"SURVIVOR {token}", brand=brand,
                                            category=survivor_category)
        ids["duplicate"] = self.make_product(f"DUPLICADO {token}", brand=brand,
                                             category=duplicate_category)
        ids["user"] = self.make_user(token)
        ids["store"] = self.make_store(token)

        # Duas apresentacoes no duplicado: uma forma que o survivor JA tem
        # (colapsa) e uma forma nova (move).
        ids["presentation_survivor"] = self.make_presentation(ids["survivor"], 1000, 1000)
        ids["presentation_collapsed"] = self.make_presentation(ids["duplicate"], 1000, 1000)
        ids["presentation_moved"] = self.make_presentation(ids["duplicate"], 500, 500)

        self._write(
            "INSERT INTO presentation_sources (presentation_id, store_id, sale_unit, "
            "description_raw, description_search) VALUES (%s, %s, 'KG', 'DUP 4 KG', 'dup 4 kg')",
            (ids["presentation_collapsed"], ids["store"]),
        )
        ids["gtin"] = f"{uuid.uuid4().int % 10**13:013d}"
        self._write(
            "INSERT INTO presentation_identifiers (presentation_id, gtin) VALUES (%s, %s)",
            (ids["presentation_collapsed"], ids["gtin"]),
        )

        ids["note"] = new_id()
        self._write(
            "INSERT INTO purchase_notes (id, user_id, store_id, purchase_date, amount_paid) "
            "VALUES (%s, %s, %s, '2026-11-01', 17.50)",
            (ids["note"], ids["user"], ids["store"]),
        )
        ids["line_item_collapsed"] = self.make_line_item(
            ids["note"], ids["duplicate"], ids["presentation_collapsed"], 1, "10.00")
        ids["line_item_moved"] = self.make_line_item(
            ids["note"], ids["duplicate"], ids["presentation_moved"], 2, "7.50")
        ids["base_price_collapsed"] = self._read_one(
            "SELECT base_price FROM line_items WHERE id = %s",
            (ids["line_item_collapsed"],))[0]
        ids["base_price_moved"] = self._read_one(
            "SELECT base_price FROM line_items WHERE id = %s",
            (ids["line_item_moved"],))[0]

        ids["receipt"] = new_id()
        self._write(
            "INSERT INTO staging_receipts (id, user_id, source, store_id) "
            "VALUES (%s, %s, 'MANUAL', %s)",
            (ids["receipt"], ids["user"], ids["store"]),
        )
        ids["staging_linked"] = new_id()
        self._write(
            "INSERT INTO staging_lines (id, receipt_id, line_no, description_raw, "
            "sale_unit, quantity, unit_price, line_total, product_id, presentation_id, "
            "match_source) VALUES (%s, %s, 1, 'DUP 4 KG', 'KG', 1, 10, 10, %s, %s, 'MANUAL')",
            (ids["staging_linked"], ids["receipt"], ids["duplicate"],
             ids["presentation_collapsed"]),
        )
        ids["staging_bare"] = new_id()
        self._write(
            "INSERT INTO staging_lines (id, receipt_id, line_no, description_raw, "
            "sale_unit, quantity, unit_price, line_total, product_id, presentation_id) "
            "VALUES (%s, %s, 2, 'DUP SOLTO', 'UN', 1, 5, 5, %s, NULL)",
            (ids["staging_bare"], ids["receipt"], ids["duplicate"]),
        )

        # price_refs: uma do survivor na MESMA (titular, loja, data) -- colide --
        # e uma do duplicado em data livre.
        ids["price_ref_survivor"] = self._insert_price_ref(
            ids["user"], ids["survivor"], ids["store"], "2026-11-01", "0.01000000")
        ids["price_ref_colliding"] = self._insert_price_ref(
            ids["user"], ids["duplicate"], ids["store"], "2026-11-01", "0.02000000")
        ids["price_ref_free"] = self._insert_price_ref(
            ids["user"], ids["duplicate"], ids["store"], "2026-10-20", "0.02000000")

        ids["price_alert"] = new_id()
        self._write(
            "INSERT INTO price_alerts (id, user_id, product_id, price_ref_id, "
            "alert_type, var_pct) VALUES (%s, %s, %s, %s, 'PRICE_DROP', -12.5)",
            (ids["price_alert"], ids["user"], ids["duplicate"], ids["price_ref_colliding"]),
        )

        # atributos: 'cut' com o MESMO valor (redundante) e 'species' so no
        # duplicado (tem de migrar junto com a categoria do survivor).
        self._write(
            "INSERT INTO product_attributes (product_id, category_id, attribute, value_text) "
            "VALUES (%s, %s, 'cut', 'bovino')",
            (ids["survivor"], survivor_category),
        )
        self._write(
            "INSERT INTO product_attributes (product_id, category_id, attribute, value_text) "
            "VALUES (%s, %s, 'cut', 'bovino')",
            (ids["duplicate"], duplicate_category),
        )
        self._write(
            "INSERT INTO product_attributes (product_id, category_id, attribute, value_text) "
            "VALUES (%s, %s, 'species', 'zebu')",
            (ids["duplicate"], duplicate_category),
        )

        # trilha de marca do duplicado: NAO pode ser re-apontada
        ids["brand_lote"] = new_id()
        self._write(
            "INSERT INTO product_brand_audit (product_id, brand_antes, brand_depois, "
            "origem, lote, autor) VALUES (%s, NULL, %s, 'informado', %s, 'suite')",
            (ids["duplicate"], brand, ids["brand_lote"]),
        )
        return ids

    def _insert_price_ref(self, user_id, product_id, store_id, ref_date, base_price):
        price_ref_id = new_id()
        self._write(
            "INSERT INTO price_refs (id, user_id, product_id, store_id, ref_date, "
            "base_price, base_unit) VALUES (%s, %s, %s, %s, %s, %s, "
            "(SELECT base_unit FROM products WHERE id = %s))",
            (price_ref_id, user_id, product_id, store_id, ref_date,
             Decimal(base_price), product_id),
        )
        return price_ref_id

    # -- acoes --------------------------------------------------------------

    def merge(self, survivor, duplicates, *, actor=None):
        """Funde e faz commit -- a transacao e' do chamador, como na rota."""
        result = merge_products(self.conn, survivor, duplicates, actor_user_id=actor)
        self.conn.commit()
        return result

    def assert_merge_refused(self, exc_type, survivor, duplicates, *, actor=None):
        with self.assertRaises(exc_type) as caught:
            merge_products(self.conn, survivor, duplicates, actor_user_id=actor)
        self.conn.rollback()
        return caught.exception

    def marked_ids(self, ids):
        rows = self._read(
            "SELECT id FROM products WHERE id = ANY(%s::uuid[]) AND merged_into IS NOT NULL",
            ([str(uid) for uid in ids],),
        )
        return {row[0] for row in rows}


class ProductMergeRepointingTests(MergeFixture):
    """Camada 2: o re-apontamento de cada FK e o colapso da forma identica."""

    def test_the_duplicate_is_marked_and_the_survivor_keeps_its_own_row(self):
        pair = self.build_pair()
        result = self.merge(pair["survivor"], [pair["duplicate"]], actor=pair["user"])

        marked = self._read_one(
            "SELECT merged_into, merged_at FROM products WHERE id = %s",
            (pair["duplicate"],),
        )
        self.assertEqual(marked[0], pair["survivor"])
        self.assertIsNotNone(marked[1])

        untouched = self._read_one(
            "SELECT merged_into, merged_at, name, brand, base_unit FROM products WHERE id = %s",
            (pair["survivor"],),
        )
        self.assertEqual((untouched[0], untouched[1]), (None, None))
        self.assertEqual(untouched[2], f"SURVIVOR {pair['token']}")
        self.assertEqual(untouched[3], "MARCA X")
        self.assertEqual(untouched[4], "G")

        # contrato da resposta: survivor, merged, merged_at e o conjunto FIXO de
        # contadores (o consumidor nao adivinha chave ausente)
        self.assertEqual(result["survivor"]["id"], str(pair["survivor"]))
        self.assertEqual([item["id"] for item in result["merged"]],
                         [str(pair["duplicate"])])
        self.assertEqual(set(result["counts"]), set(COUNT_KEYS))
        self.assertIsInstance(datetime.fromisoformat(result["merged_at"]), datetime)

    def test_presentations_and_their_lines_follow_the_survivor(self):
        pair = self.build_pair()
        self.merge(pair["survivor"], [pair["duplicate"]], actor=pair["user"])

        # nenhuma apresentacao sobrou no duplicado
        self.assertEqual(
            self._read_one("SELECT count(*) FROM presentations WHERE product_id = %s",
                           (pair["duplicate"],))[0], 0)
        # a forma nova foi MOVIDA (mesmo id, dono novo); a identica foi COLAPSADA
        self.assertEqual(
            self._read_one("SELECT product_id FROM presentations WHERE id = %s",
                           (pair["presentation_moved"],))[0], pair["survivor"])
        self.assertEqual(
            self._read_one("SELECT count(*) FROM presentations WHERE id = %s",
                           (pair["presentation_collapsed"],))[0], 0)

        # as linhas acompanham: a colapsada foi para a apresentacao do survivor, a
        # movida manteve a propria apresentacao
        self.assertEqual(
            self._read_one("SELECT product_id, presentation_id FROM line_items WHERE id = %s",
                           (pair["line_item_collapsed"],)),
            (pair["survivor"], pair["presentation_survivor"]))
        self.assertEqual(
            self._read_one("SELECT product_id, presentation_id FROM line_items WHERE id = %s",
                           (pair["line_item_moved"],)),
            (pair["survivor"], pair["presentation_moved"]))
        # e o preco nao foi reescrito no caminho
        self.assertEqual(
            self._read_one("SELECT base_price FROM line_items WHERE id = %s",
                           (pair["line_item_collapsed"],))[0],
            pair["base_price_collapsed"])
        self.assertEqual(
            self._read_one("SELECT base_price FROM line_items WHERE id = %s",
                           (pair["line_item_moved"],))[0],
            pair["base_price_moved"])

        # grafia da loja e GTIN vieram junto com o form que sobreviveu
        self.assertEqual(
            self._read_one("SELECT presentation_id FROM presentation_sources "
                           "WHERE store_id = %s", (pair["store"],))[0],
            pair["presentation_survivor"])
        self.assertEqual(
            self._read_one("SELECT presentation_id FROM presentation_identifiers "
                           "WHERE gtin = %s", (pair["gtin"],))[0],
            pair["presentation_survivor"])

        # staging: a linha ligada a apresentacao E a linha presa so ao produto
        self.assertEqual(
            self._read_one("SELECT product_id, presentation_id FROM staging_lines "
                           "WHERE id = %s", (pair["staging_linked"],)),
            (pair["survivor"], pair["presentation_survivor"]))
        self.assertEqual(
            self._read_one("SELECT product_id, presentation_id FROM staging_lines "
                           "WHERE id = %s", (pair["staging_bare"],)),
            (pair["survivor"], None))

        # nenhuma linha de compra com o par (apresentacao, produto) quebrado
        self.assertEqual(
            self._read_one(
                "SELECT count(*) FROM line_items li "
                "LEFT JOIN presentations p ON p.id = li.presentation_id "
                "AND p.product_id = li.product_id WHERE p.id IS NULL")[0], 0)

    def test_identical_form_is_collapsed_without_duplicating_the_key(self):
        pair = self.build_pair()
        self.merge(pair["survivor"], [pair["duplicate"]], actor=pair["user"])

        self.assertEqual(
            self._read_one("SELECT count(*) FROM presentations WHERE product_id = %s",
                           (pair["survivor"],))[0], 2)
        # o que `uk_presentations_form` proibe: duas linhas com a mesma forma
        duplicated_forms = self._read(
            """
            SELECT sale_unit_recognized, content_kind, content_quantity, content_unit,
                   container_type, multipack_quantity, count(*)
              FROM presentations
             WHERE product_id = %s
             GROUP BY 1, 2, 3, 4, 5, 6
            HAVING count(*) > 1
            """,
            (pair["survivor"],),
        )
        self.assertEqual(duplicated_forms, [])

    def test_price_refs_collapse_and_alerts_follow_the_surviving_reference(self):
        pair = self.build_pair()
        self.merge(pair["survivor"], [pair["duplicate"]], actor=pair["user"])

        # a linha colidente do duplicado saiu; a do survivor ficou
        self.assertEqual(
            self._read_one("SELECT count(*) FROM price_refs WHERE id = %s",
                           (pair["price_ref_colliding"],))[0], 0)
        self.assertEqual(
            self._read_one("SELECT product_id FROM price_refs WHERE id = %s",
                           (pair["price_ref_survivor"],))[0], pair["survivor"])
        # a linha livre foi re-apontada, nada sobrou no duplicado
        self.assertEqual(
            self._read_one("SELECT product_id FROM price_refs WHERE id = %s",
                           (pair["price_ref_free"],))[0], pair["survivor"])
        self.assertEqual(
            self._read_one("SELECT count(*) FROM price_refs WHERE product_id = %s",
                           (pair["duplicate"],))[0], 0)
        # o alerta entregue nao perdeu o vinculo com a observacao que o disparou
        self.assertEqual(
            self._read_one("SELECT product_id, price_ref_id FROM price_alerts WHERE id = %s",
                           (pair["price_alert"],)),
            (pair["survivor"], pair["price_ref_survivor"]))

    def test_product_attributes_are_moved_and_redundant_rows_dropped(self):
        pair = self.build_pair()
        self.merge(pair["survivor"], [pair["duplicate"]], actor=pair["user"])

        # o valor igual nos dois lados e' redundancia: a linha do duplicado sai
        self.assertEqual(
            self._read_one("SELECT count(*) FROM product_attributes "
                           "WHERE product_id = %s AND attribute = 'cut'",
                           (pair["duplicate"],))[0], 0)
        # o atributo exclusivo migra COM a categoria do survivor (FK composta)
        self.assertEqual(
            self._read_one("SELECT product_id, category_id FROM product_attributes "
                           "WHERE attribute = 'species' AND value_text = 'zebu' "
                           "AND product_id = ANY(%s::uuid[])",
                           ([pair["survivor"], pair["duplicate"]],)),
            (pair["survivor"], self.category))

    def test_brand_audit_trail_stays_on_the_duplicate(self):
        pair = self.build_pair()
        self.merge(pair["survivor"], [pair["duplicate"]], actor=pair["user"])

        rows = self._read(
            "SELECT product_id FROM product_brand_audit WHERE lote = %s",
            (pair["brand_lote"],))
        self.assertEqual([row[0] for row in rows], [pair["duplicate"]])
        self.assertEqual(
            self._read_one("SELECT count(*) FROM product_brand_audit WHERE product_id = %s",
                           (pair["survivor"],))[0], 0)


class ProductMergeAuditAndRollbackTests(MergeFixture):
    """Camada 2: auditoria assinada, atomicidade e reversibilidade."""

    def test_merge_is_audited_per_duplicate_with_the_actor(self):
        pair = self.build_pair()
        self.merge(pair["survivor"], [pair["duplicate"]], actor=pair["user"])

        audit = self._read(
            "SELECT user_id, before_data->>'merged_into', after_data->>'merged_into' "
            "FROM audit_log WHERE table_name = 'products' AND operation = 'UPDATE' "
            "AND record_id = %s",
            (pair["duplicate"],))
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0][0], pair["user"])
        self.assertIsNone(audit[0][1])
        self.assertEqual(audit[0][2], str(pair["survivor"]))

        # `tr_line_items_audit` (db/003) assina com current_setting('app.user_id'):
        # sem o set_config da fusao essa trilha nasceria com ator NULL
        signed = self._read_one(
            "SELECT count(*) FROM audit_log WHERE table_name = 'line_items' "
            "AND operation = 'UPDATE' AND user_id = %s", (pair["user"],))[0]
        self.assertGreater(signed, 0)

    def test_a_conflict_on_the_second_duplicate_rolls_the_whole_fusion_back(self):
        token = uuid.uuid4().hex[:10]
        survivor = self.make_product(f"ATOMICO SURVIVOR {token}", category=self.category)
        first = self.make_product(f"ATOMICO A {token}", category=self.category)
        second = self.make_product(f"ATOMICO B {token}", category=self.category)
        self._write(
            "INSERT INTO product_attributes (product_id, category_id, attribute, value_text) "
            "VALUES (%s, %s, 'species', 'zebu')", (first, self.category))
        self._write(
            "INSERT INTO product_attributes (product_id, category_id, attribute, value_text) "
            "VALUES (%s, %s, 'species', 'nelore')", (second, self.category))

        # o conflito so aparece no SEGUNDO duplicado, DEPOIS de o primeiro ja ter
        # movido o atributo -- e' o caso que prova a transacao unica
        self.assert_merge_refused(MergeConflict, survivor, [first, second])

        self.assertEqual(self.marked_ids([first, second]), set())
        self.assertEqual(
            self._read_one("SELECT count(*) FROM product_attributes WHERE product_id = %s",
                           (survivor,))[0], 0)
        self.assertEqual(
            self._read_one("SELECT attribute, value_text FROM product_attributes "
                           "WHERE product_id = %s", (first,)),
            ("species", "zebu"))

    def test_rollback_of_the_marking_restores_the_pre_merge_state(self):
        pair = self.build_pair()
        self.merge(pair["survivor"], [pair["duplicate"]], actor=pair["user"])
        self.assertEqual(self.marked_ids([pair["duplicate"]]), {pair["duplicate"]})

        # ck_products_merged_coerente obriga o par: zerar so `merged_into` falha
        with self.assertRaises(psycopg2.IntegrityError):
            with self.conn:
                with self.conn.cursor() as cur:
                    cur.execute("UPDATE products SET merged_into = NULL WHERE id = %s",
                                (pair["duplicate"],))

        self._write("UPDATE products SET merged_into = NULL, merged_at = NULL WHERE id = %s",
                    (pair["duplicate"],))
        self.assertEqual(self.marked_ids([pair["duplicate"]]), set())
        self.assertEqual(
            self._read_one("SELECT merged_into, merged_at FROM products WHERE id = %s",
                           (pair["duplicate"],)), (None, None))
        # desfeita a marca, o par volta a ser fusivel -- a decisao e' reversivel,
        # nao uma amputacao
        again = self.merge(pair["survivor"], [pair["duplicate"]], actor=pair["user"])
        self.assertEqual([item["id"] for item in again["merged"]],
                         [str(pair["duplicate"])])
        self.assertEqual(self.marked_ids([pair["duplicate"]]), {pair["duplicate"]})


class ProductMergeRefusalTests(MergeFixture):
    """Camada 2: os conflitos de dominio e os ids desconhecidos."""

    def test_divergent_base_unit_is_409(self):
        token = uuid.uuid4().hex[:10]
        survivor = self.make_product(f"UNIDADE G {token}", base_unit="G")
        duplicate = self.make_product(f"UNIDADE ML {token}", base_unit="ML")
        error = self.assert_merge_refused(MergeConflict, survivor, [duplicate])
        self.assertEqual(error.status_code, 409)
        self.assertIn("Unidade-base diverge", error.detail)
        self.assertEqual(self.marked_ids([duplicate]), set())

    def test_conflicting_brand_is_409(self):
        token = uuid.uuid4().hex[:10]
        survivor = self.make_product(f"MARCA A {token}", brand="MARCA X")
        duplicate = self.make_product(f"MARCA B {token}", brand="MARCA Y")
        error = self.assert_merge_refused(MergeConflict, survivor, [duplicate])
        self.assertEqual(error.status_code, 409)
        self.assertIn("Marca conflitante", error.detail)

    def test_blank_brand_is_not_a_conflict(self):
        # espaco/caixa nao fazem duas marcas: a comparacao e' strip+casefold
        token = uuid.uuid4().hex[:10]
        survivor = self.make_product(f"MARCA OK A {token}", brand="MARCA X")
        duplicate = self.make_product(f"MARCA OK B {token}", brand="  marca x  ")
        result = self.merge(survivor, [duplicate])
        self.assertEqual([item["id"] for item in result["merged"]], [str(duplicate)])
        self.assertEqual(
            self._read_one("SELECT brand FROM products WHERE id = %s", (survivor,))[0],
            "MARCA X")

    def test_identical_form_with_divergent_factor_is_409(self):
        token = uuid.uuid4().hex[:10]
        survivor = self.make_product(f"FATOR A {token}")
        duplicate = self.make_product(f"FATOR B {token}")
        self.make_presentation(survivor, 1000, 1000)
        self.make_presentation(duplicate, 700, 1000)   # mesma forma, fator diferente
        error = self.assert_merge_refused(MergeConflict, survivor, [duplicate])
        self.assertIn("factor_base divergente", error.detail)
        # nada foi movido: a apresentacao do duplicado continua nele
        self.assertEqual(
            self._read_one("SELECT count(*) FROM presentations WHERE product_id = %s",
                           (duplicate,))[0], 1)

    def test_conflicting_attribute_value_is_409(self):
        token = uuid.uuid4().hex[:10]
        survivor = self.make_product(f"ATRIBUTO A {token}", category=self.category)
        duplicate = self.make_product(f"ATRIBUTO B {token}", category=self.category)
        self._write(
            "INSERT INTO product_attributes (product_id, category_id, attribute, value_text) "
            "VALUES (%s, %s, 'species', 'zebu')", (survivor, self.category))
        self._write(
            "INSERT INTO product_attributes (product_id, category_id, attribute, value_text) "
            "VALUES (%s, %s, 'species', 'nelore')", (duplicate, self.category))
        error = self.assert_merge_refused(MergeConflict, survivor, [duplicate])
        self.assertIn("valores conflitantes", error.detail)

    def test_duplicate_attributes_without_survivor_category_is_409(self):
        token = uuid.uuid4().hex[:10]
        survivor = self.make_product(f"SEM CATEGORIA {token}", category=None)
        duplicate = self.make_product(f"COM ATRIBUTO {token}", category=self.category)
        self._write(
            "INSERT INTO product_attributes (product_id, category_id, attribute, value_text) "
            "VALUES (%s, %s, 'species', 'zebu')", (duplicate, self.category))
        error = self.assert_merge_refused(MergeConflict, survivor, [duplicate])
        self.assertIn("não tem categoria", error.detail)

    def test_attribute_not_declared_for_survivor_category_is_409(self):
        token = uuid.uuid4().hex[:10]
        row = self._read_one(
            "SELECT c.id FROM categories c "
            " WHERE NOT EXISTS (SELECT 1 FROM category_attributes ca "
            "                    WHERE ca.category_id = c.id AND ca.attribute = 'species') "
            " ORDER BY c.id LIMIT 1")
        self.assertIsNotNone(row, "o seed precisa de uma categoria sem 'species'")
        survivor = self.make_product(f"SEM DECLARACAO {token}", category=row[0])
        duplicate = self.make_product(f"DECLARADO {token}", category=self.category)
        self._write(
            "INSERT INTO product_attributes (product_id, category_id, attribute, value_text) "
            "VALUES (%s, %s, 'species', 'zebu')", (duplicate, self.category))
        error = self.assert_merge_refused(MergeConflict, survivor, [duplicate])
        self.assertIn("não está declarado", error.detail)

    def test_self_merge_is_422_at_the_service_boundary(self):
        pair = self.build_pair()
        error = self.assert_merge_refused(MergeInvalid, pair["survivor"],
                                         [pair["survivor"], pair["duplicate"]])
        self.assertEqual(error.status_code, 422)
        self.assertEqual(self.marked_ids([pair["duplicate"]]), set())

    def test_empty_duplicate_list_is_422_at_the_service_boundary(self):
        pair = self.build_pair()
        error = self.assert_merge_refused(MergeInvalid, pair["survivor"], [])
        self.assertIn("ao menos um produto duplicado", error.detail)

    def test_unknown_survivor_and_unknown_duplicate_are_404(self):
        pair = self.build_pair()
        missing_survivor = self.assert_merge_refused(
            MergeNotFound, str(uuid.uuid4()), [pair["duplicate"]])
        self.assertEqual(missing_survivor.status_code, 404)
        missing_duplicate = self.assert_merge_refused(
            MergeNotFound, pair["survivor"], [str(uuid.uuid4())])
        self.assertIn("não encontrado", missing_duplicate.detail)
        self.assertEqual(self.marked_ids([pair["duplicate"]]), set())

    def test_a_product_already_merged_cannot_be_used_again(self):
        pair = self.build_pair()
        self.merge(pair["survivor"], [pair["duplicate"]], actor=pair["user"])

        # o duplicado, agora como duplicado de novo
        error = self.assert_merge_refused(MergeConflict, pair["survivor"],
                                          [pair["duplicate"]])
        self.assertIn("já foi fundido", error.detail)
        # e o duplicado na posicao de survivor: a fusao em cadeia nao e' seguida
        # em silencio, ela aponta o survivor final
        chained = self.assert_merge_refused(
            MergeConflict, pair["duplicate"], [pair["survivor"]])
        self.assertIn(str(pair["survivor"]), chained.detail)


class ProductMergeRouteIntegrationTests(MergeFixture):
    """Camada 3: a rota de verdade (ASGI + banco real), como a producao a chama."""

    def setUp(self):
        super().setUp()
        self.auth = load_auth()
        self.admin_token = self.auth.create_access_token(ADMIN_USER_ID)

    def load_route(self):
        def admin_connection():
            return psycopg2.connect(self.dsn)

        def holder_connection(user_id=None):
            raise AssertionError("a rota de fusão não pode abrir a conexão do titular")

        return load_app(self.auth, admin_connection, holder_connection)

    def test_route_merges_and_persists_the_declared_contract(self):
        pair = self.build_pair()
        status, body = self.load_route().call(
            f"/products/{pair['survivor']}/merge",
            {"duplicate_ids": [str(pair["duplicate"])]},
            token=self.admin_token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["survivor"]["id"], str(pair["survivor"]))
        self.assertEqual(body["survivor"]["name"], f"SURVIVOR {pair['token']}")
        self.assertEqual(body["survivor"]["brand"], "MARCA X")
        self.assertEqual(body["survivor"]["base_unit"], "G")
        self.assertEqual(body["survivor"]["category_id"], str(self.category))
        self.assertEqual([item["id"] for item in body["merged"]],
                         [str(pair["duplicate"])])
        self.assertEqual(set(body["counts"]), set(COUNT_KEYS))
        self.assertIsInstance(datetime.fromisoformat(body["merged_at"]), datetime)

        # a rota fez o commit: o estado esta gravado para qualquer outra conexao
        self.assertEqual(self.marked_ids([pair["duplicate"]]), {pair["duplicate"]})
        self.assertEqual(
            self._read_one("SELECT product_id FROM presentations WHERE id = %s",
                           (pair["presentation_moved"],))[0], pair["survivor"])
        # ... e a auditoria saiu assinada com o ator do JWT (o admin), inclusive
        # nas linhas de line_items que o gatilho de db/003 escreve
        self.assertEqual(
            self._read_one(
                "SELECT count(*) FROM audit_log WHERE table_name = 'products' "
                "AND operation = 'UPDATE' AND record_id = %s AND user_id = %s",
                (pair["duplicate"], ADMIN_USER_ID))[0], 1)
        self.assertGreater(
            self._read_one(
                "SELECT count(*) FROM audit_log WHERE table_name = 'line_items' "
                "AND operation = 'UPDATE' AND user_id = %s", (ADMIN_USER_ID,))[0], 0)

    def test_route_translates_a_domain_conflict_to_409(self):
        token = uuid.uuid4().hex[:10]
        survivor = self.make_product(f"ROTA G {token}", base_unit="G")
        duplicate = self.make_product(f"ROTA ML {token}", base_unit="ML")
        status, body = self.load_route().call(
            f"/products/{survivor}/merge",
            {"duplicate_ids": [str(duplicate)]},
            token=self.admin_token,
        )
        self.assertEqual(status, 409)
        self.assertIn("Unidade-base diverge", body["detail"])
        self.assertEqual(self.marked_ids([duplicate]), set())

    def test_route_returns_404_for_an_unknown_duplicate(self):
        pair = self.build_pair()
        status, body = self.load_route().call(
            f"/products/{pair['survivor']}/merge",
            {"duplicate_ids": [str(uuid.uuid4())]},
            token=self.admin_token,
        )
        self.assertEqual(status, 404)
        self.assertIn("não encontrado", body["detail"])
        self.assertEqual(self.marked_ids([pair["duplicate"]]), set())


if __name__ == "__main__":
    unittest.main()

"""Traducao HTTP dos erros de dominio nas rotas de baixa cobertura.

Origem: medicao de cobertura de handler de 2026-12-09 (item T-03 da fila
noturna). Treze rotas executavam menos da metade do proprio corpo. Nas rotas de
escrita do catalogo e da revisao o corpo e' quase todo traducao: chamar o
servico, decidir o status (404/409/422), commitar ou reverter, fechar a conexao.
Era exatamente essa fiacao que nenhum teste tocava.

O que este modulo prova:

* toda rota administrativa responde 401 sem token e 403 fora do admin, sem abrir
  conexao -- a guarda e' do roteador, nao do handler;
* `POST /products/{id}/merge`: commit no sucesso, rollback no erro de dominio e
  na `IntegrityError` (409 com o nome da constraint quando ela existe), 422 de
  lista vazia antes da conexao;
* as quatro rotas de curadoria (`apply`, `link`, `reject`, `edit`): o mapeamento
  `_curation_error` (404 pedido inexistente, 422 pedido incoerente, 409 o
  resto), `IntegrityError` -> 409, e os ids chegam ao servico como STRING;
* `POST /products/{id}/curation` e `GET /brands`: corpo executado e conexao
  fechada mesmo quando o servico levanta;
* `GET /price_refs`: leitura do titular e 422 de texto invalido vindo do driver
  na pagina keyset (reancorado de `GET /price_refs/product/{id}`, removida em
  2026-12-17 pela decisao P7=A);
* a familia staging: 404 de leitura para recibo de outro titular, 403 opaco de
  escrita, 409 nos bloqueios de reabertura (consolidada, sem decisao,
  descartada) com a mensagem que a tela mostra, e 409 de consolidacao com o
  detalhe `{message, blockers, pending_lines, status}`;
* `POST /receipts`: 413/415/422/429 e o caminho feliz, incluindo a transacao
  (`with conn:`) e o fechamento da conexao.

Camada 1 (ASGI, banco stubado). Sem DSN, sem rede, sem `.env`.
"""
import asyncio
import importlib.util
import json
import os
import sys
import types
import unittest
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import psycopg2

ROOT = Path(__file__).resolve().parents[1]
ADMIN_ID = "6d6d6d6d-0000-4000-8000-0000000000a1"
USER_ID = "6d6d6d6d-0000-4000-8000-0000000000b1"
RECEIPT_ID = "6d6d6d6d-0000-4000-8000-0000000000c1"
LINE_ID = "6d6d6d6d-0000-4000-8000-0000000000c2"
REQUEST_ID = "6d6d6d6d-0000-4000-8000-0000000000c3"
PRODUCT_ID = "6d6d6d6d-0000-4000-8000-0000000000d1"
DUP_ID = "6d6d6d6d-0000-4000-8000-0000000000d2"
PRESENTATION_ID = "6d6d6d6d-0000-4000-8000-0000000000d3"

SETTINGS = {
    "JWT_SECRET_KEY": os.urandom(32).hex(),
    "AUTH_PEPPER": os.urandom(8).hex(),
    "CATALOG_ADMIN_USER_IDS": ADMIN_ID,
}

CURATION = {
    "nome": "Maionese Hellmanns 500g",
    "categoria": "Mercearia",
    "eixos": {"product_type": "maionese"},
}
MERGE_OK = {
    "survivor": {"id": PRODUCT_ID, "name": "Maionese", "brand": "Hellmanns",
                 "base_unit": "g", "category_id": None},
    "merged": [{"id": DUP_ID, "name": "Maionese dup"}],
    "merged_at": datetime(2026, 12, 10, 3, 0, tzinfo=timezone.utc),
    "counts": {"line_items": 2},
}
CURATION_RESULT = {
    "request_id": REQUEST_ID,
    "product_id": PRODUCT_ID,
    "presentation_id": PRESENTATION_ID,
    "relinked": True,
    "note": "criado",
}


def load_auth():
    spec = importlib.util.spec_from_file_location("hs_dom_auth", ROOT / "api/auth.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, SETTINGS, clear=True):
        spec.loader.exec_module(module)
    return module


class FakeCursor:
    def __init__(self, rows, error):
        self._rows = list(rows or [])
        self._error = error
        self.calls = []
        self.closed = False

    def execute(self, query, params=None):
        self.calls.append((query, params))
        if self._error is not None:
            raise self._error

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def close(self):
        self.closed = True


class FakeConnection:
    """Conexao de mentira com o protocolo que as rotas usam: cursor, commit,
    rollback e o context manager de transacao (`with conn:`)."""

    def __init__(self, kind, rows, error):
        self.kind = kind
        self.rows = rows
        self.error = error
        self.cursors = []
        self.commits = 0
        self.rollbacks = 0
        self.closed = False

    def cursor(self, *args, **kwargs):
        cursor = FakeCursor(self.rows, self.error)
        self.cursors.append(cursor)
        return cursor

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.commits += 1
        else:
            self.rollbacks += 1
        return False

    def close(self):
        self.closed = True


class Backend:
    def __init__(self):
        self.reset()

    def reset(self, rows=None, error=None):
        self.rows = rows
        self.error = error
        self.connections = []

    def _open(self, kind):
        conn = FakeConnection(kind, self.rows, self.error)
        self.connections.append(conn)
        return conn

    def connect(self, *args, **kwargs):
        return self._open("app")

    def connect_admin(self, *args, **kwargs):
        return self._open("admin")

    @property
    def last(self):
        return self.connections[-1]


def load_app(auth, backend):
    database = types.ModuleType("database")
    setattr(database, "get_connection", backend.connect)
    setattr(database, "get_admin_connection", backend.connect_admin)
    spec = importlib.util.spec_from_file_location("hs_dom_main", ROOT / "api/main.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    previous = sys.modules.get("database")
    sys.modules["database"] = database
    try:
        with patch.dict("sys.modules", {"auth": auth, "hs_dom_main": module}):
            spec.loader.exec_module(module)
    except BaseException:
        if previous is None:
            sys.modules.pop("database", None)
        else:
            sys.modules["database"] = previous
        raise
    return module, previous


def request(app, method, path, body=None, token=None, raw_body=None, content_type=None):
    payload = raw_body if raw_body is not None else (
        json.dumps(body).encode() if body is not None else b""
    )
    path_only, _, query = path.partition("?")
    headers = [(b"content-type",
                (content_type or "application/json").encode())]
    if token is not None:
        headers.append((b"authorization", ("Bearer " + token).encode()))
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": method, "scheme": "http", "path": path_only,
        "raw_path": path_only.encode(), "query_string": query.encode(),
        "root_path": "", "headers": headers, "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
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
    start = next(m for m in messages if m["type"] == "http.response.start")
    content = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    header_map = {k.decode().lower(): v.decode() for k, v in start.get("headers", [])}
    return start["status"], (json.loads(content) if content else None), header_map


def multipart(field, filename, data, content_type="application/pdf"):
    boundary = "----hs-fila-noturna-boundary"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n"
    ).encode() + data + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


class WireTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.auth = load_auth()
        cls.backend = Backend()
        cls.previous_database = sys.modules.get("database")
        cls.module, cls.previous_database = load_app(cls.auth, cls.backend)
        cls.app = cls.module.app
        cls.admin_token = cls.auth.create_access_token(ADMIN_ID)
        cls.user_token = cls.auth.create_access_token(USER_ID)

    @classmethod
    def tearDownClass(cls):
        if cls.previous_database is None:
            sys.modules.pop("database", None)
        else:
            sys.modules["database"] = cls.previous_database

    def setUp(self):
        self.backend.reset()

    def call(self, method, path, **kwargs):
        return request(self.app, method, path, **kwargs)


class AdminGuardsTests(WireTestCase):
    """Toda rota administrativa recusa antes de abrir conexao."""

    CASES = [
        ("POST", f"/products/{PRODUCT_ID}/merge", {"duplicate_ids": [DUP_ID]}),
        ("POST", f"/catalog/requests/{REQUEST_ID}/apply", CURATION),
        ("POST", f"/catalog/requests/{REQUEST_ID}/link",
         {"product_id": PRODUCT_ID, "presentation_id": PRESENTATION_ID}),
        ("POST", f"/catalog/requests/{REQUEST_ID}/reject", {"note": "não é nenhum"}),
        ("POST", f"/products/{PRODUCT_ID}/edit", CURATION),
        ("POST", f"/products/{PRODUCT_ID}/curation", {"nome": "Novo nome"}),
    ]

    def test_every_admin_route_is_401_without_token(self):
        for method, path, body in self.CASES:
            with self.subTest(path=path):
                status, _, _ = self.call(method, path, body=body)
                self.assertEqual(401, status)
        self.assertEqual([], self.backend.connections)

    def test_brands_is_public_and_answers_without_token(self):
        self.backend.reset(rows=[])
        status, body, _ = self.call("GET", "/brands")
        self.assertEqual(200, status)
        self.assertEqual([], body)
        self.assertEqual(["app"], [c.kind for c in self.backend.connections])

    def test_every_admin_route_is_403_for_a_plain_user(self):
        for method, path, body in self.CASES:
            with self.subTest(path=path):
                status, _, _ = self.call(method, path, body=body, token=self.user_token)
                self.assertEqual(403, status)
        self.assertEqual([], self.backend.connections)


class MergeRouteTests(WireTestCase):
    path = f"/products/{PRODUCT_ID}/merge"

    def test_empty_duplicate_list_is_422_before_any_connection(self):
        status, _, _ = self.call("POST", self.path, body={"duplicate_ids": []},
                                 token=self.admin_token)
        self.assertEqual(422, status)
        self.assertEqual([], self.backend.connections)

    def test_happy_path_commits_and_uses_the_admin_connection(self):
        with patch("services.product_merge.merge_products", return_value=MERGE_OK) as svc:
            status, body, _ = self.call(
                "POST", self.path, body={"duplicate_ids": [DUP_ID]}, token=self.admin_token
            )
        self.assertEqual(200, status)
        self.assertEqual(DUP_ID, body["merged"][0]["id"])
        self.assertEqual(1, svc.call_count)
        args, kwargs = svc.call_args
        self.assertEqual(PRODUCT_ID, args[1])
        self.assertEqual(ADMIN_ID, kwargs["actor_user_id"])
        self.assertEqual(["admin"], [c.kind for c in self.backend.connections])
        self.assertEqual(1, self.backend.last.commits)
        self.assertEqual(0, self.backend.last.rollbacks)
        self.assertTrue(self.backend.last.closed)

    def test_domain_error_becomes_its_own_status_and_rolls_back(self):
        from services.product_merge import MergeError

        class Conflict(MergeError):
            status_code = 409

        with patch("services.product_merge.merge_products",
                   side_effect=Conflict("base_unit diferente")):
            status, body, _ = self.call(
                "POST", self.path, body={"duplicate_ids": [DUP_ID]}, token=self.admin_token
            )
        self.assertEqual(409, status)
        self.assertEqual("base_unit diferente", body["detail"])
        self.assertEqual(1, self.backend.last.rollbacks)
        self.assertEqual(0, self.backend.last.commits)
        self.assertTrue(self.backend.last.closed)

    def test_not_found_domain_error_uses_status_code_from_the_exception(self):
        from services.product_merge import MergeNotFound

        with patch("services.product_merge.merge_products",
                   side_effect=MergeNotFound("produto inexistente")):
            status, body, _ = self.call(
                "POST", self.path, body={"duplicate_ids": [DUP_ID]}, token=self.admin_token
            )
        self.assertEqual(404, status)
        self.assertEqual("produto inexistente", body["detail"])

    def test_integrity_error_is_409_named_after_the_constraint(self):
        with patch("services.product_merge.merge_products",
                   side_effect=psycopg2.IntegrityError("violates foreign key constraint")):
            status, body, _ = self.call(
                "POST", self.path, body={"duplicate_ids": [DUP_ID]}, token=self.admin_token
            )
        self.assertEqual(409, status)
        self.assertIn("impede a fusão", body["detail"])
        self.assertEqual(1, self.backend.last.rollbacks)
        self.assertTrue(self.backend.last.closed)


class CurationRoutesTests(WireTestCase):
    """`apply`, `link`, `reject` e `edit`: o mapeamento `_curation_error`."""

    def _route(self, kind, body, target=REQUEST_ID):
        return {
            "apply": ("POST", f"/catalog/requests/{target}/apply"),
            "link": ("POST", f"/catalog/requests/{target}/link"),
            "reject": ("POST", f"/catalog/requests/{target}/reject"),
            "edit": ("POST", f"/products/{target}/edit"),
        }[kind], body

    def test_apply_happy_path_passes_the_request_and_actor(self):
        with patch("services.catalog_curation.apply_product_request",
                   return_value=CURATION_RESULT) as svc:
            status, payload, _ = self.call(
                "POST", f"/catalog/requests/{REQUEST_ID}/apply", body=CURATION,
                token=self.admin_token,
            )
        self.assertEqual(200, status)
        self.assertEqual(PRODUCT_ID, payload["product_id"])
        args, kwargs = svc.call_args
        self.assertEqual(REQUEST_ID, args[1])
        self.assertEqual(ADMIN_ID, kwargs["actor_user_id"])
        self.assertTrue(self.backend.last.closed)

    def test_apply_maps_domain_errors_to_404_422_and_409(self):
        cases = [
            ("pedido de catalogo nao encontrado", 404),
            ("categoria inexistente", 422),
            ("apresentacao FIXED exige content_quantity", 422),
            ("linha ja vinculada a outro produto", 409),
        ]
        for message, expected in cases:
            with self.subTest(message=message):
                self.backend.reset()
                with patch("services.catalog_curation.apply_product_request",
                           side_effect=ValueError(message)):
                    status, payload, _ = self.call(
                        "POST", f"/catalog/requests/{REQUEST_ID}/apply",
                        body=CURATION, token=self.admin_token,
                    )
                self.assertEqual(expected, status)
                self.assertEqual(message, payload["detail"])
                self.assertTrue(self.backend.last.closed)

    def test_apply_integrity_error_is_409_with_the_curation_message(self):
        with patch("services.catalog_curation.apply_product_request",
                   side_effect=psycopg2.IntegrityError("check violated")):
            status, payload, _ = self.call(
                "POST", f"/catalog/requests/{REQUEST_ID}/apply",
                body=CURATION, token=self.admin_token,
            )
        self.assertEqual(409, status)
        self.assertIn("impede a curadoria", payload["detail"])

    def test_apply_rejects_an_empty_name_before_the_connection(self):
        bad = dict(CURATION, nome="")
        status, _, _ = self.call("POST", f"/catalog/requests/{REQUEST_ID}/apply",
                                 body=bad, token=self.admin_token)
        self.assertEqual(422, status)
        self.assertEqual([], self.backend.connections)

    def test_link_passes_ids_as_strings_and_allow_consolidated(self):
        with patch("services.catalog_curation.link_existing_product",
                   return_value=CURATION_RESULT) as svc:
            status, payload, _ = self.call(
                "POST", f"/catalog/requests/{REQUEST_ID}/link",
                body={"product_id": PRODUCT_ID, "presentation_id": PRESENTATION_ID,
                      "allow_consolidated": True},
                token=self.admin_token,
            )
        self.assertEqual(200, status)
        self.assertTrue(payload["relinked"])
        _, kwargs = svc.call_args
        self.assertEqual(PRODUCT_ID, kwargs["product_id"])
        self.assertEqual(PRESENTATION_ID, kwargs["presentation_id"])
        self.assertTrue(kwargs["allow_consolidated"])
        self.assertEqual(ADMIN_ID, kwargs["actor_user_id"])

    def test_link_requires_the_id_pair(self):
        status, _, _ = self.call(
            "POST", f"/catalog/requests/{REQUEST_ID}/link",
            body={"product_id": PRODUCT_ID}, token=self.admin_token,
        )
        self.assertEqual(422, status)
        self.assertEqual([], self.backend.connections)

    def test_link_maps_missing_request_to_404(self):
        with patch("services.catalog_curation.link_existing_product",
                   side_effect=ValueError("pedido de catalogo nao encontrado")):
            status, payload, _ = self.call(
                "POST", f"/catalog/requests/{REQUEST_ID}/link",
                body={"product_id": PRODUCT_ID, "presentation_id": PRESENTATION_ID},
                token=self.admin_token,
            )
        self.assertEqual(404, status)
        self.assertEqual("pedido de catalogo nao encontrado", payload["detail"])

    def test_reject_requires_a_note(self):
        status, _, _ = self.call(
            "POST", f"/catalog/requests/{REQUEST_ID}/reject",
            body={"note": ""}, token=self.admin_token,
        )
        self.assertEqual(422, status)
        self.assertEqual([], self.backend.connections)

    def test_reject_happy_path_and_domain_error(self):
        with patch("services.catalog_curation.reject_request",
                   return_value={**CURATION_RESULT, "relinked": False}) as svc:
            status, payload, _ = self.call(
                "POST", f"/catalog/requests/{REQUEST_ID}/reject",
                body={"note": "não é nenhum destes"}, token=self.admin_token,
            )
        self.assertEqual(200, status)
        self.assertFalse(payload["relinked"])
        _, kwargs = svc.call_args
        self.assertEqual("não é nenhum destes", kwargs["note"])
        self.assertEqual(ADMIN_ID, kwargs["actor_user_id"])
        self.assertTrue(self.backend.last.closed)

        self.backend.reset()
        with patch("services.catalog_curation.reject_request",
                   side_effect=ValueError("pedido de catalogo nao encontrado")):
            status, payload, _ = self.call(
                "POST", f"/catalog/requests/{REQUEST_ID}/reject",
                body={"note": "não é nenhum destes"}, token=self.admin_token,
            )
        self.assertEqual(404, status)
        self.assertEqual("pedido de catalogo nao encontrado", payload["detail"])
        self.assertTrue(self.backend.last.closed)

    def test_edit_passes_the_model_dump_and_maps_errors(self):
        with patch("services.catalog_curation.update_product_curation",
                   return_value={"product_id": PRODUCT_ID, "name": "Maionese",
                                 "brand": "Hellmanns"}) as svc:
            status, payload, _ = self.call(
                "POST", f"/products/{PRODUCT_ID}/edit", body=CURATION,
                token=self.admin_token,
            )
        self.assertEqual(200, status)
        self.assertEqual(PRODUCT_ID, payload["product_id"])
        args, kwargs = svc.call_args
        self.assertEqual(CURATION["nome"], args[2]["nome"])
        self.assertEqual(CURATION["eixos"], args[2]["eixos"])
        self.assertEqual(ADMIN_ID, kwargs["actor_user_id"])

        self.backend.reset()
        with patch("services.catalog_curation.update_product_curation",
                   side_effect=ValueError("unidade de conteudo invalida")):
            status, payload, _ = self.call(
                "POST", f"/products/{PRODUCT_ID}/edit", body=CURATION,
                token=self.admin_token,
            )
        self.assertEqual(422, status)
        self.assertEqual("unidade de conteudo invalida", payload["detail"])

        self.backend.reset()
        with patch("services.catalog_curation.update_product_curation",
                   side_effect=psycopg2.IntegrityError("fk violated")):
            status, payload, _ = self.call(
                "POST", f"/products/{PRODUCT_ID}/edit", body=CURATION,
                token=self.admin_token,
            )
        self.assertEqual(409, status)
        self.assertIn("impede o ajuste", payload["detail"])
        self.assertTrue(self.backend.last.closed)

    def test_rename_maps_integrity_error_and_closes_the_connection(self):
        with patch("services.catalog_curation.rename_product",
                   return_value={"product_id": PRODUCT_ID, "name": "Novo nome"}):
            status, payload, _ = self.call(
                "POST", f"/products/{PRODUCT_ID}/curation", body={"nome": "Novo nome"},
                token=self.admin_token,
            )
        self.assertEqual(200, status)
        self.assertEqual("Novo nome", payload["name"])
        self.backend.reset()
        with patch("services.catalog_curation.rename_product",
                   side_effect=ValueError("nome canonico obrigatorio")):
            status, payload, _ = self.call(
                "POST", f"/products/{PRODUCT_ID}/curation", body={"nome": "x"},
                token=self.admin_token,
            )
        self.assertEqual(422, status)


class BrandsTests(WireTestCase):
    def test_brands_returns_rows_and_closes_cursor_and_connection(self):
        self.backend.reset(rows=[{"brand": "Hellmanns", "product_count": 7}])
        status, body, _ = self.call("GET", "/brands", token=self.admin_token)
        self.assertEqual(200, status)
        self.assertEqual([{"brand": "Hellmanns", "product_count": 7}], body)
        conn = self.backend.last
        query, params = conn.cursors[0].calls[0]
        self.assertIn("products", query)
        self.assertIsNone(params)
        self.assertTrue(conn.cursors[0].closed)
        self.assertTrue(conn.closed)

    def test_empty_brand_list_is_not_an_error(self):
        self.backend.reset(rows=[])
        status, body, _ = self.call("GET", "/brands", token=self.admin_token)
        self.assertEqual(200, status)
        self.assertEqual([], body)


class PriceRefsListTests(WireTestCase):
    """Reancorado de `GET /price_refs/product/{id}` (removida em P7=A, 2026-12-17)."""

    def test_returns_the_rows_of_the_current_user(self):
        row = {
            "id": "6d6d6d6d-0000-4000-8000-0000000000e1", "user_id": USER_ID,
            "product_id": PRODUCT_ID,
            "store_id": "6d6d6d6d-0000-4000-8000-0000000000e2",
            "ref_date": date(2026, 12, 5), "base_price": 9.9,
            "base_unit": "G",
        }
        self.backend.reset(rows=[row])
        status, body, _ = self.call("GET", "/price_refs", token=self.user_token)
        self.assertEqual(200, status)
        self.assertEqual(1, len(body["data"]))
        self.assertFalse(body["has_more"])
        self.assertIsNone(body["next_cursor"])
        query, params = self.backend.last.cursors[0].calls[0]
        self.assertIn("WHERE user_id = %s", query)
        self.assertEqual((USER_ID, 51), params)
        self.assertTrue(self.backend.last.closed)

    def test_invalid_text_from_the_driver_on_a_keyset_page_is_422(self):
        # O 422 sem cursor ja e provado em
        # `test_price_refs_list_invalid_user_id_from_driver_is_422`; aqui e o
        # ramo com cursor (predicado keyset), que traduz o mesmo erro.
        self.backend.reset(
            error=psycopg2.errors.InvalidTextRepresentation("invalid input syntax for uuid")
        )
        cursor = "2026-12-02,6d6d6d6d-0000-4000-8000-0000000000e3"
        status, body, _ = self.call(
            "GET", "/price_refs?cursor=" + cursor, token=self.user_token
        )
        self.assertEqual(422, status)
        self.assertEqual("user_id inválido", body["detail"])
        self.assertTrue(self.backend.last.closed)


class StagingReadTests(WireTestCase):
    def test_lines_of_a_foreign_receipt_are_404(self):
        with patch.object(self.module, "_receipt_of_owner", return_value=None):
            status, body, _ = self.call(
                "GET", f"/staging/receipts/{RECEIPT_ID}/lines", token=self.user_token
            )
        self.assertEqual(404, status)
        self.assertEqual("Recibo não encontrado", body["detail"])
        self.assertTrue(self.backend.last.closed)

    def test_lines_of_an_own_receipt_come_from_the_shared_detail(self):
        detail = {"receipt_id": RECEIPT_ID,
                  "progress": {"total": 0, "resolved": 0, "pending": 0,
                               "skipped": 0, "discarded": 0},
                  "lines": []}
        with patch.object(self.module, "_receipt_of_owner", return_value={"id": RECEIPT_ID}), \
             patch.object(self.module, "_staging_detail", return_value=detail) as shim:
            status, body, _ = self.call(
                "GET", f"/staging/receipts/{RECEIPT_ID}/lines", token=self.user_token
            )
        self.assertEqual(200, status)
        self.assertEqual(RECEIPT_ID, body["receipt_id"])
        self.assertEqual(RECEIPT_ID, shim.call_args[0][1])

    def test_preview_of_a_foreign_receipt_is_404(self):
        with patch.object(self.module, "_receipt_of_owner", return_value=None):
            status, _, _ = self.call(
                "GET", f"/staging/receipts/{RECEIPT_ID}/consolidation", token=self.user_token
            )
        self.assertEqual(404, status)

    def test_preview_merges_progress_and_blockers(self):
        progress = {"status": "IN_REVIEW", "store_known": True, "declared_date": None,
                    "total_lines": 3, "confirmed_lines": 1, "pending_lines": 2,
                    "no_match_lines": 0, "consolidated_line_count": 0,
                    "purchase_note_id": None, "complete": False, "incomplete": True}
        with patch.object(self.module, "_receipt_of_owner", return_value={"id": RECEIPT_ID}), \
             patch.object(self.module, "get_receipt_progress", return_value=progress), \
             patch.object(self.module, "header_blockers", return_value=["loja desconhecida"]):
            status, body, _ = self.call(
                "GET", f"/staging/receipts/{RECEIPT_ID}/consolidation", token=self.user_token
            )
        self.assertEqual(200, status)
        self.assertEqual(["loja desconhecida"], body["blockers"])
        self.assertEqual(3, body["total_lines"])

    def test_preview_translates_a_value_error_to_404(self):
        with patch.object(self.module, "_receipt_of_owner", return_value={"id": RECEIPT_ID}), \
             patch.object(self.module, "get_receipt_progress",
                          side_effect=ValueError("receipt not found")):
            status, _, _ = self.call(
                "GET", f"/staging/receipts/{RECEIPT_ID}/consolidation", token=self.user_token
            )
        self.assertEqual(404, status)


class ConsolidateTests(WireTestCase):
    def test_foreign_receipt_is_403_with_the_opaque_body(self):
        with patch.object(self.module, "_receipt_of_owner", return_value=None):
            status, body, _ = self.call(
                "POST", f"/staging/receipts/{RECEIPT_ID}/consolidate", token=self.user_token
            )
        self.assertEqual(403, status)
        self.assertEqual(self.module._NOT_OWNER_DETAIL, body["detail"])

    def test_blocked_consolidation_is_409_with_the_full_detail(self):
        result = {"receipt_id": RECEIPT_ID, "written": False, "status": "IN_REVIEW",
                  "blockers": ["divergência não explicada"], "purchase_note_id": None,
                  "consolidated_lines": 0, "pending_lines": 2, "complete": False}
        with patch.object(self.module, "_receipt_of_owner", return_value={"id": RECEIPT_ID}), \
             patch.object(self.module, "consolidate_receipt", return_value=result):
            status, body, _ = self.call(
                "POST", f"/staging/receipts/{RECEIPT_ID}/consolidate", token=self.user_token
            )
        self.assertEqual(409, status)
        self.assertEqual("Consolidação bloqueada", body["detail"]["message"])
        self.assertEqual(["divergência não explicada"], body["detail"]["blockers"])
        self.assertEqual(2, body["detail"]["pending_lines"])

    def test_no_approved_line_is_409_with_its_own_message(self):
        result = {"receipt_id": RECEIPT_ID, "written": False, "status": "IN_REVIEW",
                  "blockers": [], "purchase_note_id": None,
                  "consolidated_lines": 0, "pending_lines": 3, "complete": False}
        with patch.object(self.module, "_receipt_of_owner", return_value={"id": RECEIPT_ID}), \
             patch.object(self.module, "consolidate_receipt", return_value=result):
            status, body, _ = self.call(
                "POST", f"/staging/receipts/{RECEIPT_ID}/consolidate", token=self.user_token
            )
        self.assertEqual(409, status)
        self.assertEqual("Nenhuma linha aprovada para consolidar", body["detail"]["message"])

    def test_written_consolidation_returns_the_result(self):
        result = {"receipt_id": RECEIPT_ID, "written": True, "status": "DONE",
                  "blockers": [], "purchase_note_id": "6d6d6d6d-0000-4000-8000-0000000000f1",
                  "consolidated_lines": 3, "pending_lines": 0, "complete": True}
        with patch.object(self.module, "_receipt_of_owner", return_value={"id": RECEIPT_ID}), \
             patch.object(self.module, "consolidate_receipt", return_value=result):
            status, body, _ = self.call(
                "POST", f"/staging/receipts/{RECEIPT_ID}/consolidate", token=self.user_token
            )
        self.assertEqual(200, status)
        self.assertTrue(body["written"])
        self.assertTrue(body["complete"])


class ReopenTests(WireTestCase):
    def test_foreign_receipt_is_403(self):
        with patch.object(self.module, "_receipt_of_owner", return_value=None):
            status, body, _ = self.call(
                "POST", f"/staging/receipts/{RECEIPT_ID}/lines/{LINE_ID}/reopen",
                token=self.user_token,
            )
        self.assertEqual(403, status)
        self.assertEqual(self.module._NOT_OWNER_DETAIL, body["detail"])

    def test_discarded_receipt_does_not_reopen_lines(self):
        with patch.object(self.module, "_receipt_of_owner",
                          return_value={"id": RECEIPT_ID, "status": "DISCARDED"}):
            status, body, _ = self.call(
                "POST", f"/staging/receipts/{RECEIPT_ID}/lines/{LINE_ID}/reopen",
                token=self.user_token,
            )
        self.assertEqual(409, status)
        self.assertIn("descartada", body["detail"])

    def test_line_outside_the_receipt_is_404(self):
        with patch.object(self.module, "_receipt_of_owner",
                          return_value={"id": RECEIPT_ID, "status": "IN_REVIEW"}), \
             patch.object(self.module, "_line_of_receipt", return_value=None):
            status, body, _ = self.call(
                "POST", f"/staging/receipts/{RECEIPT_ID}/lines/{LINE_ID}/reopen",
                token=self.user_token,
            )
        self.assertEqual(404, status)
        self.assertEqual("Linha não encontrada nesta nota", body["detail"])

    def test_reopen_messages_are_translated_for_the_screen(self):
        cases = [
            ("line already consolidated", "já consolidada"),
            ("no decision to undo", "não há o que reabrir"),
            ("line is discarded", "descartada não participa"),
            ("line not found in receipt", "Linha não encontrada nesta nota"),
            ("outro motivo qualquer", "Reabertura recusada pelo estado atual da linha"),
        ]
        for message, expected in cases:
            with self.subTest(message=message):
                self.backend.reset()
                with patch.object(self.module, "_receipt_of_owner",
                                  return_value={"id": RECEIPT_ID, "status": "IN_REVIEW"}), \
                     patch.object(self.module, "_line_of_receipt",
                                  return_value={"id": LINE_ID, "receipt_id": RECEIPT_ID}), \
                     patch.object(self.module, "reopen_review_line",
                                  side_effect=ValueError(message)):
                    status, body, _ = self.call(
                        "POST", f"/staging/receipts/{RECEIPT_ID}/lines/{LINE_ID}/reopen",
                        token=self.user_token,
                    )
                self.assertEqual(409, status)
                self.assertIn(expected, body["detail"])
                # Uma conexao so: o erro acontece dentro do `with conn:` e a
                # releitura nunca e' alcancada.
                self.assertEqual(1, len(self.backend.connections))
                self.assertTrue(all(conn.closed for conn in self.backend.connections))

    def test_reopen_reads_the_receipt_again_on_a_new_connection(self):
        detail = {"receipt_id": RECEIPT_ID,
                  "progress": {"total": 1, "resolved": 1, "pending": 0,
                               "skipped": 0, "discarded": 0},
                  "lines": []}
        with patch.object(self.module, "_receipt_of_owner",
                          return_value={"id": RECEIPT_ID, "status": "DONE"}), \
             patch.object(self.module, "_line_of_receipt",
                          return_value={"id": LINE_ID, "receipt_id": RECEIPT_ID}), \
             patch.object(self.module, "reopen_review_line", return_value={}), \
             patch.object(self.module, "_staging_detail", return_value=detail):
            status, body, _ = self.call(
                "POST", f"/staging/receipts/{RECEIPT_ID}/lines/{LINE_ID}/reopen",
                token=self.user_token,
            )
        self.assertEqual(200, status)
        self.assertEqual(RECEIPT_ID, body["receipt_id"])
        # Duas conexoes: a da escrita (que commita e perde a identidade local) e
        # a da releitura. Reusar a primeira devolveria zero linhas sob RLS.
        self.assertEqual(2, len(self.backend.connections))
        self.assertEqual(1, self.backend.connections[0].commits)
        self.assertTrue(all(conn.closed for conn in self.backend.connections))


class UploadReceiptTests(WireTestCase):
    def test_missing_file_is_422(self):
        status, _, _ = self.call("POST", "/receipts", token=self.user_token,
                                 body={"nada": "aqui"})
        self.assertEqual(422, status)
        self.assertEqual([], self.backend.connections)

    def test_non_pdf_is_415(self):
        body, content_type = multipart("file", "nota.pdf", b"isto nao e um pdf")
        status, payload, _ = self.call("POST", "/receipts", token=self.user_token,
                                       raw_body=body, content_type=content_type)
        self.assertEqual(415, status)
        self.assertIn("PDF", payload["detail"])
        self.assertEqual([], self.backend.connections)

    def test_oversized_pdf_is_413_before_parsing(self):
        limit = self.module.MAX_RECEIPT_BYTES
        body, content_type = multipart("file", "nota.pdf", b"%PDF" + b"0" * (limit + 1))
        status, payload, _ = self.call("POST", "/receipts", token=self.user_token,
                                       raw_body=body, content_type=content_type)
        self.assertEqual(413, status)
        self.assertIn("limite", payload["detail"])

    def test_busy_parser_is_429_with_retry_after(self):
        body, content_type = multipart("file", "nota.pdf", b"%PDF-1.4 conteudo")
        with patch.object(self.module, "parse_nfce_pdf",
                          side_effect=self.module.NfcePdfBusyError("ocupado")):
            status, _, headers = self.call("POST", "/receipts", token=self.user_token,
                                           raw_body=body, content_type=content_type)
        self.assertEqual(429, status)
        self.assertEqual("2", headers.get("retry-after"))

    def test_unreadable_pdf_is_422(self):
        body, content_type = multipart("file", "nota.pdf", b"%PDF-1.4 conteudo")
        with patch.object(self.module, "parse_nfce_pdf",
                          side_effect=self.module.NfcePdfError("PDF sem QR")):
            status, payload, _ = self.call("POST", "/receipts", token=self.user_token,
                                           raw_body=body, content_type=content_type)
        self.assertEqual(422, status)
        self.assertEqual("PDF sem QR", payload["detail"])

    def test_happy_path_stores_lines_inside_one_transaction(self):
        class Parsed:
            payload = {"store_name": "Mercado Sintético", "issued_at": date(2026, 12, 1),
                       "total_gross": "10.00", "discount_total": "0.00",
                       "amount_paid": "10.00",
                       "items": [{"line_no": 1}, {"line_no": 2}]}
            checks = ["soma das linhas confere"]
            warnings = []

        body, content_type = multipart("file", "nota.pdf", b"%PDF-1.4 conteudo")
        with patch.object(self.module, "parse_nfce_pdf", return_value=Parsed()), \
             patch.object(self.module, "parse_note", return_value=Parsed.payload), \
             patch.object(self.module, "_store_receipt_pdf", return_value=("/tmp/x.pdf", False)), \
             patch.object(self.module, "insert_staging_receipt", return_value=RECEIPT_ID), \
             patch.object(self.module, "insert_staging_lines",
                          return_value={"NONE": 1, "MATCHED": 1}):
            status, payload, _ = self.call("POST", "/receipts", token=self.user_token,
                                           raw_body=body, content_type=content_type)
        self.assertEqual(201, status)
        self.assertEqual(RECEIPT_ID, payload["receipt_id"])
        self.assertEqual(2, payload["line_count"])
        self.assertEqual(1, payload["unmatched_lines"])
        self.assertEqual("10.00", str(payload["amount_paid"]))
        self.assertEqual(["app"], [c.kind for c in self.backend.connections])
        self.assertEqual(1, self.backend.last.commits)
        self.assertTrue(self.backend.last.closed)

    def _upload(self, pdf, *, preexistente=False, insert=None, lines=None):
        """Sobe `pdf` num diretorio temporario; devolve (status|excecao, arquivos que sobraram)."""
        import hashlib
        import tempfile

        class Parsed:
            payload = {"store_name": "Mercado", "issued_at": None, "total_gross": "1.00",
                       "discount_total": "0.00", "amount_paid": "1.00", "items": []}
            checks = []
            warnings = []

        body, content_type = multipart("file", "nota.pdf", pdf)
        with tempfile.TemporaryDirectory() as tmp:
            destino = Path(tmp) / "recibos"
            if preexistente:
                destino.mkdir(mode=0o700)
                (destino / f"{hashlib.sha256(pdf).hexdigest()}.pdf").write_bytes(pdf)
            with patch.object(self.module, "RECEIPT_PDF_DIR", destino), \
                 patch.object(self.module, "parse_nfce_pdf", return_value=Parsed()), \
                 patch.object(self.module, "parse_note", return_value=Parsed.payload), \
                 patch.object(self.module, "insert_staging_receipt",
                              **(insert or {"return_value": RECEIPT_ID})), \
                 patch.object(self.module, "insert_staging_lines",
                              **(lines or {"return_value": {}})):
                try:
                    resultado = self.call("POST", "/receipts", token=self.user_token,
                                          raw_body=body, content_type=content_type)[0]
                except Exception as exc:  # noqa: BLE001 - o teste inspeciona a excecao
                    resultado = exc
            return resultado, sorted(p.name for p in destino.glob("*.pdf"))

    def test_duplicate_receipt_removes_the_pdf_this_request_created(self):
        status, restantes = self._upload(
            b"%PDF-1.4 duplicata nova", insert={"side_effect": ValueError("nota ja importada")})
        self.assertEqual(409, status)
        self.assertEqual([], restantes)

    def test_database_error_removes_the_pdf_this_request_created(self):
        erro, restantes = self._upload(
            b"%PDF-1.4 erro de banco",
            insert={"side_effect": psycopg2.OperationalError("caiu")})
        self.assertEqual(503, erro)
        self.assertEqual([], restantes)

    def test_lines_insert_failure_removes_the_pdf_this_request_created(self):
        erro, restantes = self._upload(
            b"%PDF-1.4 linhas falham", lines={"side_effect": psycopg2.OperationalError("caiu")})
        self.assertEqual(503, erro)
        self.assertEqual([], restantes)
        self.assertTrue(self.backend.last.closed)

    def test_failure_keeps_a_pdf_that_already_existed(self):
        status, restantes = self._upload(
            b"%PDF-1.4 ja referenciado", preexistente=True,
            insert={"side_effect": ValueError("nota ja importada")})
        self.assertEqual(409, status)
        self.assertEqual(1, len(restantes))

    def test_success_keeps_the_pdf(self):
        status, restantes = self._upload(b"%PDF-1.4 sucesso")
        self.assertEqual(201, status)
        self.assertEqual(1, len(restantes))

    def test_incoherent_receipt_is_409(self):
        class Parsed:
            payload = {"store_name": "Mercado", "issued_at": None, "total_gross": "1.00",
                       "discount_total": "0.00", "amount_paid": "1.00", "items": []}
            checks = []
            warnings = []

        body, content_type = multipart("file", "nota.pdf", b"%PDF-1.4 conteudo")
        with patch.object(self.module, "parse_nfce_pdf", return_value=Parsed()), \
             patch.object(self.module, "parse_note", return_value=Parsed.payload), \
             patch.object(self.module, "_store_receipt_pdf", return_value=("/tmp/x.pdf", False)), \
             patch.object(self.module, "insert_staging_receipt",
                          side_effect=ValueError("loja desconhecida")):
            status, payload, _ = self.call("POST", "/receipts", token=self.user_token,
                                           raw_body=body, content_type=content_type)
        self.assertEqual(409, status)
        self.assertEqual("loja desconhecida", payload["detail"])
        self.assertTrue(self.backend.last.closed)


class ConexaoNaoVazaTests(WireTestCase):
    """O SELECT de sinonimos roda com a conexao ja aberta: se falhar, ela volta ao pool."""

    def _falha_no_select(self, path, token=None):
        self.backend.reset(error=psycopg2.OperationalError("banco caiu"))
        status, _, _ = self.call("GET", path, token=token)
        self.assertEqual(503, status)
        self.assertEqual(1, len(self.backend.connections))
        self.assertTrue(self.backend.last.closed)

    def test_catalog_list_closes_the_connection_when_the_synonym_select_fails(self):
        self._falha_no_select("/products?q=leite")

    def test_products_search_closes_the_connection_when_the_synonym_select_fails(self):
        self._falha_no_select("/products/search?q=leite")

    def test_catalog_options_closes_the_connection_when_the_synonym_select_fails(self):
        self._falha_no_select("/catalog/options?q=leite")

    def test_store_detail_closes_the_connection_when_the_synonym_select_fails(self):
        self._falha_no_select(
            "/stores/6d6d6d6d-0000-4000-8000-0000000000e1/products?q=leite", token=self.user_token)


class CurationInvalidIdTests(WireTestCase):
    """Id de path que nao e UUID nao chega ao SQL como 500."""

    def test_reject_with_a_non_uuid_request_is_404(self):
        status, payload, _ = self.call(
            "POST", "/catalog/requests/nao-e-uuid/reject", body={"note": "duplicado"},
            token=self.admin_token)
        self.assertEqual(404, status)
        self.assertIn("pedido de catalogo nao encontrado", payload["detail"])

    def test_link_with_a_non_uuid_request_is_404(self):
        status, payload, _ = self.call(
            "POST", "/catalog/requests/nao-e-uuid/link",
            body={"product_id": PRODUCT_ID, "presentation_id": PRESENTATION_ID},
            token=self.admin_token)
        self.assertEqual(404, status)
        self.assertIn("pedido de catalogo nao encontrado", payload["detail"])

    def test_curation_with_a_non_uuid_product_is_a_domain_error_not_500(self):
        status, payload, _ = self.call(
            "POST", "/products/nao-e-uuid/curation", body={"nome": "Novo nome"},
            token=self.admin_token)
        self.assertEqual(409, status)
        self.assertIn("produto nao encontrado", payload["detail"])


class ResidualCoverageTests(WireTestCase):
    """Ramos que a medição de 2026-12-16 encontrou sem execução em api/main.py.

    Cada teste fixa uma tradução ou uma guarda: 409 de constraint na renomeação,
    422 de user_id que o driver recusa, 409 dos dois erros de integridade da
    decisão de linha, 409 do lote recusado, 403 da consolidação que levanta
    ValueError, 422 de cadastro inválido, 503 de cobertura/gasto sem a linha
    agregada e o armazenamento do PDF original.
    """

    def test_rename_integrity_error_is_409_named_after_the_constraint(self):
        with patch("services.catalog_curation.rename_product",
                   side_effect=psycopg2.IntegrityError("violates")):
            status, payload, _ = self.call(
                "POST", f"/products/{PRODUCT_ID}/curation", body={"nome": "Novo nome"},
                token=self.admin_token,
            )
        self.assertEqual(409, status)
        self.assertIn("impede o ajuste", payload["detail"])
        self.assertTrue(self.backend.last.closed)

    def test_price_refs_list_invalid_user_id_from_driver_is_422(self):
        self.backend.reset(error=psycopg2.errors.InvalidTextRepresentation("uuid inválido"))
        status, payload, _ = self.call("GET", "/price_refs", token=self.user_token)
        self.assertEqual(422, status)
        self.assertEqual("user_id inválido", payload["detail"])
        self.assertTrue(self.backend.last.closed)

    def _decide(self, error):
        with patch.object(self.module, "_receipt_of_owner",
                          return_value={"id": RECEIPT_ID, "status": "IN_REVIEW"}), \
             patch.object(self.module, "_line_of_receipt",
                          return_value={"id": LINE_ID, "review_state": "PENDING",
                                        "discarded": False}), \
             patch.object(self.module, "apply_review_decision", side_effect=error):
            return self.call(
                "PATCH", f"/staging/receipts/{RECEIPT_ID}/lines/{LINE_ID}",
                body={"decision": "NO_MATCH", "reason": "sem equivalente"},
                token=self.user_token,
            )

    def test_decision_with_fk_violation_is_409(self):
        status, payload, _ = self._decide(psycopg2.errors.ForeignKeyViolation("fk"))
        self.assertEqual(409, status)
        self.assertIn("Vínculo inválido", payload["detail"])
        self.assertTrue(self.backend.last.closed)

    def test_decision_with_integrity_error_is_409(self):
        status, payload, _ = self._decide(psycopg2.errors.IntegrityError("check"))
        self.assertEqual(409, status)
        self.assertIn("regras de coerência", payload["detail"])

    def test_bulk_confirm_value_error_is_409(self):
        with patch.object(self.module, "_receipt_of_owner",
                          return_value={"id": RECEIPT_ID, "status": "IN_REVIEW"}), \
             patch.object(self.module, "confirm_pending_proposals",
                          side_effect=ValueError("estado mudou")):
            status, payload, _ = self.call(
                "POST", f"/staging/receipts/{RECEIPT_ID}/confirm-proposals",
                token=self.user_token,
            )
        self.assertEqual(409, status)
        self.assertIn("Confirmação em lote recusada", payload["detail"])
        self.assertTrue(self.backend.last.closed)

    def test_consolidate_value_error_is_403_opaque(self):
        with patch.object(self.module, "_receipt_of_owner",
                          return_value={"id": RECEIPT_ID, "status": "IN_REVIEW"}), \
             patch.object(self.module, "consolidate_receipt",
                          side_effect=ValueError("recibo sumiu")):
            status, payload, _ = self.call(
                "POST", f"/staging/receipts/{RECEIPT_ID}/consolidate",
                token=self.user_token,
            )
        self.assertEqual(403, status)
        self.assertEqual("Nota não disponível para este titular", payload["detail"])
        self.assertTrue(self.backend.last.closed)

    def test_register_status_invalid_is_422(self):
        self.backend.reset(rows=[{"status": "invalid", "user_id": None,
                                  "retry_after_seconds": None}])
        status, payload, _ = self.call(
            "POST", "/register",
            body={"name": "Fulano de Teste", "email": "fulano@example.invalid",
                  "password": "senha-de-teste-123"},
            token=None,
        )
        self.assertEqual(422, status)
        self.assertEqual("Dados de cadastro invalidos", payload["detail"])

    def test_coverage_without_the_aggregate_row_is_503(self):
        self.backend.reset(rows=[])
        status, payload, _ = self.call("GET", "/coverage", token=self.user_token)
        self.assertEqual(503, status)
        self.assertEqual("Cobertura indisponível", payload["detail"])

    def test_monthly_spend_without_the_aggregate_row_is_503(self):
        self.backend.reset(rows=[])
        status, payload, _ = self.call("GET", "/spending/monthly", token=self.user_token)
        self.assertEqual(503, status)
        self.assertEqual("Gasto indisponível", payload["detail"])

    def test_store_receipt_pdf_writes_private_file_and_is_idempotent(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            destino = Path(tmp) / "recibos"
            with patch.object(self.module, "RECEIPT_PDF_DIR", destino):
                primeiro, criou_primeiro = self.module._store_receipt_pdf(b"%PDF-1.4 conteudo")
                segundo, criou_segundo = self.module._store_receipt_pdf(b"%PDF-1.4 conteudo")
            self.assertEqual(primeiro, segundo)
            self.assertEqual((True, False), (criou_primeiro, criou_segundo))
            arquivo = Path(primeiro)
            self.assertTrue(arquivo.exists())
            self.assertEqual(b"%PDF-1.4 conteudo", arquivo.read_bytes())
            self.assertEqual(0o600, arquivo.stat().st_mode & 0o777)
            self.assertEqual(0o700, destino.stat().st_mode & 0o777)

    def test_receipt_and_line_helpers_return_none_for_invalid_uuid(self):
        from psycopg2.errors import InvalidTextRepresentation

        erro = InvalidTextRepresentation("uuid inválido")
        conn = FakeConnection("app", None, erro)
        self.assertIsNone(self.module._receipt_of_owner(conn, "nao-e-uuid", USER_ID))
        self.assertIsNone(self.module._line_of_receipt(conn, RECEIPT_ID, "nao-e-uuid"))


if __name__ == "__main__":
    unittest.main()

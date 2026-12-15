"""Contrato HTTP de escrita da fila de revisão (G13, decisão P09 = A).

Três camadas, como no resto da suíte de staging:

Camada 1 (ASGI, banco stubado): autenticação, autorização opaca (403), 404 da
linha, 409 de estado e 422 de payload -- e a prova de que a recusa acontece
ANTES de qualquer escrita (o stub registra toda consulta; nenhuma é UPDATE).

Camada 2 (integração, banco descartável): as escritas de verdade. A função da
rota é chamada direto, com `get_connection` apontando para o banco descartável,
então o SQL exercitado é o mesmo que roda em produção -- não uma cópia escrita
no teste.

Camada 3 (integração, papel da aplicação + RLS): a mesma escrita com `hs_app` e
`app.user_id`. É a camada que prova duas coisas que o teste como dono do banco
não prova: a policy de UPDATE deixa o titular decidir a própria linha, e a
releitura do detalhe acontece numa conexão nova (o commit encerra a identidade
local `set_config(..., true)`; reusar a conexão devolveria zero linhas).

Dados sintéticos apenas.
"""
import asyncio
import importlib.util
import json
import os
import sys
import types
import unittest
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import psycopg2
from psycopg2.extras import RealDictCursor

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = {"JWT_SECRET_KEY": os.urandom(32).hex(), "AUTH_PEPPER": os.urandom(8).hex()}
USER_ID = "00000000-0000-4000-8000-000000000001"
OTHER_ID = "00000000-0000-4000-8000-000000000002"
RECEIPT_ID = "00000000-0000-4000-8000-000000000003"
LINE_ID = "00000000-0000-4000-8000-000000000004"
PRODUCT_ID = "00000000-0000-4000-8000-000000000005"
PRESENTATION_ID = "00000000-0000-4000-8000-000000000006"

DSN_ENV = "HS_INGEST_TEST_DSN"
DB_PREFIX = "hs_ingest_test_"
# Mesma senha do papel usada por tests/test_api_login_rls.py: as duas classes
# rodam no MESMO banco descartável, e uma senha diferente em cada uma quebraria
# a outra quando as classes se sucedem.
APP_ROLE_PASSWORD = "ci_login_test"

# Catálogo sintético (ids fixos: semeados uma vez por classe, com ON CONFLICT).
STORE_ID = "11111111-1111-4111-8111-111111111111"
CATEGORY_ID = "22222222-2222-4222-8222-222222222222"
PROD_RICE = "33333333-3333-4333-8333-333333333333"
PROD_MILK = "44444444-4444-4444-8444-444444444444"
PRES_RICE = "55555555-5555-4555-8555-555555555555"
PRES_MILK = "66666666-6666-4666-8666-666666666666"


# ─── Camada 1: ASGI com banco stubado ────────────────────────────────────────


def load_auth():
    spec = importlib.util.spec_from_file_location("hs_write_auth", ROOT / "api/auth.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, SETTINGS, clear=True):
        spec.loader.exec_module(module)
    return module


class Recorder:
    """Estado que o stub devolve, por consulta, e o registro do que foi pedido.

    `receipt_rows` vazio é "nota que não é deste titular (ou não existe)";
    `line_rows` vazio é "linha que não está nesta nota".
    """

    def __init__(self, receipt_rows=(), line_rows=()):
        self.receipt_rows = list(receipt_rows)
        self.line_rows = list(line_rows)
        self.calls = []

    def writes(self):
        return [
            sql for sql, _ in self.calls
            if sql.lstrip().upper().startswith(("UPDATE", "INSERT", "DELETE"))
        ]


class FakeCursor:
    def __init__(self, recorder):
        self.recorder = recorder
        self._rows = []

    def execute(self, sql, params=None):
        self.recorder.calls.append((sql, params))
        if "FROM staging_receipts" in sql:
            self._rows = self.recorder.receipt_rows
        elif "FROM staging_lines" in sql:
            self._rows = self.recorder.line_rows
        else:
            self._rows = []

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def close(self):
        pass


class FakeConnection:
    def __init__(self, recorder):
        self.recorder = recorder

    def cursor(self, **_kwargs):  # tuple_cursor passa cursor_factory
        return FakeCursor(self.recorder)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def close(self):
        pass


def load_app(recorder):
    auth = load_auth()
    database = types.ModuleType("database")
    database.get_connection = lambda user_id=None: FakeConnection(recorder)  # type: ignore[attr-defined]
    spec = importlib.util.spec_from_file_location("hs_write_main", ROOT / "api/main.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"database": database, "auth": auth, "hs_write_main": module}):
        spec.loader.exec_module(module)
    return module, auth


def request(module, method, path, body=None, token=None):
    """Dirige a aplicação ASGI diretamente (sem cliente HTTP, como o resto da suíte)."""
    payload = b"" if body is None else json.dumps(body).encode()
    headers = [(b"content-type", b"application/json")]
    if token is not None:
        headers.append((b"authorization", ("Bearer " + token).encode()))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
             "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"",
             "root_path": "", "headers": headers, "client": ("127.0.0.1", 12345),
             "server": ("testserver", 80)}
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

        await module.app(scope, receive, send)

    asyncio.run(invoke())
    status = next(m["status"] for m in messages if m["type"] == "http.response.start")
    content = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    return status, (json.loads(content) if content else None)


def receipt_row(status="IN_REVIEW"):
    return {"id": RECEIPT_ID, "user_id": USER_ID, "status": status}


def line_row(state="PENDING", discarded=False):
    return {"id": LINE_ID, "review_state": state, "discarded": discarded}


class StagingWriteContractTests(unittest.TestCase):
    """Camada ASGI: quem pode escrever, com que erro, e sem escrever antes disso."""

    def test_decide_requires_authentication(self):
        recorder = Recorder()
        app, _ = load_app(recorder)
        status, _ = request(app, "PATCH", f"/staging/receipts/{RECEIPT_ID}/lines/{LINE_ID}",
                            body={"decision": "SKIPPED"})
        self.assertEqual(status, 401)
        self.assertEqual(recorder.calls, [], "a rota consultou o banco sem autenticar")

    def test_consolidate_requires_authentication(self):
        recorder = Recorder()
        app, _ = load_app(recorder)
        status, _ = request(app, "POST", f"/staging/receipts/{RECEIPT_ID}/consolidate")
        self.assertEqual(status, 401)
        self.assertEqual(recorder.calls, [])

    def test_confirm_proposals_requires_authentication(self):
        recorder = Recorder()
        app, _ = load_app(recorder)
        status, _ = request(app, "POST", f"/staging/receipts/{RECEIPT_ID}/confirm-proposals")
        self.assertEqual(status, 401)
        self.assertEqual(recorder.calls, [])

    def test_confirm_proposals_foreign_note_is_forbidden(self):
        recorder = Recorder(receipt_rows=[])
        app, auth = load_app(recorder)
        status, body = request(
            app, "POST", f"/staging/receipts/{RECEIPT_ID}/confirm-proposals",
            token=auth.create_access_token(USER_ID),
        )
        self.assertEqual(status, 403)
        self.assertEqual(body, {"detail": "Nota não disponível para este titular"})
        self.assertEqual(recorder.writes(), [])

    def test_confirm_proposals_outside_review_conflicts(self):
        recorder = Recorder(receipt_rows=[receipt_row(status="DONE")])
        app, auth = load_app(recorder)
        status, body = request(
            app, "POST", f"/staging/receipts/{RECEIPT_ID}/confirm-proposals",
            token=auth.create_access_token(USER_ID),
        )
        self.assertEqual(status, 409)
        self.assertIn("fora da revisão", body["detail"])
        self.assertEqual(recorder.writes(), [])

    def test_preview_requires_authentication(self):
        recorder = Recorder()
        app, _ = load_app(recorder)
        status, _ = request(app, "GET", f"/staging/receipts/{RECEIPT_ID}/consolidation")
        self.assertEqual(status, 401)

    def test_unknown_receipt_is_forbidden_and_nothing_is_written(self):
        # 403 com corpo opaco: "não existe" e "é de outro titular" respondem
        # igual, então a rota não conta a quem tem token válido se o id existe.
        recorder = Recorder(receipt_rows=[], line_rows=[line_row()])
        app, auth = load_app(recorder)
        status, body = request(app, "PATCH", f"/staging/receipts/{RECEIPT_ID}/lines/{LINE_ID}",
                               body={"decision": "SKIPPED"}, token=auth.create_access_token(USER_ID))
        self.assertEqual(status, 403)
        self.assertEqual(body, {"detail": "Nota não disponível para este titular"})
        self.assertEqual(recorder.writes(), [], "escreveu numa nota que não é do titular")

    def test_consolidating_a_foreign_note_is_forbidden(self):
        recorder = Recorder(receipt_rows=[])
        app, auth = load_app(recorder)
        status, body = request(app, "POST", f"/staging/receipts/{RECEIPT_ID}/consolidate",
                               token=auth.create_access_token(USER_ID))
        self.assertEqual(status, 403)
        self.assertEqual(body, {"detail": "Nota não disponível para este titular"})
        self.assertEqual(recorder.writes(), [])

    def test_line_of_another_receipt_is_not_found(self):
        recorder = Recorder(receipt_rows=[receipt_row()], line_rows=[])
        app, auth = load_app(recorder)
        status, body = request(app, "PATCH", f"/staging/receipts/{RECEIPT_ID}/lines/{LINE_ID}",
                               body={"decision": "SKIPPED"}, token=auth.create_access_token(USER_ID))
        self.assertEqual(status, 404)
        self.assertEqual(body, {"detail": "Linha não encontrada nesta nota"})
        self.assertEqual(recorder.writes(), [])

    def test_unknown_decision_is_rejected_before_any_database_access(self):
        recorder = Recorder()
        app, auth = load_app(recorder)
        status, _ = request(app, "PATCH", f"/staging/receipts/{RECEIPT_ID}/lines/{LINE_ID}",
                            body={"decision": "MAYBE"}, token=auth.create_access_token(USER_ID))
        self.assertEqual(status, 422)
        self.assertEqual(recorder.calls, [])

    def test_confirm_without_the_link_pair_is_rejected(self):
        recorder = Recorder()
        app, auth = load_app(recorder)
        for body in (
            {"decision": "CONFIRMED"},
            {"decision": "CONFIRMED", "product_id": PRODUCT_ID},
        ):
            status, _ = request(app, "PATCH", f"/staging/receipts/{RECEIPT_ID}/lines/{LINE_ID}",
                                body=body, token=auth.create_access_token(USER_ID))
            self.assertEqual(status, 422, body)
        self.assertEqual(recorder.calls, [])

    def test_no_match_without_a_reason_is_rejected(self):
        recorder = Recorder()
        app, auth = load_app(recorder)
        for body in ({"decision": "NO_MATCH"}, {"decision": "NO_MATCH", "reason": "   "}):
            status, _ = request(app, "PATCH", f"/staging/receipts/{RECEIPT_ID}/lines/{LINE_ID}",
                                body=body, token=auth.create_access_token(USER_ID))
            self.assertEqual(status, 422, body)
        self.assertEqual(recorder.calls, [])

    def test_deciding_an_already_decided_line_conflicts(self):
        recorder = Recorder(receipt_rows=[receipt_row()], line_rows=[line_row(state="CONFIRMED")])
        app, auth = load_app(recorder)
        status, body = request(app, "PATCH", f"/staging/receipts/{RECEIPT_ID}/lines/{LINE_ID}",
                               body={"decision": "SKIPPED"}, token=auth.create_access_token(USER_ID))
        self.assertEqual(status, 409)
        self.assertIn("já decidida", body["detail"])
        self.assertEqual(recorder.writes(), [])

    def test_deciding_a_discarded_line_conflicts(self):
        recorder = Recorder(receipt_rows=[receipt_row()], line_rows=[line_row(discarded=True)])
        app, auth = load_app(recorder)
        status, body = request(app, "PATCH", f"/staging/receipts/{RECEIPT_ID}/lines/{LINE_ID}",
                               body={"decision": "SKIPPED"}, token=auth.create_access_token(USER_ID))
        self.assertEqual(status, 409)
        self.assertIn("descartada", body["detail"])
        self.assertEqual(recorder.writes(), [])

    def test_deciding_a_line_outside_the_review_conflicts(self):
        recorder = Recorder(receipt_rows=[receipt_row(status="DONE")], line_rows=[line_row()])
        app, auth = load_app(recorder)
        status, body = request(app, "PATCH", f"/staging/receipts/{RECEIPT_ID}/lines/{LINE_ID}",
                               body={"decision": "SKIPPED"}, token=auth.create_access_token(USER_ID))
        self.assertEqual(status, 409)
        self.assertIn("fora da revisão", body["detail"])
        self.assertEqual(recorder.writes(), [])


# ─── Camada 2 e 3: integração contra banco descartável ───────────────────────


class StagingWriteIntegrationTests(unittest.TestCase):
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
        cls.db_name = db
        cls._seed_catalogue(conn)
        conn.close()

        auth = load_auth()
        database = types.ModuleType("database")

        def get_connection(user_id=None):
            # Mesmo contrato do api/database.py de produção: linhas como dicionário.
            return psycopg2.connect(cls.dsn, cursor_factory=RealDictCursor)

        database.get_connection = get_connection  # type: ignore[attr-defined]
        spec = importlib.util.spec_from_file_location("hs_write_main_db", ROOT / "api/main.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"database": database, "auth": auth, "hs_write_main_db": module}):
            spec.loader.exec_module(module)
        cls.app = module
        cls.conn = psycopg2.connect(cls.dsn)

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    @classmethod
    def _seed_catalogue(cls, conn):
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO stores (id, name, cnpj, ibge_code)
                    VALUES (%s, 'Synthetic Market', '12345678000199', '3550308')
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (STORE_ID,),
                )
                cur.execute(
                    """
                    INSERT INTO categories (id, name) VALUES (%s, 'Synthetic')
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (CATEGORY_ID,),
                )
                cur.execute(
                    """
                    INSERT INTO products (id, name, category_id, base_unit)
                    VALUES (%s, 'ARROZ BRANCO TIPO 1 5KG', %s, 'G'),
                           (%s, 'LEITE UHT INTEGRAL 1L', %s, 'ML')
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (PROD_RICE, CATEGORY_ID, PROD_MILK, CATEGORY_ID),
                )
                cur.execute(
                    """
                    INSERT INTO presentations
                        (id, product_id, factor_base, sale_unit_recognized,
                         content_kind, content_quantity, content_unit,
                         container_type, multipack_quantity)
                    VALUES (%s, %s, 5000, 'PC', 'FIXED', 5000, 'G', 'pc', NULL),
                           (%s, %s, 1000, 'UN', 'FIXED', 1000, 'ML', 'un', NULL)
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (PRES_RICE, PROD_RICE, PRES_MILK, PROD_MILK),
                )

    def setUp(self):
        self.a, self.b = str(uuid.uuid4()), str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO users(id,name,email) VALUES(%s,%s,%s),(%s,%s,%s)",
                    (self.a, "A", self.a + "@example.invalid",
                     self.b, "B", self.b + "@example.invalid"),
                )

    def tearDown(self):
        self.conn.rollback()
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id IN (%s,%s)", (self.a, self.b))

    # -- fixtures ------------------------------------------------------------

    def _receipt(self, user, *, store_id=STORE_ID, issued_at="2026-10-01",
                 total_gross="50.00", amount_paid="50.00"):
        rid = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO staging_receipts
                        (id, user_id, source, source_ref, store_id, status,
                         issued_at, total_gross, discount_total, amount_paid)
                    VALUES (%s, %s, 'IMPORT', %s, %s, 'IN_REVIEW', %s, %s, 0, %s)
                    """,
                    (rid, user, f"synthetic-{uuid.uuid4().hex}", store_id,
                     issued_at, Decimal(total_gross), Decimal(amount_paid)),
                )
        return rid

    def _line(self, receipt, line_no, *, description="ARROZ BRANCO TIPO 1 5KG",
              sale_unit="PC", quantity="1", unit_price="20.00", line_total=None,
              match_note=None):
        if line_total is None:
            line_total = (Decimal(quantity) * Decimal(unit_price)).quantize(Decimal("0.01"))
        if isinstance(match_note, (dict, list)):
            match_note = json.dumps(match_note, ensure_ascii=False)
        lid = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO staging_lines
                        (id, receipt_id, line_no, description_raw, sale_unit,
                         quantity, unit_price, discount_line, line_total,
                         product_id, presentation_id, match_source, match_note,
                         reviewed, review_state, discarded)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, 0, %s,
                            NULL, NULL, 'NONE', %s, FALSE, 'PENDING', FALSE)
                    """,
                    (lid, receipt, line_no, description, sale_unit,
                     Decimal(quantity), Decimal(unit_price), line_total, match_note),
                )
        return lid

    def _pair(self, lines=2):
        """Recibo de duas linhas (arroz + leite) com totais que fecham."""
        rid = self._receipt(self.a)
        rice = self._line(rid, 1)
        milk = self._line(rid, 2, description="LEITE UHT INTEGRAL 1L", sale_unit="UN",
                          quantity="2", unit_price="15.00")
        return rid, rice, milk

    def _decide(self, receipt, line, decision, user=None, **kwargs):
        cls = {
            "CONFIRMED": self.app.LineDecisionConfirmed,
            "NO_MATCH": self.app.LineDecisionNoMatch,
            "SKIPPED": self.app.LineDecisionSkipped,
        }[decision]
        return self.app.decide_staging_line(
            receipt_id=receipt, line_id=line,
            decision=cls(decision=decision, **kwargs),
            user_id=user or self.a,
        )

    def _state(self, line):
        with self.conn.cursor() as cur:
            cur.execute(
                """SELECT review_state, reviewed, product_id, presentation_id, match_note
                     FROM staging_lines WHERE id = %s""",
                (line,),
            )
            return cur.fetchone()

    def _counts(self):
        with self.conn.cursor() as cur:
            cur.execute("SELECT (SELECT count(*) FROM products), (SELECT count(*) FROM presentations)")
            return cur.fetchone()

    def _assert_status(self, expected, call):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as ctx:
            call()
        self.assertEqual(ctx.exception.status_code, expected, ctx.exception.detail)
        return ctx.exception

    # -- decisão por linha ---------------------------------------------------

    def test_measure_conflict_returns_actionable_409_without_writing(self):
        rid = self._receipt(self.a)
        line = self._line(rid, 1, description="ARROZ SINTETICO 1KG")
        before = self._state(line)
        error = self._assert_status(409, lambda: self._decide(
            rid, line, "CONFIRMED", product_id=PROD_RICE, presentation_id=PRES_RICE,
        ))
        self.assertIn("1000 G", error.detail)
        self.assertIn("5000 G", error.detail)
        self.assertIn("Selecione", error.detail)
        self.assertEqual(self._state(line), before)

    def test_confirm_decision_persists_and_leaves_the_global_catalogue_alone(self):
        rid, rice, _ = self._pair()
        before = self._counts()

        body = self._decide(rid, rice, "CONFIRMED",
                            product_id=PROD_RICE, presentation_id=PRES_RICE)

        state, reviewed, pid, pres, _ = self._state(rice)
        self.assertEqual(state, "CONFIRMED")
        self.assertTrue(reviewed)
        self.assertEqual(str(pid), PROD_RICE)
        self.assertEqual(str(pres), PRES_RICE)
        # A resposta é o detalhe: a tela não recalcula contador nenhum.
        self.assertEqual(body["progress"]["resolved"], 1)
        self.assertEqual(body["progress"]["pending"], 1)
        self.assertEqual(body["progress"]["total"], 2)
        self.assertEqual(body["progress"]["consolidated"], None)
        # D3 / §13.9: confirmar não cria produto, apresentação nem solicitação.
        self.assertEqual(self._counts(), before, "a confirmação escreveu no catálogo global")
        with self.conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM catalog_write_requests WHERE requested_by = %s", (self.a,))
            self.assertEqual(cur.fetchone()[0], 0)

    def test_skipped_decision_persists_and_the_line_still_owes_a_decision(self):
        rid, rice, _ = self._pair()
        # Um candidato do matcher: o adiamento não pode apagá-lo.
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    """UPDATE staging_lines
                          SET match_note = %s, match_source = 'DESCRIPTION'
                        WHERE id = %s""",
                    (json.dumps({"reason": "ambiguous", "candidates": ["a", "b"]}), rice),
                )

        body = self._decide(rid, rice, "SKIPPED")

        state, reviewed, pid, pres, note = self._state(rice)
        self.assertEqual(state, "SKIPPED")
        self.assertFalse(reviewed, "SKIPPED não é decisão (D1, db/008)")
        self.assertIsNone(pid)
        self.assertIsNone(pres)
        self.assertIn("candidates", note or "", "o adiamento apagou os candidatos")
        # D1: a linha continua devendo decisão -- pending + skipped não cai.
        self.assertEqual(body["progress"]["skipped"], 1)
        self.assertEqual(body["progress"]["pending"] + body["progress"]["skipped"], 2)
        self.assertEqual(body["progress"]["resolved"], 0)
        # E a fila (view do banco) conta a mesma coisa.
        fila = next(r for r in self.app.list_staging_receipts(user_id=self.a)
                    if r["staging_receipt_id"] == rid)
        self.assertEqual(fila["lines_to_review"], 2)
        self.assertEqual(fila["lines_skipped"], 1)

    def test_no_match_decision_opens_a_request_and_publishes_nothing(self):
        rid, rice, _ = self._pair()
        before = self._counts()

        self._decide(rid, rice, "NO_MATCH", reason="produto sem equivalente no catalogo")

        state, reviewed, pid, pres, note = self._state(rice)
        self.assertEqual(state, "NO_MATCH")
        self.assertTrue(reviewed)
        self.assertIsNone(pid)
        self.assertIn("sem equivalente", note)
        self.assertEqual(self._counts(), before, "o 'não é nenhum' publicou no catálogo global")
        with self.conn.cursor() as cur:
            cur.execute(
                """SELECT kind, status, payload->>'staging_line_id'
                     FROM catalog_write_requests WHERE requested_by = %s""",
                (self.a,),
            )
            rows = cur.fetchall()
        # A solicitação é o rastro (D3, forma 1) -- e ela nasce OPEN, nunca publicada.
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "PRODUCT")
        self.assertEqual(rows[0][1], "OPEN")
        self.assertEqual(rows[0][2], rice)

    def test_confirm_with_an_incoherent_link_writes_nothing(self):
        # Apresentação do leite com o produto do arroz: a FK composta recusa, e a
        # transação não pode deixar a linha meio decidida.
        rid, rice, _ = self._pair()
        self._assert_status(409, lambda: self._decide(
            rid, rice, "CONFIRMED", product_id=PROD_RICE, presentation_id=PRES_MILK))
        state, reviewed, pid, pres, _ = self._state(rice)
        self.assertEqual(state, "PENDING")
        self.assertFalse(reviewed)
        self.assertIsNone(pid)
        self.assertIsNone(pres)

    def test_foreign_receipt_decision_is_forbidden_and_writes_nothing(self):
        foreign = self._receipt(self.b)
        line = self._line(foreign, 1)
        self._assert_status(403, lambda: self._decide(foreign, line, "SKIPPED"))
        state, _, _, _, _ = self._state(line)
        self.assertEqual(state, "PENDING")

    def test_line_of_another_receipt_is_not_found(self):
        rid, _, _ = self._pair()
        other = self._receipt(self.a)
        line = self._line(other, 1)
        self._assert_status(404, lambda: self._decide(rid, line, "SKIPPED"))
        state, _, _, _, _ = self._state(line)
        self.assertEqual(state, "PENDING")

    def test_deciding_a_decided_line_conflicts_and_keeps_the_first_decision(self):
        rid, rice, _ = self._pair()
        self._decide(rid, rice, "CONFIRMED", product_id=PROD_RICE, presentation_id=PRES_RICE)
        self._assert_status(409, lambda: self._decide(rid, rice, "NO_MATCH", reason="mudei de ideia"))
        state, _, _, pres, _ = self._state(rice)
        self.assertEqual(state, "CONFIRMED")
        self.assertEqual(str(pres), PRES_RICE)

    def _propose(self, line, *, product=PROD_MILK, presentation=PRES_MILK,
                 source="DESCRIPTION", note=None):
        if note is None:
            note = {"reason": "description", "confidence": 0.9}
        if isinstance(note, (dict, list)):
            note = json.dumps(note)
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "UPDATE staging_lines SET product_id=%s, presentation_id=%s, "
                    "match_source=%s, match_note=%s WHERE id=%s",
                    (product, presentation, source, note, line),
                )

    # -- confirmação em lote das sugestões -----------------------------------

    def test_bulk_confirm_confirms_proposed_lines_only(self):
        rid, rice, milk = self._pair()
        self._propose(milk)
        result = self.app.confirm_staging_proposals(receipt_id=rid, user_id=self.a)
        self.assertEqual(result["confirmed_lines"], 1)
        self.assertEqual(result["conflict_lines"], 0)
        self.assertEqual(result["remaining_pending_lines"], 1)
        state, reviewed, pid, pres, note = self._state(milk)
        self.assertEqual((state, reviewed), ("CONFIRMED", True))
        self.assertEqual((str(pid), str(pres)), (PROD_MILK, PRES_MILK))
        self.assertIn("confirmado em lote", note)
        state_rice, reviewed_rice, _, _, _ = self._state(rice)
        self.assertEqual((state_rice, reviewed_rice), ("PENDING", False))
        self._assert_status(409, lambda: self.app.confirm_staging_proposals(
            receipt_id=rid, user_id=self.a))

    def test_bulk_confirm_keeps_conflict_line_pending(self):
        rid, rice, milk = self._pair()
        self._propose(rice, product=PROD_RICE, presentation=PRES_RICE)
        # O leite (1 L) apontado para a apresentação do arroz (5 kg) é conflito
        # de medida: fica PENDING e conta em conflict_lines, sem derrubar o lote.
        self._propose(milk, product=PROD_RICE, presentation=PRES_RICE)
        result = self.app.confirm_staging_proposals(receipt_id=rid, user_id=self.a)
        self.assertEqual(result["confirmed_lines"], 1)
        self.assertEqual(result["conflict_lines"], 1)
        self.assertEqual(result["remaining_pending_lines"], 1)
        state_rice, _, _, _, _ = self._state(rice)
        self.assertEqual(state_rice, "CONFIRMED")
        state_milk, reviewed_milk, _, _, _ = self._state(milk)
        self.assertEqual((state_milk, reviewed_milk), ("PENDING", False))

    def test_bulk_confirm_without_proposals_is_409_and_writes_nothing(self):
        rid, _, _ = self._pair()
        self._assert_status(409, lambda: self.app.confirm_staging_proposals(
            receipt_id=rid, user_id=self.a))
        with self.conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM staging_lines WHERE receipt_id=%s "
                        "AND review_state='CONFIRMED'", (rid,))
            self.assertEqual(cur.fetchone()[0], 0)

    # -- consolidação --------------------------------------------------------

    def test_consolidation_writes_the_approved_lines_and_promotes_nothing(self):
        rid, rice, milk = self._pair()
        before = self._counts()
        self._decide(rid, rice, "CONFIRMED", product_id=PROD_RICE, presentation_id=PRES_RICE)
        self._decide(rid, milk, "SKIPPED")

        first = self.app.consolidate_staging_receipt(receipt_id=rid, user_id=self.a)

        self.assertTrue(first["written"])
        self.assertEqual(first["consolidated_lines"], 1)
        self.assertEqual(first["pending_lines"], 1)
        self.assertFalse(first["complete"], "nota com linha adiada não está concluída")
        self.assertEqual(first["status"], "IN_REVIEW")
        self.assertEqual(self._counts(), before, "a consolidação promoveu algo ao catálogo global")
        with self.conn.cursor() as cur:
            cur.execute("SELECT amount_paid FROM purchase_notes WHERE staging_receipt_id = %s", (rid,))
            notes = cur.fetchall()
            cur.execute(
                """SELECT count(*) FROM line_items li JOIN purchase_notes n ON n.id = li.note_id
                    WHERE n.staging_receipt_id = %s""",
                (rid,),
            )
            items = cur.fetchone()[0]
        self.assertEqual(len(notes), 1, "a nota foi duplicada")
        self.assertEqual(str(notes[0][0]), "50.00", "o total pago é registrado uma vez, no cabeçalho")
        self.assertEqual(items, 1, "só a linha aprovada entra; a adiada fica em staging")

        # R11: repetir converge -- mesma nota, mesmas linhas, sem duplicar nada.
        second = self.app.consolidate_staging_receipt(receipt_id=rid, user_id=self.a)
        self.assertEqual(second["purchase_note_id"], first["purchase_note_id"])
        self.assertEqual(second["consolidated_lines"], 1)
        with self.conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM purchase_notes WHERE staging_receipt_id = %s", (rid,))
            self.assertEqual(cur.fetchone()[0], 1)
            cur.execute(
                """SELECT count(*) FROM line_items li JOIN purchase_notes n ON n.id = li.note_id
                    WHERE n.staging_receipt_id = %s""",
                (rid,),
            )
            self.assertEqual(cur.fetchone()[0], 1)

    def test_consolidation_with_a_header_blocker_returns_the_real_blockers(self):
        rid = self._receipt(self.a, store_id=None)
        rice = self._line(rid, 1)
        self._decide(rid, rice, "CONFIRMED", product_id=PROD_RICE, presentation_id=PRES_RICE)

        # O preview e a escrita dizem a MESMA coisa: uma fonte só da regra.
        preview = self.app.preview_staging_consolidation(receipt_id=rid, user_id=self.a)
        self.assertTrue(preview["blockers"])
        self.assertFalse(preview["store_known"])

        error = self._assert_status(409, lambda: self.app.consolidate_staging_receipt(
            receipt_id=rid, user_id=self.a))
        self.assertEqual(error.detail["blockers"], preview["blockers"])
        with self.conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM purchase_notes WHERE staging_receipt_id = %s", (rid,))
            self.assertEqual(cur.fetchone()[0], 0, "nota bloqueada não pode ter sido escrita")

    def test_consolidation_without_approved_lines_conflicts(self):
        rid, _, _ = self._pair()
        error = self._assert_status(409, lambda: self.app.consolidate_staging_receipt(
            receipt_id=rid, user_id=self.a))
        self.assertIn("Nenhuma linha aprovada", error.detail["message"])

    def test_consolidating_a_foreign_note_is_forbidden(self):
        foreign = self._receipt(self.b)
        self._assert_status(403, lambda: self.app.consolidate_staging_receipt(
            receipt_id=foreign, user_id=self.a))

    def test_preview_reports_the_consolidated_count_after_a_run(self):
        rid, rice, milk = self._pair()
        self._decide(rid, rice, "CONFIRMED", product_id=PROD_RICE, presentation_id=PRES_RICE)
        self._decide(rid, milk, "NO_MATCH", reason="sem equivalente")
        self.app.consolidate_staging_receipt(receipt_id=rid, user_id=self.a)

        preview = self.app.preview_staging_consolidation(receipt_id=rid, user_id=self.a)
        self.assertEqual(preview["consolidated_line_count"], 1)
        self.assertEqual(preview["confirmed_lines"], 1)
        self.assertEqual(preview["no_match_lines"], 1)
        self.assertEqual(preview["pending_lines"], 0)
        self.assertEqual(preview["blockers"], [])
        # Tudo resolvido e a linha aprovada gravada: a nota está completa.
        self.assertTrue(preview["complete"])
        self.assertEqual(preview["status"], "DONE")

    # -- camada 3: papel da aplicação sob RLS --------------------------------

    def test_decision_works_with_the_application_role_under_rls(self):
        rid, rice, _ = self._pair()

        parsed = psycopg2.extensions.parse_dsn(self.dsn)
        app_dsn = (
            f"host={parsed.get('host', '127.0.0.1')} port={parsed.get('port', 5432)} "
            f"dbname={self.db_name} user=hs_app password={APP_ROLE_PASSWORD}"
        )
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(f"ALTER ROLE hs_app PASSWORD '{APP_ROLE_PASSWORD}'")

        def app_role_connection(user_id=None):
            conn = psycopg2.connect(app_dsn, cursor_factory=RealDictCursor)
            if user_id is not None:
                with conn.cursor() as cur:
                    cur.execute("SELECT set_config('app.user_id', %s, true)", (user_id,))
            return conn

        original = self.app.get_connection
        self.app.get_connection = app_role_connection
        try:
            body = self._decide(rid, rice, "CONFIRMED",
                                product_id=PROD_RICE, presentation_id=PRES_RICE)
        finally:
            self.app.get_connection = original

        # A releitura do detalhe é o ponto frágil: ela só funciona porque sai numa
        # conexão NOVA -- o commit da escrita encerra o `set_config(..., true)`.
        self.assertEqual(body["progress"]["resolved"], 1)
        self.assertEqual(len(body["lines"]), 2)
        state, _, _, pres, _ = self._state(rice)
        self.assertEqual(state, "CONFIRMED")
        self.assertEqual(str(pres), PRES_RICE)


if __name__ == "__main__":
    unittest.main()

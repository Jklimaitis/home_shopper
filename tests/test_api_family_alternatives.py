"""Contrato de `GET /families/{id}/alternatives` — alternativas de compra.

Por que existe: a comparação por produto responde "esta marca, entre lojas"; a
família responde "quais marcas equivalentes estão mais baratas". A spec de
equivalência (R2/R5) mantém marca como identidade, então esta rota é um nível
ACIMA — e a resposta nunca diz "mesmo produto".

O que cada bloco prova:

* exige token (401 sem ele) e 404 para família inexistente ou id inválido;
* `ALTERNATIVES` só com 2+ membros com preço fresco na MESMA unidade-base;
* empate destaca todos os membros (P07 preservada no nível da família);
* um membro com preço é `SINGLE_MEMBER` (observação, nunca "mais barato");
* unidades diferentes => `MIXED_UNITS`, sem média;
* membro incoerente com o snapshot aparece marcado e não disputa;
* `scope` e os eixos da família são ecoados como vieram do banco.
"""
import asyncio
import importlib.util
import json
import os
import sys
import types
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = {"JWT_SECRET_KEY": os.urandom(32).hex(), "AUTH_PEPPER": os.urandom(8).hex()}

FAMILY = "77777777-0000-4000-8000-0000000000f1"
PROD_A = "88888888-0000-4000-8000-0000000000a1"
PROD_B = "88888888-0000-4000-8000-0000000000a2"
STORE_A = "99999999-0000-4000-8000-0000000000b1"
STORE_B = "99999999-0000-4000-8000-0000000000b2"
USER = "aaaaaaaa-0000-4000-8000-0000000000c1"


def load_auth():
    spec = importlib.util.spec_from_file_location("hs_fam_auth", ROOT / "api/auth.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, SETTINGS, clear=True):
        spec.loader.exec_module(module)
    return module


class Cenario:
    """Respostas por consulta: cada SQL conhecido devolve o que o teste montou."""

    def __init__(self, *, familia=None, axes=(), membros=(), incoerentes=(),
                 stores=(), janela=None):
        self.familia = familia
        self.axes = list(axes)
        self.membros = list(membros)
        self.incoerentes = list(incoerentes)
        self.stores = list(stores)
        # janela: {product_id: [linhas de price_window]}
        self.janela = janela or {}
        self.calls = []
        self._rows = []


class FakeCursor:
    def __init__(self, cenario):
        self.c = cenario
        self._rows = []

    def execute(self, sql, params=None):
        self.c.calls.append((sql, params))
        texto = " ".join(sql.split())
        if "FROM product_family pf LEFT JOIN categories" in texto:
            self._rows = [self.c.familia] if self.c.familia else []
        elif "FROM product_family_attribute" in texto:
            self._rows = self.c.axes
        elif "FROM products WHERE family_id" in texto:
            self._rows = self.c.membros
        elif "FROM v_family_incoherent_members" in texto:
            self._rows = [{"product_id": pid} for pid in self.c.incoerentes]
        elif "FROM stores WHERE id = ANY" in texto:
            self._rows = self.c.stores
        elif "FROM stores s WHERE EXISTS" in texto:
            self._rows = self.c.stores
        elif "FROM price_window" in texto:
            produto = str(params[3])
            self._rows = self.c.janela.get(produto, [])
        else:
            self._rows = []

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def close(self):
        pass


class FakeConnection:
    def __init__(self, cenario):
        self.c = cenario

    def cursor(self, **_kwargs):  # tuple_cursor passa cursor_factory
        return FakeCursor(self.c)

    def close(self):
        pass


def load_app(cenario):
    auth = load_auth()
    database = types.ModuleType("database")
    database.get_connection = lambda user_id=None: FakeConnection(cenario)  # type: ignore[attr-defined]
    spec = importlib.util.spec_from_file_location("hs_fam_main", ROOT / "api/main.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"database": database, "auth": auth, "hs_fam_main": module}):
        spec.loader.exec_module(module)
    return module


def request(module, path, query_string=b"", token=None):
    headers = [(b"content-type", b"application/json")]
    if token is not None:
        headers.append((b"authorization", ("Bearer " + token).encode()))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET",
             "scheme": "http", "path": path, "raw_path": path.encode(),
             "query_string": query_string, "root_path": "", "headers": headers,
             "client": ("127.0.0.1", 12345), "server": ("testserver", 80)}
    messages = []

    async def invoke():
        sent = False

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": b"", "more_body": False}
            return {"type": "http.disconnect"}

        async def send(message):
            messages.append(message)

        await module.app(scope, receive, send)

    asyncio.run(invoke())
    status = next(m["status"] for m in messages if m["type"] == "http.response.start")
    content = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    return status, (json.loads(content.decode()) if content else None)


def membro(pid, nome, marca):
    return {"id": uuid.UUID(pid), "name": nome, "brand": marca}


def janela(base_unit="ML", preco="4.49", store=STORE_A, unidade_count=1, data="2026-06-01"):
    return {
        "store_id": uuid.UUID(store), "base_unit": base_unit, "unit_count": unidade_count,
        "ref_date": data, "base_price": preco, "price_change_pct": None, "samples": 2,
        "price_min": preco, "price_max": preco, "coverage": "OK",
    }


class FamilyAlternativesTests(unittest.TestCase):
    def setUp(self):
        self.token = load_auth().create_access_token(USER)

    def _cenario(self, **kwargs):
        kwargs.setdefault("familia", {"id": uuid.UUID(FAMILY), "label": "Leite integral",
                                      "category": "Laticínios"})
        kwargs.setdefault("axes", [{"attribute": "product_type", "value_text": "leite",
                                    "value_boolean": None},
                                   {"attribute": "lactose_free", "value_text": None,
                                    "value_boolean": False}])
        return Cenario(**kwargs)

    def test_a_token_is_required(self):
        c = self._cenario()
        app = load_app(c)
        status, _ = request(app, f"/families/{FAMILY}/alternatives")
        self.assertEqual(status, 401)
        self.assertEqual(c.calls, [], "a rota consultou o banco sem credencial")

    def test_an_unknown_family_is_404(self):
        app = load_app(self._cenario(familia=None))
        status, body = request(app, f"/families/{FAMILY}/alternatives", token=self.token)
        self.assertEqual(status, 404, body)

    def test_a_family_id_that_is_not_a_uuid_is_404(self):
        app = load_app(self._cenario())
        status, _ = request(app, "/families/nao-e-uuid/alternatives", token=self.token)
        self.assertEqual(status, 404)

    def test_two_members_in_the_same_unit_are_alternatives(self):
        c = self._cenario(
            membros=[membro(PROD_A, "LEITE A 1L", "Marca A"),
                     membro(PROD_B, "LEITE B 1L", "Marca B")],
            stores=[{"id": uuid.UUID(STORE_A), "name": "Mercado Um"},
                    {"id": uuid.UUID(STORE_B), "name": "Mercado Dois"}],
            janela={PROD_A: [janela(preco="4.49", store=STORE_A)],
                    PROD_B: [janela(preco="3.95", store=STORE_B)]},
        )
        app = load_app(c)
        status, body = request(app, f"/families/{FAMILY}/alternatives", token=self.token)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["comparison"]["status"], "ALTERNATIVES")
        self.assertEqual(body["comparison"]["lowest_member_price"], 3.95)
        self.assertEqual(body["comparison"]["best_member_ids"], [PROD_B])
        self.assertEqual(body["comparison"]["base_unit"], "ML")
        self.assertEqual(body["family"]["label"], "Leite integral")
        self.assertEqual(len(body["family"]["axes"]), 2)
        self.assertEqual(body["members"][0]["product_id"], PROD_A)

    def test_a_tie_highlights_every_member(self):
        c = self._cenario(
            membros=[membro(PROD_A, "A", "Marca A"), membro(PROD_B, "B", "Marca B")],
            stores=[{"id": uuid.UUID(STORE_A), "name": "Um"}],
            janela={PROD_A: [janela(preco="3.95")], PROD_B: [janela(preco="3.95")]},
        )
        app = load_app(c)
        status, body = request(app, f"/families/{FAMILY}/alternatives", token=self.token)
        self.assertEqual(status, 200, body)
        self.assertEqual(sorted(body["comparison"]["best_member_ids"]), sorted([PROD_A, PROD_B]))

    def test_one_member_with_price_is_an_observation(self):
        c = self._cenario(
            membros=[membro(PROD_A, "A", "Marca A"), membro(PROD_B, "B", "Marca B")],
            stores=[{"id": uuid.UUID(STORE_A), "name": "Um"}],
            janela={PROD_A: [janela(preco="4.49")]},
        )
        app = load_app(c)
        status, body = request(app, f"/families/{FAMILY}/alternatives", token=self.token)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["comparison"]["status"], "SINGLE_MEMBER")
        self.assertIsNone(body["comparison"]["lowest_member_price"])

    def test_different_units_are_never_averaged(self):
        c = self._cenario(
            membros=[membro(PROD_A, "A", "Marca A"), membro(PROD_B, "B", "Marca B")],
            stores=[{"id": uuid.UUID(STORE_A), "name": "Um"}],
            janela={PROD_A: [janela(base_unit="ML", preco="4.49")],
                    PROD_B: [janela(base_unit="G", preco="0.02")]},
        )
        app = load_app(c)
        status, body = request(app, f"/families/{FAMILY}/alternatives", token=self.token)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["comparison"]["status"], "MIXED_UNITS")
        self.assertIsNone(body["comparison"]["lowest_member_price"])

    def test_an_incoherent_member_is_marked_and_does_not_compete(self):
        c = self._cenario(
            membros=[membro(PROD_A, "A", "Marca A"), membro(PROD_B, "B", "Marca B")],
            incoerentes=[PROD_B],
            stores=[{"id": uuid.UUID(STORE_A), "name": "Um"}],
            janela={PROD_A: [janela(preco="4.49")], PROD_B: [janela(preco="2.00")]},
        )
        app = load_app(c)
        status, body = request(app, f"/families/{FAMILY}/alternatives", token=self.token)
        self.assertEqual(status, 200, body)
        marcados = {m["product_id"]: m["incoherent"] for m in body["members"]}
        self.assertTrue(marcados[PROD_B])
        self.assertFalse(marcados[PROD_A])
        # O membro mais barato é incoerente: não pode ganhar a disputa.
        self.assertEqual(body["comparison"]["status"], "SINGLE_MEMBER")
        self.assertIsNone(body["comparison"]["lowest_member_price"])

    def test_the_scope_is_echoed(self):
        c = self._cenario(
            membros=[membro(PROD_A, "A", "Marca A")],
            stores=[{"id": uuid.UUID(STORE_A), "name": "Um"}],
            janela={PROD_A: [janela()]},
        )
        app = load_app(c)
        status, body = request(app, f"/families/{FAMILY}/alternatives",
                               query_string=b"window_days=90", token=self.token)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["scope"]["window_days"], 90)
        self.assertEqual(body["scope"]["freshness_days"], 90)
        self.assertEqual(body["scope"]["store_ids"], [STORE_A])

    def test_an_invalid_store_id_is_422(self):
        app = load_app(self._cenario())
        status, _ = request(app, f"/families/{FAMILY}/alternatives",
                            query_string=b"store_ids=nao-e-uuid", token=self.token)
        self.assertEqual(status, 422)

    def test_a_family_without_active_members_is_404(self):
        app = load_app(self._cenario(membros=[]))
        status, _ = request(app, f"/families/{FAMILY}/alternatives", token=self.token)
        self.assertEqual(status, 404)

    def test_explicit_store_ids_are_deduplicated_and_echoed(self):
        c = self._cenario(
            membros=[membro(PROD_A, "LEITE A 1L", "Marca A")],
            stores=[{"id": uuid.UUID(STORE_A), "name": "Loja A"}],
            janela={PROD_A: [janela()]},
        )
        app = load_app(c)
        status, body = request(
            app, f"/families/{FAMILY}/alternatives",
            query_string=f"store_ids={STORE_A}&store_ids={STORE_A}".encode(),
            token=self.token,
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["scope"]["store_mode"], "EXPLICIT")
        self.assertEqual(body["scope"]["store_ids"], [STORE_A])

    def test_a_family_id_refused_by_the_driver_is_404(self):
        import psycopg2

        class DriverErrorCursor:
            def execute(self, sql, params=None):
                raise psycopg2.errors.InvalidTextRepresentation("uuid inválido")

            def close(self):
                pass

        class DriverErrorConnection:
            def cursor(self, **_kwargs):
                return DriverErrorCursor()

            def close(self):
                pass

        app = load_app(self._cenario())
        with patch.object(app, "get_connection", lambda user_id=None: DriverErrorConnection()):
            status, _ = request(app, "/families/nao-e-uuid/alternatives", token=self.token)
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()


class FamilyScopeTests(unittest.TestCase):
    def setUp(self):
        self.token = load_auth().create_access_token(USER)

    def test_the_scope_lists_every_store_with_price_across_members(self):
        """Q6: membro A só na loja A, membro B só na loja B — escopo tem as duas."""
        cenario = Cenario(
            familia={"id": uuid.UUID(FAMILY), "label": "Leite integral",
                     "category": "Laticínios"},
            axes=[],
            membros=[membro(PROD_A, "LEITE A 1L", "Marca A"),
                     membro(PROD_B, "LEITE B 1L", "Marca B")],
            stores=[{"id": uuid.UUID(STORE_A), "name": "Loja A"},
                    {"id": uuid.UUID(STORE_B), "name": "Loja B"}],
            janela={PROD_A: [janela(store=STORE_A)], PROD_B: [janela(store=STORE_B)]},
        )
        app = load_app(cenario)
        status, body = request(app, f"/families/{FAMILY}/alternatives", token=self.token)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["scope"]["store_ids"], [STORE_A, STORE_B])

"""Privilégio de leitura do papel da aplicação, objeto por objeto (a classe do 500 silencioso).

O defeito que este arquivo fecha aconteceu duas vezes e é sempre o mesmo: uma
migração cria tabela ou view em `public` **depois** do `db/020`, o
`GRANT ... ON ALL TABLES` daquele arquivo é uma foto (não alcança objeto
criado depois), nada é concedido a `hs_app`, e a rota que lê o objeto responde
500 no fio — enquanto o teste com banco dublê continua verde. Foi assim com
`v_family_incoherent_members` (`db/033`) e com `v_products_brand_undeclared`
(`db/039`, cujo comentário registra o caso).

Duas provas, independentes:

* **Estática, sem banco:** varre `db/*.sql` na ordem da cadeia. Todo objeto
  criado em `public` a partir do `db/021` precisa de `GRANT ... SELECT ... TO
  hs_app` em cláusula posterior à criação (ou estar na lista de objetos
  internos, lida só pelo dono e por funções `SECURITY DEFINER`). Também reprova
  `GRANT` para objeto que não existe — nome com erro de digitação.
* **De execução, no banco descartável:** todo objeto de `public` do banco
  construído pela cadeia inteira, fora da lista interna, responde `true` a
  `has_table_privilege('hs_app', oid, 'SELECT')`; e os objetos internos
  continuam **sem** `SELECT` — privilégio é fronteira, não pode crescer sozinho.

A lista interna é curta e datada de propósito: `email_verification`,
`login_attempt`, `product_brand_audit`, `registration_attempt` e
`registration_invite` guardam trilha/fingerprint e são lidos pelo dono ou por
função `app.*` definida com privilégio do dono. Se um deles passar a ser lido
pela API, o teste de execução reprova com o nome no lugar de virar 500 de
madrugada.
"""
import os
import re
import unittest
from pathlib import Path

import psycopg2

ROOT = Path(__file__).resolve().parents[1]
DB_DIR = ROOT / "db"

# Objetos de `public` que o papel da aplicação NÃO lê direto. Cada um tem dono
# (script operacional roda como DB_USER) ou acesso só por função `app.*`.
INTERNAL_ONLY = {
    "email_verification",
    "login_attempt",
    "product_brand_audit",
    "registration_attempt",
    "registration_invite",
}

# A partir deste arquivo o `GRANT ... ON ALL TABLES` do db/020 já não alcança
# objeto criado depois: a concessão tem de ser explícita.
FIRST_EXPLICIT = 21

CREATE_RE = re.compile(
    r"CREATE\s+(?:OR\s+REPLACE\s+)?"
    r"(TABLE|VIEW|MATERIALIZED\s+VIEW)\s+"
    r"(?:IF\s+NOT\s+EXISTS\s+)?"
    r"([a-z_][\w.]*)",
    re.IGNORECASE,
)
GRANT_RE = re.compile(
    r"GRANT\s+(.+?)\s+ON\s+(.+?)\s+TO\s+([^;]+);",
    re.IGNORECASE | re.DOTALL,
)


def _strip_comments(sql: str) -> str:
    """Remove `-- ...` de linha; o texto comentado já citou nomes de objeto."""
    return "\n".join(line.split("--", 1)[0] for line in sql.splitlines())


def parse_migrations():
    """Devolve (criações, concessões de SELECT para hs_app), na ordem da cadeia."""
    creates = []  # (arquivo_num, posição, nome)
    grants = []   # (arquivo_num, posição, nomes|None para ALL TABLES)
    for path in sorted(DB_DIR.glob("*.sql")):
        numero = int(path.name.split("_", 1)[0])
        texto = _strip_comments(path.read_text(encoding="utf-8"))
        for match in CREATE_RE.finditer(texto):
            nome = match.group(2).lower()
            creates.append((numero, match.start(), nome))
        for match in GRANT_RE.finditer(texto):
            privilegios, alvo, destinatarios = match.groups()
            if "hs_app" not in {d.strip() for d in destinatarios.split(",")}:
                continue
            if not re.search(r"\bSELECT\b|\bALL\b", privilegios, re.IGNORECASE):
                continue
            alvo = alvo.strip().lower()
            if alvo.startswith("all tables in schema"):
                grants.append((numero, match.start(), None))
                continue
            if alvo.startswith("all "):
                # `ALL SEQUENCES`/`ALL FUNCTIONS` não são objeto de tabela/view.
                continue
            nomes = []
            for item in alvo.split(","):
                item = item.strip()
                if item.startswith("table ") or item.startswith("view "):
                    item = item.split(None, 1)[1]
                nomes.append(item)
            grants.append((numero, match.start(), nomes))
    return creates, grants


def public_objects(creates):
    """Primeira aparição de cada objeto de `public` (schema explícito ou implícito)."""
    primeira = {}
    for numero, posicao, nome in creates:
        if "." in nome:
            schema, nome = nome.split(".", 1)
            if schema != "public":
                continue
        primeira.setdefault(nome, (numero, posicao))
    return primeira


class GrantStaticTests(unittest.TestCase):
    def setUp(self):
        self.creates, self.grants = parse_migrations()
        self.objetos = public_objects(self.creates)

    def test_cadeia_de_migracoes_foi_lida(self):
        """Guarda contra o teste passar no vácuo: a cadeia tem de aparecer."""
        numeros = sorted({n for n, _, _ in self.creates})
        self.assertGreaterEqual(len(self.objetos), 35, sorted(self.objetos))
        self.assertIn(39, numeros)
        self.assertIn("product_family", self.objetos)
        self.assertTrue(any(alvo is None for _, _, alvo in self.grants))

    def test_objeto_novo_em_public_tem_select_para_hs_app(self):
        concedidos = set()
        for numero, posicao, alvo in self.grants:
            if alvo is None:
                continue
            concedidos.update(alvo)
        faltando = []
        for nome, (numero, posicao) in sorted(self.objetos.items()):
            if numero < FIRST_EXPLICIT or nome in INTERNAL_ONLY or nome in concedidos:
                continue
            coberto = any(
                gnum > numero or (gnum == numero and gpos > posicao)
                for gnum, gpos, alvo in self.grants
                if alvo is None or nome in alvo
            )
            if not coberto:
                faltando.append(f"db/{numero:03d} cria {nome} sem GRANT SELECT para hs_app")
        self.assertEqual(faltando, [], "\n".join(faltando))

    def test_grant_select_aponta_para_objeto_que_existe(self):
        orfaos = sorted(
            f"db/{numero:03d}: GRANT para {nome}"
            for numero, _, alvo in self.grants
            if alvo is not None
            for nome in alvo
            if nome not in self.objetos
        )
        self.assertEqual(orfaos, [], "\n".join(orfaos))

    def test_lista_interna_e_real_e_documentada_na_cadeia(self):
        for nome in sorted(INTERNAL_ONLY):
            with self.subTest(objeto=nome):
                self.assertIn(nome, self.objetos, "objeto interno citado não existe em db/")

    def test_objeto_interno_nao_recebe_select_de_hs_app(self):
        """Conceder leitura direta a um objeto interno muda a fronteira — reprova aqui."""
        for numero, posicao, alvo in self.grants:
            if alvo is None:
                continue
            for nome in sorted(INTERNAL_ONLY & set(alvo)):
                primeiro_numero, _ = self.objetos[nome]
                if numero >= primeiro_numero:
                    self.fail(f"db/{numero:03d} concede SELECT de {nome} a hs_app")


class GrantRuntimeTests(unittest.TestCase):
    """No banco descartável (cadeia inteira aplicada), sem dublê."""

    @classmethod
    def setUpClass(cls):
        dsn = os.environ.get("HS_INGEST_TEST_DSN")
        if not dsn:
            raise unittest.SkipTest("HS_INGEST_TEST_DSN descartável obrigatório")
        cls.conn = psycopg2.connect(dsn)
        with cls.conn.cursor() as cur:
            cur.execute("SELECT current_database()")
            assert cur.fetchone()[0].startswith("hs_ingest_test_")
        cls.conn.rollback()

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def _objetos(self):
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT c.relname, c.relkind, has_table_privilege('hs_app', c.oid, 'SELECT')"
                "  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
                " WHERE n.nspname = 'public' AND c.relkind IN ('r', 'v', 'm')"
                " ORDER BY 1"
            )
            return cur.fetchall()

    def test_todo_objeto_public_fora_da_lista_interna_e_legivel_por_hs_app(self):
        sem_leitura = [
            f"{nome} ({kind})"
            for nome, kind, pode_ler in self._objetos()
            if not pode_ler and nome not in INTERNAL_ONLY
        ]
        self.assertEqual(sem_leitura, [], "sem SELECT para hs_app: " + ", ".join(sem_leitura))

    def test_objetos_internos_existem_e_continuam_sem_select(self):
        privilegios = {nome: pode_ler for nome, _, pode_ler in self._objetos()}
        for nome in sorted(INTERNAL_ONLY):
            with self.subTest(objeto=nome):
                self.assertIn(nome, privilegios)
                self.assertFalse(privilegios[nome], f"{nome} ganhou SELECT para hs_app")

    def test_nenhuma_tabela_de_sonda_sobra_no_banco(self):
        """`pool_probe_*` é criada por sonda de pool; não pode ficar no banco da cadeia."""
        sobras = [nome for nome, _, _ in self._objetos() if nome.startswith("pool_probe")]
        self.assertEqual(sobras, [])

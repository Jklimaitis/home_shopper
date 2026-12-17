#!/usr/bin/env python3
"""Varredura de brechas: onde o produto promete algo e o caminho não existe.

Brecha, aqui, é uma coisa concreta e verificável — não opinião:

* **rota sem tela**: a API expõe e nenhum consumidor do BFF chama;
* **tela sem rota**: o BFF chama caminho que a API não declara;
* **tabela sem leitor**: existe no schema e nenhum código lê nem escreve;
* **view sem leitor**: idem para view;
* **estado sem saída**: valor de enum que a API grava e nenhum caminho tira;
* **pendência declarada**: o documento diz "pendente/fora de escopo" e o
  código não tem registro de que aquilo foi feito;
* **teste que não prova**: teste que pula sem ambiente (na prática, cobertura
  que some quando o banco não sobe).

Cada achado leva evidência (arquivo:linha ou nome da tabela), porque brecha sem
prova é palpite. A saída é JSON (para a Central) e Markdown (para ler).

Uso: `python scripts/varrer_brechas.py [--json PATH] [--md PATH] [--quiet]`
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Pastas que contam como "código que usa o banco" e "consumidor de API".
CODE_DIRS = ("api", "services", "scripts", "frontend/shell")
SKIP_DIRS = {".venv", ".worktrees", "__pycache__", ".git", "node_modules"}
# Documentos que declaram pendência: raiz do repositório + docs/.
DOC_GLOBS = ("*.md", "docs/**/*.md")
# Onde mora a decisão sobre o que já foi julgado (N-05 e as noites seguintes).
REGISTRO_REL = Path("docs/varredura/pendencias-aceitas.json")

_ROUTE_RE = re.compile(r'^@app\.(get|post|patch|put|delete)\("([^"]+)"')
_CALL_RE = re.compile(r'_request\(\s*"(GET|POST|PATCH|PUT|DELETE)"\s*,\s*f?"([^"]+)"')
# Muitas funções do cliente recebem o caminho pronto (`return _request("GET", path)`),
# então o literal do fio não aparece na chamada: aparece na docstring, que é a
# convenção do módulo ("`GET /products` — ..."). Ler as duas fontes evita o
# falso positivo em massa de "rota sem tela" para tudo que usa variável.
_DOC_ROUTE_RE = re.compile(r"`(GET|POST|PATCH|PUT|DELETE) (/[^`\s]+)`")
# Só frases que dizem "isto não está no código". A palavra "pendente" solta é
# vocabulário do domínio (o estado PENDENTE da revisão) e num PRD aparece
# centenas de vezes: usá-la como gatilho produzia 250 falsos positivos em 298
# achados — relatório que ninguém lê é pior que relatório vazio.
_PENDENCIA_RE = re.compile(
    r"n[ãa]o implementad|nao implementad|sem tela|n[ãa]o h[áa] tela|"
    r"fora de escopo(?:\W|$)|\ba implementar\b|falta (?:a )?(?:tela|rota|implementa)|"
    r"ainda n[ãa]o (?:existe|tem)|pend[êe]ncia de prioridade",
    re.IGNORECASE,
)
# `TODO`/`FIXME` em maiúsculas e como palavra: em português "todo preço" é
# pronome, e comparar sem caixa transformava prosa normal em brecha.
_MARCADOR_RE = re.compile(r"\b(?:TODO|FIXME|XXX)\b")


def _ignorar(caminho: Path) -> bool:
    """Ignora lixo -- pelas partes RELATIVAS à raiz.

    Checar o caminho absoluto marcava tudo quando o repositório é um worktree
    (`.../home_shopper/.worktrees/<card>/tests`): ".worktrees" aparecia no meio
    e a varredura inteira voltava vazia, sem erro.
    """
    try:
        partes = caminho.relative_to(ROOT).parts
    except ValueError:
        partes = caminho.parts
    return any(parte in SKIP_DIRS for parte in partes)


def _files(base: Path, suffix: str) -> list[Path]:
    return sorted(c for c in base.rglob(f"*{suffix}") if c.is_file() and not _ignorar(c))


def _rel(path: Path, base: Path | None = None) -> str:
    try:
        return str(path.relative_to(base or ROOT))
    except ValueError:
        return str(path)


def _normalizar(rota: str) -> str:
    """`/staging/receipts/{id}/lines/{line}` → `/staging/receipts/*/lines/*`."""
    return re.sub(r"\{[^}]+\}", "*", rota.split("?")[0])


def rotas_da_api() -> dict[str, dict]:
    rotas: dict[str, dict] = {}
    arquivo = ROOT / "api" / "main.py"
    for numero, linha in enumerate(arquivo.read_text(encoding="utf-8").splitlines(), 1):
        achado = _ROUTE_RE.match(linha.strip())
        if achado:
            metodo, caminho = achado.group(1).upper(), achado.group(2)
            rotas[f"{metodo} {_normalizar(caminho)}"] = {
                "metodo": metodo, "caminho": caminho, "linha": numero,
            }
    return rotas


def chamadas_do_bff() -> dict[str, dict]:
    """O que o BFF (api_client) chama, normalizado do mesmo jeito.

    Duas fontes: a chamada literal a `_request` e a rota citada na docstring da
    função. O módulo documenta o contrato assim desde o começo; usar só o
    literal subcontava (13 de 41) e transformava tudo em "rota sem tela".
    """
    chamadas: dict[str, dict] = {}
    arquivo = ROOT / "frontend" / "shell" / "api_client.py"
    texto = arquivo.read_text(encoding="utf-8")
    for regex in (_CALL_RE, _DOC_ROUTE_RE):
        for achado in regex.finditer(texto):
            metodo, caminho = achado.group(1), achado.group(2)
            if not caminho.startswith("/"):
                continue
            linha = texto[: achado.start()].count("\n") + 1
            chamadas[f"{metodo} {_normalizar(caminho)}"] = {"metodo": metodo, "caminho": caminho,
                                                             "linha": linha}
    return chamadas


def detectar_rotas_sem_tela(rotas, chamadas) -> list[dict]:
    achados = []
    for chave, rota in sorted(rotas.items()):
        if chave in chamadas:
            continue
        # Uma rota com parâmetro pode ser chamada com outro literal: compara
        # pelo prefixo normalizado quando há curinga.
        if any(c.split(" ")[0] == rota["metodo"] and _casa(c.split(" ")[1], chave.split(" ")[1])
               for c in chamadas):
            continue
        achados.append({
            "tipo": "rota sem tela",
            "evidencia": f"api/main.py:{rota['linha']}",
            "detalhe": f"{chave} — nenhum consumidor em frontend/shell/api_client.py",
        })
    return achados


def _casa(chamada: str, rota: str) -> bool:
    """A chamada casa a rota segmento a segmento; `*` da rota aceita qualquer literal.

    `/receipts/abc` casa `/receipts/*`; `/receipts` não casa `/receipts/*`
    (contagem de segmentos diferente) e o curinga só vale no lado da rota.
    """
    partes_chamada, partes_rota = chamada.split("/"), rota.split("/")
    if len(partes_chamada) != len(partes_rota):
        return False
    return all(r == c or (r == "*" and c != "")
               for c, r in zip(partes_chamada, partes_rota))


def detectar_telas_sem_rota(rotas, chamadas) -> list[dict]:
    achados = []
    for chave, chamada in sorted(chamadas.items()):
        if chave in rotas:
            continue
        achados.append({
            "tipo": "tela sem rota",
            "evidencia": f"frontend/shell/api_client.py:{chamada['linha']}",
            "detalhe": f"{chave} — a API não declara este caminho",
        })
    return achados


def _texto_do_codigo() -> str:
    partes = []
    for base in CODE_DIRS:
        for sufixo in (".py", ".html"):
            for caminho in _files(ROOT / base, sufixo):
                partes.append(caminho.read_text(encoding="utf-8", errors="ignore"))
    return "\n".join(partes)


def nomes_do_schema() -> list[tuple[str, str]]:
    """(nome, tipo) das tabelas/views de `public`, lidos das migrações."""
    nomes: dict[tuple[str, str], None] = {}
    for arquivo in _files(ROOT / "db", ".sql"):
        texto = arquivo.read_text(encoding="utf-8", errors="ignore")
        for achado in re.finditer(
            r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?public\.([a-z0-9_]+)", texto, re.I
        ):
            nomes[(achado.group(1), "tabela")] = None
        for achado in re.finditer(
            r"CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+public\.([a-z0-9_]+)", texto, re.I
        ):
            nomes[(achado.group(1), "view")] = None
    return sorted(nomes)


def detectar_schema_sem_leitor(codigo: str) -> list[dict]:
    achados = []
    for nome, tipo in nomes_do_schema():
        if nome not in codigo:
            achados.append({
                "tipo": f"{tipo} sem leitor",
                "evidencia": f"db/*.sql · public.{nome}",
                "detalhe": f"{tipo} existe no schema e nenhum código em "
                           f"{', '.join(CODE_DIRS)} a referencia",
            })
    return achados


def detectar_estados_sem_saida(codigo: str) -> list[dict]:
    """Valor de enum que o schema declara e o código nunca transiciona.

    Não tenta adivinhar a máquina de estados: verifica se o rótulo aparece em
    código. Rótulo que só existe na migração é sinal de estado sem caminho.
    """
    achados = []
    for arquivo in _files(ROOT / "db", ".sql"):
        texto = arquivo.read_text(encoding="utf-8", errors="ignore")
        for bloco in re.finditer(r"CREATE\s+TYPE\s+([a-z_]+)\s+AS\s+ENUM\s*\(([^)]*)\)", texto, re.I):
            tipo, valores = bloco.group(1), bloco.group(2)
            for valor in re.findall(r"'([^']+)'", valores):
                if valor.upper() not in codigo.upper():
                    achados.append({
                        "tipo": "estado sem saída",
                        "evidencia": f"db · tipo {tipo} = '{valor}'",
                        "detalhe": f"o enum {tipo} declara '{valor}' e nenhum código lê ou "
                                   f"escreve esse valor",
                    })
    return achados


def carregar_registro(base: Path | None = None) -> list[dict]:
    """Pendências declaradas que já foram julgadas (o registro durável).

    Três passadas noturnas classificaram as mesmas frases à mão (N-05, mais as
    de 2026-12-06 e 2026-12-07) e todas voltaram como achado na noite seguinte:
    sem lugar onde a decisão mora, o relatório repete o trabalho e a pessoa
    relê o mesmo documento. O registro é um JSON com `arquivo` + `trecho`
    (substring da linha), `etiqueta`, `justificativa` e `decidido_em`.

    Registro ausente não é erro: a varredura volta a tratar tudo como nova.
    """
    caminho = (base or ROOT) / REGISTRO_REL
    if not caminho.is_file():
        return []
    dados = json.loads(caminho.read_text(encoding="utf-8"))
    entradas = dados.get("pendencias_aceitas", [])
    if not isinstance(entradas, list):
        raise SystemExit(f"{REGISTRO_REL}: 'pendencias_aceitas' tem de ser lista")
    return entradas


def _casa_registro(arquivo_rel: str, limpa: str, registro: list[dict]) -> dict | None:
    for entrada in registro:
        if entrada.get("arquivo") != arquivo_rel:
            continue
        trecho = (entrada.get("trecho") or "").strip()
        if trecho and trecho.lower() in limpa.lower():
            return entrada
    return None


def detectar_pendencias_declaradas(
    base: Path | None = None, registro: list[dict] | None = None
) -> list[dict]:
    raiz = base or ROOT
    aceitas = carregar_registro(raiz) if registro is None else registro
    achados = []
    usadas: set[int] = set()
    for padrao in DOC_GLOBS:
        for arquivo in sorted(raiz.glob(padrao)):
            if not arquivo.is_file() or _ignorar(arquivo):
                continue
            for numero, linha in enumerate(
                arquivo.read_text(encoding="utf-8", errors="ignore").splitlines(), 1
            ):
                limpa = linha.strip()
                if not limpa or limpa.startswith(("#", "|", "```", ">", "- **")):
                    continue
                # Linha que fala do estado PENDENTE (domínio) não é pendência de
                # implementação; o gatilho é a frase de ausência, não a palavra.
                if "PENDENTE" in limpa:
                    continue
                if (_PENDENCIA_RE.search(limpa) or _MARCADOR_RE.search(limpa)) and len(limpa) > 25:
                    rel = _rel(arquivo, raiz)
                    entrada = _casa_registro(rel, limpa, aceitas)
                    if entrada is not None:
                        usadas.add(id(entrada))
                        achados.append({
                            "tipo": "pendência aceita",
                            "evidencia": f"{rel}:{numero}",
                            "detalhe": f"[{entrada.get('etiqueta', 'aceita')}] {limpa[:200]}",
                        })
                        continue
                    achados.append({
                        "tipo": "pendência declarada",
                        "evidencia": f"{rel}:{numero}",
                        "detalhe": limpa[:220],
                    })

    # O registro não pode apodrecer: entrada que não casa com nada é um pedido
    # de revisão (o documento mudou) e sai como UM achado, com a lista.
    orfas = [
        f"{e.get('arquivo')} · {(e.get('trecho') or '')[:60]}"
        for e in aceitas
        if id(e) not in usadas
    ]
    if orfas:
        achados.append({
            "tipo": "registro órfão",
            "evidencia": str(REGISTRO_REL),
            "detalhe": (
                f"{len(orfas)} entrada(s) do registro não casam com nenhuma linha: "
                + "; ".join(orfas[:8]) + ("…" if len(orfas) > 8 else "")
                + " -- revisar (documento mudou ou a pendência foi resolvida)"
            ),
        })
    return achados


def _nome_do_skip(func: ast.AST) -> str:
    """`unittest.SkipTest` e `SkipTest` contam igual."""
    if isinstance(func, ast.Attribute):
        return func.attr
    return getattr(func, "id", "")


def _testes_de(node: ast.AST) -> int:
    """Quantos `def test_*` existem dentro do nó (classe ou função)."""
    return sum(
        1 for filho in ast.walk(node)
        if isinstance(filho, ast.FunctionDef) and filho.name.startswith("test_")
    )


def _base_nome(base: ast.AST) -> str:
    """`Base` e `modulo.Base` viram o mesmo nome para casar herança."""
    if isinstance(base, ast.Name):
        return base.id
    if isinstance(base, ast.Attribute):
        return base.attr
    return ""


def detectar_testes_pulados(raiz: Path | None = None) -> list[dict]:
    """Guarda de DSN: quantos testes só provam com banco descartável.

    Contar `raise unittest.SkipTest` sozinho não mede cobertura: a guarda mora
    no `setUpClass` e derruba a classe inteira. O número que interessa é o de
    métodos de teste atrás da guarda. E o texto não pode chamá-los de
    "pulados": no gate, com os bancos descartáveis, eles rodam e o placar é
    zero pulado — o que existe é uma suíte local menor do que a real.
    """
    pasta = raiz or (ROOT / "tests")
    guardas = 0
    condicionais = 0
    por_arquivo: list[tuple[str, int]] = []
    for arquivo in _files(pasta, ".py"):
        try:
            tree = ast.parse(arquivo.read_text(encoding="utf-8", errors="ignore"))
        except SyntaxError:
            continue
        achadas = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call)
            and _nome_do_skip(node.exc.func) == "SkipTest"
        ]
        if not achadas:
            continue
        guardas += len(achadas)
        classes = [
            classe for classe in ast.walk(tree)
            if isinstance(classe, ast.ClassDef)
            and any(guarda in ast.walk(classe) for guarda in achadas)
        ]
        if classes:
            # `setUpClass` é herdado: subclasse de classe guardada também pula,
            # e é onde mora a maior parte dos testes de integração.
            guardadas = {classe.name for classe in classes}
            todas = [c for c in ast.walk(tree) if isinstance(c, ast.ClassDef)]
            mudou = True
            while mudou:
                mudou = False
                for classe in todas:
                    if classe.name in guardadas:
                        continue
                    if any(_base_nome(base) in guardadas for base in classe.bases):
                        guardadas.add(classe.name)
                        classes.append(classe)
                        mudou = True
            quantos = sum(_testes_de(classe) for classe in classes)
        else:  # guarda no nível do módulo: derruba o arquivo inteiro
            quantos = sum(
                _testes_de(node) for node in ast.walk(tree)
                if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
            )
        condicionais += quantos
        por_arquivo.append((_rel(arquivo), quantos))
    if not guardas:
        return []
    por_arquivo.sort(key=lambda item: (-item[1], item[0]))
    return [{
        "tipo": "cobertura condicional",
        "evidencia": "tests/*.py",
        "detalhe": (
            f"{guardas} guarda(s) de DSN em {len(por_arquivo)} arquivo(s): "
            f"{condicionais} teste(s) só provam com banco descartável. No gate eles rodam "
            "(zero pulado); sem banco, a suíte verde é menor do que a real. Maiores: "
            + ", ".join(f"{arquivo} ({quantos})" for arquivo, quantos in por_arquivo[:4])
            + ("…" if len(por_arquivo) > 4 else "")
        ),
    }]


def varrer() -> dict:
    rotas = rotas_da_api()
    chamadas = chamadas_do_bff()
    codigo = _texto_do_codigo()
    achados = []
    achados += detectar_rotas_sem_tela(rotas, chamadas)
    achados += detectar_telas_sem_rota(rotas, chamadas)
    achados += detectar_schema_sem_leitor(codigo)
    achados += detectar_estados_sem_saida(codigo)
    achados += detectar_pendencias_declaradas()
    achados += detectar_testes_pulados()

    por_tipo: dict[str, int] = {}
    for achado in achados:
        por_tipo[achado["tipo"]] = por_tipo.get(achado["tipo"], 0) + 1

    return {
        "gerado_em": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "data": date.today().isoformat(),
        "totais": {
            "rotas_api": len(rotas),
            "chamadas_bff": len(chamadas),
            "achados": len(achados),
            "por_tipo": dict(sorted(por_tipo.items())),
        },
        "achados": sorted(achados, key=lambda a: (a["tipo"], a["evidencia"])),
    }


def markdown(relatorio: dict) -> str:
    linhas = [
        f"# Brechas — {relatorio['data']}",
        "",
        f"Gerado em {relatorio['gerado_em']} · {relatorio['totais']['rotas_api']} rotas de API · "
        f"{relatorio['totais']['chamadas_bff']} chamadas do BFF · "
        f"**{relatorio['totais']['achados']} achado(s)**",
        "",
        "| tipo | quantos |",
        "|---|---|",
    ]
    for tipo, quantos in relatorio["totais"]["por_tipo"].items():
        linhas.append(f"| {tipo} | {quantos} |")
    linhas.append("")
    tipo_atual = None
    for achado in relatorio["achados"]:
        if achado["tipo"] != tipo_atual:
            tipo_atual = achado["tipo"]
            linhas += ["", f"## {tipo_atual}", ""]
        linhas.append(f"- `{achado['evidencia']}` — {achado['detalhe']}")
    linhas.append("")
    return "\n".join(linhas)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", default=os.path.expanduser(
        "~/.local/share/home_shopper/brechas/ultima-varredura.json"))
    ap.add_argument("--md", default=os.path.expanduser(
        "~/.local/share/home_shopper/brechas/ultima-varredura.md"))
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    relatorio = varrer()
    for caminho, conteudo in (
        (Path(args.json), json.dumps(relatorio, ensure_ascii=False, indent=1)),
        (Path(args.md), markdown(relatorio)),
    ):
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_text(conteudo, encoding="utf-8")

    if not args.quiet:
        print(f"achados: {relatorio['totais']['achados']} "
              f"({', '.join(f'{k}: {v}' for k, v in relatorio['totais']['por_tipo'].items())})")
        for achado in relatorio["achados"]:
            print(f"  [{achado['tipo']}] {achado['evidencia']} — {achado['detalhe'][:110]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

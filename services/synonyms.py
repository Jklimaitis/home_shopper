"""Camada 1 do matching: expansão de abreviação do cupom.

O cupom abrevia (`maion hellmanns`, `bisc`, `qj`, `mant`) e a pessoa digita a
palavra inteira. A tabela `synonyms` guarda o par **abreviação → palavra**, e a
expansão funciona nos dois sentidos:

- **cupom → palavra** (matcher): `maion hellmanns` também é procurado como
  `maionese hellmanns`, para casar com a frase aprendida já expandida;
- **palavra → abreviação** (busca): quem digita `maionese` também procura por
  `maion`, que é como o produto está gravado no catálogo.

Sem a tabela povoada nada muda: `load()` devolve dicionário vazio e as funções
devolvem o texto como veio. Isso é de propósito — a expansão é dado, não regra
escondida no código.
"""
from __future__ import annotations

from typing import Iterable

import psycopg2.extensions

from services.cursors import tuple_cursor
from services.text_norm import normalize_text

# Teto de variantes por consulta: cada variante é um padrão de ILIKE a mais no
# SQL. Acima disso o ganho por abreviação some e o custo de varredura cresce.
MAX_VARIANTS = 6


def load(conn: psycopg2.extensions.connection) -> dict[str, str]:
    """Carrega `synonyms` como {abreviação normalizada: palavra normalizada}.

    `scope` ainda não é usado no casamento: todas as linhas valem como globais.
    Quando o escopo por loja entrar, ele precisa entrar aqui e no `WHERE` do
    matcher, nunca num filtro em Python depois de ler.
    """
    with tuple_cursor(conn) as cur:
        cur.execute("SELECT term, expands_to FROM synonyms")
        linhas = cur.fetchall()
    mapa: dict[str, str] = {}
    for linha in linhas:
        # A conexão da API usa `RealDictCursor`; `tuple_cursor` já força tuplas,
        # mas um chamador pode passar cursor de dicionário — aceitar os dois
        # evita que `load` devolva {"term": "expands_to"} em silêncio.
        if isinstance(linha, dict):
            termo, completo = linha.get("term"), linha.get("expands_to")
        else:
            termo, completo = linha[0], linha[1]
        chave = normalize_text(termo or "")
        valor = normalize_text(completo or "")
        if chave and valor and chave != valor:
            mapa[chave] = valor
    return mapa


def expand(text: str, mapping: dict[str, str]) -> str:
    """Troca cada abreviação do texto pela palavra completa."""
    if not text or not mapping:
        return text
    return " ".join(mapping.get(token, token) for token in text.split())


def variants(text: str, mapping: dict[str, str]) -> list[str]:
    """Formas do texto que valem procurar: original, expandida e contraídas.

    A contração troca **uma** palavra pela abreviação por vez (não o produto
    cartesiano): é o que faz `maionese` achar `maion hellmanns` sem explodir em
    dezenas de padrões.
    """
    if not text:
        return []
    normalizado = normalize_text(text)
    if not normalizado or not mapping:
        return [normalizado] if normalizado else []

    formas: list[str] = [normalizado]
    expandido = expand(normalizado, mapping)
    if expandido != normalizado:
        formas.append(expandido)

    por_palavra: dict[str, str] = {}
    for abreviacao, palavra in mapping.items():
        por_palavra.setdefault(palavra, abreviacao)

    tokens = normalizado.split()
    for indice, token in enumerate(tokens):
        abreviacao = por_palavra.get(token)
        if not abreviacao:
            continue
        contraida = list(tokens)
        contraida[indice] = abreviacao
        formas.append(" ".join(contraida))
        if len(formas) >= MAX_VARIANTS:
            break

    vistas: list[str] = []
    for forma in formas:
        if forma and forma not in vistas:
            vistas.append(forma)
    return vistas[:MAX_VARIANTS]


def like_patterns(text: str, mapping: dict[str, str], escape) -> list[str]:
    """Padrões `%forma%` prontos para `ILIKE ANY`, já com curinga escapado."""
    return [f"%{escape(forma)}%" for forma in variants(text, mapping)]

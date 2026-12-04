"""Normalização de texto — uma definição só, usada por matcher, sinônimos e busca.

Sem acento, minúsculo, espaço simples. É o que faz `CAFÉ  COM   Leite` e
`cafe com leite` serem a mesma frase nas duas pontas (dado gravado e consulta).
"""
from __future__ import annotations

import unicodedata


def normalize_text(text: str) -> str:
    if not text:
        return ""
    nfkd = unicodedata.normalize("NFKD", text)
    cleaned = "".join(c for c in nfkd if not unicodedata.combining(c))
    return " ".join(cleaned.lower().split())

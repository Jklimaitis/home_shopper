"""Cursores com a forma de linha que os serviços deste pacote esperam.

Os serviços (`consolidation`, `catalog_requests`) desempacotam a linha por
POSIÇÃO -- `for state, n in cur.fetchall()`, `note_id = cur.fetchone()[0]` --
porque nasceram nos scripts, onde o cursor é o de tuplas. A API conecta com
`RealDictCursor` (api/database.py) e recebe dicionários: aí o desempacotamento
itera as CHAVES, e uma linha com `discarded = FALSE` chega como a string
'discarded', que é verdadeira. Medido em 2026-10-29: a rota de decisão da
revisão recusava toda decisão com "linha descartada".

Fixar a fábrica no CURSOR (não na conexão) resolve na fronteira e mantém a
conexão do chamador como está -- a API continua lendo dicionários nas suas
próprias consultas, e o serviço recebe sempre tuplas.
"""
from __future__ import annotations

from contextlib import contextmanager

import psycopg2.extensions


@contextmanager
def tuple_cursor(conn: psycopg2.extensions.connection):
    """Cursor que devolve tuplas, seja qual for a fábrica da conexão."""
    cur = conn.cursor(cursor_factory=psycopg2.extensions.cursor)
    try:
        yield cur
    finally:
        cur.close()

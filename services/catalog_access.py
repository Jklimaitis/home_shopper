"""Autorização de catálogo compartilhada por API e serviços internos.

Configuração do servidor, nunca campo enviado pelo consumidor da API.
"""
import os
from uuid import UUID


def configured_catalog_admin_ids() -> frozenset[str]:
    raw = os.environ.get("CATALOG_ADMIN_USER_IDS", "")
    if not raw.strip():
        return frozenset()
    try:
        return frozenset(str(UUID(value.strip())) for value in raw.split(","))
    except ValueError:
        raise RuntimeError("CATALOG_ADMIN_USER_IDS deve conter UUIDs separados por virgula") from None


def is_catalog_admin(actor_user_id: str | None) -> bool:
    if actor_user_id is None:
        return False
    try:
        actor = str(UUID(str(actor_user_id)))
    except ValueError:
        return False
    return actor in configured_catalog_admin_ids()

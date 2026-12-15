import sys
from pathlib import Path

# `services/` vive na raiz do repositorio, mas a API roda com `api/` como
# diretorio de trabalho (unidade systemd: `uvicorn main:app`, sem PYTHONPATH).
# A raiz entra no sys.path ANTES do primeiro import local -- `auth` ja consulta
# `services.catalog_access`, e a ordem errada derrubava o boot com
# ModuleNotFoundError: No module named 'services'.
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from fastapi import (
    FastAPI, HTTPException, Query, Depends, Request, BackgroundTasks, File, UploadFile,
)
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, SecretStr, StringConstraints
from database import get_connection
from datetime import date, datetime, timedelta
from typing import Annotated, Literal, Any, Union, cast
from uuid import UUID
from auth import (
    create_access_token, create_refresh_token,
    get_current_user_id, require_catalog_admin, PEPPER,
)
import json
import hashlib
import logging
import os
import re
import secrets
import psycopg2
import psycopg2.errors
import uuid
from decimal import Decimal

# Serviços compartilhados: a raiz já está no sys.path desde o topo do módulo.
from services.consolidation import (  # noqa: E402  (após o ajuste de sys.path)
    apply_review_decision, confirm_pending_proposals, consolidate_receipt,
    get_receipt_progress, header_blockers, reopen_review_line,
)
from services.mailer import (  # noqa: E402
    send_account_exists_email, send_verification_email,
)
from services.nfce_pdf import (  # noqa: E402
    MAX_PDF_BYTES, NfcePdfBusyError, NfcePdfError, parse_nfce_pdf,
)
from services.presentation import PresentationMeasureConflict  # noqa: E402
from scripts.ingest_receipt import (  # noqa: E402
    insert_staging_lines, insert_staging_receipt, parse_note,
)

logger = logging.getLogger("home_shopper.api")

app = FastAPI()


def _is_login_request(request: Request) -> bool:
    # Route identity also works when the application is mounted under a prefix.
    return getattr(request.scope.get("route"), "path", None) == "/login"


@app.exception_handler(RequestValidationError)
async def login_validation_error_handler(request: Request, exc: RequestValidationError):
    if _is_login_request(request):
        return JSONResponse(status_code=422, content={"detail": "Dados de login invalidos"})
    return await request_validation_exception_handler(request, exc)


@app.exception_handler(StarletteHTTPException)
async def login_http_error_handler(request: Request, exc: StarletteHTTPException):
    if _is_login_request(request) and exc.status_code in (400, 422):
        return JSONResponse(
            status_code=exc.status_code, content={"detail": "Dados de login invalidos"},
            headers=exc.headers,
        )
    return await http_exception_handler(request, exc)

# Tabela de conversão
UNIT_CONVERSION = {
    "KG": "G", "G": "G", "MG": "G",
    "L": "ML", "ML": "ML",
    "UN": "UN", "PCT": "UN", "CX": "UN",
}

# Parse para validar o cursor de pagina
def parse_cursor(cursor: str) -> tuple[date,str]:
    try:
        raw_date, raw_id = cursor.split(",", 1)
        return date.fromisoformat(raw_date), str(uuid.UUID(raw_id))
    except ValueError:
        raise HTTPException(status_code=422, detail="Cursor Inválido")

def _q_like_patterns(conn, termo: str | None) -> list[str] | None:
    """Padrões de busca com a expansão de abreviação (camada 1 do matching).

    `maionese` também procura `maion`; `maion hellmanns` também procura a forma
    expandida. A expansão é dado (`synonyms`), não regra escondida: sem linha
    na tabela, o resultado é o padrão único de antes.
    """
    if termo is None:
        return None
    from services.synonyms import like_patterns, load as load_synonyms

    return like_patterns(termo, load_synonyms(conn), _escape_like)


def _escape_like(text: str) -> str:
    """Escapa os curingas do ILIKE para que o texto digitado case literalmente.

    `%`, `_` e `\` sao texto do usuario, nao padrao de busca: sem isto um `%`
    digitado devolveria o catalogo inteiro. Uma definicao so, usada pelas rotas
    de leitura que filtram por texto.
    """
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# Model Pydantic - define a "base" do produto - Estou usando para validar e aprender
class Product(BaseModel):
    # Mesma correcao de tipo de `Store`: a coluna e UUID.
    id: UUID
    name: str
    brand: str | None = None
    base_unit: str


class CatalogProduct(Product):
    """Produto do catalogo com a categoria resolvida (G06) e a procedencia da marca.

    `Product` continua sendo o modelo da escrita e do detalhe do produto -- que
    nao expoe categoria. A DESCOBERTA precisa dela: sem `category_id`/`category`
    na resposta, o filtro de categoria nao e verificavel na tela (G06 aberto
    desde 2026-10-18). Os dois campos sao aditivos: quem ja le `list[Product]`
    continua lendo os mesmos quatro campos e mais dois.

    `brand_origem`/`brand_status` (db/026) sao a PROCEDENCIA da marca, tambem
    aditivos e nulos quando nao ha registro: `brand_status = 'sem_marca'` e
    decisao (produto sem fabricante: hortifruti, corte, granel), enquanto
    `brand_status IS NULL` e lacuna (ninguem avaliou). Sem eles na resposta o
    consumidor nao distingue as duas -- e trataria 103 produtos decididos como
    catalogo por revisar.
    """

    category_id: UUID | None = None
    category: str | None = None
    brand_origem: str | None = None
    brand_status: str | None = None


class BrandSummary(BaseModel):
    """Uma marca do catalogo com quantos produtos a tem (para `GET /brands`)."""

    brand: str
    product_count: int


class CatalogPage(BaseModel):
    """Bloco de pagina com o MESMO vocabulario de `StoreProductPage`.

    `matched` e o total FILTRADO (nao o tamanho da pagina); `has_more` diz se ha
    linha depois desta pagina.
    """

    limit: int
    offset: int
    matched: int
    returned: int
    has_more: bool


class CatalogProducts(BaseModel):
    """Resposta da descoberta de catalogo: a pagina + o total filtrado."""

    page: CatalogPage
    products: list[CatalogProduct]


@app.exception_handler(psycopg2.OperationalError)
def db_operational_error_handler(request, exc):
    return JSONResponse(
        status_code=503,
        content={"detail": "Banco de dados temporariamente indisponível"},
    )

@app.get("/")
def home():
    return {"message": "API do home_shopper funcionando!"}

# Descoberta de catalogo (G06). O filtro de categoria e a lacuna que este card
# fecha: `GET /products` era um `SELECT ... ORDER BY name` sem parametro algum,
# enquanto `GET /stores/{store_id}/products` ja filtrava por `q`/`category_id`.
# P08 = A: filtro e coisa de DESCOBERTA/COMPARACAO -- e exatamente esta rota;
# nenhum bloco de cobertura herda estes parametros (nao ha bloco aqui).
#
# ORDENACAO POR WHITELIST. `sort` e texto do cliente: em vez de interpolar na
# query, ele escolhe uma chave deste dicionario. `id` fecha o desempate para a
# pagina ser estavel entre chamadas (sem ele, dois produtos de mesmo nome podem
# trocar de lugar e a paginacao pular linha).
CATALOG_SORT = {
    "name": "p.name, p.id",
    "category": "c.name NULLS LAST, p.name, p.id",
}

# Uma consulta por pagina, igual a `STORE_DETAIL_SQL`: `count(*) OVER ()` conta o
# conjunto FILTRADO inteiro (a janela roda antes do LIMIT), entao `matched` nao e
# o tamanho da pagina. `category_id` vai como TEXTO porque o cast `::uuid` espera
# texto e o psycopg2 nao adapta `uuid.UUID` (o 500 de `/stores/{id}/products`).
#
# MARCA (db/026). `brand` e filtro de igualdade EXATA no valor canonico, sem
# diferenciar caixa: `lower()` nos dois lados faz "nestle" achar "Nestle" e
# "NESTLE" sem transformar o filtro em busca por pedaco (`LIKE '%...%'` casaria
# "Nestle Ninho" com "Nestle" e inflaria a comparacao). Efeito colateral
# declarado: a expressao `lower(p.brand)` nao usa `idx_products_brand` (o indice
# e sobre `brand`); com 384 linhas o plano e irrelevante -- um indice funcional
# seria migration nova, e este card nao cria `db/027`.
#
# `brand_status` filtra o ESTADO, nao o valor: e o unico jeito de pedir os 103
# produtos decididos `sem_marca` (que tem `brand IS NULL` por decisao, nao por
# lacuna). Os dois filtros combinam por AND com `q`/`category_id`, como todo
# filtro desta rota.
CATALOG_SQL = """
    SELECT p.id, p.name, p.brand, p.base_unit,
           p.brand_origem, p.brand_status,
           p.category_id, c.name AS category_name,
           count(*) OVER () AS total_matched
      FROM products p
      LEFT JOIN categories c ON c.id = p.category_id
     WHERE (%(q)s::text IS NULL OR p.name ILIKE ANY(%(q_patterns)s::text[])
            OR coalesce(p.brand, '') ILIKE ANY(%(q_patterns)s::text[]))
       AND (%(category_id)s::uuid IS NULL OR p.category_id = %(category_id)s::uuid)
       AND (%(brand)s::text IS NULL OR lower(p.brand) = lower(%(brand)s::text))
       AND (%(brand_status)s::text IS NULL OR p.brand_status = %(brand_status)s::text)
     ORDER BY {order_by}
     LIMIT %(limit)s OFFSET %(offset)s
"""

# Fallback do `matched` quando a pagina pedida esta ALEM do fim: nao ha linha
# para carregar o `count(*) OVER ()` e devolver zero afirmaria que o filtro nao
# casou nada. Aqui o total e o do filtro, medido. O WHERE e o MESMO do
# `CATALOG_SQL` -- dois WHERE que divergem fariam `matched` mentir em silencio.
CATALOG_MATCHED_SQL = """
    SELECT count(*)::int AS matched
      FROM products p
     WHERE (%(q)s::text IS NULL OR p.name ILIKE ANY(%(q_patterns)s::text[])
            OR coalesce(p.brand, '') ILIKE ANY(%(q_patterns)s::text[]))
       AND (%(category_id)s::uuid IS NULL OR p.category_id = %(category_id)s::uuid)
       AND (%(brand)s::text IS NULL OR lower(p.brand) = lower(%(brand)s::text))
       AND (%(brand_status)s::text IS NULL OR p.brand_status = %(brand_status)s::text)
"""

# `GET /brands`: as marcas que EXISTEM no catalogo, com a contagem de produtos.
#
# Duas decisoes que a query carrega:
#
#   1. `brand IS NOT NULL` + `btrim(brand) <> ''`: produto `sem_marca` nao tem
#      marca (e o `sem_marca` e decisao registrada, nao um nome de marca) e
#      marca em branco nao e marca. Nenhum dos dois vira opcao de filtro.
#   2. Agrupamento por `lower(brand)`: o filtro de `GET /products` nao diferencia
#      caixa, entao "Nestle" e "NESTLE" sao A MESMA marca na busca. Listar as
#      duas grafias daria duas opcoes que devolvem o mesmo conjunto, e a
#      contagem de cada uma seria meia verdade. Agrupa, soma e escolhe a grafia
#      mais frequente (empate: ordem alfabetica) -- determinístico, nao "a
#      primeira que o banco devolver".
BRANDS_SQL = """
    WITH por_grafia AS (
        SELECT brand, count(*)::int AS cnt
          FROM products
         WHERE brand IS NOT NULL AND btrim(brand) <> ''
         GROUP BY brand
    ), por_marca AS (
        SELECT lower(brand) AS chave,
               (array_agg(brand ORDER BY cnt DESC, brand))[1] AS brand,
               sum(cnt)::int AS product_count
          FROM por_grafia
         GROUP BY lower(brand)
    )
    SELECT brand, product_count
      FROM por_marca
     ORDER BY chave, brand
"""


def _catalog_params(q: str | None, category_id: UUID | None, brand: str | None,
                    brand_status: str | None, limit: int, offset: int) -> dict[str, Any]:
    # `?brand=` (vazio) e como o "todas" de um formulario HTML chega aqui: nao e
    # o pedido de uma marca chamada "". Vira ausencia de filtro, e nao um filtro
    # que nunca casa. Espacos nas pontas sao digitacao, nao parte do nome.
    brand_value = brand.strip() if brand is not None else None
    return {
        "q": q,
        "q_patterns": None,
        "category_id": str(category_id) if category_id is not None else None,
        "brand": brand_value or None,
        "brand_status": brand_status,
        "limit": limit,
        "offset": offset,
    }


@app.get("/products", response_model=CatalogProducts)
def list_products(
    q: str | None = None,
    category_id: UUID | None = None,
    brand: str | None = None,
    brand_status: Literal["com_marca", "sem_marca", "pendente"] | None = None,
    sort: Literal["name", "category"] = "name",
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """Descoberta do catalogo canonico: texto, categoria, marca e paginacao.

    Leitura PUBLICA (sem JWT): o catalogo e compartilhado e nao tem recorte por
    titular (ADR-0004), entao a conexao e a da aplicacao sem `app.user_id`.
    `q` casa em `products.name` com os curingas escapados; `category_id` filtra
    pela categoria; produto SEM categoria continua na resposta enquanto nao
    houver filtro de categoria.

    `brand` e igualdade exata sem diferenciar caixa; `brand_status` aceita
    `com_marca`/`sem_marca`/`pendente` e e validado ANTES da leitura (valor fora
    da lista e 422, nao uma lista vazia silenciosa). Cada produto carrega
    `brand_origem`/`brand_status` -- nulos para o produto legado, que tem marca
    sem procedencia registrada.

    Mudanca de forma registrada em `docs/api/2026-10-29-product-catalog-contract.md`
    (G06) e em `docs/api/2026-11-01-product-brand-contract.md` (marca): a
    resposta deixou de ser o array cru de `Product` e passou a ser
    `{page, products}`. O array cru continua em `GET /products/list` -- a
    superficie v1 congelada, que NAO ganhou os campos de marca.
    """
    params = _catalog_params(q, category_id, brand, brand_status, limit, offset)

    conn = get_connection()
    params["q_patterns"] = _q_like_patterns(conn, q)
    cur = conn.cursor()
    try:
        cur.execute(CATALOG_SQL.format(order_by=CATALOG_SORT[sort]), params)
        rows = cast(list[dict[str, Any]], cur.fetchall())
        if rows:
            matched = rows[0]["total_matched"]
        else:
            cur.execute(CATALOG_MATCHED_SQL, params)
            counted = cast(dict[str, Any] | None, cur.fetchone())
            matched = counted["matched"] if counted is not None else 0
    finally:
        cur.close()
        conn.close()

    products = [
        {
            "id": row["id"],
            "name": row["name"],
            "brand": row["brand"],
            "base_unit": row["base_unit"],
            "category_id": row["category_id"],
            "category": row["category_name"],
            "brand_origem": row["brand_origem"],
            "brand_status": row["brand_status"],
        }
        for row in rows
    ]

    return {
        "page": {
            "limit": limit,
            "offset": offset,
            "matched": matched,
            "returned": len(products),
            "has_more": offset + len(products) < matched,
        },
        "products": products,
    }


@app.get("/brands", response_model=list[BrandSummary])
def list_brands():
    """As marcas do catalogo, para alimentar o filtro por marca.

    Publica como o resto do catalogo (ADR-0004): `products` e compartilhado e a
    conexao e a da aplicacao sem `app.user_id`. Devolve uma linha por marca,
    ordenada por nome, com `product_count` contando SO os produtos que tem
    aquela marca. Produto `sem_marca`/`pendente` (marca nula, por decisao ou por
    falta de avaliacao) nao aparece: nao ha marca para listar.
    """
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(BRANDS_SQL)
        return cur.fetchall()
    finally:
        cur.close()
        conn.close()



# Superficie v1 congelada: o array cru de `Product` que `GET /products` devolvia
# antes do G06. Existe para nao quebrar quem itera a lista; NAO aceita filtro nem
# pagina (para isso, a rota acima). Declarada ANTES de `/products/{product_id}`
# para "list" nao ser lido como id de produto.
@app.get("/products/list", response_model=list[Product])
def list_products_v1():
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("SELECT id, name, brand, base_unit FROM products ORDER BY name")
        return cur.fetchall()
    finally:
        cur.close()
        conn.close()

@app.get("/products/search", response_model=list[Product])
def search_products(q: str):
    conn = get_connection()
    padroes = _q_like_patterns(conn, q)
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT id, name, brand, base_unit FROM products "
            "WHERE name ILIKE ANY(%s) ORDER BY name",
            (padroes,),
        )
        return cur.fetchall()
    finally:
        cur.close()
        conn.close()

class CatalogOption(BaseModel):
    """Um par produto+apresentação que pode ser vinculado a uma linha revisada.

    Existe porque a revisão decide `CONFIRMED` com **dois** identificadores
    (`product_id` + `presentation_id`) e o catálogo não tinha nenhuma superfície
    que devolvesse o par pronto: a tela de revisão só oferecia o que o matcher
    propôs, e o caminho manual pedia dois UUIDs digitados à mão.
    """

    product_id: UUID
    product_name: str
    brand: str | None = None
    base_unit: str
    presentation_id: UUID
    # Rótulo do conteúdo declarado ("500 G", "1000 ML") ou a ausência explícita
    # de medida — a tela nunca inventa quantidade.
    presentation_label: str
    content_quantity: Decimal | None = None
    content_unit: str | None = None
    factor_base: Decimal | None = None


class CatalogOptions(BaseModel):
    query: str
    matched: int
    returned: int
    has_more: bool
    options: list[CatalogOption]


CATALOG_OPTIONS_SQL = """
SELECT p.id AS product_id, p.name AS product_name, p.brand, p.base_unit,
       pr.id AS presentation_id, pr.content_quantity, pr.content_unit,
       pr.factor_base, pr.multipack_quantity, pr.sale_unit_recognized,
       count(*) OVER () AS total_matched
FROM products p
JOIN presentations pr ON pr.product_id = p.id
WHERE p.merged_into IS NULL
  AND (p.name ILIKE ANY(%(q_patterns)s::text[]) OR coalesce(p.brand, '') ILIKE ANY(%(q_patterns)s::text[]))
ORDER BY p.name, pr.created_at
LIMIT %(limit)s OFFSET %(offset)s
"""

# Fallback do `matched` quando a página pedida está além do fim: sem linha não
# existe `count(*) OVER ()`. Conta com os MESMOS filtros, senão o total mente.
CATALOG_OPTIONS_MATCHED_SQL = """
SELECT count(*)::int AS matched
FROM products p
JOIN presentations pr ON pr.product_id = p.id
WHERE p.merged_into IS NULL
  AND (p.name ILIKE ANY(%(q_patterns)s::text[]) OR coalesce(p.brand, '') ILIKE ANY(%(q_patterns)s::text[]))
"""


def _staging_presentation_label(row: dict) -> str:
    """Mesmo rótulo na sugestão e na busca; unidade da forma, não alias fiscal."""
    return _presentation_label(
        row.get("content_quantity"), row.get("content_unit"),
        multipack_quantity=row.get("multipack_quantity"),
        sale_unit=row.get("sale_unit_recognized"),
    )


def _presentation_label(content_quantity: object, content_unit: object, *,
                        multipack_quantity=None, sale_unit=None) -> str:
    """Conteúdo individual, quantidade do pack, total e unidade de venda."""
    if content_quantity is None or content_unit is None:
        if sale_unit == "KG":
            return "vendido por peso (kg)"
        label = (f"{multipack_quantity} unidades · conteúdo individual não declarado"
                 if multipack_quantity else "conteúdo não declarado")
    else:
        quantity = Decimal(str(content_quantity)).normalize()
        label = f"{quantity:f} {content_unit}"
        if multipack_quantity:
            total = (quantity * multipack_quantity).normalize()
            label = f"{multipack_quantity} × {label} (total {total:f} {content_unit})"
    if sale_unit:
        label += f" · venda: {sale_unit}"
    return label


@app.get("/catalog/options", response_model=CatalogOptions)
def catalog_options(
    q: str = Query(..., min_length=2, max_length=80),
    limit: int = Query(20, ge=1, le=50),
    offset: int = Query(0, ge=0),
):
    """Pares prontos para vínculo manual (`CONFIRMED`), buscados por nome.

    Leitura pública como o resto do catálogo (ADR-0004), sem recorte por
    titular. `q` casa em `products.name` com os curingas escapados e exige 2
    caracteres — validado ANTES da leitura, porque uma busca de 1 letra devolve
    o catálogo inteiro e não ajuda ninguém. Produto fundido (`merged_into`) não
    aparece: ele não recebe vínculo novo. Produto sem apresentação também não,
    porque o par seria incompleto e a API recusaria o `PATCH` com 422.
    """
    # O termo passa pela mesma normalização do dado (minúscula e espaço antes da
    # unidade): quem digita "500G" ou "Garoto" acha "500 g" e "garoto".
    from services.catalog_curation import normalize_name
    termo = normalize_name(q)
    conn = get_connection()
    params = {
        "q_patterns": _q_like_patterns(conn, termo),
        "limit": limit,
        "offset": offset,
    }
    cur = conn.cursor()
    try:
        cur.execute(CATALOG_OPTIONS_SQL, params)
        rows = cast(list[dict[str, Any]], cur.fetchall())
        if rows:
            matched = rows[0]["total_matched"]
        else:
            # Página além do fim: o total é contado à parte, com os mesmos filtros.
            cur.execute(CATALOG_OPTIONS_MATCHED_SQL, params)
            contado = cast(dict[str, Any] | None, cur.fetchone())
            matched = contado["matched"] if contado is not None else 0
    finally:
        cur.close()
        conn.close()
    options = [
        {
            "product_id": row["product_id"],
            "product_name": row["product_name"],
            "brand": row["brand"],
            "base_unit": row["base_unit"],
            "presentation_id": row["presentation_id"],
            "presentation_label": _staging_presentation_label(row),
            "content_quantity": row["content_quantity"],
            "content_unit": row["content_unit"],
            "factor_base": row["factor_base"],
        }
        for row in rows
    ]
    return {
        "query": q,
        "matched": matched,
        "returned": len(options),
        "has_more": offset + len(options) < matched,
        "options": options,
    }


# ─── Superfície morta de produto: removida em 2026-12-04 ──────────
#
# `GET /products/{product_id}`, `POST /products`, `PUT /products/{product_id}` e
# `DELETE /products/{product_id}` saíram da API: nenhum consumidor no shell, nos
# serviços ou nos scripts, e a curadoria inteira passa por `/products/{id}/edit`,
# `/products/{id}/curation` e `/products/{id}/merge`. O `DELETE` era físico, sem o
# soft-delete (`merged_into`) que a fusão usa — manter a rota era manter um caminho
# de apagar histórico. Decisão de Jonas (2026-12-04, D1 = A) e contrato em
# `docs/api/2026-12-04-remocao-superficie-morta-produtos.md`.

# ─── Fusão de produtos duplicados ───────────────────────────────────────────
#
# Operação de catálogo, não de titular: quem decide que dois produtos são o
# mesmo é o admin do catálogo (require_catalog_admin). O trabalho em si vive em
# `services/product_merge.py`; aqui só há contrato de fio, transação e tradução
# de erro.

class MergeRequest(BaseModel):
    # `min_length=1`: lista vazia é 422 do Pydantic, ANTES de qualquer conexão.
    duplicate_ids: list[UUID] = Field(..., min_length=1)


class MergeSurvivor(BaseModel):
    id: UUID
    name: str
    brand: str | None = None
    base_unit: str
    category_id: UUID | None = None


class MergeMovedProduct(BaseModel):
    id: UUID
    name: str


class MergeResponse(BaseModel):
    survivor: MergeSurvivor
    merged: list[MergeMovedProduct]
    merged_at: datetime
    counts: dict[str, int]


@app.post("/products/{survivor_id}/merge", response_model=MergeResponse)
def merge_products_route(
    survivor_id: str,
    payload: MergeRequest,
    actor_user_id: str = Depends(require_catalog_admin),
):
    """Funde `duplicate_ids` no survivor, numa transação só.

    Erros: 401 sem token, 403 fora do admin do catálogo, 404 id desconhecido,
    409 conflito de domínio (base_unit, marca, fator de apresentação idêntica,
    atributo, produto já fundido), 422 survivor na própria lista de duplicados.
    """
    # Import local de propósito: a conexão administrativa só existe para esta
    # rota, e os testes de outras rotas substituem o módulo `database` inteiro
    # por um dublê que só tem `get_connection`.
    from database import get_admin_connection
    from services.product_merge import merge_products, MergeError

    conn = get_admin_connection()
    try:
        result = merge_products(
            conn, survivor_id, payload.duplicate_ids, actor_user_id=actor_user_id,
        )
        conn.commit()
        return result
    except MergeError as exc:
        conn.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None
    except psycopg2.IntegrityError as exc:
        # Última barreira: uma constraint que o serviço não previu. O nome dela
        # vai no detalhe para o erro ser acionável em vez de um 500 anônimo.
        conn.rollback()
        raise HTTPException(
            status_code=409,
            detail=f"Estado do catálogo impede a fusão ({exc.diag.constraint_name or 'constraint'})",
        ) from None
    finally:
        conn.close()


# ─── Curadoria dos pedidos de catálogo ──────────────────────────────────────
#
# A linha da nota disse "não é nenhum" e deixou um pedido em
# `catalog_write_requests` (db/009). Sem esta rota o pedido ficava esperando um
# script de lote: o produto nunca existia, a linha nunca era aprovada e a nota
# nunca consolidava. Quem decide o que o item é continua sendo o admin do
# catálogo (`require_catalog_admin`); aqui só há contrato de fio e tradução de
# erro. O trabalho vive em `services/catalog_curation.py`.

class CurationPresentation(BaseModel):
    sale_unit: str = "UN"
    content_kind: str = "FIXED"
    content_quantity: Decimal | None = None
    content_unit: str | None = None
    container_type: str | None = None
    multipack_quantity: int | None = None


class CurationRequest(BaseModel):
    # `min_length=1`: nome/categoria vazios são 422 do Pydantic, antes da conexão.
    nome: str = Field(..., min_length=1, max_length=200)
    marca: str | None = None
    categoria: str = Field(..., min_length=1)
    eixos: dict[str, str | bool] = Field(default_factory=dict)
    apresentacao: CurationPresentation = Field(default_factory=CurationPresentation)
    # Só com decisão explícita: religa linha de nota já consolidada.
    allow_consolidated: bool = False


class CurationResult(BaseModel):
    request_id: str
    product_id: str | None = None
    presentation_id: str | None = None
    relinked: bool
    note: str


class CatalogRequestRow(BaseModel):
    request_id: str
    kind: str
    status: str
    created_at: datetime
    raw_name: str
    sale_unit: str | None = None
    line_id: str | None = None
    receipt_id: str | None = None
    line_no: int | None = None
    description_raw: str | None = None
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    line_total: Decimal | None = None
    review_state: str | None = None
    receipt_status: str | None = None
    issued_at: date | None = None
    store_name: str | None = None
    existing_product_category: str | None = None


class CatalogCategory(BaseModel):
    id: str
    name: str
    eixos: list[dict]


class LinkExistingRequest(BaseModel):
    product_id: UUID
    presentation_id: UUID
    allow_consolidated: bool = False


class RejectRequestBody(BaseModel):
    note: str = Field(..., min_length=1, max_length=500)


def _curation_error(exc: Exception) -> HTTPException:
    """Traduz o domínio para status: 409 é estado, 422 é pedido incoerente."""
    mensagem = str(exc)
    if mensagem.startswith(("pedido de catalogo nao encontrado",)):
        return HTTPException(status_code=404, detail=mensagem)
    if mensagem.startswith(("categoria inexistente", "eixo(s) nao declarados",
                            "unidade de venda nao reconhecida", "unidade de conteudo invalida",
                            "tipo de conteudo invalido", "apresentacao FIXED exige",
                            "content_quantity precisa", "multipack_quantity precisa",
                            "nome canonico obrigatorio", "categoria obrigatoria",
                            "motivo da recusa obrigatorio")):
        return HTTPException(status_code=422, detail=mensagem)
    return HTTPException(status_code=409, detail=mensagem)


@app.get("/catalog/requests", response_model=list[CatalogRequestRow],
         dependencies=[Depends(require_catalog_admin)])
def list_catalog_requests(status: str = "OPEN"):
    """Pedidos de catálogo, com a linha que os originou.

    401 sem token, 403 fora do admin do catálogo. A lista é a mesma para quem
    tem a autoridade: não há recorte por titular porque criar produto no
    catálogo é ato sobre o catálogo inteiro, não sobre a nota de alguém.
    """
    from database import get_admin_connection
    from services.catalog_curation import open_requests

    conn = get_admin_connection()
    try:
        return open_requests(conn, status=status.upper())
    finally:
        conn.close()


@app.get("/catalog/categories", response_model=list[CatalogCategory],
         dependencies=[Depends(require_catalog_admin)])
def list_catalog_categories():
    """Categorias e os eixos que cada uma declara: o formulário não inventa eixo."""
    from database import get_admin_connection
    from services.catalog_curation import list_categories

    conn = get_admin_connection()
    try:
        return list_categories(conn)
    finally:
        conn.close()


@app.post("/catalog/requests/{request_id}/apply", response_model=CurationResult)
def apply_catalog_request(
    request_id: str,
    payload: CurationRequest,
    actor_user_id: str = Depends(require_catalog_admin),
):
    """Cria o produto do pedido, fecha o pedido e religa a linha de origem.

    Erros: 401 sem token, 403 fora do admin, 404 pedido desconhecido, 409 pedido
    já decidido / produto já existente / linha já vinculada, 422 curadoria
    incoerente (categoria, eixo, unidade).
    """
    from database import get_admin_connection
    from services.catalog_curation import apply_product_request

    conn = get_admin_connection()
    try:
        return apply_product_request(
            conn, request_id, payload.model_dump(), actor_user_id=actor_user_id,
        )
    except ValueError as exc:
        raise _curation_error(exc) from None
    except psycopg2.IntegrityError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"Estado do catalogo impede a curadoria ({exc.diag.constraint_name or 'constraint'})",
        ) from None
    finally:
        conn.close()


@app.post("/catalog/requests/{request_id}/reject", response_model=CurationResult)
def reject_catalog_request(
    request_id: str,
    payload: RejectRequestBody,
    actor_user_id: str = Depends(require_catalog_admin),
):
    """Fecha o pedido como REJECTED, com o motivo. Não cria produto e não mexe na linha."""
    from database import get_admin_connection
    from services.catalog_curation import reject_request

    conn = get_admin_connection()
    try:
        return reject_request(conn, request_id, actor_user_id=actor_user_id, note=payload.note)
    except ValueError as exc:
        raise _curation_error(exc) from None
    finally:
        conn.close()


@app.post("/catalog/requests/{request_id}/link", response_model=CurationResult)
def link_catalog_request(
    request_id: str,
    payload: LinkExistingRequest,
    actor_user_id: str = Depends(require_catalog_admin),
):
    """O produto já existia: fecha o pedido e religa a linha no par informado."""
    from database import get_admin_connection
    from services.catalog_curation import link_existing_product

    conn = get_admin_connection()
    try:
        return link_existing_product(
            conn, request_id, product_id=str(payload.product_id),
            presentation_id=str(payload.presentation_id),
            actor_user_id=actor_user_id,
            allow_consolidated=payload.allow_consolidated,
        )
    except ValueError as exc:
        raise _curation_error(exc) from None
    finally:
        conn.close()


class DecidedRequestRow(BaseModel):
    request_id: str
    status: str
    review_note: str | None = None
    decided_at: datetime | None = None
    raw_name: str | None = None
    line_no: int | None = None
    product_id: str | None = None
    product_name: str | None = None
    brand: str | None = None
    base_unit: str | None = None
    category: str | None = None
    content_quantity: Decimal | None = None
    content_unit: str | None = None
    factor_base: Decimal | None = None
    sale_unit: str | None = None
    eixos: str | None = None


class RenameProductRequest(BaseModel):
    nome: str = Field(..., min_length=1, max_length=200)
    marca: str | None = None


class RenameProductResult(BaseModel):
    product_id: str
    name: str
    brand: str | None = None


@app.get("/catalog/requests/decided", response_model=list[DecidedRequestRow],
         dependencies=[Depends(require_catalog_admin)])
def list_decided_requests(receipt_id: str):
    """Pedidos já decididos de uma nota, com o produto que ficou no catálogo."""
    from database import get_admin_connection
    from services.catalog_curation import decided_requests

    conn = get_admin_connection()
    try:
        return decided_requests(conn, receipt_id)
    finally:
        conn.close()


@app.post("/products/{product_id}/edit", response_model=RenameProductResult)
def edit_product_curation(
    product_id: str,
    payload: CurationRequest,
    actor_user_id: str = Depends(require_catalog_admin),
):
    """Reescreve nome, marca, categoria, eixos e medida de um produto curado.

    Recusa (409) quando o produto já tem preço consolidado: mudar a medida
    deixaria `line_items.base_price` mentindo — o caminho é recomputar.
    """
    from database import get_admin_connection
    from services.catalog_curation import update_product_curation

    conn = get_admin_connection()
    try:
        return update_product_curation(conn, product_id, payload.model_dump(),
                                       actor_user_id=actor_user_id)
    except ValueError as exc:
        raise _curation_error(exc) from None
    except psycopg2.IntegrityError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"Estado do catalogo impede o ajuste ({exc.diag.constraint_name or 'constraint'})",
        ) from None
    finally:
        conn.close()


@app.post("/products/{product_id}/curation", response_model=RenameProductResult)
def rename_product_route(
    product_id: str,
    payload: RenameProductRequest,
    actor_user_id: str = Depends(require_catalog_admin),
):
    """Corrige nome canônico e marca de um produto já criado pela curadoria."""
    from database import get_admin_connection
    from services.catalog_curation import rename_product

    conn = get_admin_connection()
    try:
        return rename_product(conn, product_id, nome=payload.nome, marca=payload.marca,
                              actor_user_id=actor_user_id)
    except ValueError as exc:
        raise _curation_error(exc) from None
    except psycopg2.IntegrityError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"Estado do catalogo impede o ajuste ({exc.diag.constraint_name or 'constraint'})",
        ) from None
    finally:
        conn.close()


class Store(BaseModel):
    # UUID, nao str: a coluna e UUID e o psycopg2 entrega `uuid.UUID`. Anotado
    # como `str` o pydantic v2 RECUSA o valor (nao ha coerção UUID->str) e a
    # rota respondia 500. No fio o formato nao muda: UUID serializa como string.
    id: UUID
    name: str
    cnpj: str | None = None
    ibge_code: str | None = None
    trade_name: str | None = None

class Category(BaseModel):
    id: UUID
    name: str
    parent_id: UUID | None = None

@app.get("/stores", response_model=list[Store])
def list_stores():
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("SELECT id, name, cnpj, ibge_code, trade_name FROM stores ORDER BY name")
        return cur.fetchall()
    finally:
        cur.close()
        conn.close()

@app.get("/categories", response_model=list[Category])
def list_categories():
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("SELECT id, name, parent_id FROM categories ORDER BY name")
        return cur.fetchall()
    finally:
        cur.close()
        conn.close()

class PriceRef(BaseModel):
    # Ids de coluna sao UUID (ver `Store`); o fio continua string.
    id: UUID
    user_id: UUID
    product_id: UUID
    store_id: UUID
    ref_date: date
    base_price: float
    base_unit: Literal["UN", "G", "ML"]
    updated_at: datetime | None = None
    price_change_pct: float | None = None

# Colunas fixas (nunca vêm do usuário), compartilhadas entre as rotas de price_refs
PRICE_REF_COLUMNS = """
    id, user_id, product_id, store_id, ref_date,
    base_price, base_unit, updated_at, price_change_pct
"""

class User(BaseModel):
    id: UUID

@app.get("/export/price-refs")
def export_price_refs(
    formato: Literal["csv", "json", "ndjson"] = "csv",
    de: date | None = None,
    ate: date | None = None,
    user_id: str = Depends(get_current_user_id),
):
    """Exportação dos preços do titular — LGPD art. 18, V e art. 19 §3º.

    Recorte é o do token (nunca parâmetro), janela opcional inclusiva nas duas
    pontas, decimal como string e cabeçalho `no-store`: é dado pessoal, proxy e
    navegador não guardam. Acima de 5 mil linhas o JSON vira NDJSON para o
    servidor não montar o documento inteiro em memória.
    """
    if de is not None and ate is not None and de > ate:
        raise HTTPException(status_code=422, detail="de nao pode ser depois de ate")

    from services import price_export

    conn = get_connection(user_id)
    try:
        total = price_export.count_rows(conn, user_id, de, ate)
        escolhido = "ndjson" if (formato == "json" and total > 5000) else formato
        try:
            price_export.audit_export(conn, user_id, de, ate, total, escolhido)
        except psycopg2.Error:
            # Exportar não pode falhar porque o registro do evento falhou; a
            # linha de auditoria é registrada como ausente no log do serviço.
            conn.rollback()
            logger.warning("export sem linha de auditoria: user=%s total=%s", user_id, total)
    except Exception:
        conn.close()
        raise

    tipos = {
        "csv": "text/csv; charset=utf-8",
        "json": "application/json",
        "ndjson": "application/x-ndjson",
    }
    return StreamingResponse(
        price_export.stream(conn, user_id, de, ate, total, escolhido),
        media_type=tipos[escolhido],
        headers={
            "Content-Disposition": f'attachment; filename="{price_export.filename(user_id, escolhido)}"',
            "Cache-Control": "no-store",
        },
    )


@app.get("/users", response_model=list[User])
def list_users(user_id: str = Depends(get_current_user_id)):
    conn = get_connection(user_id)
    try:
        cur = conn.cursor()
        try:
            cur.execute("SELECT id FROM users WHERE id = %s", (user_id,))
            return cur.fetchall()
        finally:
            cur.close()
    finally:
        conn.close()

class PriceRefPage(BaseModel): #Classe para termos o scroll "infinito"
    data: list[PriceRef]
    has_more: bool
    next_cursor: str | None = None

@app.get("/price_refs", response_model=PriceRefPage)
def list_price_refs(
    user_id: str = Depends(get_current_user_id),
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = None,
):
    # Valida o cursor antes de abrir a conexão (cursor mal formado -> 422, não 500)
    cursor_date, cursor_id = parse_cursor(cursor) if cursor else (None, None)

    conn = get_connection(user_id)
    cur = conn.cursor()
    try:
        # A ordem (ref_date DESC, id DESC) precisa bater com a comparação (ref_date, id) < (%s, %s)
        if cursor:
            cur.execute(f"""
                SELECT {PRICE_REF_COLUMNS}
                FROM price_refs
                WHERE user_id = %s
                  AND (ref_date, id) < (%s, %s)
                ORDER BY ref_date DESC, id DESC
                LIMIT %s
            """, (user_id, cursor_date, cursor_id, limit + 1))
        else:
            cur.execute(f"""
                SELECT {PRICE_REF_COLUMNS}
                FROM price_refs
                WHERE user_id = %s
                ORDER BY ref_date DESC, id DESC
                LIMIT %s
            """, (user_id, limit + 1))

        rows = cur.fetchall()
    except psycopg2.errors.InvalidTextRepresentation:
        raise HTTPException(status_code=422, detail="user_id inválido")
    finally:
        cur.close()
        conn.close()

    # Se retornou limit+1 linhas, tem mais
    has_more = len(rows) > limit
    data = rows[:limit]  # esconde a linha extra

    # Cursor da próxima página = (ref_date, id) da última linha devolvida
    next_cursor = None
    if has_more:
        last = cast(dict[str, Any], data[-1])
        next_cursor = f"{last['ref_date'].isoformat()},{last['id']}"

    return {"data": data, "has_more": has_more, "next_cursor": next_cursor}

@app.get("/price_refs/product/{product_id}", response_model=PriceRefPage)
def get_price_refs_by_product(product_id: str, user_id: str = Depends(get_current_user_id)):
    """LEGADO -- leitura bruta, sem janela e sem recorte de lojas.

    Devolve TODAS as referências de preço do produto para o titular, da mais
    recente para a mais antiga, sem janela de tempo e sem recorte de lojas
    elegíveis: nada aqui é filtrado pela tela. Não é o contrato da comparação --
    esse é `GET /products/{product_id}/prices` (janela parametrizável, última
    referência por loja, recorte explícito e nº de amostras). Mantida para não
    quebrar consumidores existentes; **não usar como contrato novo**.
    Ver `docs/api/2026-10-29-product-prices-contract.md` §6.
    """
    conn = get_connection(user_id)
    cur = conn.cursor()
    try:
        cur.execute(f"""
            SELECT {PRICE_REF_COLUMNS}
            FROM price_refs
            WHERE product_id = %s AND user_id = %s
            ORDER BY ref_date DESC, id
        """, (product_id, user_id))
        rows = cur.fetchall()
    except psycopg2.errors.InvalidTextRepresentation:
        raise HTTPException(status_code=422, detail="UUID inválido")
    finally:
        cur.close()
        conn.close()
    
    return {"data": rows, "has_more": False}

# ─── Preços por produto: a leitura da tela de comparação (G07/G08) ───────────
#
# A tela de comparação precisa da última referência de preço POR LOJA, numa
# janela escolhida e dentro de um recorte de lojas elegíveis -- e precisa saber
# quando um número não é comparável. A agregação já existe no banco: `db/016`
# (decisão D10) criou `price_window()`, que devolve um par (produto, loja) por
# janela ancorada numa data explícita, com nº de amostras, mínimo, máximo e
# `coverage`. Esta rota NÃO reescreve min/max/média em SQL próprio: ela lê a
# função e compõe a resposta. Duas verdades sobre a mesma janela é o defeito
# que a D10 eliminou.
#
# Decisões de produto (DEC-HS-FRONTEND-20261029-01 r1), registradas no contrato
# docs/api/2026-10-29-product-prices-contract.md:
#
#   P04 -- a média "vs média" é calculada NO SERVIDOR (a outra camada que a
#          decisão permite). `comparator_mean_price` é a média SIMPLES das
#          OUTRAS lojas frescas do recorte, na mesma base_unit e na mesma
#          janela, com o nº de comparadores e a data da janela na resposta.
#          Sem peso por recência e sem peso por nº de amostras: uma observação
#          de ontem e uma de 29 dias atrás pesam igual.
#   P07 -- a rota devolve o FATO (preço, loja, data, frescor, menor preço entre
#          as lojas frescas do recorte) e o estado da comparação. Com UMA loja
#          fresca o estado é SINGLE_STORE_OBSERVATION e `lowest_price` /
#          `best_store_ids` vêm vazios: "melhor preço" com um só candidato é a
#          ficção que a decisão proíbe. O rótulo exibido é da UI.
#   P06 -- `vs_comparator_mean_pct` é a variação numérica exata; o limiar de
#          ±10% é apresentação, então nenhuma classe (queda/alta/estável) sai
#          daqui.
#
# Unidades (ADR-0003 §1): `base_unit` é por linha. Havendo mais de uma unidade
# na janela -- de uma loja (`unit_count > 1`) ou entre lojas -- não há
# comparação: o estado é MIXED_UNITS, o preço da linha ambígua não é exposto e
# nenhuma média é calculada. G e ML nunca entram no mesmo cálculo.

PRICE_WINDOW_DEFAULT_DAYS = 30
# Teto = o maior preset da tela (7/30/90/180/365, decisão D10). Acima disso não
# é janela de comparação, é histórico -- que o card não pede.
PRICE_WINDOW_MAX_DAYS = 365


class LastPurchase(BaseModel):
    """O que a pessoa pagou de fato na compra mais recente daquela loja.

    Vem de `line_items` (quantidade × unitário), **não** da média ponderada de
    `price_refs`: quando duas embalagens diferentes foram compradas no mesmo dia,
    a ref guarda a média e não existe "preço da embalagem".
    """

    date: date
    quantity: float
    unit_price: float
    paid_total: float
    sale_unit: str | None = None
    content_kind: str | None = None
    content_quantity: float | None = None
    content_unit: str | None = None
    multipack_quantity: int | None = None


class ProductPriceStore(BaseModel):
    store_id: str
    store_name: str
    # Fresco = tem pelo menos UMA observação DENTRO da janela. O mesmo critério
    # que a tela usa para dizer "esta loja está no páreo" (P07).
    fresh: bool
    coverage: Literal["OK", "INSUFFICIENT", "NO_OBSERVATIONS"]
    base_unit: Literal["UN", "G", "ML"] | None = None
    # > 1 significa janela com unidades misturadas: preço e unidade não são
    # atribuíveis, então `price` vem nulo (ADR-0003 §1).
    unit_count: int
    price: float | None = None          # última referência dentro da janela
    price_min: float | None = None
    price_max: float | None = None
    observed_at: date | None = None     # data da última referência (last_ref_date)
    price_change_pct: float | None = None  # vs. observação anterior; NULL se < 2 amostras
    samples: int                        # nº de amostras dentro da janela
    # P04: média simples das OUTRAS lojas frescas do recorte (mesma unidade,
    # mesma janela). Nulo quando não há outro comparador.
    comparator_mean_price: float | None = None
    comparator_store_count: int = 0
    vs_comparator_mean_pct: float | None = None
    # Valor efetivamente pago na compra mais recente desta loja (dentro da
    # janela). `None` quando não há linha de nota no recorte.
    last_purchase: LastPurchase | None = None


class ProductPriceScope(BaseModel):
    window_days: int
    freshness_days: int                 # o que "fresco" significa nesta resposta
    as_of: date | None = None           # âncora da janela (nunca CURRENT_DATE)
    store_mode: Literal["EXPLICIT", "ALL_WITH_OBSERVATIONS"]
    store_ids: list[str]                # recorte resolvido, ecoado


class ProductPriceComparison(BaseModel):
    status: Literal["COMPARISON", "SINGLE_STORE_OBSERVATION", "NO_FRESH_STORE", "MIXED_UNITS",
                    "STORE_MADE"]
    base_unit: Literal["UN", "G", "ML"] | None = None
    fresh_store_count: int
    lowest_price: float | None = None   # só com >= 2 lojas frescas (P07)
    best_store_ids: list[str]           # empate => todos os ids no menor preço


class ProductWithFamily(Product):
    """Produto com a família de alternativas, quando existe.

    Só a rota de preços do produto usa este modelo: é a leitura que a Tela 2 já
    faz, e é dela que sai o link para o bloco "alternativas". Fica nulo quando o
    produto não pertence a família nenhuma -- nulo é "não tem", não "não sei".
    """

    family_id: str | None = None
    # Produção da loja (rotisseria): comparável só consigo mesma. A coluna é
    # curada; marca nula NÃO significa produção da loja.
    store_made: bool = False


class ProductPrices(BaseModel):
    product: ProductWithFamily
    scope: ProductPriceScope
    comparison: ProductPriceComparison
    stores: list[ProductPriceStore]


def _last_purchase_payload(row: dict[str, Any] | None) -> dict[str, Any] | None:
    """Traduz a linha de `line_items` para o par quantidade paga/preço pago."""
    if not row:
        return None
    quantidade = row.get("content_quantity")
    return {
        "date": row["purchase_date"],
        "quantity": float(row["quantity"]),
        "unit_price": float(row["unit_price"]),
        "paid_total": float(row["paid_total"]),
        "sale_unit": row.get("sale_unit"),
        "content_kind": row.get("content_kind"),
        "content_quantity": float(quantidade) if quantidade is not None else None,
        "content_unit": row.get("content_unit"),
        "multipack_quantity": row.get("multipack_quantity"),
    }


def _product_price_row(entry: dict[str, Any], raw: dict[str, Any] | None,
                       last_purchase: dict[str, Any] | None = None) -> dict[str, Any]:
    """Uma linha por loja do recorte, inclusive as que não têm observação.

    `raw` é a linha de `price_window()`; `None` significa loja do recorte sem
    nenhuma observação do produto na janela -- ela continua aparecendo, com
    `samples = 0` e `coverage = NO_OBSERVATIONS`, porque "não tenho preço desta
    loja agora" é uma resposta que a tela precisa poder dizer.
    """
    if raw is None:
        return {
            "store_id": entry["store_id"], "store_name": entry["store_name"],
            "fresh": False, "coverage": "NO_OBSERVATIONS", "base_unit": None,
            "unit_count": 0, "price": None, "price_min": None, "price_max": None,
            "observed_at": None, "price_change_pct": None, "samples": 0,
            "last_purchase": _last_purchase_payload(last_purchase),
            "comparator_mean_price": None, "comparator_store_count": 0,
            "vs_comparator_mean_pct": None,
        }
    samples = int(raw["samples"] or 0)
    unit_count = int(raw["unit_count"] or 0)
    mixed = unit_count > 1
    return {
        "store_id": entry["store_id"], "store_name": entry["store_name"],
        "fresh": samples >= 1,
        "coverage": raw["coverage"],
        # Unidades heterogêneas não são comparáveis nem atribuíveis: sem preço.
        "base_unit": None if mixed else raw["base_unit"],
        "unit_count": unit_count,
        "price": None if mixed else raw["base_price"],
        "price_min": None if mixed else raw["price_min"],
        "price_max": None if mixed else raw["price_max"],
        "observed_at": raw["ref_date"],
        "price_change_pct": None if mixed else raw["price_change_pct"],
        "samples": samples,
        "last_purchase": _last_purchase_payload(last_purchase),
        "comparator_mean_price": None, "comparator_store_count": 0,
        "vs_comparator_mean_pct": None,
    }


@app.get("/products/{product_id}/prices", response_model=ProductPrices)
def get_product_prices(
    product_id: str,
    user_id: str = Depends(get_current_user_id),
    window_days: int = Query(PRICE_WINDOW_DEFAULT_DAYS, ge=1, le=PRICE_WINDOW_MAX_DAYS),
    as_of: date | None = Query(None),
    store_ids: list[str] | None = Query(None),
):
    """Preços do produto por loja, em unidade-base, com janela e recorte.

    `window_days` é a janela em dias que TERMINA em `as_of`, inclusive nas duas
    pontas (mesma definição de `price_window()`/db/016). `as_of` ausente = a
    última observação deste produto para este titular: "os últimos 30 dias"
    significam os 30 dias que terminam no último preço que temos, nunca os 30
    dias que terminam hoje.

    `store_ids` repetido (`?store_ids=a&store_ids=b`) é o recorte explícito:
    só as lojas pedidas aparecem, inclusive as sem observação. Sem o parâmetro,
    o recorte são as lojas com observação do produto -- e ele é sempre ecoado
    em `scope`, para não existir recorte implícito.
    """
    # Recorte pedido: UUID válido, sem repetição, ordem preservada.
    requested: list[str] = []
    for raw_id in store_ids or []:
        try:
            canonical = str(uuid.UUID(raw_id))
        except (AttributeError, TypeError, ValueError):
            raise HTTPException(status_code=422, detail="store_ids deve conter UUIDs válidos")
        if canonical not in requested:
            requested.append(canonical)

    conn = get_connection(user_id)
    cur = conn.cursor()
    try:
        try:
            cur.execute(
                "SELECT id, name, brand, base_unit, family_id, store_made FROM products WHERE id = %s",
                (product_id,),
            )
            product = cast(dict[str, Any] | None, cur.fetchone())
        except psycopg2.errors.InvalidTextRepresentation:
            raise HTTPException(status_code=404, detail="Produto não encontrado")
        if product is None:
            raise HTTPException(status_code=404, detail="Produto não encontrado")
        # psycopg2 devolve UUID; o modelo publica string (o mesmo formato do
        # resto da API). Sem esta normalização o response_model recusa a linha.
        product = {
            **product,
            "id": str(product["id"]),
            "family_id": str(product["family_id"]) if product.get("family_id") else None,
            "store_made": bool(product.get("store_made")),
        }
        product_id = product["id"]

        if as_of is None:
            cur.execute(
                "SELECT max(ref_date) AS as_of FROM price_refs"
                " WHERE user_id = %s AND product_id = %s",
                (user_id, product_id),
            )
            anchor = cast(dict[str, Any] | None, cur.fetchone())
            as_of = anchor["as_of"] if anchor else None

        if requested:
            cur.execute("SELECT id, name FROM stores WHERE id = ANY(%s::uuid[])", (requested,))
            names = {
                str(row["id"]): row["name"]
                for row in cast(list[dict[str, Any]], cur.fetchall())
            }
            if any(store_id not in names for store_id in requested):
                raise HTTPException(status_code=404, detail="Loja não encontrada")
            cut = [{"store_id": store_id, "store_name": names[store_id]} for store_id in requested]
            store_mode = "EXPLICIT"
        else:
            # Recorte declarado: toda loja com observação DESTE produto para
            # este titular, em qualquer data. A janela é aplicada depois.
            cur.execute(
                """
                SELECT s.id, COALESCE(s.trade_name, s.name) AS name
                  FROM stores s
                 WHERE EXISTS (
                       SELECT 1 FROM price_refs pr
                        WHERE pr.user_id = %s
                          AND pr.product_id = %s
                          AND pr.store_id = s.id
                 )
                 ORDER BY name
                """,
                (user_id, product_id),
            )
            cut = [{"store_id": str(row["id"]), "store_name": row["name"]}
                   for row in cast(list[dict[str, Any]], cur.fetchall())]
            store_mode = "ALL_WITH_OBSERVATIONS"

        cur.execute(
            """
            SELECT w.store_id, w.base_unit, w.unit_count, w.ref_date, w.base_price,
                   w.price_change_pct, w.samples, w.price_min, w.price_max, w.coverage
              FROM price_window(%s::uuid, %s::integer, %s::date) AS w
             WHERE w.product_id = %s::uuid
            """,
            (user_id, window_days, as_of, product_id),
        )
        window_rows = {str(row["store_id"]): row
                       for row in cast(list[dict[str, Any]], cur.fetchall())}

        # O valor que a pessoa PAGOU na compra mais recente de cada loja, dentro
        # da mesma janela. Fonte é a linha da nota (`line_items`), não a ref: a
        # ref é média ponderada e pode juntar embalagens diferentes no mesmo dia.
        cur.execute(
            """
            SELECT DISTINCT ON (pn.store_id)
                   pn.store_id, pn.purchase_date, li.quantity, li.unit_price,
                   li.line_total AS paid_total,
                   pr.content_kind::text AS content_kind, pr.content_quantity,
                   pr.content_unit::text AS content_unit, pr.multipack_quantity,
                   pr.sale_unit_recognized::text AS sale_unit
              FROM line_items li
              JOIN purchase_notes pn ON pn.id = li.note_id
              JOIN presentations pr ON pr.id = li.presentation_id
             WHERE li.product_id = %s::uuid
               AND pn.user_id = %s::uuid
               AND pn.purchase_date <= %s::date
               AND pn.purchase_date > (%s::date - %s::integer)
             ORDER BY pn.store_id, pn.purchase_date DESC, li.line_no DESC
            """,
            (product_id, user_id, as_of, as_of, window_days),
        )
        last_purchases = {str(row["store_id"]): row
                          for row in cast(list[dict[str, Any]], cur.fetchall())}
    finally:
        cur.close()
        conn.close()

    rows = [_product_price_row(entry, window_rows.get(entry["store_id"]),
                               last_purchases.get(entry["store_id"])) for entry in cut]
    fresh = [row for row in rows if row["fresh"]]

    # Unidades heterogêneas: nada de média entre G e ML (ADR-0003 §1).
    mixed_units = any(row["unit_count"] > 1 for row in fresh) or len(
        {row["base_unit"] for row in fresh}
    ) > 1

    comparison: dict[str, Any] = {
        "status": "NO_FRESH_STORE", "base_unit": None,
        "fresh_store_count": len(fresh), "lowest_price": None, "best_store_ids": [],
    }
    if product.get("store_made"):
        # Produção da loja: o mesmo nome esconde composição diferente em cada
        # mercado. Expor "menor preço" aqui seria comparar alimentos distintos.
        comparison.update(
            status="STORE_MADE",
            base_unit=fresh[0]["base_unit"] if fresh else None,
        )
    elif fresh and mixed_units:
        comparison["status"] = "MIXED_UNITS"
    elif len(fresh) == 1:
        # P07: uma loja só é OBSERVAÇÃO. Expor "menor preço" aqui seria chamar
        # de comparação o que não tem com o que comparar.
        comparison.update(status="SINGLE_STORE_OBSERVATION", base_unit=fresh[0]["base_unit"])
    elif len(fresh) > 1:
        lowest = min(row["price"] for row in fresh)
        comparison.update(
            status="COMPARISON",
            base_unit=fresh[0]["base_unit"],
            lowest_price=float(lowest),
            best_store_ids=[row["store_id"] for row in fresh if row["price"] == lowest],
        )
        # P04 no servidor: média SIMPLES das outras lojas frescas. Sem peso por
        # recência e sem peso por número de amostras.
        for row in fresh:
            others = [other["price"] for other in fresh if other["store_id"] != row["store_id"]]
            mean = sum(others, Decimal("0")) / len(others)
            row["comparator_mean_price"] = float(mean)
            row["comparator_store_count"] = len(others)
            if mean != 0:
                row["vs_comparator_mean_pct"] = float(
                    round((Decimal(str(row["price"])) - mean) / mean * 100, 6)
                )

    return {
        "product": product,
        "scope": {
            "window_days": window_days,
            "freshness_days": window_days,
            "as_of": as_of,
            "store_mode": store_mode,
            "store_ids": [entry["store_id"] for entry in cut],
        },
        "comparison": comparison,
        "stores": rows,
    }

# ── Alternativas de compra (família) ────────────────────────────────────────
# A comparação por PRODUTO responde "esta marca, entre lojas". A família
# responde outra pergunta: "quais marcas equivalentes estão mais baratas?".
# Ela não substitui a primeira nem a mistura -- a tela mostra os dois blocos
# separados, e a alternativa nunca é chamada de "o mesmo produto" (a spec de
# equivalência, R2/R5, mantém marca como identidade).


class FamilyAxis(BaseModel):
    attribute: str
    value_text: str | None = None
    value_boolean: bool | None = None


class FamilyInfo(BaseModel):
    id: str
    label: str
    category: str | None = None
    axes: list[FamilyAxis]
    member_count: int


class FamilyMember(BaseModel):
    product_id: str
    name: str
    brand: str | None = None
    # `incoherent`: os atributos atuais não batem com o snapshot da família
    # (`v_family_incoherent_members`). O membro aparece marcado e NÃO entra na
    # disputa -- comparar preço de quem não é mais equivalente seria inventar.
    incoherent: bool = False
    fresh_store_count: int = 0
    lowest_price: float | None = None
    best_store_ids: list[str] = []
    stores: list[ProductPriceStore] = []


class FamilyComparison(BaseModel):
    status: Literal["ALTERNATIVES", "SINGLE_MEMBER", "NO_FRESH_STORE", "MIXED_UNITS"]
    base_unit: Literal["UN", "G", "ML"] | None = None
    fresh_member_count: int
    lowest_member_price: float | None = None
    best_member_ids: list[str] = []


class FamilyAlternatives(BaseModel):
    family: FamilyInfo
    scope: ProductPriceScope
    comparison: FamilyComparison
    members: list[FamilyMember]


def _member_price_rows(
    cur, user_id: str, product_id: str, window_days: int, as_of: date | None,
    requested: list[str],
) -> tuple[list[dict[str, Any]], str]:
    """Linhas de preço de UM membro, com o mesmo recorte e as mesmas regras da
    comparação por produto (janela que termina na última observação, unidade
    mista sem preço, `P07` preservada no nível da família)."""
    if requested:
        cur.execute("SELECT id, name FROM stores WHERE id = ANY(%s::uuid[])", (requested,))
        names = {str(row["id"]): row["name"]
                 for row in cast(list[dict[str, Any]], cur.fetchall())}
        cut = [{"store_id": store_id, "store_name": names.get(store_id, "")}
               for store_id in requested if store_id in names]
        store_mode = "EXPLICIT"
    else:
        cur.execute(
            "SELECT s.id, COALESCE(s.trade_name, s.name) AS name FROM stores s "
            " WHERE EXISTS (SELECT 1 FROM price_refs pr "
            "                WHERE pr.user_id = %s AND pr.product_id = %s "
            "                  AND pr.store_id = s.id) "
            " ORDER BY name",
            (user_id, product_id),
        )
        cut = [{"store_id": str(row["id"]), "store_name": row["name"]}
               for row in cast(list[dict[str, Any]], cur.fetchall())]
        store_mode = "ALL_WITH_OBSERVATIONS"

    cur.execute(
        "SELECT w.store_id, w.base_unit, w.unit_count, w.ref_date, w.base_price, "
        "       w.price_change_pct, w.samples, w.price_min, w.price_max, w.coverage "
        "  FROM price_window(%s::uuid, %s::integer, %s::date) AS w "
        " WHERE w.product_id = %s::uuid",
        (user_id, window_days, as_of, product_id),
    )
    window_rows = {str(row["store_id"]): row
                   for row in cast(list[dict[str, Any]], cur.fetchall())}
    return [_product_price_row(entry, window_rows.get(entry["store_id"])) for entry in cut], store_mode


@app.get("/families/{family_id}/alternatives", response_model=FamilyAlternatives)
def get_family_alternatives(
    family_id: str,
    user_id: str = Depends(get_current_user_id),
    window_days: int = Query(PRICE_WINDOW_DEFAULT_DAYS, ge=1, le=PRICE_WINDOW_MAX_DAYS),
    as_of: date | None = Query(None),
    store_ids: list[str] | None = Query(None),
):
    """Alternativas de compra de uma família, com preço por membro.

    Estado (`comparison.status`), sem nunca inventar número:
      * `ALTERNATIVES` -- 2+ membros com preço fresco na MESMA unidade-base;
        `lowest_member_price` e `best_member_ids` (empate => todos);
      * `SINGLE_MEMBER` -- só um membro com preço fresco: é observação;
      * `NO_FRESH_STORE` -- nenhum membro com preço na janela;
      * `MIXED_UNITS` -- membros em unidades diferentes: nenhuma média.

    Membro incoerente com o snapshot da família aparece na resposta, marcado, e
    fica fora da disputa.
    """
    requested: list[str] = []
    for raw_id in store_ids or []:
        try:
            canonical = str(uuid.UUID(raw_id))
        except (AttributeError, TypeError, ValueError):
            raise HTTPException(status_code=422, detail="store_ids deve conter UUIDs válidos")
        if canonical not in requested:
            requested.append(canonical)

    conn = get_connection(user_id)
    cur = conn.cursor()
    try:
        try:
            cur.execute(
                "SELECT pf.id, pf.label, c.name AS category "
                "  FROM product_family pf LEFT JOIN categories c ON c.id = pf.category_id "
                " WHERE pf.id = %s",
                (family_id,),
            )
            familia = cast(dict[str, Any] | None, cur.fetchone())
        except psycopg2.errors.InvalidTextRepresentation:
            raise HTTPException(status_code=404, detail="Família não encontrada")
        if familia is None:
            raise HTTPException(status_code=404, detail="Família não encontrada")
        family_id = str(familia["id"])

        cur.execute(
            "SELECT attribute, value_text, value_boolean "
            "  FROM product_family_attribute WHERE family_id = %s ORDER BY attribute",
            (family_id,),
        )
        axes = [
            {"attribute": row["attribute"], "value_text": row["value_text"],
             "value_boolean": row["value_boolean"]}
            for row in cast(list[dict[str, Any]], cur.fetchall())
        ]

        cur.execute(
            "SELECT id, name, brand FROM products "
            " WHERE family_id = %s AND merged_into IS NULL "
            " ORDER BY brand NULLS LAST, name",
            (family_id,),
        )
        membros = cast(list[dict[str, Any]], cur.fetchall())
        if not membros:
            raise HTTPException(status_code=404, detail="Família sem membros ativos")

        cur.execute(
            "SELECT DISTINCT product_id::text FROM v_family_incoherent_members "
            " WHERE family_id = %s",
            (family_id,),
        )
        incoerentes = {row["product_id"] for row in cast(list[dict[str, Any]], cur.fetchall())}

        saida: list[dict[str, Any]] = []
        store_mode = "ALL_WITH_OBSERVATIONS"
        recorte: list[str] = []
        for membro in membros:
            pid = str(membro["id"])
            rows, modo = _member_price_rows(cur, user_id, pid, window_days, as_of, requested)
            store_mode = modo
            # O recorte ecoado e a UNIAO das lojas com observacao de todos os
            # membros: membro A so na loja X e B so na loja Y aparecem juntos na
            # comparacao, entao o escopo precisa listar X e Y, nao so o primeiro.
            for row in rows:
                if row["store_id"] not in recorte:
                    recorte.append(row["store_id"])
            frescos = [row for row in rows if row["fresh"]]
            preco = None
            melhores: list[str] = []
            if len({row["base_unit"] for row in frescos}) == 1 and frescos:
                precos = [row["price"] for row in frescos if row["price"] is not None]
                if precos:
                    preco = float(min(precos))
                    melhores = [row["store_id"] for row in frescos if row["price"] == preco]
            saida.append({
                "product_id": pid,
                "name": membro["name"],
                "brand": membro["brand"],
                "incoherent": pid in incoerentes,
                "fresh_store_count": len(frescos),
                "lowest_price": preco,
                "best_store_ids": melhores,
                "stores": rows,
            })
    finally:
        cur.close()
        conn.close()

    elegiveis = [m for m in saida if not m["incoherent"] and m["lowest_price"] is not None]
    unidades = {row["base_unit"] for m in elegiveis for row in m["stores"]
                if row["fresh"] and row["base_unit"]}
    comparison: dict[str, Any] = {
        "status": "NO_FRESH_STORE", "base_unit": None,
        "fresh_member_count": len(elegiveis), "lowest_member_price": None,
        "best_member_ids": [],
    }
    if len(elegiveis) == 1:
        comparison.update(status="SINGLE_MEMBER", base_unit=next(iter(unidades), None))
    elif len(elegiveis) > 1:
        if len(unidades) > 1:
            comparison.update(status="MIXED_UNITS")
        else:
            menor = min(m["lowest_price"] for m in elegiveis)
            comparison.update(
                status="ALTERNATIVES",
                base_unit=next(iter(unidades), None),
                lowest_member_price=float(menor),
                best_member_ids=[m["product_id"] for m in elegiveis
                                 if m["lowest_price"] == menor],
            )

    return {
        "family": {
            "id": family_id,
            "label": familia["label"],
            "category": familia["category"],
            "axes": axes,
            "member_count": len(saida),
        },
        "scope": {
            "window_days": window_days,
            "freshness_days": window_days,
            "as_of": as_of,
            "store_mode": store_mode,
            "store_ids": recorte,
        },
        "comparison": comparison,
        "members": saida,
    }


class LoginRequest(BaseModel):
    email: str
    password: SecretStr = Field(min_length=1)


def _normalized_client_ip(value: object) -> str | None:
    from ipaddress import ip_address
    if not isinstance(value, str) or len(value) > 64 or "%" in value:
        return None
    try:
        address = ip_address(value.strip())
    except ValueError:
        return None
    return str(getattr(address, "ipv4_mapped", None) or address)


def _login_source(request: Request) -> str:
    """Origem usada no limite de tentativas do login.

    Atrás do proxy local (Caddy na 8443), o par TCP é 127.0.0.1 e o cliente real
    chega em `X-Forwarded-For`. Ler o cabeçalho de qualquer par deixaria o
    próprio cliente escolher a "origem" e escapar do limite, então ele só vale
    quando o par é loopback — hoje o único caminho que faz isso é o proxy deste
    host.
    """
    peer = _normalized_client_ip(request.client.host if request.client is not None else None)
    if peer in {"127.0.0.1", "::1"}:
        # Caddy/BFF sobrescrevem com UM IP validado; não confiar no primeiro
        # elemento de uma cadeia arbitrária enviada por cliente.
        forwarded = _normalized_client_ip(request.headers.get("x-forwarded-for"))
        if forwarded is not None:
            return forwarded
    return peer or "unknown"

@app.post("/login")
def login(data: LoginRequest, request: Request):
    # O login inteiro acontece no banco, em `app.login_authenticate` (db/028):
    # limite de tentativas por titular e por origem, verificação bcrypt via
    # pgcrypto e registro da tentativa. O hash de senha não é devolvido ao
    # papel da aplicação — nem por esta rota, nem por `app.login_credential`,
    # cujo EXECUTE foi revogado do hs_app.
    source = _login_source(request)
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT status, user_id, retry_after_seconds"
            "  FROM app.login_authenticate(%s, %s, %s, %s)",
            (data.email, data.password.get_secret_value(), PEPPER, source),
        )
        outcome = cast(dict[str, Any] | None, cur.fetchone())
        # A função registra a tentativa em `login_attempt`; sem o commit o
        # registro volta atrás no close e o limite nunca conta nada.
        conn.commit()
    finally:
        cur.close()
        conn.close()

    status = (outcome or {}).get("status")

    if status == "throttled":
        retry = int((outcome or {}).get("retry_after_seconds") or 1)
        raise HTTPException(
            status_code=429,
            detail="Muitas tentativas de login. Tente novamente em instantes.",
            headers={"Retry-After": str(max(retry, 1))},
        )

    # Conta correta mas e-mail não confirmado (db/031): não é credencial errada,
    # então a tela precisa poder dizer o que falta em vez de "senha incorreta".
    if status == "unverified":
        raise HTTPException(
            status_code=403,
            detail="Confirme seu e-mail antes de entrar.",
        )

    # Mesma mensagem para "Não existe" e "senha errada" para não revelar quais e-mails existem
    if status != "ok" or outcome is None or outcome.get("user_id") is None:
        raise HTTPException(status_code=401, detail="Email ou senha incorretos")

    # 5. Gerar access_token e refresh_token
    access_token = create_access_token(str(outcome["user_id"]))
    refresh_token = create_refresh_token(str(outcome["user_id"]))
    # 7. Retornar os dois tokens
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
    }


# ─── Cadastro: criação de conta com confirmação de e-mail ────────────────────
#
# Três rotas, todas sem sessão: cadastrar, confirmar e reenviar confirmação.
# O banco faz o trabalho pesado (`app.register_user` / `app.verify_email` /
# `app.resend_verification`, db/031): hash dentro do banco, limite de cadastro
# por origem, token de uso único guardado só por impressão digital.
#
# Enumeração de e-mail: `register_user` sabe se o endereço já tem conta (o
# e-mail enviado muda), mas a resposta HTTP **não** sabe. Criado ou já
# cadastrado respondem a mesma 202 -- quem tem a conta é avisado por e-mail, e
# quem tentou não descobre nada pela tela.

_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

NameField = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
EmailField = Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=254)]
TokenField = Annotated[str, StringConstraints(strip_whitespace=True, min_length=20, max_length=200)]

MIN_PASSWORD_LENGTH = 12


class RegisterRequest(BaseModel):
    name: NameField
    email: EmailField
    password: SecretStr
    # Codigo do convite (emitido por scripts/criar_convite.py). Sem ele, a API
    # recusa: o cadastro é fechado por decisão de 2026-11-29 (db/032).
    invite: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None


class ResendVerificationRequest(BaseModel):
    email: EmailField


class VerifyEmailRequest(BaseModel):
    token: TokenField


def _token_fingerprint(token: str) -> str:
    """SHA-256 do token: é o que o banco guarda. O token em claro só vai no e-mail."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _password_is_acceptable(password: str) -> bool:
    """Mesmo limite do `db/031`: mínimo de 12 caracteres e senha+pepper ≤ 72 bytes."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return False
    return len((password + PEPPER).encode("utf-8")) <= 72


@app.post("/register", status_code=202)
def register(data: RegisterRequest, request: Request, background: BackgroundTasks):
    email = data.email.strip().lower()
    password = data.password.get_secret_value()

    if not _EMAIL_PATTERN.match(email) or not _password_is_acceptable(password):
        raise HTTPException(status_code=422, detail="Dados de cadastro invalidos")

    token = secrets.token_urlsafe(32)
    invite = (data.invite or "").strip()
    source = _login_source(request)

    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT status, user_id, retry_after_seconds"
            "  FROM app.register_user(%s, %s, %s, %s, %s, %s, %s)",
            (
                email, data.name, password, PEPPER,
                _token_fingerprint(token),
                hashlib.sha256(invite.encode("utf-8")).hexdigest(),
                source,
            ),
        )
        outcome = cast(dict[str, Any] | None, cur.fetchone())
        conn.commit()
    finally:
        cur.close()
        conn.close()

    status = (outcome or {}).get("status")

    if status in {"invite_required", "invite_invalid"}:
        # Mesma resposta para convite ausente, vencido, usado ou de outro
        # e-mail: a tela não vira oráculo de convites.
        raise HTTPException(
            status_code=403,
            detail="O cadastro é por convite. Peça um link a quem administra.",
        )
    if status == "throttled":
        retry = int((outcome or {}).get("retry_after_seconds") or 1)
        raise HTTPException(
            status_code=429,
            detail="Muitos cadastros desta origem. Tente novamente mais tarde.",
            headers={"Retry-After": str(max(retry, 1))},
        )
    if status == "invalid":
        raise HTTPException(status_code=422, detail="Dados de cadastro invalidos")

    # O envio não bloqueia a resposta e não pode falhar a resposta (mailer não levanta).
    if status == "created":
        background.add_task(
            send_verification_email, to_email=email, name=data.name, token=token
        )
    elif status == "email_taken":
        background.add_task(
            send_account_exists_email, to_email=email, name=data.name
        )

    return {"status": "pending_verification"}


@app.post("/register/resend", status_code=202)
def resend_verification(data: ResendVerificationRequest, request: Request, background: BackgroundTasks):
    email = data.email.strip().lower()
    if not _EMAIL_PATTERN.match(email):
        raise HTTPException(status_code=422, detail="Dados de cadastro invalidos")

    token = secrets.token_urlsafe(32)
    source = _login_source(request)

    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT status, retry_after_seconds"
            "  FROM app.resend_verification(%s, %s, %s)",
            (email, _token_fingerprint(token), source),
        )
        outcome = cast(dict[str, Any] | None, cur.fetchone())
        conn.commit()
    finally:
        cur.close()
        conn.close()

    status = (outcome or {}).get("status")
    if status == "throttled":
        retry = int((outcome or {}).get("retry_after_seconds") or 1)
        raise HTTPException(
            status_code=429,
            detail="Muitos reenvios desta origem. Tente novamente mais tarde.",
            headers={"Retry-After": str(max(retry, 1))},
        )
    if status == "created":
        background.add_task(
            send_verification_email, to_email=email, name="", token=token
        )

    # unknown/already_verified/invalid respondem igual: a tela não vira oráculo.
    return {"status": "pending_verification"}


@app.post("/verify-email")
def verify_email(data: VerifyEmailRequest):
    token = data.token.strip()

    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT status, user_id FROM app.verify_email(%s)",
            (_token_fingerprint(token),),
        )
        outcome = cast(dict[str, Any] | None, cur.fetchone())
        conn.commit()
    finally:
        cur.close()
        conn.close()

    status = (outcome or {}).get("status")

    if status in {"verified", "already"}:
        # "already" não é erro: o link foi clicado duas vezes, a conta está
        # confirmada do mesmo jeito.
        return {"status": "verified"}
    if status == "expired":
        raise HTTPException(
            status_code=410,
            detail="Este link expirou. Peça um novo e-mail de confirmação.",
        )
    raise HTTPException(status_code=400, detail="Link de confirmacao invalido")


# ─── Envio de nota em PDF (consulta resumida da SEFAZ) ───────────────────────
#
# O QR da NFC-e só carrega a chave; os itens vêm da consulta da SEFAZ, que é
# protegida por CAPTCHA. O caminho real é: a pessoa resolve o CAPTCHA, imprime a
# página em PDF e envia. Aqui o PDF vira staging do próprio titular.
#
# O parser (`services/nfce_pdf.py`) confere a chave e as contas ANTES de
# qualquer escrita: nota que não fecha não entra no banco, e o motivo vai na
# resposta. O arquivo original é preservado em área privada (0700/0600), por
# hash -- a mesma exigência de durabilidade da fonte que a ADR-0002 pede para a
# ingestão por JSON.

RECEIPT_PDF_DIR = Path(
    os.getenv("HS_RECEIPT_PDF_DIR")
    or (Path.home() / ".local/share/home_shopper/private/receipt-audit/pdfs")
)
# O teto do upload nunca pode ser mais frouxo que o orçamento do parser: acima
# dele o arquivo passaria do 413 e viraria 422 com mensagem que contradiz a
# configuração do servidor. `MAX_PDF_BYTES` é a fonte do número.
MAX_RECEIPT_BYTES = min(int(os.getenv("MAX_UPLOAD_MB", "10")) * 1024 * 1024, MAX_PDF_BYTES)


class ReceiptUploadResult(BaseModel):
    receipt_id: str
    store_name: str
    issued_at: date | None = None
    total_gross: Decimal
    discount_total: Decimal
    amount_paid: Decimal
    line_count: int
    unmatched_lines: int
    checks: list[str]
    warnings: list[str]


def _store_receipt_pdf(data: bytes) -> str:
    """Grava o PDF original em área privada, nomeada pelo SHA-256."""
    RECEIPT_PDF_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(RECEIPT_PDF_DIR, 0o700)
    path = RECEIPT_PDF_DIR / f"{hashlib.sha256(data).hexdigest()}.pdf"
    if not path.exists():
        path.write_bytes(data)
        os.chmod(path, 0o600)
    return str(path)


@app.post("/receipts", status_code=201, response_model=ReceiptUploadResult)
def upload_receipt(file: UploadFile = File(...), user_id: str = Depends(get_current_user_id)):
    data = file.file.read(MAX_RECEIPT_BYTES + 1)
    if len(data) > MAX_RECEIPT_BYTES:
        raise HTTPException(status_code=413, detail="PDF maior que o limite configurado")
    if not data.startswith(b"%PDF"):
        raise HTTPException(status_code=415, detail="Envie o PDF da consulta da SEFAZ")

    try:
        parsed = parse_nfce_pdf(data)
    except NfcePdfBusyError as exc:
        raise HTTPException(status_code=429, detail=str(exc), headers={"Retry-After": "2"}) from None
    except NfcePdfError as exc:
        # A mensagem já é a razão, sem dado pessoal do consumidor.
        raise HTTPException(status_code=422, detail=str(exc)) from None

    note = parse_note(parsed.payload)
    stored_path = _store_receipt_pdf(data)

    conn = get_connection(user_id)
    try:
        with conn:
            try:
                receipt_id = insert_staging_receipt(
                    conn=conn,
                    note=note,
                    user_id=user_id,
                    source="SEFAZ",
                    file_path=stored_path,
                )
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from None
            stats = insert_staging_lines(conn, receipt_id, note["items"])
    finally:
        conn.close()

    return ReceiptUploadResult(
        receipt_id=str(receipt_id),
        store_name=note["store_name"],
        issued_at=note["issued_at"],
        total_gross=Decimal(str(note["total_gross"])),
        discount_total=Decimal(str(note["discount_total"])),
        amount_paid=Decimal(str(note["amount_paid"])),
        line_count=len(note["items"]),
        unmatched_lines=int(stats.get("NONE", 0)),
        checks=parsed.checks,
        warnings=parsed.warnings,
    )


# ─── Staging: a fila de revisão do titular ───────────────────────────────────
#
# Duas rotas de leitura (fila e detalhe) e, adiante, as de escrita: decisão por
# linha (confirmar / não é nenhum / pular) e consolidação da nota como etapa
# separada (G13, decisão P09 = A).
#
# O escopo é do titular e vai no SQL como parâmetro -- não é filtro aplicado
# depois de ler. Sem isso, um id de recibo alheio devolveria a fila de outra
# pessoa: é a lição do achado ING-01.


class StagingReceiptSummary(BaseModel):
    staging_receipt_id: str
    source: str
    status: str
    store_name: str | None = None
    issued_at: date | None = None
    total_gross: Decimal | None = None
    discount_total: Decimal | None = None
    amount_paid: Decimal | None = None
    total_computed: Decimal | None = None
    divergence_cents: int | None = None
    total_lines: int
    lines_to_review: int
    lines_skipped: int
    unmatched_lines: int


class StagingLine(BaseModel):
    id: str
    line_no: int
    description_raw: str
    store_code: str | None = None
    sale_unit: str
    quantity: Decimal
    unit_price: Decimal
    discount_line: Decimal
    line_total: Decimal
    product_id: str | None = None
    presentation_id: str | None = None
    match_source: str
    review_state: str
    reviewed: bool
    # `discarded` não é estado de decisão: a linha está fora da revisão e do
    # cálculo do recibo (db/008). Vem marcada para a tela distinguir isso de
    # "pendente".
    discarded: bool
    match_note: str | None = None
    # O vínculo sugerido, com NOME: o card mostrava o UUID do produto e o usuário
    # não sabia que a linha já vinha casada com o catálogo. `presentation_label`
    # é o que identifica a embalagem ("300 g", "1 L"); `match_confidence` vem do
    # JSON do matcher (0.9 em match por descrição).
    product_name: str | None = None
    product_brand: str | None = None
    presentation_label: str | None = None
    match_confidence: float | None = None
    # `match_note` é texto do banco: o matcher grava JSON com o motivo e, na
    # ambiguidade, a lista de candidatos. Vai cru E interpretado, para a tela não
    # reimplementar o parsing e para o texto legado continuar legível.
    match_note_parsed: dict | None = None
    # Verdadeiro quando o preço desta linha já está em `line_items`: reabrir é
    # recusado com 409, então a tela não deve oferecer a ação.
    consolidated: bool = False


class StagingReviewProgress(BaseModel):
    total: int  # todas as linhas do recibo, igual ao `total_lines` da lista
    resolved: int  # decisão tomada: CONFIRMED + NO_MATCH
    pending: int
    skipped: int
    discarded: int  # fora da revisão; não é estado de decisão (db/008)
    consolidated: int | None = None  # chega junto com a consolidação (item 3)
    # Sem agregado próprio de "linhas a decidir": ele já existe na lista como
    # `lines_to_review` (= `pending + skipped`) e um segundo nome com regra própria
    # foi exatamente a divergência silenciosa que apareceu em duas revisões.


class StagingReceiptLines(BaseModel):
    receipt_id: str
    progress: StagingReviewProgress
    lines: list[StagingLine]


STAGING_QUEUE_SQL = """
    SELECT vq.staging_receipt_id, vq.source, vq.status, vq.store_name, sr.issued_at,
           vq.total_gross, vq.discount_total, vq.amount_paid, vq.total_computed,
           vq.divergence_cents, vq.total_lines, vq.lines_to_review, vq.lines_skipped,
           vq.unmatched_lines
    FROM v_review_queue vq
    JOIN staging_receipts sr ON sr.id = vq.staging_receipt_id
    WHERE vq.user_id = %s
    ORDER BY abs(coalesce(vq.divergence_cents, 0)) DESC, vq.unmatched_lines DESC,
             sr.issued_at DESC NULLS LAST
"""

# O vínculo sugerido vai com NOME: a tela mostrava o UUID, e o usuário não tinha
# como saber que a linha já vinha com "mexerica morgot kg" ao lado. O LEFT JOIN
# é pela chave (product_id, presentation_id) -- apresentação de outro produto não
# empresta rótulo.
STAGING_LINES_SQL = """
    SELECT sl.id, sl.line_no, sl.description_raw, sl.store_code, sl.sale_unit,
           sl.quantity, sl.unit_price, sl.discount_line, sl.line_total,
           sl.product_id, sl.presentation_id, sl.match_source, sl.review_state,
           sl.reviewed, sl.discarded, sl.match_note,
           p.name AS product_name, p.brand AS product_brand,
           pr.content_quantity, pr.content_unit, pr.factor_base,
           pr.multipack_quantity, pr.sale_unit_recognized,
           -- Consolidada = o preço desta linha já vive em `line_items`; a
           -- reabertura recusa com 409 nesse caso (services/consolidation.py).
           EXISTS (
               SELECT 1 FROM line_items li
                 JOIN purchase_notes pn ON pn.id = li.note_id
                WHERE pn.staging_receipt_id = sl.receipt_id
                  AND li.line_no = sl.line_no
           ) AS consolidated
    FROM staging_lines sl
    LEFT JOIN products p ON p.id = sl.product_id
    LEFT JOIN presentations pr
           ON pr.id = sl.presentation_id AND pr.product_id = sl.product_id
    WHERE sl.receipt_id = %s
    ORDER BY sl.line_no
"""


def _match_note_parsed(text: str | None) -> dict | None:
    """O `match_note` como objeto quando ele é JSON; None quando é texto legado."""
    if not text:
        return None
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


@app.get("/staging/receipts", response_model=list[StagingReceiptSummary])
def list_staging_receipts(user_id: str = Depends(get_current_user_id)):
    """Recibos deste titular ainda na fila de revisão, com os contadores.

    Reusa `v_review_queue` de propósito: o que é "estar na fila" é definição do
    banco, em um lugar só, e não uma segunda interpretação escrita aqui.
    """
    conn = get_connection(user_id)
    cur = conn.cursor()
    try:
        cur.execute(STAGING_QUEUE_SQL, (user_id,))
        return cur.fetchall()
    finally:
        cur.close()
        conn.close()


def _receipt_of_owner(conn, receipt_id: str, user_id: str) -> dict | None:
    """O recibo, se for deste titular; None em qualquer outro caso.

    "Qualquer outro caso" inclui id que nem UUID é e id de outro titular: a
    consulta já é escopada pelo titular (`AND user_id = %s`), e sob RLS a
    conexão da aplicação nem enxerga o recibo alheio. Quem decide o código
    HTTP é a rota -- leitura responde 404, escrita responde 403 opaco.
    """
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT id, user_id, status FROM staging_receipts WHERE id = %s AND user_id = %s",
            (receipt_id, user_id),
        )
        return cast(dict[str, Any] | None, cur.fetchone())
    except psycopg2.errors.InvalidTextRepresentation:
        return None
    finally:
        cur.close()


def _line_of_receipt(conn, receipt_id: str, line_id: str) -> dict | None:
    """A linha, se pertencer a este recibo; None caso contrário."""
    cur = conn.cursor()
    try:
        cur.execute(
            """SELECT id, review_state, discarded FROM staging_lines
                WHERE id = %s AND receipt_id = %s""",
            (line_id, receipt_id),
        )
        return cast(dict[str, Any] | None, cur.fetchone())
    except psycopg2.errors.InvalidTextRepresentation:
        return None
    finally:
        cur.close()


def _staging_detail(conn, receipt_id: str) -> dict:
    """`{receipt_id, progress, lines}` de um recibo JÁ autorizado.

    Uma conta só, usada pela leitura E pela resposta da escrita. Se a escrita
    devolvesse um progresso calculado à parte, a tela teria dois números para
    a mesma grandeza -- exatamente a divergência silenciosa que já apareceu
    duas vezes na revisão desta rota.

    Cada contador do `progress` sai de UMA conta e tem no máximo um par na lista:
      `total`             = `total_lines`        (todas as linhas do recibo)
      `pending + skipped` = `lines_to_review`    (o que ainda deve decisão)
      `skipped`           = `lines_skipped`
      `resolved`          = derivável: `total_lines − lines_to_review − discarded`
      `discarded`         = sem par na lista (a view não expõe coluna de descartadas)
      `consolidated`      = sem par (chega junto com a consolidação)
    Não existe aqui um "total em revisão": seria um segundo nome para
    `lines_to_review` com regra própria, e foi assim que a lista e o detalhe
    divergiram em duas revisões seguidas.
    """
    cur = conn.cursor()
    try:
        cur.execute(STAGING_LINES_SQL, (receipt_id,))
        rows = cur.fetchall()
    finally:
        cur.close()

    lines = []
    for row in rows:
        parsed = _match_note_parsed(row.get("match_note"))
        confianca = (parsed or {}).get("confidence")
        linha = dict(row)
        linha["presentation_label"] = _staging_presentation_label(linha)
        linha["match_confidence"] = (
            float(confianca) if isinstance(confianca, (int, float)) else None
        )
        lines.append({**linha, "match_note_parsed": parsed})
    # A linha descartada sai da conta do progresso -- a MESMA regra que a view da
    # fila usa (`NOT discarded`), senão a lista e o detalhe discordariam. Ela
    # continua na resposta, marcada, para a tela distinguir "fora da revisão" de
    # "pendente". Dict, não instância do modelo: a função devolve dados uniformes e
    # quem valida o contrato é o `response_model`, na borda HTTP.
    em_revisao = [row for row in lines if not row["discarded"]]
    progress = {
        # `total` espelha o `total_lines` da fila (todas as linhas do recibo). A
        # linha descartada continua na resposta, marcada, para a tela distinguir
        # "fora da revisão" de "pendente".
        "total": len(lines),
        "resolved": sum(1 for row in em_revisao if row["review_state"] in ("CONFIRMED", "NO_MATCH")),
        "pending": sum(1 for row in em_revisao if row["review_state"] == "PENDING"),
        "skipped": sum(1 for row in em_revisao if row["review_state"] == "SKIPPED"),
        "discarded": len(lines) - len(em_revisao),
        "consolidated": None,
    }
    return {"receipt_id": receipt_id, "progress": progress, "lines": lines}


@app.get("/staging/receipts/{receipt_id}/lines", response_model=StagingReceiptLines)
def list_staging_lines(receipt_id: str, user_id: str = Depends(get_current_user_id)):
    """Linhas de um recibo deste titular: estado de revisão e candidatos.

    Confere primeiro se o recibo é deste titular e só então lê as linhas. Recibo
    de outro titular devolve 404 -- e não 403, que confirmaria que ele existe.
    (A rota de escrita usa 403 com corpo opaco: ver a nota da seção de escrita.)

    O cabeçalho do recibo (loja, totais, divergência) NÃO vem por esta rota: a tela
    o pega na lista. Duplicar aqui seria criar uma segunda fonte para o mesmo
    número. Se a tela precisar dele junto das linhas, isso é decisão de contrato a
    tomar com a tela na frente, não por conta própria.
    """
    conn = get_connection(user_id)
    try:
        if _receipt_of_owner(conn, receipt_id, user_id) is None:
            raise HTTPException(status_code=404, detail="Recibo não encontrado")
        return _staging_detail(conn, receipt_id)
    finally:
        conn.close()


# ─── Staging: escrita da revisão (G13 / P09 = A) ─────────────────────────────
#
# Três decisões explícitas por linha -- confirmar, "não é nenhum", pular -- e a
# consolidação da nota como ETAPA SEPARADA. A única ação em lote é a
# confirmação dos vínculos que o matcher já propôs (`confirm-proposals`, regra
# de 2026-12-15); linha sem sugestão continua sendo decidida uma a uma,
# nenhuma linha é descartada por conta própria e nenhuma escreve no catálogo
# global (D3 / §13.9): a confirmação vincula a linha a um produto/apresentação
# que JÁ existem, e o "não é nenhum" abre uma solicitação (status OPEN) que só
# um aprovador publica.
#
# ERROS, e por que são distintos
#   401  sem token / token inválido (dependência de autenticação).
#   403  a nota não está sob a autoridade do titular: NÃO EXISTE **ou** é de
#        outro titular, com o MESMO corpo nos dois casos. A classe é a
#        autorização porque a operação é escrita, e o corpo opaco é o que
#        impede a rota de responder "esse id existe?" a quem tem token válido.
#        (A leitura responde 404 pelo mesmo motivo: esconder a existência.)
#   404  a linha não existe ou não pertence a esta nota. Só é alcançável com a
#        nota já autorizada, então não revela nada de terceiro.
#   409  conflito de estado: linha já decidida, linha descartada, nota fora da
#        revisão, vínculo produto/apresentação incoerente, consolidação
#        bloqueada ou sem nenhuma linha aprovada.
#   422  payload inválido (decisão desconhecida, confirmação sem o par de ids,
#        "não é nenhum" sem motivo).
#
# TRANSAÇÃO: cada escrita acontece dentro de `with conn:`. Uma falha no meio do
# lote reverte TUDO -- nunca sobra linha decidida pela metade nem nota criada
# sem as linhas.

# As três decisões, discriminadas por `decision`: o payload diz QUAL decisão é,
# e não há caminho em que uma decisão "padrão" seja inferida. Os ids do vínculo
# são UUIDs validados aqui -- candidato do matcher não tem schema rico
# garantido, mas o id escolhido pela pessoa tem de ser um id.
class LineDecisionConfirmed(BaseModel):
    decision: Literal["CONFIRMED"]
    product_id: UUID
    presentation_id: UUID


class LineDecisionNoMatch(BaseModel):
    decision: Literal["NO_MATCH"]
    # db/008 (ck_staging_lines_no_match) exige motivo não vazio: sem ele o
    # "não é nenhum" seria indistinguível de "nunca revisada".
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class LineDecisionSkipped(BaseModel):
    decision: Literal["SKIPPED"]


LineDecision = Annotated[
    Union[LineDecisionConfirmed, LineDecisionNoMatch, LineDecisionSkipped],
    Field(discriminator="decision"),
]


class StagingConsolidation(BaseModel):
    receipt_id: str
    written: bool
    status: str
    blockers: list[str]
    purchase_note_id: str | None = None
    consolidated_lines: int
    pending_lines: int
    complete: bool


class StagingConsolidationPreview(BaseModel):
    """O que a etapa de confirmação mostra ANTES do CTA (R10)."""

    receipt_id: str
    status: str
    store_known: bool
    declared_date: date | None = None
    total_lines: int
    confirmed_lines: int
    pending_lines: int
    no_match_lines: int
    consolidated_line_count: int
    purchase_note_id: str | None = None
    # Bloqueios REAIS, os mesmos que a consolidação aplica: `header_blockers`
    # do serviço. Reimplementá-los na tela daria duas verdades para a mesma
    # regra -- e a tela diria "pode consolidar" quando o servidor recusa.
    blockers: list[str]
    complete: bool
    incomplete: bool


class StagingBulkConfirm(BaseModel):
    """Resultado da confirmação em lote das sugestões do matcher."""

    receipt_id: str
    confirmed_lines: int
    conflict_lines: int
    remaining_pending_lines: int


# Estados de recibo em que ainda se decide linha (consolidation_status, db/001).
# DONE e DISCARDED estão fora da revisão: a linha não recebe decisão nova.
_RECEIPT_STATUSES_IN_REVIEW = ("PENDING", "IN_REVIEW")

_NOT_OWNER_DETAIL = "Nota não disponível para este titular"


@app.patch("/staging/receipts/{receipt_id}/lines/{line_id}", response_model=StagingReceiptLines)
def decide_staging_line(
    receipt_id: str,
    line_id: str,
    decision: LineDecision,
    user_id: str = Depends(get_current_user_id),
):
    """Registra UMA decisão explícita numa linha e devolve o detalhe atualizado.

    CONFIRMED  exige `product_id` + `presentation_id` (o par que já existe no
               catálogo). Grava o vínculo, `reviewed=TRUE` e a procedência.
    NO_MATCH   exige `reason`. Limpa o vínculo, grava o motivo e abre a
               solicitação de catálogo (OPEN) -- não publica nada.
    SKIPPED    adiamento (D1): grava o estado, `reviewed` continua FALSE e a
               linha segue devendo decisão (`lines_to_review` não cai).

    A resposta é o MESMO corpo do `GET .../lines`: a tela troca o estado que
    tem pelo que o servidor devolve, sem recalcular contador nenhum. E o corpo
    só é devolvido depois do commit -- resposta de sucesso significa gravação
    persistida, não intenção.
    """
    conn = get_connection(user_id)
    try:
        receipt = _receipt_of_owner(conn, receipt_id, user_id)
        if receipt is None:
            raise HTTPException(status_code=403, detail=_NOT_OWNER_DETAIL)
        if receipt["status"] not in _RECEIPT_STATUSES_IN_REVIEW:
            raise HTTPException(
                status_code=409,
                detail=f"Nota fora da revisão (status {receipt['status']}): não recebe decisão",
            )

        line = _line_of_receipt(conn, receipt_id, line_id)
        if line is None:
            raise HTTPException(status_code=404, detail="Linha não encontrada nesta nota")
        # Recusas de estado são conferidas AQUI para que a mensagem seja a do
        # domínio; o serviço continua sendo o árbitro final da coerência.
        if line["discarded"]:
            raise HTTPException(
                status_code=409,
                detail="Linha descartada não participa da revisão e não recebe decisão",
            )
        if line["review_state"] in ("CONFIRMED", "NO_MATCH"):
            raise HTTPException(
                status_code=409,
                detail=f"Linha já decidida ({line['review_state']})",
            )

        try:
            # Os ids chegam validados como UUID; o serviço/psycopg2 esperam
            # texto (não há register_uuid() na conexão da API).
            link = decision if isinstance(decision, LineDecisionConfirmed) else None
            reason = decision.reason if isinstance(decision, LineDecisionNoMatch) else None
            with conn:  # transação: grava tudo ou não grava nada
                apply_review_decision(
                    conn,
                    line_id,
                    decision.decision,
                    product_id=str(link.product_id) if link else None,
                    presentation_id=str(link.presentation_id) if link else None,
                    match_note=reason,
                    actor_user_id=user_id,
                )
        except PresentationMeasureConflict as exc:
            # Mensagem de domínio controlada, sem descrição privada nem SQL.
            raise HTTPException(status_code=409, detail=str(exc))
        except ValueError:
            # O pydantic já barrou payload inválido (422); o que o serviço
            # recusa além disso é conflito com o estado da linha.
            raise HTTPException(
                status_code=409, detail="Decisão recusada pelo estado atual da linha"
            )
        except psycopg2.errors.ForeignKeyViolation:
            raise HTTPException(
                status_code=409,
                detail="Vínculo inválido: produto/apresentação inexistente ou incoerentes",
            )
        except psycopg2.errors.IntegrityError:
            raise HTTPException(
                status_code=409, detail="Decisão recusada pelas regras de coerência da revisão"
            )
    finally:
        conn.close()

    # O commit encerra a transação e, com ela, a identidade local
    # (`set_config('app.user_id', ..., true)`) da conexão de escrita. A
    # releitura sai numa conexão nova, pelo mesmo contrato de api/database.py:
    # reusar a primeira devolveria zero linhas sob RLS.
    conn = get_connection(user_id)
    try:
        return _staging_detail(conn, receipt_id)
    finally:
        conn.close()


@app.post("/staging/receipts/{receipt_id}/lines/{line_id}/reopen",
          response_model=StagingReceiptLines)
def reopen_staging_line(
    receipt_id: str,
    line_id: str,
    user_id: str = Depends(get_current_user_id),
):
    """Desfaz a decisão de UMA linha e a devolve para `PENDING`.

    A decisão é explícita e registrada; desfazê-la também é. O que muda nesta
    rota, e só isto: `review_state` volta a `PENDING`, o vínculo produto/
    apresentação é limpo, o texto da decisão anterior fica registrado em
    `match_note` e a solicitação de catálogo aberta pelo "não é nenhum" é
    encerrada como REJECTED (o esquema não prevê CANCELLED).

    Recusa com 409 quando não há o que desfazer (`PENDING`/`SKIPPED`), quando a
    linha foi descartada ou quando ela **já foi consolidada** -- nesse caso o
    preço vive em `line_items` e reabrir criaria duas verdades. 403 quando a
    nota é de outro titular; 404 quando a linha não é desta nota.

    Nota `DONE` **não** bloqueia por si: se a linha nunca foi consolidada, ela
    reabre, a nota volta a `IN_REVIEW` (uma nota fechada com linha devendo
    decisão é estado que a consolidação não prevê) e a transição fica em
    `audit_log`. É o caminho para completar uma nota fechada quando o catálogo
    ganhou o produto que faltava, sem tocar em preço já gravado.

    É ação do TITULAR, não do admin do catálogo: a nota é dele.
    """
    conn = get_connection(user_id)
    try:
        receipt = _receipt_of_owner(conn, receipt_id, user_id)
        if receipt is None:
            raise HTTPException(status_code=403, detail=_NOT_OWNER_DETAIL)
        if receipt["status"] == "DISCARDED":
            raise HTTPException(
                status_code=409,
                detail="Nota descartada não reabre linha",
            )
        line = _line_of_receipt(conn, receipt_id, line_id)
        if line is None:
            raise HTTPException(status_code=404, detail="Linha não encontrada nesta nota")
        try:
            with conn:  # transação única: linha + pedido de catálogo
                reopen_review_line(conn, line_id, actor_user_id=user_id)
        except ValueError as exc:
            # O serviço fala em termos de modelo; a tela mostra o `detail` como
            # veio. Tradução aqui, para o usuário não ler diagnóstico técnico.
            motivo = str(exc)
            if "already consolidated" in motivo:
                detalhe = ("Linha já consolidada nesta nota: o preço dela está na camada "
                           "confiável e a decisão não pode ser desfeita")
            elif "no decision to undo" in motivo:
                detalhe = "Linha sem decisão: não há o que reabrir"
            elif "discarded" in motivo:
                detalhe = "Linha descartada não participa da revisão"
            elif "not found" in motivo:
                detalhe = "Linha não encontrada nesta nota"
            else:
                detalhe = "Reabertura recusada pelo estado atual da linha"
            raise HTTPException(status_code=409, detail=detalhe)
    finally:
        conn.close()

    # Leitura numa conexão nova: o commit encerra a identidade local da conexão
    # de escrita (o mesmo motivo do `PATCH` de decisão).
    conn = get_connection(user_id)
    try:
        return _staging_detail(conn, receipt_id)
    finally:
        conn.close()


@app.post("/staging/receipts/{receipt_id}/confirm-proposals", response_model=StagingBulkConfirm)
def confirm_staging_proposals(receipt_id: str, user_id: str = Depends(get_current_user_id)):
    """Confirma em lote as linhas pendentes que já têm vínculo proposto.

    Ação explícita do titular sobre a própria nota: só alcança linha sem
    decisão, não descartada e com `product_id` + `presentation_id` já
    preenchidos pelo matcher. Linha sem sugestão continua precisando de busca
    ou curadoria; linha que a validação de medida recusa permanece PENDING e
    entra em `conflict_lines`. Nada é criado no catálogo.

    409 quando a nota está fora da revisão ou quando não há nenhuma linha
    nesse estado (nada foi escrito).
    """
    conn = get_connection(user_id)
    try:
        receipt = _receipt_of_owner(conn, receipt_id, user_id)
        if receipt is None:
            raise HTTPException(status_code=403, detail=_NOT_OWNER_DETAIL)
        if receipt["status"] not in _RECEIPT_STATUSES_IN_REVIEW:
            raise HTTPException(
                status_code=409,
                detail=f"Nota fora da revisão (status {receipt['status']}): não recebe decisão",
            )
        try:
            with conn:
                result = confirm_pending_proposals(conn, receipt_id, actor_user_id=user_id)
        except ValueError:
            raise HTTPException(
                status_code=409,
                detail="Confirmação em lote recusada pelo estado atual da nota",
            )
    finally:
        conn.close()

    if result["confirmed_lines"] == 0:
        raise HTTPException(
            status_code=409,
            detail="Nenhuma linha pendente com sugestão do matcher para confirmar",
        )
    return {"receipt_id": receipt_id, **result}


@app.get("/staging/receipts/{receipt_id}/consolidation", response_model=StagingConsolidationPreview)
def preview_staging_consolidation(receipt_id: str, user_id: str = Depends(get_current_user_id)):
    """Resumo da etapa de confirmação: progresso, consolidado e bloqueios reais.

    Leitura, e a única fonte dos bloqueios: são os mesmos que a consolidação
    aplica (`header_blockers`). `consolidated_line_count` aqui é conhecido --
    por isso esta rota pode dizer um número onde `GET .../lines` devolve
    `consolidated = null` (lá o número ainda não foi consultado).
    """
    conn = get_connection(user_id)
    try:
        if _receipt_of_owner(conn, receipt_id, user_id) is None:
            raise HTTPException(status_code=404, detail="Recibo não encontrado")
        progress = get_receipt_progress(conn, receipt_id)
        blockers = header_blockers(conn, receipt_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Recibo não encontrado")
    finally:
        conn.close()
    return {**progress, "receipt_id": receipt_id, "blockers": blockers}


@app.post("/staging/receipts/{receipt_id}/consolidate", response_model=StagingConsolidation)
def consolidate_staging_receipt(receipt_id: str, user_id: str = Depends(get_current_user_id)):
    """Consolida as linhas aprovadas desta nota na camada confiável.

    Etapa separada da decisão (P09 = A): só o que está CONFIRMED entra; linha
    PENDING ou SKIPPED fica em staging e a nota NÃO é apresentada como
    concluída (decisão 1 de t_11fea91d). Repetir a consolidação é idempotente:
    a nota é reaproveitada e as linhas já gravadas não duplicam (R11).

    Nada é promovido ao catálogo global: `purchase_notes` e `line_items` são do
    titular (D3 / §13.9).

    409 com `blockers` quando a nota tem bloqueio de cabeçalho (loja/data
    ausentes, divergência não explicada) ou quando não há nenhuma linha
    aprovada -- os mesmos bloqueios que `GET .../consolidation` já mostrou.
    """
    conn = get_connection(user_id)
    try:
        if _receipt_of_owner(conn, receipt_id, user_id) is None:
            raise HTTPException(status_code=403, detail=_NOT_OWNER_DETAIL)
        try:
            result = consolidate_receipt(conn, receipt_id, actor_user_id=user_id)
        except ValueError:
            raise HTTPException(status_code=403, detail=_NOT_OWNER_DETAIL)
    finally:
        conn.close()

    if not result["written"]:
        raise HTTPException(
            status_code=409,
            detail={
                "message": (
                    "Consolidação bloqueada" if result["blockers"]
                    else "Nenhuma linha aprovada para consolidar"
                ),
                "blockers": result["blockers"],
                "pending_lines": result["pending_lines"],
                "status": result["status"],
            },
        )
    return result


# --- Detalhe da loja: produtos, preco e "vs media" (G10 / P04 = A, P08 = A) ---
#
# O que esta rota entrega e a LEITURA que a tela 3 (Store Detail) consome:
# produtos de UMA loja com o preco praticado, a data da ultima referencia, o
# contador de amostras -- e os INSUMOS do "vs media" de P04.
#
# O QUE E DECISAO DE PRODUTO AQUI (nao inventar de novo)
#
#   P04 = A: a media e a MEDIA ARITMETICA SIMPLES da ULTIMA referencia do MESMO
#   produto/unidade nas OUTRAS lojas elegiveis, dentro de uma janela de 30 dias,
#   exibindo o numero de comparadores e a data mais recente. Proibido ponderar
#   por recencia, e proibido misturar produtos ou unidades heterogeneas.
#
#   P08 = A: os blocos fiscais/cobertura tem RECORTE PROPRIO e rotulado; eles
#   NAO herdam os filtros (q, categoria, paginacao) aplicados a lista. Filtro e
#   ferramenta de descoberta/comparacao, nao pode enviesar o painel de cobertura
#   sem dizer que enviesou.
#
# COMO CADA TERMO DA P04 FOI LIDO (e por que)
#
#   "ultima referencia"          = uma linha por produto x loja: a observacao de
#                                  price_refs com maior ref_date. Duas compras no
#                                  mesmo dia ja sao uma linha (uk_..._date), e a
#                                  media ponderada por quantidade e do BATCH
#                                  (v_price_aggregation), nao desta rota.
#
#   "outras lojas elegiveis"     = lojas em que o PROPRIO titular tem observacao
#                                  do mesmo produto e da mesma base_unit dentro
#                                  da janela. Nao existe preco de terceiro para
#                                  comparar: price_refs e do titular (e a policy
#                                  price_refs_select_own garante o resto).
#
#   "janela de 30 dias"          = [ref_date - 29, ref_date], inclusiva nas duas
#                                  pontas, ancorada na ultima referencia DESTA
#                                  loja para o produto -- o mesmo intervalo que
#                                  db/016 fixou para `price_window`. Ancorar na
#                                  referencia que esta sendo exibida e o que
#                                  mantem preco e media no MESMO momento; ancorar
#                                  em current_date esvaziaria todo historico.
#
#   "mesma unidade"              = filtro explicito base_unit = base_unit da
#                                  referencia exibida. Comparar G com ML nao da
#                                  erro de tipo (os dois sao NUMERIC), da erro de
#                                  milhar -- o mesmo motivo que levou o schema a
#                                  nao ter KG/L.
#
#   "numero de comparadores"     = quantas LOJAS entraram na media, nao quantas
#                                  linhas de price_refs. Uma loja entra uma vez
#                                  so, com a sua referencia mais recente.
#
# SEM BASE COMPARAVEL -- NULL, NUNCA ZERO
#
#   Sem comparador, `comparators_count`, `comparators_mean`,
#   `latest_comparator_date` e `comparator_store_ids` vem TODOS nulos, juntos, e
#   a tela escreve o rotulo de P04 ("sem base comparavel"). Zero seria uma
#   afirmacao diferente e falsa: "medi e deu zero" / "media de zero lojas".
#   Mesma regra de db/016 para amostra insuficiente.
#
# O QUE ESTA ROTA NAO FAZ
#
#   * Nao elege "melhor preco" nem vencedor entre lojas (P07 e da tela de
#     comparacao). Com UM comparador a media e o preco daquela loja; o campo
#     `comparators_count` deixa a tela dizer "1 loja comparada" em vez de
#     apresentar um numero solitario como media.
#   * Nao calcula a posicao (acima/abaixo) nem percentual de desvio: entrega os
#     insumos, e a media e calculada em UM lugar so (aqui, em SQL). Se a tela
#     recalcular a media, passa a existir uma segunda verdade para o mesmo
#     numero.
#   * Nao aceita janela por parametro: mudar a janela e mudar a decisao de
#     produto, nao um ajuste de tela.

# A janela do "vs media" (P04 = A). Constante, nao parametro de consulta.
COMPARISON_WINDOW_DAYS = 30

COMPARISON_CONTRACT = {
    "window_days": COMPARISON_WINDOW_DAYS,
    "window_rule": (
        "por produto: [ref_date - (window_days - 1), ref_date], inclusiva nas duas "
        "pontas, ancorada na ultima referencia DESTA loja para o produto "
        "(a mesma aritmetica de price_window/db-016)"
    ),
    "comparators_scope": (
        "outras lojas em que o proprio titular tem observacao do MESMO produto e da "
        "MESMA base_unit dentro da janela; uma referencia por loja (a mais recente); "
        "a loja desta rota nunca entra como comparadora"
    ),
    "mean_rule": (
        "media aritmetica simples das referencias dos comparadores; sem ponderacao "
        "por recencia ou quantidade; nunca entre unidades diferentes"
    ),
    "no_base_label": "sem base comparável",
}

COVERAGE_SCOPE = (
    "titular + esta loja; TODAS as observacoes de preco da loja. Recorte proprio: "
    "nao herda q/category_id/limit/offset da lista"
)

FISCAL_SCOPE = (
    "notas consolidadas do titular nesta loja (camada confiavel, purchase_notes e "
    "line_items). Recorte proprio: independe dos filtros da lista e nao deve ser "
    "comparado ao subconjunto filtrado"
)


class StoreComparisonContract(BaseModel):
    """O recorte do "vs media" declarado na resposta, nao no README."""

    window_days: int
    window_rule: str
    comparators_scope: str
    mean_rule: str
    no_base_label: str


class StoreProductRow(BaseModel):
    """Um produto desta loja, com o preco praticado e os insumos do "vs media"."""

    product_id: UUID
    name: str
    brand: str | None = None
    category: str | None = None
    # Unidade base do preco. Preco nunca e exibido sem ela.
    base_unit: Literal["UN", "G", "ML"]
    # Observacao desta loja: preco na unidade base, data e amostras da janela.
    price: Decimal
    ref_date: date
    samples: int
    # Insumos do "vs media" (P04). Quando nao ha base comparavel, os QUATRO vem
    # nulos juntos -- nunca zero, nunca lista vazia com contador 0.
    comparators_count: int | None = None
    comparators_mean: Decimal | None = None
    latest_comparator_date: date | None = None
    comparator_store_ids: list[UUID] | None = None


class StoreProductPage(BaseModel):
    limit: int
    offset: int
    # Produtos desta loja que casam com os filtros da lista (independente da pagina).
    matched: int
    returned: int
    has_more: bool


class StoreFiscalBlock(BaseModel):
    """Cobertura fiscal da loja -- recorte proprio (P08), nao herda filtro."""

    scope: str
    notes: int
    first_purchase_date: date | None = None
    last_purchase_date: date | None = None
    amount_paid_total: Decimal | None = None
    # Nota com chave de acesso e nota identificada fiscalmente; sem chave, a nota
    # existe mas nao e conferivel contra a SEFAZ. A contagem e a cobertura.
    notes_with_access_key: int
    notes_without_access_key: int
    lines: int


class StoreCoverageBlock(BaseModel):
    """Cobertura de preco e fiscal da loja -- recorte proprio (P08)."""

    scope: str
    products: int
    observations: int
    first_ref_date: date | None = None
    last_ref_date: date | None = None
    fiscal: StoreFiscalBlock


class StoreDetail(BaseModel):
    store: Store
    comparison: StoreComparisonContract
    page: StoreProductPage
    products: list[StoreProductRow]
    coverage: StoreCoverageBlock


STORE_HEADER_SQL = """
    SELECT id, name, cnpj, ibge_code, trade_name
      FROM stores
     WHERE id = %(store_id)s::uuid
"""

# Uma consulta por pagina. As CTEs, na ordem em que a regra se le:
#   latest       a ULTIMA referencia do titular nesta loja, por produto
#   page         o recorte da lista (filtros de descoberta + paginacao), e o
#                total filtrado via count(*) OVER () -- o total NAO conta so a pagina
#   own_window   as amostras do par dentro da janela [ref_date-29, ref_date]
#   comparators  a ultima referencia de CADA OUTRA loja dentro da mesma janela,
#                exigindo mesma base_unit (DISTINCT ON por loja: uma por loja)
#   comparator_agg  contador, media simples, data mais recente e o conjunto
STORE_DETAIL_SQL = """
    WITH latest AS (
        SELECT DISTINCT ON (pr.product_id)
               pr.product_id, pr.ref_date, pr.base_price, pr.base_unit
          FROM price_refs pr
         WHERE pr.user_id = %(user_id)s
           AND pr.store_id = %(store_id)s::uuid
         ORDER BY pr.product_id, pr.ref_date DESC
    ),
    page AS (
        SELECT l.product_id, l.ref_date, l.base_price, l.base_unit,
               p.name AS product_name, p.brand, c.name AS category_name,
               count(*) OVER () AS total_matched
          FROM latest l
          JOIN products p ON p.id = l.product_id
          LEFT JOIN categories c ON c.id = p.category_id
         WHERE (%(q)s::text IS NULL OR p.name ILIKE ANY(%(q_patterns)s::text[])
            OR coalesce(p.brand, '') ILIKE ANY(%(q_patterns)s::text[]))
           AND (%(category_id)s::uuid IS NULL OR p.category_id = %(category_id)s::uuid)
         ORDER BY p.name, l.product_id
         LIMIT %(limit)s OFFSET %(offset)s
    ),
    own_window AS (
        SELECT pg.product_id, count(*) AS samples
          FROM page pg
          JOIN price_refs w
            ON w.user_id = %(user_id)s
           AND w.product_id = pg.product_id
           AND w.store_id = %(store_id)s::uuid
           AND w.base_unit = pg.base_unit
           AND w.ref_date BETWEEN pg.ref_date - (%(window_days)s - 1) AND pg.ref_date
         GROUP BY pg.product_id
    ),
    comparators AS (
        SELECT pg.product_id, other.store_id, other.ref_date, other.base_price
          FROM page pg
          JOIN LATERAL (
              SELECT DISTINCT ON (o.store_id) o.store_id, o.ref_date, o.base_price
                FROM price_refs o
               WHERE o.user_id = %(user_id)s
                 AND o.product_id = pg.product_id
                 AND o.store_id <> %(store_id)s::uuid
                 AND o.base_unit = pg.base_unit
                 AND o.ref_date BETWEEN pg.ref_date - (%(window_days)s - 1) AND pg.ref_date
               ORDER BY o.store_id, o.ref_date DESC
          ) other ON TRUE
    ),
    comparator_agg AS (
        SELECT product_id,
               count(*)::int AS comparators_count,
               round(avg(base_price), 8) AS comparators_mean,
               max(ref_date) AS latest_comparator_date,
               -- `store_id::text` de proposito: psycopg2 nao sabe ler `uuid[]`
               -- (devolve o literal cru '{...}' como texto). O id sai do banco
               -- como texto e o modelo valida de volta como UUID.
               array_agg(store_id::text ORDER BY store_id) AS comparator_store_ids
          FROM comparators
         GROUP BY product_id
    )
    SELECT pg.product_id, pg.product_name, pg.brand, pg.category_name,
           pg.base_price, pg.base_unit, pg.ref_date, pg.total_matched,
           ow.samples,
           ca.comparators_count, ca.comparators_mean,
           ca.latest_comparator_date, ca.comparator_store_ids
      FROM page pg
      LEFT JOIN own_window ow ON ow.product_id = pg.product_id
      LEFT JOIN comparator_agg ca ON ca.product_id = pg.product_id
     ORDER BY pg.product_name, pg.product_id
"""

# Fallback do `matched` quando a página pedida está além do fim: repete o
# `latest` e os filtros da lista, sem paginar, para o total não virar zero.
STORE_DETAIL_MATCHED_SQL = """
    WITH latest AS (
        SELECT DISTINCT ON (pr.product_id) pr.product_id
          FROM price_refs pr
         WHERE pr.user_id = %(user_id)s
           AND pr.store_id = %(store_id)s::uuid
         ORDER BY pr.product_id, pr.ref_date DESC
    )
    SELECT count(*)::int AS matched
      FROM latest l
      JOIN products p ON p.id = l.product_id
     WHERE (%(q)s::text IS NULL OR p.name ILIKE ANY(%(q_patterns)s::text[])
            OR coalesce(p.brand, '') ILIKE ANY(%(q_patterns)s::text[]))
       AND (%(category_id)s::uuid IS NULL OR p.category_id = %(category_id)s::uuid)
"""

# Cobertura: recorte PROPRIO (P08). Nenhum parametro de filtro entra aqui de
# proposito -- e o que faz o painel nao herdar o recorte da lista.
STORE_COVERAGE_SQL = """
    WITH obs AS (
        SELECT count(*)::int                      AS observations,
               count(DISTINCT pr.product_id)::int AS products,
               min(pr.ref_date)                   AS first_ref_date,
               max(pr.ref_date)                   AS last_ref_date
          FROM price_refs pr
         WHERE pr.user_id = %(user_id)s
           AND pr.store_id = %(store_id)s::uuid
    ),
    notes AS (
        SELECT count(*)::int                        AS notes,
               min(pn.purchase_date)                AS first_purchase_date,
               max(pn.purchase_date)                AS last_purchase_date,
               sum(pn.amount_paid)                  AS amount_paid_total,
               count(pn.access_key)::int            AS notes_with_access_key,
               (count(*) - count(pn.access_key))::int AS notes_without_access_key
          FROM purchase_notes pn
         WHERE pn.user_id = %(user_id)s
           AND pn.store_id = %(store_id)s::uuid
    ),
    lines AS (
        SELECT count(*)::int AS lines
          FROM line_items li
          JOIN purchase_notes pn ON pn.id = li.note_id
         WHERE pn.user_id = %(user_id)s
           AND pn.store_id = %(store_id)s::uuid
    )
    SELECT obs.products, obs.observations, obs.first_ref_date, obs.last_ref_date,
           notes.notes, notes.first_purchase_date, notes.last_purchase_date,
           notes.amount_paid_total, notes.notes_with_access_key,
           notes.notes_without_access_key, lines.lines
      FROM obs, notes, lines
"""


@app.get("/stores/{store_id}/products", response_model=StoreDetail)
def get_store_detail(
    store_id: str,
    q: str | None = None,
    category_id: UUID | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user_id: str = Depends(get_current_user_id),
):
    """Produtos de uma loja com preco e os insumos do "vs media" (P04 = A).

    Leitura escopada no titular: `user_id` vai no SQL como parametro (nao como
    filtro aplicado depois de ler) e a conexao da aplicacao (`hs_app`) tem RLS
    por `app.user_id` como segunda barreira. Loja inexistente -- e id que nem
    UUID e -- responde 404 sem revelar nada de terceiro.

    `q` e `category_id` filtram SO a lista de produtos. Os blocos `coverage` e
    `coverage.fiscal` tem recorte proprio e devolvem sempre o total da loja
    (P08 = A).
    """
    params = {
        "user_id": user_id,
        "store_id": store_id,
        "q": q,
        "q_patterns": None,
        "category_id": str(category_id) if category_id is not None else None,
        "limit": limit,
        "offset": offset,
        "window_days": COMPARISON_WINDOW_DAYS,
    }

    conn = get_connection(user_id)
    params["q_patterns"] = _q_like_patterns(conn, q)
    try:
        cur = conn.cursor()
        try:
            cur.execute(STORE_HEADER_SQL, params)
            store = cast(dict[str, Any] | None, cur.fetchone())
            if store is None:
                raise HTTPException(status_code=404, detail="Loja não encontrada")
            cur.execute(STORE_DETAIL_SQL, params)
            rows = cur.fetchall()
            if rows:
                matched = rows[0]["total_matched"]
            else:
                # Página além do fim: conta com os mesmos filtros do `latest`.
                cur.execute(STORE_DETAIL_MATCHED_SQL, params)
                contado = cast(dict[str, Any] | None, cur.fetchone())
                matched = contado["matched"] if contado is not None else 0
            cur.execute(STORE_COVERAGE_SQL, params)
            coverage = cast(dict[str, Any], cur.fetchone())
        except psycopg2.errors.InvalidTextRepresentation:
            # id que nao e UUID: mesma resposta de "nao existe".
            raise HTTPException(status_code=404, detail="Loja não encontrada")
        finally:
            cur.close()
    finally:
        conn.close()


    products = [
        {
            "product_id": row["product_id"],
            "name": row["product_name"],
            "brand": row["brand"],
            "category": row["category_name"],
            "base_unit": row["base_unit"],
            "price": row["base_price"],
            "ref_date": row["ref_date"],
            "samples": row["samples"],
            "comparators_count": row["comparators_count"],
            "comparators_mean": row["comparators_mean"],
            "latest_comparator_date": row["latest_comparator_date"],
            "comparator_store_ids": row["comparator_store_ids"],
        }
        for row in rows
    ]

    return {
        "store": store,
        "comparison": COMPARISON_CONTRACT,
        "page": {
            "limit": limit,
            "offset": offset,
            "matched": matched,
            "returned": len(products),
            "has_more": offset + len(products) < matched,
        },
        "products": products,
        "coverage": {
            "scope": COVERAGE_SCOPE,
            "products": coverage["products"],
            "observations": coverage["observations"],
            "first_ref_date": coverage["first_ref_date"],
            "last_ref_date": coverage["last_ref_date"],
            "fiscal": {
                "scope": FISCAL_SCOPE,
                "notes": coverage["notes"],
                "first_purchase_date": coverage["first_purchase_date"],
                "last_purchase_date": coverage["last_purchase_date"],
                "amount_paid_total": coverage["amount_paid_total"],
                "notes_with_access_key": coverage["notes_with_access_key"],
                "notes_without_access_key": coverage["notes_without_access_key"],
                "lines": coverage["lines"],
            },
        },
    }


# --- Cobertura de preco por recorte (G11 / P02 = texto de limite, P08 = A) ----
#
# O QUE ESTA ROTA E
#
#   O TEXTO DE LIMITE do dashboard: "quanto do meu recorte tem preco na janela".
#   Ela responde com CONTADORES e DATAS, nao com um numero de economia nem com um
#   percentual (P02). Quem consome escreve a frase ("3 de 5 produtos com preco
#   nos ultimos 30 dias, ultima observacao em 2026-10-05"); a API nao publica a
#   razao porque duas superficies para o mesmo numero divergem em silencio na
#   primeira mudanca de regra -- o mesmo motivo do G10 para calcular a media em
#   SQL e nao na tela.
#
#   Ela NAO e a cobertura fiscal (que ja existe em
#   `GET /stores/{store_id}/products`, bloco `coverage.fiscal`) nem a
#   `v_comparison_coverage` do resumo de mercado (db/023, por titular e sem
#   janela: produtos observados, comparaveis e frescos). Aqui a pergunta e outra
#   -- recorte de lojas + janela de dias + quantos produtos/lojas do recorte tem
#   observacao DENTRO dessa janela -- e por isso a view de db/023 nao serve:
#   ela nao aceita nem janela nem recorte.
#
# RECORTE (P08 = A) -- rotulado no corpo, nunca implicito
#
#   lojas     as de `store_ids` (repetido: ?store_ids=a&store_ids=b), inclusive
#             as que NAO tem observacao -- estar no recorte e nao ter preco e
#             exatamente o limite que a tela precisa poder dizer; ou, sem
#             `store_ids`, todas as lojas em que o titular tem observacao em
#             QUALQUER data (o acervo de precos do titular).
#
#   produtos  produtos do titular no recorte de lojas, em QUALQUER data. E o
#             denominador honesto: o catalogo global tem milhares de produtos e
#             "cobertura" contra ele mediria o catalogo, nao o preco.
#
#   janela    [as_of - (window_days - 1), as_of], inclusiva nas duas pontas --
#             a mesma aritmetica de `price_window`/db/016. `as_of` ausente = a
#             ultima observacao do titular NO RECORTE, nunca CURRENT_DATE:
#             ancorar em hoje esvaziaria todo historico (dm/019). Trocar a
#             ancora por CURRENT_DATE seria a unica forma de este painel ficar
#             permanentemente em zero sem ninguem perceber.
#
# ZERO E UM VALOR LEGITIMO AQUI (ao contrario do G10)
#
#   `products.covered = 0` com `products.in_scope > 0` e uma medicao: "tenho 5
#   produtos neste recorte e nenhum tem preco na janela". `0 de 0` (recorte
#   vazio) e outra coisa -- "sem base de preco no recorte" -- e para isso existe
#   `no_base_label`, para a tela nao escrever "0%" nem "0 de 0".
#
#   Quando `as_of` vem do proprio dado (padrao), a ancora e a observacao mais
#   recente do recorte -- e mesmo assim os dois contadores de LOJA nao sao o
#   mesmo numero: uma loja do recorte cujas observacoes sao TODAS mais antigas
#   que a janela fica no denominador e sai do numerador (e o caso que a tela tem
#   de escrever: "tenho preco desta loja, mas nao nos ultimos 30 dias").
#
# O QUE ESTA ROTA NAO FAZ
#
#   * Nao publica percentual, razao nem "economia" (P02).
#   * Nao herda filtro de outra tela: nao aceita q/category_id/page (P08).
#   * Nao le preco de outro titular: `user_id` e parametro do SQL e a conexao
#     `hs_app` tem RLS por `app.user_id` como segunda barreira.

COVERAGE_NO_BASE_LABEL = "sem base de preço no recorte"

COVERAGE_WINDOW_RULE = (
    "janela = [as_of - (window_days - 1), as_of], inclusiva nas duas pontas; "
    "as_of ausente = a ultima observacao do titular NO RECORTE, nunca "
    "CURRENT_DATE (a mesma aritmetica de price_window/db-016)"
)

COVERAGE_STORES_RULE = (
    "lojas do recorte: as de store_ids (inclusive as que nao tem observacao) ou, "
    "sem store_ids, todas as lojas em que o titular tem observacao de preco em "
    "QUALQUER data; coberta = tem ao menos uma observacao dentro da janela"
)

COVERAGE_PRODUCTS_RULE = (
    "produtos do recorte: produtos do titular nas lojas do recorte, em QUALQUER "
    "data; coberto = tem ao menos uma observacao dentro da janela"
)

COVERAGE_LIMIT_RULE = (
    "cobertura e texto de limite (P02): conta quanto do recorte tem preco na "
    "janela; nao e indicador de economia, nao substitui o beneficio financeiro e "
    "nao e publicada como percentual"
)


class CoverageScope(BaseModel):
    """O recorte desta resposta, declarado no corpo -- nunca implicito (P08)."""

    label: str
    store_mode: Literal["EXPLICIT", "ALL_WITH_OBSERVATIONS"]
    store_ids: list[UUID]              # recorte resolvido, ecoado
    window_days: int
    as_of: date | None = None          # ancora da janela (nunca CURRENT_DATE)
    window_start: date | None = None   # primeira data da janela (inclusive)
    window_end: date | None = None     # ultima data da janela (inclusive)
    window_rule: str
    stores_rule: str
    products_rule: str


class CoverageCounter(BaseModel):
    """Um par de contadores. Zero e medicao; ausencia de base esta no rotulo."""

    covered: int
    in_scope: int


class PriceCoverage(BaseModel):
    """Cobertura de preco do recorte: contadores de limite, nao indicador."""

    scope: CoverageScope
    products: CoverageCounter
    stores: CoverageCounter
    observations_in_window: int
    earliest_observation_date: date | None = None
    latest_observation_date: date | None = None
    no_base_label: str
    limit_rule: str


# Uma consulta. As CTEs, na ordem em que a regra se le:
#   scope_stores  as lojas do recorte (explicitas ou todo o acervo do titular)
#   scoped_obs    as observacoes do titular nessas lojas, em QUALQUER data --
#                 e daqui que sai o denominador (produtos e lojas do recorte)
#   anchor        a ancora: as_of pedido ou a ultima observacao do recorte
#   windowed      as observacoes dentro da janela -- e daqui que sai o numerador
#
# `store_ids` volta como TEXT: psycopg2 nao le `uuid[]` (devolve o literal cru).
COVERAGE_SQL = """
    WITH scope_stores AS (
        SELECT unnest(%(store_ids)s::uuid[]) AS store_id
         WHERE %(store_ids)s::uuid[] IS NOT NULL
        UNION
        SELECT DISTINCT pr.store_id
          FROM price_refs pr
         WHERE %(store_ids)s::uuid[] IS NULL
           AND pr.user_id = %(user_id)s
    ),
    scoped_obs AS (
        SELECT pr.product_id, pr.store_id, pr.ref_date
          FROM price_refs pr
          JOIN scope_stores ss ON ss.store_id = pr.store_id
         WHERE pr.user_id = %(user_id)s
    ),
    anchor AS (
        SELECT coalesce(%(as_of)s::date,
                        (SELECT max(ref_date) FROM scoped_obs)) AS as_of
    ),
    windowed AS (
        SELECT o.product_id, o.store_id, o.ref_date
          FROM scoped_obs o
          CROSS JOIN anchor a
         WHERE a.as_of IS NOT NULL
           AND o.ref_date BETWEEN a.as_of - (%(window_days)s::integer - 1) AND a.as_of
    )
    SELECT
        (SELECT array_agg(store_id::text ORDER BY store_id) FROM scope_stores)
                                                            AS store_ids,
        (SELECT count(*)::int FROM scope_stores)            AS stores_in_scope,
        (SELECT count(DISTINCT product_id)::int FROM scoped_obs)
                                                            AS products_in_scope,
        (SELECT count(*)::int FROM windowed)                AS observations_in_window,
        (SELECT count(DISTINCT store_id)::int FROM windowed) AS stores_covered,
        (SELECT count(DISTINCT product_id)::int FROM windowed)
                                                            AS products_covered,
        (SELECT min(ref_date) FROM windowed)                AS earliest_observation_date,
        (SELECT max(ref_date) FROM windowed)                AS latest_observation_date,
        (SELECT as_of FROM anchor)                          AS as_of
"""


def _coverage_label(store_mode: str, store_count: int, window_days: int,
                    as_of: date | None) -> str:
    """Rotulo do recorte (P08): o que foi contado, com que janela e ancora.

    Construido no servidor para que a frase da tela nao precise reinferir o
    recorte a partir dos parametros que ela mandou -- e para nao existir um
    segundo lugar que decida o que "recorte" significa.
    """
    if store_mode == "EXPLICIT":
        base = f"cobertura de preço — recorte de {store_count} loja(s) informada(s)"
    else:
        base = (f"cobertura de preço — todas as {store_count} loja(s) com observação "
                f"do titular")
    if as_of is None:
        return f"{base}; sem observação no recorte (janela de {window_days} dias)"
    return f"{base}, janela de {window_days} dias encerrada em {as_of}"


@app.get("/coverage", response_model=PriceCoverage)
def get_price_coverage(
    user_id: str = Depends(get_current_user_id),
    window_days: int = Query(PRICE_WINDOW_DEFAULT_DAYS, ge=1, le=PRICE_WINDOW_MAX_DAYS),
    as_of: date | None = Query(None),
    store_ids: list[str] | None = Query(None),
):
    """Cobertura de preco do recorte: quantos produtos e lojas tem observacao.

    Contadores de limite (P02), nao indicador de economia: `products.covered` /
    `products.in_scope`, `stores.covered` / `stores.in_scope`, a contagem de
    observacoes dentro da janela e as datas da mais antiga e da mais recente.

    `store_ids` repetido e o recorte explicito: as lojas pedidas entram mesmo sem
    observacao (404 se alguma nao existir no cadastro). Sem `store_ids`, o recorte
    e o acervo do titular -- e ele e sempre ecoado em `scope.store_ids`.

    `window_days` termina em `as_of`, inclusive nas duas pontas; `as_of` ausente
    = a ultima observacao do titular no recorte (nunca `CURRENT_DATE`).
    """
    # Recorte pedido: UUID valido, sem repeticao, ordem preservada.
    requested: list[str] = []
    for raw_id in store_ids or []:
        try:
            canonical = str(uuid.UUID(raw_id))
        except (AttributeError, TypeError, ValueError):
            raise HTTPException(status_code=422, detail="store_ids deve conter UUIDs válidos")
        if canonical not in requested:
            requested.append(canonical)

    params = {
        "user_id": user_id,
        "window_days": window_days,
        "as_of": as_of,
        "store_ids": requested or None,
    }

    conn = get_connection(user_id)
    cur = conn.cursor()
    try:
        if requested:
            # Loja inexistente -- e id que nem UUID e, que a validacao acima ja
            # recusou -- responde 404 sem revelar nada de terceiro.
            cur.execute("SELECT id FROM stores WHERE id = ANY(%s::uuid[])", (requested,))
            found = {str(row["id"]) for row in cast(list[dict[str, Any]], cur.fetchall())}
            if any(store_id not in found for store_id in requested):
                raise HTTPException(status_code=404, detail="Loja não encontrada")
        cur.execute(COVERAGE_SQL, params)
        row = cast(dict[str, Any] | None, cur.fetchone())
    finally:
        cur.close()
        conn.close()

    if row is None:
        # A consulta tem agregados sem GROUP BY: uma linha, sempre. Um resultado
        # vazio aqui e banco fora do contrato, nao "sem cobertura".
        raise HTTPException(status_code=503, detail="Cobertura indisponível")

    store_mode = "EXPLICIT" if requested else "ALL_WITH_OBSERVATIONS"
    resolved_stores = (
        list(requested) if requested
        else [str(store_id) for store_id in (row["store_ids"] or [])]
    )
    anchor = row["as_of"]
    return {
        "scope": {
            "label": _coverage_label(store_mode, len(resolved_stores), window_days, anchor),
            "store_mode": store_mode,
            "store_ids": resolved_stores,
            "window_days": window_days,
            "as_of": anchor,
            "window_start": (
                anchor - timedelta(days=window_days - 1) if anchor is not None else None
            ),
            "window_end": anchor,
            "window_rule": COVERAGE_WINDOW_RULE,
            "stores_rule": COVERAGE_STORES_RULE,
            "products_rule": COVERAGE_PRODUCTS_RULE,
        },
        "products": {
            "covered": row["products_covered"],
            "in_scope": row["products_in_scope"],
        },
        "stores": {
            "covered": row["stores_covered"],
            "in_scope": row["stores_in_scope"],
        },
        "observations_in_window": row["observations_in_window"],
        "earliest_observation_date": row["earliest_observation_date"],
        "latest_observation_date": row["latest_observation_date"],
        "no_base_label": COVERAGE_NO_BASE_LABEL,
        "limit_rule": COVERAGE_LIMIT_RULE,
    }


# ─── Alertas de preço: leitura estruturada e marcação de leitura (G02) ───────
#
# `price_alerts` existe desde db/002 e ganhou dedup/canal em db/023, mas nunca
# teve HTTP. A tela que consome (Dashboard, FE-003) precisa de LOJA, PREÇO,
# UNIDADE e DATA em campos, não de uma frase: `message` continua no payload
# como texto de exibição e NUNCA é a fonte desses quatro dados.
#
# FONTE ESTRUTURADA -- `price_alerts.price_ref_id` -> `price_refs` -> `stores`
#
#   store_id / store_name  price_refs.store_id / stores.name
#   price                  price_refs.base_price   (unidade-base, ver ADR-0003 §1)
#   base_unit              price_refs.base_unit    (a unidade do preço, por linha)
#   observed_at            price_refs.ref_date     (a data da observação)
#   var_pct                price_alerts.var_pct    (gravado no alerta, exato)
#
#   A FK é ON DELETE SET NULL (db/002: o alerta é registro de entrega e não pode
#   morrer junto com o recálculo de preço). Alerta sem `price_refs` continua
#   sendo devolvido -- com os quatro campos nulos e `structure_state =
#   PRICE_REF_MISSING` --, porque sumir com o alerta esconderia do titular que
#   ele recebeu uma mensagem. O que NÃO se faz é preencher esses campos a partir
#   de `message`: texto livre não é contrato.
#
# P06 = A -- o limiar que gera alerta é |variação| >= 10% INCLUSIVO. Esta rota
#   não cria alerta nem classifica movimento: publica `var_pct` exato (2 casas,
#   Decimal no fio -- nunca float, que arredonda -10.00 para -9.999...) e
#   declara o limiar em `scope.threshold_pct`/`scope.threshold_rule`.
#
# P08 = A -- bloco com recorte próprio e rotulado: só os alertas do titular
#   autenticado, sem herdar filtro de nenhuma outra tela (nem produto, nem
#   loja, nem janela). O recorte vem declarado em `scope.label`/`recut_rule`.
#
# ORDEM -- `created_at DESC, id DESC`: chave TOTAL (id é PK), então não existe
#   empate e a paginação não pula nem repete linha. `limit` + cursor keyset na
#   mesma tupla; `has_more`/`next_cursor` como em GET /price_refs.

ALERT_DEFAULT_LIMIT = 50
ALERT_MAX_LIMIT = 200
ALERT_THRESHOLD_PCT = Decimal("10")

ALERT_THRESHOLD_RULE = (
    "P06 = A: o alerta nasce quando |variacao| >= 10% INCLUSIVO; esta rota nao "
    "recalcula o limiar nem classifica o movimento -- publica `var_pct` exato, "
    "como gravado no alerta (2 casas decimais, sem float)"
)

ALERT_RECUT_RULE = (
    "P08 = A: bloco com recorte proprio e rotulado -- apenas os alertas do "
    "titular autenticado, sem herdar filtro de produto, loja, categoria ou "
    "janela de outra tela"
)

ALERT_ORDERING = "created_at DESC, id DESC"

ALERT_ORDERING_RULE = (
    "mais recente primeiro: ORDER BY created_at DESC, id DESC -- chave total, "
    "sem empate; o cursor repete a mesma tupla (created_at, id) na pagina "
    "seguinte"
)

ALERT_STRUCTURE_MISSING_LABEL = (
    "alerta sem observacao de preco vinculada: loja, preco, unidade e data nao "
    "estao disponiveis (a referencia de preco nao existe mais); `message` e "
    "texto livre e nao substitui esses campos"
)

ALERT_READ_RULE = (
    "POST idempotente: marca `read = true` no alerta do titular e devolve o "
    "alerta no mesmo formato da lista; `changed` diz se ESTA chamada virou o "
    "valor. `delivered_at` nao muda -- entrega nao e leitura"
)


class PriceAlertItem(BaseModel):
    """Um alerta com os dados estruturados que a tela precisa exibir."""

    id: UUID
    product_id: UUID
    product_name: str
    alert_type: Literal["PRICE_DROP", "PRICE_RISE", "BEST_PRICE"]
    # Exato, Decimal no fio: -10.00 é -10.00 (P06), nunca -9.999999.
    var_pct: Decimal
    store_id: UUID | None = None
    store_name: str | None = None
    price: Decimal | None = None       # base_price, na base_unit abaixo
    base_unit: Literal["UN", "G", "ML"] | None = None
    observed_at: date | None = None    # data da observação de preço
    price_ref_id: UUID | None = None
    # OBSERVED = os quatro campos acima vieram da observação vinculada.
    # PRICE_REF_MISSING = não há observação: os campos são nulos, por contrato.
    structure_state: Literal["OBSERVED", "PRICE_REF_MISSING"]
    read: bool
    delivered_at: datetime | None = None
    channel: Literal["in_app", "email"]
    created_at: datetime
    message: str | None = None         # exibição; nunca fonte de loja/preço


class PriceAlertScope(BaseModel):
    """O recorte do bloco de alertas, declarado no corpo (P08 = A)."""

    label: str
    recut_rule: str
    ordering: Literal["created_at DESC, id DESC"]
    ordering_rule: str
    limit: int
    returned: int                      # alertas nesta página
    total: int                         # alertas no recorte (todas as páginas)
    unread_total: int                  # sem leitura no recorte, não na página
    has_more: bool
    next_cursor: str | None = None
    threshold_pct: Decimal             # P06: ±10 inclusivo
    threshold_rule: str
    structure_missing_label: str


class PriceAlerts(BaseModel):
    scope: PriceAlertScope
    alerts: list[PriceAlertItem]


class PriceAlertRead(BaseModel):
    alert: PriceAlertItem
    changed: bool                      # esta chamada virou o valor (idempotência)
    read_rule: str


# Projeção única, usada pela lista e pela marcação de leitura: as duas rotas
# devolvem o MESMO formato de alerta -- um segundo SELECT com as mesmas colunas
# escrito à mão divergiria na primeira alteração (precedente: PRICE_REF_COLUMNS).
#
# `pr.user_id = a.user_id` no LEFT JOIN é redundante com a RLS e com a FK, e é
# de propósito: se uma referência de preço de outro titular aparecesse aqui por
# qualquer motivo, o join não a empresta para este alerta.
ALERT_COLUMNS = """
        a.id, a.product_id, p.name AS product_name,
        a.alert_type, a.var_pct, a.message, a.read, a.channel,
        a.delivered_at, a.created_at, a.price_ref_id,
        pr.store_id, COALESCE(s.trade_name, s.name) AS store_name,
        pr.base_price, pr.base_unit, pr.ref_date AS observed_at
"""

ALERT_FROM = """
      FROM price_alerts a
      JOIN products p ON p.id = a.product_id
      LEFT JOIN price_refs pr
             ON pr.id = a.price_ref_id
            AND pr.user_id = a.user_id
      LEFT JOIN stores s ON s.id = pr.store_id
"""


def parse_alert_cursor(cursor: str) -> tuple[datetime, str]:
    """Cursor keyset de alertas: `<created_at ISO-8601 com offset>,<uuid>`.

    Exige offset explícito: um carimbo sem fuso seria interpretado no fuso do
    servidor e andaria horas conforme a configuração -- 422 é melhor que uma
    página silenciosamente errada.
    """
    try:
        raw_at, raw_id = cursor.rsplit(",", 1)
        created_at = datetime.fromisoformat(raw_at)
        if created_at.tzinfo is None:
            raise ValueError("cursor sem offset")
        return created_at, str(uuid.UUID(raw_id))
    except (AttributeError, TypeError, ValueError):
        raise HTTPException(status_code=422, detail="Cursor Inválido")


def _price_alert_item(row: dict[str, Any]) -> dict[str, Any]:
    """Linha do banco -> alerta no fio. Nenhum campo vem de `message`."""
    observed = row["base_price"] is not None
    return {
        "id": row["id"],
        "product_id": row["product_id"],
        "product_name": row["product_name"],
        "alert_type": row["alert_type"],
        "var_pct": row["var_pct"],
        "store_id": row["store_id"] if observed else None,
        "store_name": row["store_name"] if observed else None,
        "price": row["base_price"] if observed else None,
        "base_unit": row["base_unit"] if observed else None,
        "observed_at": row["observed_at"] if observed else None,
        "price_ref_id": row["price_ref_id"],
        "structure_state": "OBSERVED" if observed else "PRICE_REF_MISSING",
        "read": row["read"],
        "delivered_at": row["delivered_at"],
        "channel": row["channel"],
        "created_at": row["created_at"],
        "message": row["message"],
    }


def _price_alert_label(returned: int, total: int, limit: int, unread_total: int,
                       has_more: bool) -> str:
    """Rótulo do recorte (P08): o que está sendo listado e sob que ordem."""
    page = f"{returned} de {total} alerta(s) nesta página (limite {limit}"
    page += ", há mais" if has_more else ", fim da lista"
    page += ")"
    unread = (f"{unread_total} sem leitura" if unread_total
              else "nenhum sem leitura")
    return (f"alertas de preço — recorte próprio do titular: {page}; {unread}; "
            f"mais recente primeiro")


@app.get("/price-alerts", response_model=PriceAlerts)
def list_price_alerts(
    user_id: str = Depends(get_current_user_id),
    limit: int = Query(ALERT_DEFAULT_LIMIT, ge=1, le=ALERT_MAX_LIMIT),
    cursor: str | None = None,
):
    """Alertas do titular com loja, preço, unidade e data em campos.

    Cada alerta traz `store_id`/`store_name`, `price`, `base_unit`,
    `observed_at` e `var_pct` exato -- os quatro primeiros vindos da observação
    de preço vinculada (`price_refs`), nunca de `message`. Alerta cuja
    referência de preço não existe mais vem com esses campos nulos e
    `structure_state = PRICE_REF_MISSING` (não desaparece da lista).

    Ordem determinística `created_at DESC, id DESC` (chave total), com `limit`
    (1..200, padrão 50) e cursor keyset opcional. `scope` declara o recorte
    (P08), o limiar de ±10% inclusive (P06) e os totais do recorte inteiro.
    """
    cursor_at, cursor_id = parse_alert_cursor(cursor) if cursor else (None, None)

    params: dict[str, Any] = {"user_id": user_id, "limit": limit + 1}
    sql = "SELECT " + ALERT_COLUMNS + ALERT_FROM + " WHERE a.user_id = %(user_id)s"
    if cursor:
        sql += "\n   AND (a.created_at, a.id) < (%(cursor_at)s, %(cursor_id)s)"
        params["cursor_at"] = cursor_at
        params["cursor_id"] = cursor_id
    sql += "\n ORDER BY a.created_at DESC, a.id DESC\n LIMIT %(limit)s"

    conn = get_connection(user_id)
    cur = conn.cursor()
    try:
        # Totais do RECORTE (todas as páginas), separados da página: um badge
        # de não lidos que só contasse a página mentiria a cada virada.
        cur.execute(
            "SELECT count(*)::int AS total,"
            " count(*) FILTER (WHERE NOT read)::int AS unread_total"
            " FROM price_alerts WHERE user_id = %s",
            (user_id,),
        )
        totals = cast(dict[str, Any], cur.fetchone())
        cur.execute(sql, params)
        rows = cast(list[dict[str, Any]], cur.fetchall())
    finally:
        cur.close()
        conn.close()

    has_more = len(rows) > limit
    page = rows[:limit]
    next_cursor = None
    if has_more and page:
        last = page[-1]
        next_cursor = f"{last['created_at'].isoformat()},{last['id']}"

    total = int(totals["total"]) if totals else 0
    unread_total = int(totals["unread_total"]) if totals else 0

    return {
        "scope": {
            "label": _price_alert_label(len(page), total, limit, unread_total,
                                        has_more),
            "recut_rule": ALERT_RECUT_RULE,
            "ordering": ALERT_ORDERING,
            "ordering_rule": ALERT_ORDERING_RULE,
            "limit": limit,
            "returned": len(page),
            "total": total,
            "unread_total": unread_total,
            "has_more": has_more,
            "next_cursor": next_cursor,
            "threshold_pct": ALERT_THRESHOLD_PCT,
            "threshold_rule": ALERT_THRESHOLD_RULE,
            "structure_missing_label": ALERT_STRUCTURE_MISSING_LABEL,
        },
        "alerts": [_price_alert_item(row) for row in page],
    }


@app.post("/price-alerts/{alert_id}/read", response_model=PriceAlertRead)
def mark_price_alert_read(alert_id: str, user_id: str = Depends(get_current_user_id)):
    """Marca um alerta do titular como lido. Idempotente.

    `404 {"detail": "Alerta não encontrado"}` cobre os dois casos que não se
    distinguem de fora: alerta que não existe e alerta de outro titular (a RLS
    e o `user_id` da consulta fazem a mesma coisa, em duas barreiras).

    Chamar de novo com o alerta já lido devolve `200`, o mesmo alerta e
    `changed = false`: nenhum efeito novo, nenhum erro. `delivered_at` não é
    tocado -- entrega e leitura são fatos diferentes (db/023 §5.4).
    """
    try:
        canonical_id = str(uuid.UUID(alert_id))
    except (AttributeError, TypeError, ValueError):
        raise HTTPException(status_code=422, detail="Alerta inválido")

    conn = get_connection(user_id)
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT " + ALERT_COLUMNS + ALERT_FROM +
            " WHERE a.id = %s AND a.user_id = %s",
            (canonical_id, user_id),
        )
        row = cast(dict[str, Any] | None, cur.fetchone())
        if row is None:
            raise HTTPException(status_code=404, detail="Alerta não encontrado")
        was_read = bool(row["read"])
        if not was_read:
            # Uma coluna: `read`. Sem `delivered_at`, sem `updated_at` -- marcar
            # leitura não reescreve o registro de entrega.
            cur.execute(
                "UPDATE price_alerts SET read = TRUE WHERE id = %s AND user_id = %s",
                (canonical_id, user_id),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()

    item = _price_alert_item(row)
    item["read"] = True
    return {"alert": item, "changed": not was_read, "read_rule": ALERT_READ_RULE}


# ─── Gasto por mês: série do titular ancorada na última compra (G03, P08 = A) ─
#
# `v_monthly_spend` existe desde db/004 (gasto por mês e por loja) mas nunca foi
# exposta por HTTP -- e ela NÃO serve a esta tela: agrupa por (user, loja, mês),
# então um mês com duas lojas aparece duas vezes e um mês sem compra não aparece
# nenhuma. O Dashboard precisa de uma série contígua por mês, com zero explícito.
#
# FONTE -- `purchase_notes` (camada confiável): `amount_paid` (NUMERIC(12,2)),
# `purchase_date` e `user_id`. Nenhuma linha de `staging_*`, nenhum `line_items`:
# gasto é o que foi pago na nota, não o preço por unidade das linhas (essa rota
# não converte unidade -- ADR-0003 §1 vale para preço, não para gasto).
#
# P08 = A -- o mês final da série é o mês da ÚLTIMA COMPRA do titular
#   (`max(purchase_date)`), NUNCA o mês corrente: uma tela que abre em "outubro"
#   com a última compra em julho mostra um mês vazio e mente sobre o gasto. A
#   âncora e as duas datas do titular (`first_purchase_date`,
#   `last_purchase_date`) vão no payload para o seletor da tela; `end_month`
#   explícito substitui a âncora e o `scope.anchor_source` diz qual dos dois
#   valeu.
#
# SÉRIE CONTÍGUA -- `generate_series` cobre TODOS os meses do intervalo. Mês sem
#   compra sai com `amount_paid = "0.00"` e `note_count = 0`: zero é medição
#   dentro do intervalo, não ausência. Mês fora do intervalo não existe na série
#   (recorte é o intervalo, não o histórico inteiro).
#
# P02 -- gasto não é economia. `amount_paid` somado é o que saiu do bolso; esta
#   rota não deriva economia média, desconto, percentual nem "quanto daria para
#   economizar". O texto de `spend_rule` declara isso no próprio corpo.
#
# VALORES -- `Decimal` no fio (string JSON), como gravados: `10.10 + 20.25` é
#   `30.35`, nunca `30.349999...`. Nenhuma conversão de unidade, nenhuma
#   normalização de moeda.

SPEND_DEFAULT_MONTHS = 6
SPEND_MAX_MONTHS = 24

SPEND_RECUT_RULE = (
    "P08 = A: recorte proprio e rotulado -- apenas as compras do titular "
    "autenticado (`purchase_notes.user_id`), sem herdar filtro de produto, loja, "
    "categoria ou janela de preco de outra tela; nao existe agregado global"
)

SPEND_ANCHOR_RULE = (
    "P08 = A: o mes final da serie e o mes da ULTIMA compra do titular "
    "(max(purchase_date)) -- nunca o mes corrente; `end_month` explicito "
    "substitui a ancora e `anchor_source` diz qual dos dois valeu"
)

SPEND_ORDERING = "month ASC"

SPEND_ORDERING_RULE = (
    "do mes mais antigo para o mais recente; a serie e contigua (generate_series) "
    "e todo mes do intervalo aparece, com zero explicito quando nao houve compra"
)

SPEND_CURRENCY_RULE = (
    "valores monetarios como Decimal (string JSON), somados como gravados em "
    "`purchase_notes.amount_paid` (NUMERIC(12,2)); esta rota NAO converte unidade "
    "nem normaliza moeda"
)

SPEND_SPEND_RULE = (
    "P02: `amount_paid` somado e gasto, nao economia -- nenhum indicador de "
    "economia media, desconto ou percentual e derivado deste payload"
)

_SPEND_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


class SpendingMonth(BaseModel):
    """Um mês da série. Mês sem compra existe, com zero explícito."""

    month: str                 # "YYYY-MM"
    month_start: date          # primeiro dia do mês
    month_end: date            # último dia do mês
    amount_paid: Decimal       # soma de `purchase_notes.amount_paid` no mês
    note_count: int            # quantas notas caíram no mês


class SpendingScope(BaseModel):
    """O recorte desta série, declarado no corpo (P08 = A)."""

    label: str
    recut_rule: str
    anchor_rule: str
    # LAST_PURCHASE = âncora derivada de max(purchase_date); END_MONTH = o mês
    # foi pedido explicitamente. None = titular sem compra e sem âncora pedida.
    anchor_source: Literal["LAST_PURCHASE", "END_MONTH"] | None = None
    anchor_month: str | None = None       # "YYYY-MM" da âncora resolvida
    end_month: str | None = None          # eco do parâmetro, quando enviado
    window_months: int                    # tamanho do intervalo pedido
    first_month: str | None = None        # primeiro mês da série devolvida
    last_month: str | None = None         # último mês da série devolvida
    first_purchase_date: date | None = None   # histórico INTEIRO do titular
    last_purchase_date: date | None = None    # histórico INTEIRO do titular
    last_purchase_month: str | None = None
    ordering: Literal["month ASC"]
    ordering_rule: str
    currency_rule: str
    spend_rule: str


class MonthlySpend(BaseModel):
    scope: SpendingScope
    months: list[SpendingMonth]
    total_amount_paid: Decimal          # soma da SÉRIE (não do histórico)
    total_notes: int                    # notas dentro da série


# Uma consulta. As CTEs, na ordem em que a regra se lê:
#   holder   as datas do histórico do titular (min/max), sempre uma linha
#   anchor   o mês final: `end_month` pedido ou o mês da última compra
#   series   generate_series do intervalo -- é daqui que sai o zero explícito
#   spent    o gasto por mês do titular (uma linha por mês COM compra)
#
# `holder` à esquerda do LEFT JOIN: um titular sem compra continua devolvendo
# UMA linha (datas nulas, série vazia) em vez de zero linhas -- "sem compra" e
# "consulta não rodou" passam a ser distinguíveis pela própria resposta.
MONTHLY_SPEND_SQL = """
    WITH holder AS (
        SELECT min(purchase_date) AS first_purchase_date,
               max(purchase_date) AS last_purchase_date
          FROM purchase_notes
         WHERE user_id = %(user_id)s
    ),
    anchor AS (
        SELECT coalesce(%(end_month)s::date,
                        date_trunc('month', h.last_purchase_date)::date) AS month_start
          FROM holder h
    ),
    series AS (
        SELECT gs::date AS month_start
          FROM anchor a
          CROSS JOIN LATERAL generate_series(
                 a.month_start - make_interval(months => (%(months)s::integer - 1)),
                 a.month_start,
                 interval '1 month') AS gs
         WHERE a.month_start IS NOT NULL
    ),
    spent AS (
        SELECT date_trunc('month', n.purchase_date)::date AS month_start,
               sum(n.amount_paid)                        AS amount_paid,
               count(*)::int                             AS note_count
          FROM purchase_notes n
         WHERE n.user_id = %(user_id)s
         GROUP BY 1
    )
    SELECT h.first_purchase_date,
           h.last_purchase_date,
           s.month_start,
           (s.month_start + interval '1 month' - interval '1 day')::date AS month_end,
           coalesce(sp.amount_paid, 0)::numeric(18,2) AS amount_paid,
           coalesce(sp.note_count, 0)::int            AS note_count
      FROM holder h
      LEFT JOIN series s ON TRUE
      LEFT JOIN spent sp ON sp.month_start = s.month_start
     ORDER BY s.month_start
"""


def _parse_spend_month(value: str) -> date:
    """`YYYY-MM` -> primeiro dia do mês. Qualquer outra forma é 422.

    Sem ``date.fromisoformat``: ele aceita `2026-10-01` e devolveria um dia
    arbitrário do mês, o que faria o intervalo começar em outro lugar.
    """
    if not isinstance(value, str) or not _SPEND_MONTH_RE.match(value):
        raise HTTPException(status_code=422, detail="end_month inválido (use YYYY-MM)")
    year, month = value.split("-")
    try:
        # O regex aceita quatro dígitos quaisquer: `0000-12` passava daqui e
        # `date()` estourava ValueError, virando 500 para um erro de entrada.
        return date(int(year), int(month), 1)
    except ValueError:
        raise HTTPException(
            status_code=422, detail="end_month inválido (use YYYY-MM)"
        ) from None


def _month_label(value: date) -> str:
    """`date` -> "YYYY-MM" (o mês como a tela escreve)."""
    return f"{value.year:04d}-{value.month:02d}"


def _spending_label(first_month: str | None, last_month: str | None,
                    anchor_source: str | None, zero_months: int) -> str:
    """Rótulo do recorte (P08): qual intervalo, qual âncora e quantos zeros."""
    if first_month is None or last_month is None:
        return ("gasto por mês — recorte próprio do titular: sem compra registrada, "
                "série vazia (nenhum mês é inventado)")
    base = f"gasto por mês — recorte próprio do titular: {first_month} a {last_month}"
    if anchor_source == "END_MONTH":
        base += f", âncora no mês pedido em end_month ({last_month})"
    else:
        base += f", âncora na última compra ({last_month})"
    if zero_months:
        base += f"; {zero_months} mês(es) sem compra na série contam zero"
    else:
        base += "; todo mês da série tem compra"
    return base


@app.get("/spending/monthly", response_model=MonthlySpend)
def get_monthly_spend(
    user_id: str = Depends(get_current_user_id),
    months: int = Query(SPEND_DEFAULT_MONTHS, ge=1, le=SPEND_MAX_MONTHS),
    end_month: str | None = None,
):
    """Gasto do titular por mês, com o mês final ancorado na última compra.

    A série é contígua: `months` meses terminando em `end_month` ou, sem ele,
    no mês da **última compra** do titular — nunca no mês corrente (P08 = A).
    Mês sem compra vem com `amount_paid = "0.00"` e `note_count = 0`: zero
    explícito dentro do intervalo, não ausência.

    `scope.first_purchase_date`/`last_purchase_date` são do histórico inteiro do
    titular (fora do intervalo também), para a tela ancorar o seletor. Os valores
    são `Decimal` somados como gravados e esta rota não converte unidade nem
    deriva indicador de economia (P02).
    """
    anchor_start = _parse_spend_month(end_month) if end_month is not None else None
    params = {
        "user_id": user_id,
        "months": months,
        "end_month": anchor_start,
    }

    conn = get_connection(user_id)
    cur = conn.cursor()
    try:
        cur.execute(MONTHLY_SPEND_SQL, params)
        rows = cast(list[dict[str, Any]], cur.fetchall())
    finally:
        cur.close()
        conn.close()

    if not rows:
        # `holder` tem agregado sem GROUP BY: uma linha, sempre. Zero linhas aqui
        # é banco fora do contrato, não "sem compra".
        raise HTTPException(status_code=503, detail="Gasto indisponível")

    first_purchase: date | None = rows[0]["first_purchase_date"]
    last_purchase: date | None = rows[0]["last_purchase_date"]
    filled = [row for row in rows if row["month_start"] is not None]

    series = [
        {
            "month": _month_label(row["month_start"]),
            "month_start": row["month_start"],
            "month_end": row["month_end"],
            "amount_paid": row["amount_paid"],
            "note_count": int(row["note_count"]),
        }
        for row in filled
    ]

    total_amount = sum((row["amount_paid"] for row in filled), Decimal("0.00"))
    total_notes = sum(int(row["note_count"]) for row in filled)
    zero_months = sum(1 for row in filled if int(row["note_count"]) == 0)

    if anchor_start is not None:
        anchor_source: str | None = "END_MONTH"
        anchor_month = _month_label(anchor_start)
    elif last_purchase is not None:
        anchor_source = "LAST_PURCHASE"
        anchor_month = _month_label(last_purchase)
    else:
        anchor_source = None
        anchor_month = None

    first_month = series[0]["month"] if series else None
    last_month = series[-1]["month"] if series else None

    return {
        "scope": {
            "label": _spending_label(first_month, last_month, anchor_source,
                                     zero_months),
            "recut_rule": SPEND_RECUT_RULE,
            "anchor_rule": SPEND_ANCHOR_RULE,
            "anchor_source": anchor_source,
            "anchor_month": anchor_month,
            "end_month": end_month,
            "window_months": months,
            "first_month": first_month,
            "last_month": last_month,
            "first_purchase_date": first_purchase,
            "last_purchase_date": last_purchase,
            "last_purchase_month": (
                _month_label(last_purchase) if last_purchase is not None else None
            ),
            "ordering": SPEND_ORDERING,
            "ordering_rule": SPEND_ORDERING_RULE,
            "currency_rule": SPEND_CURRENCY_RULE,
            "spend_rule": SPEND_SPEND_RULE,
        },
        "months": series,
        "total_amount_paid": total_amount,
        "total_notes": total_notes,
    }




# ─── Movimentação de preço por produto/loja na janela (P06 = A, P08 = A) ─────
#
# O QUE ESTA ROTA É
#
#   O bloco de variação do Dashboard: para cada par (produto, loja, unidade) do
#   titular, a ÚLTIMA observação dentro da janela e a variação exata contra a
#   observação anterior do MESMO par e da MESMA unidade.
#
#   O SQL já existia: `v_price_movements` (db/023) dá, por observação, a anterior
#   do mesmo par, `gap_days`, `var_pct` e `samples_30d`, sem CURRENT_DATE.
#   Faltava a rota. Ela NÃO reescreve a variação em SQL próprio: lê a view (uma
#   verdade sobre o par) e compõe a resposta -- duas contas da mesma variação é
#   o defeito que a D10 eliminou no G10.
#
# P06 = A -- o limiar em UM lugar só
#
#   A faixa de estabilidade é ±10% INCLUSIVO e é da TELA. A rota não publica
#   queda/alta/estável (a view tem `movement_class`, e ela NÃO sai daqui):
#   entrega `var_pct` exato (2 casas, Decimal no fio -- -10.00 continua -10.00,
#   nunca -9.999999) e `samples`, e declara o limiar em
#   `scope.threshold_pct`/`scope.threshold_rule`. Duas superfícies decidindo a
#   classe do movimento divergem em silêncio na primeira mudança de limiar.
#
# P01/P02 -- variação é comparação, não "oportunidade"
#
#   Nenhum campo aqui diz economia, desconto ou oportunidade: preço, unidade,
#   as duas datas e a variação numérica exata.
#
# UNIDADES (ADR-0003 §1, a mesma regra de MIXED_UNITS do G07)
#
#   A linha é por (produto, loja, base_unit): G e ML NUNCA entram no mesmo item.
#   Um par observado em duas unidades na janela aparece em DUAS linhas, cada uma
#   com o seu preço e a sua variação; `pair_unit_count` > 1 avisa que aquele par
#   tem mais de uma unidade na janela, para a tela não somar nem tirar média.
#
# JANELA ANCORADA NO DADO
#
#   janela = [as_of - (window_days - 1), as_of], inclusiva nas duas pontas (a
#   mesma aritmética de `price_window`/db/016). `as_of` ausente = a última
#   observação do titular, nunca CURRENT_DATE: ancorar em hoje esvaziaria o
#   histórico inteiro. A janela seleciona o par pela ÚLTIMA observação dentro
#   dela, e `samples` conta as observações do par/unidade DENTRO dessa janela --
#   não o `samples_30d` fixo da view, que não aceita janela parametrizada.
#
#   `var_pct` é a variação contra a observação ANTERIOR do par, em qualquer
#   data: `gap_days` e `previous_observed_at` dizem a distância, e a tela decide
#   se aquilo é variação "da janela". Sem par anterior, `var_pct`,
#   `previous_price` e `gap_days` vêm nulos -- nunca 0, que afirmaria que o
#   preço não mudou.
#
# O QUE ESTA ROTA NÃO FAZ
#
#   * Não classifica o movimento nem publica o limiar aplicado (P06 é da tela).
#   * Não agrega unidades, lojas ou produtos: uma linha por par/unidade.
#   * Não herda filtro de outra tela: não aceita q/category_id/page (P08).
#   * Não lê preço de outro titular: `user_id` é parâmetro do SQL e a conexão
#     `hs_app` tem RLS por `app.user_id` como segunda barreira.

MOVEMENTS_DEFAULT_LIMIT = 50
MOVEMENTS_MAX_LIMIT = 200
MOVEMENTS_THRESHOLD_PCT = Decimal("10")

MOVEMENTS_THRESHOLD_RULE = (
    "P06 = A: a faixa de estabilidade e +-10% INCLUSIVO e ela e da TELA -- esta "
    "rota nao classifica o movimento nem publica queda/alta/estavel; entrega "
    "`var_pct` exato (2 casas decimais, Decimal no fio, sem float) e `samples`"
)

MOVEMENTS_RECUT_RULE = (
    "P08 = A: bloco com recorte proprio e rotulado -- apenas as observacoes do "
    "titular autenticado, sem herdar filtro de produto, loja, categoria ou "
    "janela de outra tela"
)

MOVEMENTS_WINDOW_RULE = (
    "janela = [as_of - (window_days - 1), as_of], inclusiva nas duas pontas; a "
    "janela seleciona o par pela ULTIMA observacao dentro dela; as_of ausente = "
    "a ultima observacao do titular, nunca CURRENT_DATE"
)

MOVEMENTS_COMPARISON_RULE = (
    "var_pct e a variacao exata da ultima observacao do par (produto, loja, "
    "base_unit) contra a observacao ANTERIOR do MESMO par e da MESMA unidade, "
    "em qualquer data; gap_days e a distancia entre as duas e "
    "previous_observed_at e a data da anterior. Sem observacao anterior, "
    "var_pct/previous_price/gap_days sao nulos (nunca 0) e `state` diz por que"
)

MOVEMENTS_MIXED_UNITS_RULE = (
    "unidade heterogenea nunca e agregada no mesmo item (mesma regra de "
    "MIXED_UNITS do G07): a linha e por (produto, loja, base_unit), e um par com "
    "G e ML na janela aparece em DUAS linhas, cada uma com seu preco e sua "
    "variacao; `pair_unit_count` > 1 avisa que o par tem mais de uma unidade na "
    "janela -- nenhuma media, soma ou comparacao entre unidades e publicada"
)

MOVEMENTS_ORDERING = (
    "observed_at DESC, product_name ASC, store_name ASC, base_unit ASC, "
    "product_id ASC, store_id ASC"
)

MOVEMENTS_ORDERING_RULE = (
    "observacao mais recente primeiro; o desempate vai do rotulo ao id "
    "(product_name, store_name, base_unit, product_id, store_id) -- chave total, "
    "porque (produto, loja, base_unit) e unico nesta resposta; duas chamadas "
    "devolvem a mesma ordem"
)

MOVEMENTS_NO_PAIR_LABEL = (
    "primeira observacao deste par na base: nao existe preco anterior para "
    "comparar (var_pct nulo, nunca 0)"
)

MOVEMENTS_NO_BASE_LABEL = "sem observacao de preco na janela"

MOVEMENTS_NO_VARIATION_BASE_LABEL = (
    "o par tem observacao anterior, mas ela nao permite calcular variacao "
    "(preco anterior igual a zero): var_pct nulo, nunca 0"
)


class PriceMovementItem(BaseModel):
    """Uma linha por par (produto, loja, base_unit), com a variação exata."""

    product_id: UUID
    product_name: str
    store_id: UUID
    store_name: str
    base_unit: Literal["UN", "G", "ML"]     # a unidade do preço desta linha
    price: Decimal                          # base_price da última observação
    observed_at: date                       # data da última observação na janela
    previous_price: Decimal | None = None   # a observação anterior do mesmo par
    previous_observed_at: date | None = None
    # Exato, Decimal no fio: -10.00 é -10.00 (P06). Nulo quando não há par.
    var_pct: Decimal | None = None
    samples: int                            # observações do par/unidade na janela
    gap_days: int | None = None             # dias entre as duas observações
    # > 1 = este par tem mais de uma unidade na janela (nada é agregado).
    pair_unit_count: int
    # COMPARED = há var_pct; NO_PREVIOUS = primeira observação do par;
    # NO_VARIATION_BASE = há anterior, mas ela não permite calcular (preço 0).
    state: Literal["COMPARED", "NO_PREVIOUS", "NO_VARIATION_BASE"]


class PriceMovementScope(BaseModel):
    """O recorte desta resposta, declarado no corpo -- nunca implícito (P08)."""

    label: str
    recut_rule: str
    window_days: int
    as_of: date | None = None               # âncora da janela (nunca CURRENT_DATE)
    window_start: date | None = None        # primeira data da janela (inclusive)
    window_end: date | None = None          # última data da janela (inclusive)
    window_rule: str
    comparison_rule: str
    ordering: Literal[
        "observed_at DESC, product_name ASC, store_name ASC, base_unit ASC, "
        "product_id ASC, store_id ASC"
    ]
    ordering_rule: str
    limit: int
    returned: int
    total: int                              # pares no recorte (todas as páginas)
    has_more: bool
    threshold_pct: Decimal                  # P06: ±10 inclusivo
    threshold_rule: str
    mixed_units_rule: str
    mixed_unit_pairs: int                   # pares (produto, loja) com > 1 unidade
    no_pair_label: str
    no_variation_base_label: str
    no_base_label: str


class PriceMovements(BaseModel):
    scope: PriceMovementScope
    movements: list[PriceMovementItem]


# As CTEs, na ordem em que a regra se lê:
#   anchor    a âncora: `as_of` pedido ou a última observação do titular
#   windowed  as observações do titular DENTRO da janela (todas, de todos os
#             pares) -- é daqui que saem tanto as amostras quanto as unidades
#   counted   `samples` = nº de observações do par/unidade na janela. Vem de
#             window function porque `count(DISTINCT ...) OVER (...)` não existe
#             no PostgreSQL: a contagem de unidades precisa da CTE `units`
#   units     `pair_unit_count` = unidades distintas do par (produto, loja) na
#             janela -- o aviso de unidade heterogênea, sem agregar nada
#   latest    a ÚLTIMA observação de cada par/unidade dentro da janela
#
# A definição do recorte fica em UM lugar (`MOVEMENTS_CTES`), consumida pelas
# duas consultas: a página (`MOVEMENTS_SQL`) e os totais do recorte inteiro
# (`MOVEMENTS_TOTALS_SQL`). Um segundo SELECT escrito à mão divergiria na
# primeira alteração -- o precedente é `ALERT_COLUMNS`.
MOVEMENTS_CTES = """
    WITH anchor AS (
        SELECT coalesce(%(as_of)s::date, max(ref_date)) AS as_of
          FROM price_refs
         WHERE user_id = %(user_id)s
    ),
    windowed AS (
        SELECT m.product_id, m.store_id, m.base_unit, m.price_ref_id,
               m.ref_date, m.base_price, m.prev_date, m.prev_price,
               m.gap_days, m.var_pct
          FROM v_price_movements m
         CROSS JOIN anchor a
         WHERE m.user_id = %(user_id)s
           AND a.as_of IS NOT NULL
           AND m.ref_date BETWEEN a.as_of - (%(window_days)s::integer - 1)
                              AND a.as_of
    ),
    counted AS (
        SELECT w.*,
               count(*) OVER (PARTITION BY w.product_id, w.store_id, w.base_unit)
                                                            AS samples
          FROM windowed w
    ),
    units AS (
        SELECT product_id, store_id, count(DISTINCT base_unit)::int
                                                    AS pair_unit_count
          FROM windowed
         GROUP BY product_id, store_id
    ),
    latest AS (
        SELECT DISTINCT ON (c.product_id, c.store_id, c.base_unit) c.*
          FROM counted c
         ORDER BY c.product_id, c.store_id, c.base_unit,
                  c.ref_date DESC, c.price_ref_id DESC
    )
"""

MOVEMENTS_SQL = MOVEMENTS_CTES + """
    SELECT l.product_id, p.name AS product_name,
           l.store_id, COALESCE(s.trade_name, s.name) AS store_name,
           l.base_unit, l.base_price AS price, l.ref_date AS observed_at,
           l.prev_date AS previous_observed_at, l.prev_price AS previous_price,
           l.var_pct, l.samples, l.gap_days, u.pair_unit_count
      FROM latest l
      JOIN products p ON p.id = l.product_id
      JOIN stores   s ON s.id = l.store_id
      JOIN units    u ON u.product_id = l.product_id
                     AND u.store_id   = l.store_id
     ORDER BY l.ref_date DESC, p.name ASC, store_name ASC, l.base_unit ASC,
              l.product_id ASC, l.store_id ASC
     LIMIT %(limit)s
"""

MOVEMENTS_TOTALS_SQL = MOVEMENTS_CTES + """
    SELECT (SELECT count(*)::int FROM latest)                   AS total,
           (SELECT count(*)::int FROM units
             WHERE pair_unit_count > 1)                         AS mixed_unit_pairs,
           (SELECT as_of FROM anchor)                           AS as_of
"""


def _price_movement_item(row: dict[str, Any]) -> dict[str, Any]:
    """Linha do banco -> movimento no fio. Nada é recalculado aqui.

    A variação é a da view (db/023), não uma segunda conta: se `var_pct` é nulo
    a linha continua sendo devolvida -- o par existe, o que não existe é base de
    comparação, e `state` diz qual dos dois casos é.
    """
    if row["var_pct"] is not None:
        state = "COMPARED"
    elif row["previous_observed_at"] is not None:
        state = "NO_VARIATION_BASE"
    else:
        state = "NO_PREVIOUS"
    return {
        "product_id": row["product_id"],
        "product_name": row["product_name"],
        "store_id": row["store_id"],
        "store_name": row["store_name"],
        "base_unit": row["base_unit"],
        "price": row["price"],
        "observed_at": row["observed_at"],
        "previous_price": row["previous_price"],
        "previous_observed_at": row["previous_observed_at"],
        "var_pct": row["var_pct"],
        "samples": int(row["samples"]),
        "gap_days": row["gap_days"],
        "pair_unit_count": int(row["pair_unit_count"]),
        "state": state,
    }


def _price_movement_label(returned: int, total: int, limit: int, window_days: int,
                          as_of: date | None, mixed_unit_pairs: int) -> str:
    """Rótulo do recorte (P08): o que está sendo listado, com que janela e âncora."""
    if as_of is None:
        return (f"movimentação de preço — recorte próprio do titular: sem "
                f"observação na janela de {window_days} dias")
    page = f"{returned} de {total} par(es) produto/loja/unidade"
    page += ", há mais" if returned < total else ", fim da lista"
    mixed = (f"{mixed_unit_pairs} par(es) com mais de uma unidade"
             if mixed_unit_pairs else "nenhum par com unidade mista")
    return (f"movimentação de preço — recorte próprio do titular: janela de "
            f"{window_days} dias encerrada em {as_of}; {page} (limite {limit}); "
            f"{mixed}; observação mais recente primeiro")


@app.get("/price-movements", response_model=PriceMovements)
def list_price_movements(
    user_id: str = Depends(get_current_user_id),
    window_days: int = Query(PRICE_WINDOW_DEFAULT_DAYS, ge=1, le=PRICE_WINDOW_MAX_DAYS),
    as_of: date | None = Query(None),
    limit: int = Query(MOVEMENTS_DEFAULT_LIMIT, ge=1, le=MOVEMENTS_MAX_LIMIT),
):
    """Movimentação de preço por par (produto, loja, unidade) na janela.

    Uma linha por par/unidade: a última observação dentro da janela
    (`price`, `base_unit`, `observed_at`, `samples`) e a variação exata contra a
    observação anterior do mesmo par (`previous_price`, `previous_observed_at`,
    `var_pct`, `gap_days`). Unidades heterogêneas nunca entram no mesmo item:
    um par com G e ML vem em duas linhas e `pair_unit_count` avisa (G07).

    `window_days` é a janela que TERMINA em `as_of`, inclusive nas duas pontas;
    `as_of` ausente = a última observação do titular, nunca `CURRENT_DATE`.

    Ordem determinística `observed_at DESC, product_name, store_name, base_unit,
    product_id, store_id` com `limit` (1..200, padrão 50). `scope` declara o
    recorte (P08), o limiar ±10% inclusive (P06) e os totais do recorte inteiro.
    """
    params: dict[str, Any] = {
        "user_id": user_id,
        "window_days": window_days,
        "as_of": as_of,
        "limit": limit,
    }

    conn = get_connection(user_id)
    cur = conn.cursor()
    try:
        # Totais do RECORTE antes da página: `has_more` e o rótulo não podem
        # depender de quantas linhas couberam no limite.
        cur.execute(MOVEMENTS_TOTALS_SQL, params)
        totals = cast(dict[str, Any] | None, cur.fetchone())
        cur.execute(MOVEMENTS_SQL, params)
        rows = cast(list[dict[str, Any]], cur.fetchall())
    finally:
        cur.close()
        conn.close()

    if totals is None:
        # A consulta de totais tem agregados sem GROUP BY: uma linha, sempre.
        # Um resultado vazio aqui é banco fora do contrato, não "sem movimento".
        raise HTTPException(status_code=503, detail="Movimentação indisponível")

    anchor = totals["as_of"]
    total = int(totals["total"])
    mixed_unit_pairs = int(totals["mixed_unit_pairs"])
    movements = [_price_movement_item(row) for row in rows]

    return {
        "scope": {
            "label": _price_movement_label(len(movements), total, limit,
                                           window_days, anchor, mixed_unit_pairs),
            "recut_rule": MOVEMENTS_RECUT_RULE,
            "window_days": window_days,
            "as_of": anchor,
            "window_start": (
                anchor - timedelta(days=window_days - 1) if anchor is not None else None
            ),
            "window_end": anchor,
            "window_rule": MOVEMENTS_WINDOW_RULE,
            "comparison_rule": MOVEMENTS_COMPARISON_RULE,
            "ordering": MOVEMENTS_ORDERING,
            "ordering_rule": MOVEMENTS_ORDERING_RULE,
            "limit": limit,
            "returned": len(movements),
            "total": total,
            "has_more": len(movements) < total,
            "threshold_pct": MOVEMENTS_THRESHOLD_PCT,
            "threshold_rule": MOVEMENTS_THRESHOLD_RULE,
            "mixed_units_rule": MOVEMENTS_MIXED_UNITS_RULE,
            "mixed_unit_pairs": mixed_unit_pairs,
            "no_pair_label": MOVEMENTS_NO_PAIR_LABEL,
            "no_variation_base_label": MOVEMENTS_NO_VARIATION_BASE_LABEL,
            "no_base_label": MOVEMENTS_NO_BASE_LABEL,
        },
        "movements": movements,
    }


# ─── Resumo de mercado do recorte (TASK-FE-MKT / P02, P04 = A, P08 = A) ──────
#
# O QUE ESTA ROTA É
#
#   O CONTEXTO AGREGADO do dashboard: "no meu recorte de lojas e nesta janela,
#   quantas lojas e quantos produtos têm preço, e qual é o preço mediano/mínimo
#   do produto quando a base é comparável". Ela é CONTEXTO, não indicador: não
#   existe campo de economia, de desconto, de "você economizou" nem percentual
#   derivado (P02). Um resumo de mercado que virasse número de economia seria a
#   mesma ficção com outro nome.
#
#   Ela NÃO é o texto de limite do G11 (`GET /coverage`): lá a pergunta é
#   "quanto do recorte tem preço" com denominador (in_scope) e percentual
#   proibido; aqui a cobertura é só o denominador do próprio agregado (quantas
#   lojas e produtos sustentam os números de preço) e vem em BLOCO SEPARADO
#   (`coverage`), nunca misturada com o preço. Duas perguntas, dois blocos.
#
# RECORTE (P08 = A) -- rotulado no corpo, nunca implícito
#
#   lojas     as de `store_ids` (repetido: ?store_ids=a&store_ids=b), inclusive
#             as que não têm observação -- 404 se alguma não existir no
#             cadastro; ou, sem `store_ids`, todas as lojas em que o titular tem
#             observação de preço em QUALQUER data.
#   janela    [as_of - (window_days - 1), as_of], inclusiva nas duas pontas.
#             `as_of` ausente = a última observação do titular NO RECORTE,
#             nunca CURRENT_DATE: ancorar em hoje esvaziaria todo histórico.
#
# PREÇO -- P04 = A, a média simples do mesmo produto/unidade
#
#   A linha é por (produto, base_unit) e o preço de cada loja é a ÚLTIMA
#   observação dela DENTRO da janela -- uma observação por loja, sem peso por
#   recência nem por número de amostras (`samples` é informado, não pondera).
#   `median_price` é a mediana das últimas observações das lojas naquele
#   produto/unidade (média aritmética exata dos dois valores centrais quando o
#   número de lojas é par, em NUMERIC -- não em float) e `min_price` é o menor
#   deles. Nenhuma média entre unidades diferentes: `base_unit` é chave da
#   linha, então G e ML nunca entram no mesmo cálculo.
#
#   Comparável = a linha tem >= 2 lojas com observação na janela E o produto tem
#   UMA única `base_unit` na janela (`state = COMPARABLE`). Fora disso
#   `median_price`/`min_price` são NULOS, nunca 0:
#     SINGLE_STORE_OBSERVATION  só uma loja observou aquela unidade: não existe
#                               comparação entre lojas para resumir;
#     MIXED_UNITS               o produto aparece com mais de uma unidade na
#                               janela (G e ML, por exemplo): a base não é uma
#                               só, então nenhum preço mediano/mínimo é
#                               publicado -- a ausência é o dado.
#   As observações individuais continuam na linha (`stores[]`), porque a tela
#   precisa poder mostrar o fato mesmo quando o agregado não existe.
#
# O QUE ESTA ROTA NÃO FAZ
#
#   * Não publica economia, desconto, percentual nem "ranking de loja por
#     índice" (P02). O `price_index` de `v_market_summary` (db/023) NÃO é
#     reusado: ele fixa frescor em 90 dias, ignora `base_unit` (normaliza
#     `base_price` de unidades diferentes contra o mesmo mínimo) e não aceita
#     janela nem recorte de lojas -- os três pontos que P04 e P08 proíbem.
#   * Não herda filtro de outra tela: não aceita q/category_id/page (P08).
#   * Não lê preço de outro titular: `user_id` é parâmetro do SQL e a conexão
#     `hs_app` tem RLS por `app.user_id` como segunda barreira.
#   * Não cria/atualiza nada: leitura pura, sem migração.

MARKET_DEFAULT_LIMIT = 50
MARKET_MAX_LIMIT = 200

MARKET_RECUT_RULE = (
    "P08 = A: bloco com recorte proprio e rotulado -- apenas as observacoes do "
    "titular autenticado, sem herdar filtro de produto, loja, categoria ou "
    "janela de outra tela"
)

MARKET_WINDOW_RULE = (
    "janela = [as_of - (window_days - 1), as_of], inclusiva nas duas pontas; a "
    "janela seleciona, por loja, a ULTIMA observacao dentro dela; as_of ausente "
    "= a ultima observacao do titular NO RECORTE, nunca CURRENT_DATE"
)

MARKET_STORES_RULE = (
    "lojas do recorte: as de store_ids (inclusive as que nao tem observacao) ou, "
    "sem store_ids, todas as lojas em que o titular tem observacao de preco em "
    "QUALQUER data"
)

MARKET_PRODUCTS_RULE = (
    "produtos do recorte: os que tem ao menos uma observacao de preco do titular "
    "nas lojas do recorte DENTRO da janela -- o catalogo global nao e denominador"
)

MARKET_AGGREGATE_RULE = (
    "P04 = A: a linha e por (produto, base_unit) e cada loja contribui com UMA "
    "observacao (a ultima dentro da janela); `median_price` e a mediana dessas "
    "observacoes (media aritmetica exata dos dois centrais quando o numero de "
    "lojas e par, em NUMERIC -- sem float) e `min_price` o menor deles. Media "
    "simples: sem peso por recencia e sem peso por numero de amostras. Preco "
    "mediano/minimo so onde a base e comparavel (>= 2 lojas e uma unica "
    "base_unit para o produto na janela)"
)

MARKET_MIXED_UNITS_RULE = (
    "unidade heterogenea nunca e agregada (mesma regra de MIXED_UNITS do G07): "
    "`base_unit` e chave da linha, e um produto com G e ML na janela vem em "
    "DUAS linhas, cada uma com as lojas daquela unidade; como a base do produto "
    "deixa de ser uma so, `median_price`/`min_price` sao nulos nas duas "
    "(state = MIXED_UNITS) -- a ausencia nao vira zero nem media entre unidades"
)

MARKET_ORDERING = (
    "state (COMPARABLE, SINGLE_STORE_OBSERVATION, MIXED_UNITS), product_name "
    "ASC, base_unit ASC, product_id ASC"
)

MARKET_ORDERING_RULE = (
    "linhas comparaveis primeiro; o desempate vai do rotulo ao id (product_name, "
    "base_unit, product_id) -- chave total, porque (produto, base_unit) e unico "
    "nesta resposta; `base_unit` compara como TEXTO (G, ML, UN), nao pela ordem "
    "do enum do banco; `limit` corta a cauda e `total` conta o recorte inteiro, "
    "entao duas chamadas devolvem a mesma ordem"
)

MARKET_COVERAGE_RULE = (
    "cobertura DESTE bloco de resumo: contadores das observacoes do recorte na "
    "janela, o denominador do agregado de preco -- NAO e o bloco GET /coverage "
    "(G11, que tem recorte proprio e compara covered x in_scope) nem e "
    "indicador de economia/percentual (P02); cobertura e preco vivem em blocos "
    "separados porque respondem perguntas diferentes"
)

MARKET_NO_COMPARABLE_LABEL = (
    "uma unica loja com preco nesta unidade na janela: nao existe comparacao "
    "entre lojas para resumir, entao `median_price`/`min_price` sao nulos (a "
    "ausencia nao e zero)"
)

MARKET_MIXED_UNITS_LABEL = (
    "produto com mais de uma unidade-base na janela: nenhum preco mediano ou "
    "minimo e publicado entre unidades diferentes -- cada linha traz as lojas e "
    "os precos da SUA unidade"
)

MARKET_NO_BASE_LABEL = "sem observacao de preco na janela para o recorte"


class MarketScope(BaseModel):
    """O recorte desta resposta, declarado no corpo -- nunca implícito (P08)."""

    label: str
    recut_rule: str
    store_mode: Literal["EXPLICIT", "ALL_WITH_OBSERVATIONS"]
    store_ids: list[UUID]                   # recorte resolvido, ecoado
    window_days: int
    as_of: date | None = None               # âncora da janela (nunca CURRENT_DATE)
    window_start: date | None = None        # primeira data da janela (inclusive)
    window_end: date | None = None          # última data da janela (inclusive)
    window_rule: str
    stores_rule: str
    products_rule: str
    aggregate_rule: str                     # P04: média simples, mesma unidade
    mixed_units_rule: str
    mixed_units_label: str
    no_comparable_label: str
    no_base_label: str
    ordering: Literal["state (COMPARABLE, SINGLE_STORE_OBSERVATION, "
                      "MIXED_UNITS), product_name ASC, base_unit ASC, "
                      "product_id ASC"]
    ordering_rule: str
    limit: int
    returned: int
    total: int
    has_more: bool


class MarketCoverage(BaseModel):
    """Cobertura do recorte -- contadores, nunca percentual (P02)."""

    stores_with_observation: int
    products_with_observation: int
    observations_in_window: int
    earliest_observation_date: date | None = None
    latest_observation_date: date | None = None
    coverage_rule: str


class MarketStorePrice(BaseModel):
    """O preço de UMA loja naquela unidade: a última observação na janela."""

    store_id: UUID
    store_name: str
    price: Decimal                          # base_price, na base_unit da linha
    observed_at: date
    samples: int                            # observações da loja na janela


class MarketPrice(BaseModel):
    """Uma linha por (produto, base_unit); agregado só se a base é comparável."""

    product_id: UUID
    product_name: str
    base_unit: Literal["UN", "G", "ML"]
    store_count: int                        # lojas com observação nesta unidade
    # > 1 = o produto tem mais de uma unidade na janela (nada é agregado).
    product_unit_count: int
    state: Literal["COMPARABLE", "SINGLE_STORE_OBSERVATION", "MIXED_UNITS"]
    # Só em COMPARABLE; nulo (nunca 0) quando não há base comparável.
    median_price: Decimal | None = None
    min_price: Decimal | None = None
    stores: list[MarketStorePrice]


class MarketSummary(BaseModel):
    scope: MarketScope
    coverage: MarketCoverage
    prices: list[MarketPrice]


# As CTEs, na ordem em que a regra se lê:
#   scope_stores  as lojas do recorte (explícitas ou o acervo do titular)
#   scoped_obs    as observações do titular nessas lojas, em QUALQUER data
#   anchor        a âncora: `as_of` pedido ou a última observação do recorte
#   windowed      as observações DENTRO da janela -- recorte do agregado
#   latest        a última observação de cada (produto, loja, unidade)
#   counted       amostras da loja na janela (informadas, não ponderam)
#   product_units quantas unidades o produto tem na janela (o aviso MIXED_UNITS)
#   per_unit      contagem de lojas e menor preço por (produto, unidade)
#   ranked        posição de cada loja dentro da unidade, para a mediana
#   median_mid    mediana exata: os centrais (um se ímpar, dois se par) em NUMERIC
#
# Mesmo padrão de `MOVEMENTS_CTES`: a definição do recorte fica em UM lugar
# (`MARKET_CTES`), consumida pelas três consultas -- totais, página e as
# observações por loja da página. Um segundo SELECT escrito à mão divergiria na
# primeira alteração.
MARKET_CTES = """
    WITH scope_stores AS (
        SELECT unnest(%(store_ids)s::uuid[]) AS store_id
         WHERE %(store_ids)s::uuid[] IS NOT NULL
        UNION
        SELECT DISTINCT pr.store_id
          FROM price_refs pr
         WHERE %(store_ids)s::uuid[] IS NULL
           AND pr.user_id = %(user_id)s
    ),
    scoped_obs AS (
        SELECT pr.product_id, pr.store_id, pr.base_unit,
               pr.ref_date, pr.base_price
          FROM price_refs pr
          JOIN scope_stores ss ON ss.store_id = pr.store_id
         WHERE pr.user_id = %(user_id)s
    ),
    anchor AS (
        SELECT coalesce(%(as_of)s::date,
                        (SELECT max(ref_date) FROM scoped_obs)) AS as_of
    ),
    windowed AS (
        SELECT o.product_id, o.store_id, o.base_unit, o.ref_date, o.base_price
          FROM scoped_obs o
          CROSS JOIN anchor a
         WHERE a.as_of IS NOT NULL
           AND o.ref_date BETWEEN a.as_of - (%(window_days)s::integer - 1)
                              AND a.as_of
    ),
    latest AS (
        SELECT DISTINCT ON (w.product_id, w.store_id, w.base_unit)
               w.product_id, w.store_id, w.base_unit, w.ref_date, w.base_price
          FROM windowed w
         ORDER BY w.product_id, w.store_id, w.base_unit,
                  w.ref_date DESC, w.base_price DESC
    ),
    counted AS (
        SELECT c.product_id, c.store_id, c.base_unit, count(*)::int AS samples
          FROM windowed c
         GROUP BY c.product_id, c.store_id, c.base_unit
    ),
    product_units AS (
        SELECT u.product_id,
               count(DISTINCT u.base_unit)::int AS product_unit_count
          FROM windowed u
         GROUP BY u.product_id
    ),
    per_unit AS (
        SELECT l.product_id, l.base_unit,
               count(*)::int     AS store_count,
               min(l.base_price) AS min_price
          FROM latest l
         GROUP BY l.product_id, l.base_unit
    ),
    ranked AS (
        SELECT l.product_id, l.base_unit, l.base_price,
               count(*) OVER w AS n,
               row_number() OVER (w ORDER BY l.base_price, l.store_id) AS rn
          FROM latest l
        WINDOW w AS (PARTITION BY l.product_id, l.base_unit)
    ),
    median_mid AS (
        SELECT r.product_id, r.base_unit,
               round(avg(r.base_price), 8) AS median_price
          FROM ranked r
         WHERE (mod(r.n, 2) = 1 AND r.rn = (r.n + 1) / 2)
            OR (mod(r.n, 2) = 0 AND r.rn IN (r.n / 2, r.n / 2 + 1))
         GROUP BY r.product_id, r.base_unit
    )
"""

MARKET_PRICES_SQL = MARKET_CTES + """
    SELECT u.product_id, p.name AS product_name, u.base_unit,
           u.store_count, pu.product_unit_count,
           u.min_price, m.median_price
      FROM per_unit u
      JOIN products      p  ON p.id = u.product_id
      JOIN product_units pu ON pu.product_id = u.product_id
      LEFT JOIN median_mid m ON m.product_id = u.product_id
                            AND m.base_unit = u.base_unit
     ORDER BY CASE WHEN pu.product_unit_count > 1 THEN 2
                   WHEN u.store_count >= 2          THEN 0
                   ELSE 1 END,
              p.name ASC, u.base_unit::text ASC, u.product_id ASC
     LIMIT %(limit)s
"""

MARKET_STORE_ROWS_SQL = MARKET_CTES + """
    SELECT l.product_id, l.store_id, st.name AS store_name,
           l.base_unit, l.base_price AS price, l.ref_date AS observed_at,
           c.samples
      FROM latest l
      JOIN stores  st ON st.id = l.store_id
      JOIN counted c  ON c.product_id = l.product_id
                     AND c.store_id   = l.store_id
                     AND c.base_unit  = l.base_unit
     WHERE l.product_id = ANY(%(product_ids)s::uuid[])
     ORDER BY l.product_id ASC, l.base_unit::text ASC, l.base_price ASC,
              st.name ASC, l.store_id ASC
"""

MARKET_TOTALS_SQL = MARKET_CTES + """
    SELECT (SELECT as_of FROM anchor)                             AS as_of,
           (SELECT array_agg(store_id::text ORDER BY store_id) FROM scope_stores)
                                                                    AS store_ids,
           (SELECT count(*)::int FROM per_unit)                   AS total,
           (SELECT count(DISTINCT store_id)::int FROM windowed)
                                                AS stores_with_observation,
           (SELECT count(DISTINCT product_id)::int FROM windowed)
                                                AS products_with_observation,
           (SELECT count(*)::int FROM windowed)  AS observations_in_window,
           (SELECT min(ref_date) FROM windowed)  AS earliest_observation_date,
           (SELECT max(ref_date) FROM windowed)  AS latest_observation_date
"""


def _market_price_state(product_unit_count: int, store_count: int) -> str:
    """O estado da base desta linha. A ordem importa: unidade mista vence tudo."""
    if product_unit_count > 1:
        return "MIXED_UNITS"
    if store_count >= 2:
        return "COMPARABLE"
    return "SINGLE_STORE_OBSERVATION"


def _market_store_price(row: dict[str, Any]) -> dict[str, Any]:
    """Uma loja da linha: a última observação dela naquela unidade."""
    return {
        "store_id": row["store_id"],
        "store_name": row["store_name"],
        "price": row["price"],
        "observed_at": row["observed_at"],
        "samples": int(row["samples"]),
    }


def _market_price_row(row: dict[str, Any],
                      stores: list[dict[str, Any]]) -> dict[str, Any]:
    """Linha (produto, unidade) -> o que vai no fio. Nada é recalculado aqui.

    O agregado só é publicado com `state = COMPARABLE`: nas outras duas a
    ausência de base é a resposta, e 0 afirmaria um preço que ninguém observou.
    """
    state = _market_price_state(int(row["product_unit_count"]),
                                int(row["store_count"]))
    comparable = state == "COMPARABLE"
    return {
        "product_id": row["product_id"],
        "product_name": row["product_name"],
        "base_unit": row["base_unit"],
        "store_count": int(row["store_count"]),
        "product_unit_count": int(row["product_unit_count"]),
        "state": state,
        "median_price": row["median_price"] if comparable else None,
        "min_price": row["min_price"] if comparable else None,
        "stores": stores,
    }


def _market_label(store_mode: str, store_count: int, window_days: int,
                  as_of: date | None, returned: int, total: int, limit: int,
                  comparable: int, mixed_units: int) -> str:
    """Rótulo do recorte (P08): o que está resumido, com que janela e âncora."""
    if store_mode == "EXPLICIT":
        base = (f"resumo de mercado — recorte próprio do titular: "
                f"{store_count} loja(s) informada(s)")
    else:
        base = (f"resumo de mercado — recorte próprio do titular: todas as "
                f"{store_count} loja(s) com observação")
    if as_of is None:
        return (f"{base}; sem observação no recorte (janela de "
                f"{window_days} dias)")
    page = f"{returned} de {total} linha(s) produto/unidade"
    page += ", há mais" if returned < total else ", fim da lista"
    return (f"{base}, janela de {window_days} dias encerrada em {as_of}; "
            f"{page} (limite {limit}); {comparable} linha(s) com base "
            f"comparável, {mixed_units} com unidade mista; preço mediano/mínimo "
            f"só onde a base é comparável")


@app.get("/market-summary", response_model=MarketSummary)
def get_market_summary(
    user_id: str = Depends(get_current_user_id),
    window_days: int = Query(PRICE_WINDOW_DEFAULT_DAYS, ge=1, le=PRICE_WINDOW_MAX_DAYS),
    as_of: date | None = Query(None),
    store_ids: list[str] | None = Query(None),
    limit: int = Query(MARKET_DEFAULT_LIMIT, ge=1, le=MARKET_MAX_LIMIT),
):
    """Resumo de mercado do recorte: cobertura + preço mediano/mínimo.

    Uma linha por (produto, base_unit) com a última observação de cada loja
    dentro da janela (`stores[]`), `store_count`, `samples` e o preço
    `median_price`/`min_price` **só quando a base é comparável**: pelo menos duas
    lojas e uma única `base_unit` para o produto na janela. Sem base comparável
    os agregados vêm nulos -- `SINGLE_STORE_OBSERVATION` ou `MIXED_UNITS` --,
    nunca 0 (P04).

    `coverage` é um bloco separado: contadores de lojas/produtos com observação
    no recorte, sem percentual e sem se confundir com `GET /coverage` (G11).

    `window_days` termina em `as_of`, inclusive nas duas pontas; `as_of` ausente
    = a última observação do titular no recorte (nunca `CURRENT_DATE`).
    `store_ids` repetido é o recorte explícito (404 se a loja não existir); sem
    ele, o recorte são as lojas com observação do titular, ecoadas em `scope`.
    """
    # Recorte pedido: UUID válido, sem repetição, ordem preservada.
    requested: list[str] = []
    for raw_id in store_ids or []:
        try:
            canonical = str(uuid.UUID(raw_id))
        except (AttributeError, TypeError, ValueError):
            raise HTTPException(status_code=422, detail="store_ids deve conter UUIDs válidos")
        if canonical not in requested:
            requested.append(canonical)

    params: dict[str, Any] = {
        "user_id": user_id,
        "window_days": window_days,
        "as_of": as_of,
        "store_ids": requested or None,
        "limit": limit,
    }

    conn = get_connection(user_id)
    cur = conn.cursor()
    try:
        if requested:
            # Loja inexistente responde 404 sem revelar nada de terceiro.
            cur.execute("SELECT id FROM stores WHERE id = ANY(%s::uuid[])", (requested,))
            found = {str(row["id"]) for row in cast(list[dict[str, Any]], cur.fetchall())}
            if any(store_id not in found for store_id in requested):
                raise HTTPException(status_code=404, detail="Loja não encontrada")

        # Totais do RECORTE antes da página: `has_more` e o rótulo não podem
        # depender de quantas linhas couberam no limite.
        cur.execute(MARKET_TOTALS_SQL, params)
        totals = cast(dict[str, Any] | None, cur.fetchone())

        cur.execute(MARKET_PRICES_SQL, params)
        rows = cast(list[dict[str, Any]], cur.fetchall())

        # As observações por loja da PÁGINA, em uma consulta só (sem N+1).
        store_rows: list[dict[str, Any]] = []
        page_keys = {(row["product_id"], row["base_unit"]) for row in rows}
        if page_keys:
            cur.execute(MARKET_STORE_ROWS_SQL,
                        {**params, "product_ids": [key[0] for key in page_keys]})
            store_rows = [
                store_row
                for store_row in cast(list[dict[str, Any]], cur.fetchall())
                if (store_row["product_id"], store_row["base_unit"]) in page_keys
            ]
    finally:
        cur.close()
        conn.close()

    if totals is None:
        # A consulta de totais tem agregados sem GROUP BY: uma linha, sempre.
        # Um resultado vazio aqui e banco fora do contrato, nao "sem mercado".
        raise HTTPException(status_code=503, detail="Resumo de mercado indisponível")

    stores_by_key: dict[tuple[Any, str], list[dict[str, Any]]] = {}
    for store_row in store_rows:
        key = (store_row["product_id"], store_row["base_unit"])
        stores_by_key.setdefault(key, []).append(_market_store_price(store_row))

    prices = [
        _market_price_row(row, stores_by_key.get((row["product_id"], row["base_unit"]), []))
        for row in rows
    ]

    anchor = totals["as_of"]
    total = int(totals["total"])
    store_mode = "EXPLICIT" if requested else "ALL_WITH_OBSERVATIONS"
    # O recorte resolvido é ecoado sempre: as lojas pedidas (inclusive as sem
    # observação) ou as que o titular tem observação, vindas da mesma consulta.
    resolved_stores = (
        list(requested) if requested
        else [str(store_id) for store_id in (totals["store_ids"] or [])]
    )

    comparable = sum(1 for item in prices if item["state"] == "COMPARABLE")
    mixed_units = sum(1 for item in prices if item["state"] == "MIXED_UNITS")

    return {
        "scope": {
            "label": _market_label(store_mode, len(resolved_stores), window_days,
                                   anchor, len(prices), total, limit,
                                   comparable, mixed_units),
            "recut_rule": MARKET_RECUT_RULE,
            "store_mode": store_mode,
            "store_ids": resolved_stores,
            "window_days": window_days,
            "as_of": anchor,
            "window_start": (
                anchor - timedelta(days=window_days - 1) if anchor is not None else None
            ),
            "window_end": anchor,
            "window_rule": MARKET_WINDOW_RULE,
            "stores_rule": MARKET_STORES_RULE,
            "products_rule": MARKET_PRODUCTS_RULE,
            "aggregate_rule": MARKET_AGGREGATE_RULE,
            "mixed_units_rule": MARKET_MIXED_UNITS_RULE,
            "mixed_units_label": MARKET_MIXED_UNITS_LABEL,
            "no_comparable_label": MARKET_NO_COMPARABLE_LABEL,
            "no_base_label": MARKET_NO_BASE_LABEL,
            "ordering": MARKET_ORDERING,
            "ordering_rule": MARKET_ORDERING_RULE,
            "limit": limit,
            "returned": len(prices),
            "total": total,
            "has_more": len(prices) < total,
        },
        "coverage": {
            "stores_with_observation": int(totals["stores_with_observation"]),
            "products_with_observation": int(totals["products_with_observation"]),
            "observations_in_window": int(totals["observations_in_window"]),
            "earliest_observation_date": totals["earliest_observation_date"],
            "latest_observation_date": totals["latest_observation_date"],
            "coverage_rule": MARKET_COVERAGE_RULE,
        },
        "prices": prices,
    }

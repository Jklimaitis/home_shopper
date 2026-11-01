"""Marca do produto: rótulo, procedência e opções de filtro (db/026).

A API entrega marca em QUATRO estados no fio (contrato
`docs/api/2026-11-01-product-brand-contract.md` §3.1) e a tela não pode reduzir
isso a "tem marca / não tem":

| `brand` | `brand_origem` | `brand_status` | o que a tela escreve |
|---|---|---|---|
| valor | `derivado` / `informado` | `com_marca` | a própria marca, em pill neutra |
| valor | nulo | nulo | a própria marca (legado: procedência não registrada) |
| nulo | nulo | `sem_marca` | **"sem marca"** — DECISÃO registrada |
| nulo | nulo | `pendente` | **"marca a avaliar"** — ainda não avaliado |
| nulo | nulo | nulo | **"marca não registrada"** — nem marca, nem decisão |

Duas regras duras desta camada:

* célula de marca nunca fica vazia e nunca vira "—": "sem marca" é uma decisão
  do catálogo (hortifrúti, corte, granel), não uma lacuna; "marca não
  registrada" diz apenas que o catálogo não registrou nada e não afirma nada
  sobre o produto;
* `brand_origem = 'informado'` não ganha selo visual (regra 4 do card): uma
  decisão por produto que prevalece sobre o dicionário não muda o que a pessoa
  precisa ler — só mudaria o ruído.

`GET /products` manda `brand_status` por produto. As linhas da Tela 3
(`GET /stores/{id}/products`) e o produto da Tela 2 (`GET /products/{id}/prices`)
NÃO mandam: para essas, o status é cruzado no servidor com a lista de produtos
decididos (`status_by_product_id`), e — se a leitura dessa lista falhar — a
linha cai em "marca não registrada" em vez de afirmar uma decisão que não foi
lida.
"""
from __future__ import annotations

from . import api_client

SEM_MARCA = "sem_marca"
PENDENTE = "pendente"
COM_MARCA = "com_marca"

STATUSES = (COM_MARCA, SEM_MARCA, PENDENTE)
"""Vocabulário fechado de `brand_status`; fora dele a tela não inventa rótulo."""

SEM_MARCA_LABEL = "sem marca"
PENDENTE_LABEL = "marca a avaliar"
DESCONHECIDA_LABEL = "marca não registrada"

BRAND_CLASS = "badge badge--store"
"""Marca existente: pill neutra do DS (`badge--store`), o mesmo tag de loja."""

SEM_MARCA_CLASS = "t-caption t-steel"
"""Decisão sem marca: texto discreto, sem pill — não é um valor de marca."""

PENDENTE_CLASS = "badge badge--warning"
"""Não avaliado: `badge--warning` — o DS já usa esse badge para "revisar".

Não é `badge--attention`: branco sobre `--color-attention` (#f2a918) mede 2,01:1
e reprova WCAG AA (4,5:1) no tamanho de caption, que é o defeito do próprio DS
registrado no README. `--color-warning` com tinta `ink-deep` mede 10,66:1."""

DESCONHECIDA_CLASS = "t-caption t-steel"

SEM_MARCA_NOTE = "decisão registrada: produto sem fabricante (hortifrúti, corte, granel)"
PENDENTE_NOTE = "ainda não avaliado pela carga de marca"
DESCONHECIDA_NOTE = "o catálogo não registrou marca nem decisão para este produto"

STATUS_PAGE_SIZE = 200
"""Teto de `limit` de `GET /products` (contrato §3.1)."""

STATUS_MAX_PAGES = 5
"""Teto de páginas ao cruzar status. 5 × 200 cobre o catálogo medido (384
produtos) com folga; se o teto for atingido, o cruzamento fica incompleto e as
linhas não cruzadas caem em "marca não registrada" — nunca numa decisão
adivinhada."""


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def label(
    brand: object,
    status: object = None,
    *,
    origem: object = None,
    decided_sem_marca: bool = False,
) -> dict:
    """Rótulo de exibição da marca de UM produto. Nunca vazio, nunca "—"."""
    name = _text(brand)
    state = _text(status)
    origin = _text(origem)
    if name:
        # Marca presente vence o status: se o fio trouxer os dois incoerentes
        # (a constraint `ck_products_brand_coerente` impede), o texto é o dado.
        return {
            "kind": "brand",
            "text": name,
            "cls": BRAND_CLASS,
            "note": "",
            "present": True,
            "sem_marca": False,
            "pendente": False,
            "status": state,
            "origem": origin,
        }
    if state == SEM_MARCA or (not state and decided_sem_marca):
        return {
            "kind": "sem_marca",
            "text": SEM_MARCA_LABEL,
            "cls": SEM_MARCA_CLASS,
            "note": SEM_MARCA_NOTE,
            "present": False,
            "sem_marca": True,
            "pendente": False,
            "status": SEM_MARCA,
            "origem": origin,
        }
    if state == PENDENTE:
        return {
            "kind": "pendente",
            "text": PENDENTE_LABEL,
            "cls": PENDENTE_CLASS,
            "note": PENDENTE_NOTE,
            "present": False,
            "sem_marca": False,
            "pendente": True,
            "status": PENDENTE,
            "origem": origin,
        }
    return {
        "kind": "desconhecida",
        "text": DESCONHECIDA_LABEL,
        "cls": DESCONHECIDA_CLASS,
        "note": DESCONHECIDA_NOTE,
        "present": False,
        "sem_marca": False,
        "pendente": False,
        "status": state,
        "origem": origin,
    }


def status_by_product_id(statuses: tuple[str, ...] = (SEM_MARCA, PENDENTE)) -> dict[str, str]:
    """`{product_id: brand_status}` para as telas que não recebem o status.

    A Tela 3 (por loja) e o produto da Tela 2 vêm de rotas que só publicam
    `brand`; o status é lido da descoberta do catálogo, filtrando por
    `brand_status`, e cruzado por identificador aqui. Uma leitura que falha não
    derruba a tela: o mapa volta sem aquelas chaves e a linha usa o rótulo
    neutro.
    """
    found: dict[str, str] = {}
    for status in statuses:
        offset = 0
        for _ in range(STATUS_MAX_PAGES):
            try:
                payload = api_client.list_catalog(
                    brand_status=status, limit=STATUS_PAGE_SIZE, offset=offset
                )
            except api_client.ApiError:
                break
            products = payload.get("products") if isinstance(payload, dict) else None
            rows = products if isinstance(products, list) else []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                product_id = _text(row.get("id"))
                if product_id:
                    found[product_id] = status
            raw_page = payload.get("page") if isinstance(payload, dict) else None
            page = raw_page if isinstance(raw_page, dict) else {}
            if not rows or not page.get("has_more"):
                break
            offset += len(rows)
    return found


def needs_status_lookup(brands: list[object]) -> bool:
    """`True` se alguma linha chegou sem marca — só então vale cruzar status."""
    return any(not _text(brand) for brand in brands)


def filter_options(brands: list[dict] | None, selected: str) -> dict:
    """Opções do `<select>` de marca, com "todas as marcas" como padrão.

    `brands` é a resposta crua de `GET /brands` (`{brand, product_count}`). A
    contagem ao lado da opção é a do servidor — a tela não recorta nem reordena
    a lista; produto `sem_marca`/`pendente` não tem marca, então nunca vira
    opção. Quando a lista não pôde ser lida (`None`), o filtro por texto
    continua valendo e o valor já escolhido é preservado num campo oculto.
    """
    current = _text(selected)
    if brands is None:
        return {
            "available": False,
            "options": [],
            "selected": current,
            "note": (
                "As marcas do catálogo não puderam ser lidas agora (GET /brands), então esta busca foi feita "
                "SEM o filtro de marca — o servidor não confirma o que não sabe filtrar. A busca por texto "
                "continua valendo e a marca escolhida fica guardada para a próxima tentativa."
            ),
            "count_text": "",
        }

    options: list[dict] = [
        {"value": "", "label": "Todas as marcas", "count_text": "", "selected": not current}
    ]
    seen: set[str] = set()
    for row in brands:
        if not isinstance(row, dict):
            continue
        value = _text(row.get("brand"))
        if not value:
            continue
        key = value.casefold()
        if key in seen:
            # Duas grafias da mesma marca devolveriam o mesmo conjunto: o
            # servidor já agrupa, e o filtro não diferencia caixa.
            continue
        seen.add(key)
        count = row.get("product_count")
        count_text = ""
        if isinstance(count, int) and count >= 0:
            count_text = "1 produto" if count == 1 else f"{count} produtos"
        options.append(
            {
                "value": value,
                "label": value,
                "count_text": count_text,
                "selected": bool(current) and key == current.casefold(),
            }
        )
    if current and not any(option["selected"] for option in options):
        # O filtro da URL não está na lista lida (grafia ausente ou lista
        # parcial): mostrar a opção é melhor que sumir com o filtro ativo.
        options.insert(
            1,
            {"value": current, "label": current, "count_text": "", "selected": True},
        )
    total = len(options) - 1
    return {
        "available": True,
        "options": options,
        "selected": current,
        "note": "",
        "count_text": (
            "1 marca com produto no catálogo"
            if total == 1
            else f"{total} marcas com produto no catálogo"
        ),
    }

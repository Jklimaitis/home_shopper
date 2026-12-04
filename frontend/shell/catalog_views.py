"""Curadoria do catálogo — tela restrita ao admin (SSR, sem JS).

O que esta tela resolve: a linha da nota foi marcada "não é nenhum", o pedido
de catálogo abriu (db/009) e **parou ali** — sem produto criado, a linha nunca
vira aprovada e a nota nunca consolida. Aqui o admin do catálogo diz o que o
item é e a escrita acontece numa transação (produto, apresentação, eixos,
pedido fechado e linha religada).

Fronteira: o navegador nunca fala com a API. A página é renderizada pelo BFF,
os formulários são POST com CSRF e a resposta é 303 (PRG) voltando para a lista
com o desfecho na query — recarregar não repete a escrita.

Autoridade: quem decide é a API (`require_catalog_admin`). O BFF não mantém
lista de admin; um 403 da API vira a tela "fora da autoridade".

Dois passos, sem JS: escolher a categoria e carregar os eixos (GET), depois
preencher e gravar (POST). Os eixos que aparecem são os que a categoria declara
em `category_attributes` — a tela não inventa eixo.
"""
from __future__ import annotations

import uuid
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_POST, require_safe

from . import api_client
from .views import SCREENS

# As unidades que a API reconhece (`sale_unit_recognized`, db/001). A tela do
# BFF não importa o serviço da API: são venvs separados, e o contrato de fio já
# está replicado aqui em `api_client`.
SALE_UNITS = ("UN", "KG", "G", "ML", "L", "PC", "CX", "PCT", "SC", "LT", "FD", "DZ")
MAX_TEXTO = 200


def _dynamic_url(**params) -> str:
    """URL da tela com a âncora do bloco que a ação afetou.

    Sem isso todo POST voltava para o topo da página: quem cura 25 itens em
    sequência era jogado para o cabeçalho a cada gravação.
    """
    ancora = params.pop("_ancora", None)
    base = reverse("shell:catalog_requests")
    limpo = {k: v for k, v in params.items() if v not in (None, "")}
    url = f"{base}?{urlencode(limpo)}" if limpo else base
    return f"{url}#{ancora}" if ancora else url


def _context(request, **extra) -> dict:
    contexto = {
        "page": {"label": "Curadoria do catálogo"},
        "screens": SCREENS,
        "current_screen": "",
        "query": "",
        "connected": True,
        "sale_units": SALE_UNITS,
    }
    contexto.update(extra)
    return contexto


def _edicao_de(decidido: dict, categorias: list[dict], categoria_pedida: str | None) -> dict:
    """Monta o formulário de edição a partir do que está no catálogo.

    A categoria pode vir trocada por `?categoria=`, e aí os eixos mostrados são
    os da categoria escolhida — com os valores antigos quando o eixo ainda
    existe nela.
    """
    eixos_atuais: dict[str, str] = {}
    for par in (decidido.get("eixos") or "").split(","):
        if "=" in par:
            chave, valor = par.split("=", 1)
            eixos_atuais[chave.strip()] = valor.strip()
    categoria = _categoria_escolhida(categorias, categoria_pedida) or _categoria_escolhida(
        categorias, decidido.get("category"))
    return {
        "product_id": decidido.get("product_id"),
        "line_no": decidido.get("line_no"),
        "raw_name": decidido.get("raw_name"),
        "nome": decidido.get("product_name") or "",
        "marca": decidido.get("brand") or "",
        "categoria": categoria,
        "eixos": [
            {"attribute": eixo["attribute"], "kind": eixo.get("kind", "TEXT"),
             "value": eixos_atuais.get(eixo["attribute"], ""),
             "valores": eixo.get("valores") or []}
            for eixo in _eixos_da_categoria(categoria)
        ],
        "medida": {
            "sale_unit": decidido.get("sale_unit") or "UN",
            "content_quantity": decidido.get("content_quantity"),
            "content_unit": decidido.get("content_unit") or "UN",
            "multipack_quantity": None,
        },
    }


def _mensagem(exc: Exception) -> str:
    """O motivo que a API deu, não o status.

    `str(ApiError)` é o código ("409"); o que a pessoa precisa ler é o `detail`
    ("produto ja existe: ..."). Sem isso a tela mostraria um número.
    """
    detalhe = getattr(exc, "detail", None)
    return str(detalhe or exc)


def _canonical_uuid(valor: str | None) -> str | None:
    try:
        return str(uuid.UUID(valor or ""))
    except (ValueError, AttributeError):
        return None


def _categoria_escolhida(categorias: list[dict], nome: str | None) -> dict | None:
    alvo = (nome or "").strip().lower()
    if not alvo:
        return None
    for categoria in categorias:
        if (categoria.get("name") or "").strip().lower() == alvo:
            return categoria
    return None


def _eixos_da_categoria(categoria: dict | None) -> list[dict]:
    if not categoria:
        return []
    return [eixo for eixo in categoria.get("eixos") or [] if eixo.get("attribute")]


def _render_estado(request, estado: str, status: int, **extra):
    return render(request, "pages/catalog_requests.html",
                  _context(request, state=estado, **extra), status=status)


@require_safe
def index(request):
    """Lista os pedidos abertos; com `?pedido=`, abre o formulário daquele item."""
    # Sem sessão o middleware já manda para o login, e no preview o cliente da
    # API usa o token de ambiente: aqui só resta tratar o que a API responder.
    try:
        pedidos = api_client.list_catalog_requests("OPEN")
        categorias = api_client.list_catalog_categories()
    except api_client.ApiUnauthorized:
        return _render_estado(request, "unauthorized", 401)
    except api_client.ApiForbidden:
        return _render_estado(request, "forbidden", 403)
    except api_client.ApiError as exc:
        return _render_estado(request, "unavailable", 503, erro_detalhe=_mensagem(exc))

    # `?recibo=` recorta a lista para os pedidos de uma nota: é o que o botão
    # "curar os itens desta nota" usa, para não obrigar a caçar 32 linhas no
    # meio da fila inteira.
    recibo = _canonical_uuid(request.GET.get("recibo"))
    if recibo:
        pedidos = [p for p in pedidos if _canonical_uuid(p.get("receipt_id")) == recibo]

    pedido_id = _canonical_uuid(request.GET.get("pedido"))
    selecionado = None
    if pedido_id:
        selecionado = next(
            (p for p in pedidos if _canonical_uuid(p.get("request_id")) == pedido_id), None
        )
        if selecionado is None:
            return _render_estado(request, "pedido_sumiu", 404, pedidos=pedidos)

    categoria = _categoria_escolhida(categorias, request.GET.get("categoria"))
    valores = {
        chave[5:]: valor
        for chave, valor in request.GET.items()
        if chave.startswith("eixo_") and valor != ""
    }
    # O template não indexa dicionário por variável: os eixos já saem com o
    # valor que veio do passo anterior, na forma que o formulário consome.
    campos_eixo = [
        {"attribute": eixo["attribute"], "kind": eixo.get("kind", "TEXT"),
         "value": valores.get(eixo["attribute"], ""),
         "valores": eixo.get("valores") or []}
        for eixo in _eixos_da_categoria(categoria)
    ]

    # Busca no catálogo dentro do item aberto: é o caminho das duplicatas — a
    # segunda linha do mesmo produto não cria produto novo, vincula ao existente.
    termo = (request.GET.get("q") or "").strip()[:80]
    busca = {"term": termo, "results": [], "error": "", "ran": False}
    if selecionado and termo:
        try:
            opcoes = api_client.search_catalog_options(termo)
            busca.update(results=opcoes.get("options") or [], ran=True)
        except api_client.ApiInvalidRequest as exc:
            busca["error"] = str(exc)
        except api_client.ApiError:
            busca["error"] = "A busca do catálogo não pôde ser lida. Nada foi alterado."

    # O que já foi aprovado nesta nota: nome canônico errado só aparece quando a
    # lista está na frente, e corrigir depois tem de ser aqui mesmo.
    decididos = []
    recibo_da_nota = recibo or (selecionado or {}).get("receipt_id") or ""
    if recibo_da_nota:
        try:
            decididos = api_client.list_decided_requests(recibo_da_nota)
        except api_client.ApiError:
            decididos = []

    # Edição de um produto já criado: mesma tela, campos preenchidos e ação
    # apontando para o produto (não para o pedido).
    edicao = None
    editar_id = _canonical_uuid(request.GET.get("editar"))
    if editar_id:
        for d in decididos:
            if _canonical_uuid(d.get("product_id")) == editar_id:
                edicao = _edicao_de(d, categorias, request.GET.get("categoria"))
                break
        if edicao is None:
            return _render_estado(request, "pedido_sumiu", 404, pedidos=pedidos)

    return render(request, "pages/catalog_requests.html", _context(
        request,
        state="listing",
        edicao=edicao,
        decididos=decididos,
        recibo_da_nota=recibo_da_nota,
        pedido_atual=pedido_id or "",
        busca=busca,
        pedidos=pedidos,
        categorias=categorias,
        selecionado=selecionado,
        categoria=categoria,
        eixos=campos_eixo,
        valores=valores,
        total=len(pedidos),
        recibo=recibo or "",
        ok=request.GET.get("ok", ""),
        erro=request.GET.get("erro", ""),
    ))


def _curation_payload(request) -> dict:
    """Traduz o formulário para o contrato da API. Nada é inferido aqui."""
    nome = (request.POST.get("nome") or "").strip()
    if not nome or len(nome) > MAX_TEXTO:
        raise ValueError("nome canonico obrigatorio (ate 200 caracteres)")
    categoria = (request.POST.get("categoria") or "").strip()
    if not categoria:
        raise ValueError("escolha a categoria")

    eixos: dict[str, object] = {}
    for campo in request.POST:
        if campo.startswith("eixo_booleano_"):
            eixos[campo[len("eixo_booleano_"):]] = request.POST.get(campo) == "true"
        elif campo.startswith("eixo_"):
            valor = (request.POST.get(campo) or "").strip()
            if valor:
                eixos[campo[len("eixo_"):]] = valor

    quantidade = (request.POST.get("content_quantity") or "").strip()
    try:
        quantidade_valor = Decimal(quantidade) if quantidade else None
    except InvalidOperation:
        raise ValueError("quantidade de conteudo invalida") from None
    multipack = (request.POST.get("multipack_quantity") or "").strip()

    return {
        "nome": nome,
        "marca": (request.POST.get("marca") or "").strip() or None,
        "categoria": categoria,
        "eixos": eixos,
        "apresentacao": {
            "sale_unit": (request.POST.get("sale_unit") or "UN").strip(),
            "content_kind": (request.POST.get("content_kind") or "FIXED").strip(),
            "content_quantity": str(quantidade_valor) if quantidade_valor is not None else None,
            "content_unit": (request.POST.get("content_unit") or "").strip() or None,
            "multipack_quantity": int(multipack) if multipack.isdigit() else None,
        },
        "allow_consolidated": request.POST.get("allow_consolidated") == "on",
    }


@require_POST
def apply(request, request_id):
    """Cria o produto do pedido e religa a linha. Responde 303 (PRG)."""
    canonical = _canonical_uuid(request_id)
    if canonical is None:
        return _render_estado(request, "pedido_sumiu", 404, pedidos=[])

    try:
        payload = _curation_payload(request)
    except ValueError as exc:
        return redirect_303(_dynamic_url(
            pedido=canonical, categoria=request.POST.get("categoria"), erro=str(exc)
        ))

    try:
        resultado = api_client.apply_catalog_request(canonical, payload)
    except api_client.ApiUnauthorized:
        return _render_estado(request, "unauthorized", 401)
    except api_client.ApiForbidden:
        return _render_estado(request, "forbidden", 403)
    except (api_client.ApiConflict, api_client.ApiInvalidRequest) as exc:
        return redirect_303(_dynamic_url(
            pedido=canonical, categoria=payload["categoria"], erro=_mensagem(exc)
        ))
    except api_client.ApiError:
        return _render_estado(request, "unavailable", 503)

    aviso = "produto criado" if resultado.get("relinked") else (
        "produto criado, linha nao religada"
    )
    return redirect_303(_dynamic_url(recibo=request.POST.get("recibo") or None,
                                     ok=f"{payload['nome']} — {aviso}", _ancora="ja-criados"))


@require_POST
def link(request, request_id):
    """Vincula o pedido a um produto que já existe. Responde 303 (PRG)."""
    canonical = _canonical_uuid(request_id)
    produto = _canonical_uuid(request.POST.get("product_id"))
    apresentacao = _canonical_uuid(request.POST.get("presentation_id"))
    if canonical is None:
        return _render_estado(request, "pedido_sumiu", 404, pedidos=[])
    if produto is None or apresentacao is None:
        return redirect_303(_dynamic_url(pedido=canonical, erro="escolha uma apresentacao do catalogo"))

    try:
        resultado = api_client.link_catalog_request(canonical, produto, apresentacao)
    except api_client.ApiUnauthorized:
        return _render_estado(request, "unauthorized", 401)
    except api_client.ApiForbidden:
        return _render_estado(request, "forbidden", 403)
    except (api_client.ApiConflict, api_client.ApiInvalidRequest) as exc:
        return redirect_303(_dynamic_url(pedido=canonical, erro=_mensagem(exc)))
    except api_client.ApiError:
        return _render_estado(request, "unavailable", 503)

    aviso = "vinculado ao produto existente" if resultado.get("relinked") else (
        "vinculado, linha nao religada")
    return redirect_303(_dynamic_url(recibo=request.POST.get("recibo") or None,
                                     ok=aviso, _ancora="ja-criados"))


@require_POST
def edit(request, product_id):
    """Grava a curadoria reescrita de um produto. Responde 303 (PRG)."""
    canonical = _canonical_uuid(product_id)
    if canonical is None:
        return redirect_303(_dynamic_url(erro="produto invalido"))
    try:
        payload = _curation_payload(request)
    except ValueError as exc:
        return redirect_303(_dynamic_url(editar=canonical, erro=str(exc)))

    try:
        api_client.edit_product(canonical, payload)
    except api_client.ApiUnauthorized:
        return _render_estado(request, "unauthorized", 401)
    except api_client.ApiForbidden:
        return _render_estado(request, "forbidden", 403)
    except (api_client.ApiConflict, api_client.ApiInvalidRequest) as exc:
        return redirect_303(_dynamic_url(editar=canonical, erro=_mensagem(exc)))
    except api_client.ApiError:
        return _render_estado(request, "unavailable", 503)
    return redirect_303(_dynamic_url(recibo=request.POST.get("recibo") or None,
                                     ok=f"{payload['nome']} ajustado", _ancora="ja-criados"))


@require_POST
def rename(request, product_id):
    """Corrige nome/marca de um produto já criado. Responde 303 (PRG)."""
    canonical = _canonical_uuid(product_id)
    nome = (request.POST.get("nome") or "").strip()
    if canonical is None:
        return redirect_303(_dynamic_url(erro="produto invalido"))
    if not nome:
        return redirect_303(_dynamic_url(erro="nome canonico obrigatorio"))
    try:
        api_client.rename_product(canonical, nome, (request.POST.get("marca") or "").strip() or None)
    except api_client.ApiUnauthorized:
        return _render_estado(request, "unauthorized", 401)
    except api_client.ApiForbidden:
        return _render_estado(request, "forbidden", 403)
    except (api_client.ApiConflict, api_client.ApiInvalidRequest) as exc:
        return redirect_303(_dynamic_url(pedido=request.POST.get("pedido") or None,
                                         recibo=request.POST.get("recibo") or None,
                                         erro=_mensagem(exc)))
    except api_client.ApiError:
        return _render_estado(request, "unavailable", 503)
    return redirect_303(_dynamic_url(pedido=request.POST.get("pedido") or None,
                                     recibo=request.POST.get("recibo") or None,
                                     ok="nome ajustado", _ancora="ja-criados"))


@require_POST
def reject(request, request_id):
    """Fecha o pedido como recusado, com motivo. Responde 303 (PRG)."""
    canonical = _canonical_uuid(request_id)
    motivo = (request.POST.get("motivo") or "").strip()
    if canonical is None:
        return _render_estado(request, "pedido_sumiu", 404, pedidos=[])
    if not motivo:
        return redirect_303(_dynamic_url(pedido=canonical, erro="motivo da recusa obrigatorio"))

    try:
        api_client.reject_catalog_request(canonical, motivo[:500])
    except api_client.ApiUnauthorized:
        return _render_estado(request, "unauthorized", 401)
    except api_client.ApiForbidden:
        return _render_estado(request, "forbidden", 403)
    except (api_client.ApiConflict, api_client.ApiInvalidRequest) as exc:
        return redirect_303(_dynamic_url(pedido=canonical, erro=_mensagem(exc)))
    except api_client.ApiError:
        return _render_estado(request, "unavailable", 503)

    return redirect_303(_dynamic_url(ok="pedido recusado", _ancora="lista"))


def redirect_303(url: str) -> HttpResponseRedirect:
    """PRG com 303: o navegador troca o POST por um GET e recarregar não grava."""
    resposta = HttpResponseRedirect(url)
    resposta.status_code = 303
    return resposta

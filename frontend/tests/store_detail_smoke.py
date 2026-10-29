"""Evidência de navegador da Tela 3 (detalhe da loja) com dado real da API.

Roda contra a prévia local do front-end, que lê a API **no servidor** (BFF).
O dado vem do PostgreSQL descartável + `tests/demo_store_detail.sql` (sintético),
onde o contrato G10 acontece de verdade: produto com 2 comparadores, com 1
comparador, sem base, mesma unidade vs unidade diferente, observação fora da
janela, `matched=13` com `limit=10`, nota com e sem chave de acesso e uma loja
do catálogo sem nenhuma compra do titular.

O que o script prova, em navegador de verdade e em quatro larguras:

* a página renderiza o payload real de `GET /stores/{id}/products`;
* nenhuma requisição do navegador vai para a API — nenhuma URL de API e nenhum
  token aparecem no documento, e não há `<script>`;
* preço sempre com unidade-base; "vs média" com os quatro insumos ou o rótulo
  de ausência de base; cobertura/fiscal com recorte próprio;
* paginação por `page.matched` (13) e não pelo tamanho da página (10);
* sem overflow horizontal em 320/390/768/1440, foco por teclado e axe-core
  (WCAG 2.0/2.1/2.2 A/AA) sem violações nem incompletos.

Uso:
    frontend/.venv/bin/python frontend/tests/store_detail_smoke.py \
        --url http://127.0.0.1:8767 --api http://127.0.0.1:8011
"""
import argparse
import json
import os
import re
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / ".venv/browsers"))
parser = argparse.ArgumentParser()
parser.add_argument("--url", default="http://127.0.0.1:8767")
parser.add_argument("--api", default="http://127.0.0.1:8011")
parser.add_argument("--output", type=Path, default=ROOT / "evidence")
args = parser.parse_args()
LOCAL = {"127.0.0.1", "localhost", "::1"}
assert urlparse(args.url).hostname in LOCAL, "prévia local apenas"
assert urlparse(args.api).hostname in LOCAL, "API local apenas"
args.output.mkdir(parents=True, exist_ok=True)
axe_file = ROOT / "node_modules/axe-core/axe.min.js"
assert axe_file.exists(), "rode npm ci para instalar axe-core"

STORE = "aaaaaaaa-0000-4000-8000-00000000000a"      # Mercado Bom Preço (13 produtos)
EMPTY_STORE = "dddddddd-0000-4000-8000-00000000000d"  # Mercearia da Esquina (sem compra)
MISSING_STORE = "eeeeeeee-0000-4000-8000-0000000000ff"
DAIRY = "9f1c0000-0000-4000-8000-000000000001"        # Laticínios (1 produto nesta loja)

SCREENS = [
    ("lista-lojas", "/stores/", 200),
    ("detalhe-loja", f"/stores/{STORE}/", 200),
    ("detalhe-pagina-2", f"/stores/{STORE}/?limit=10&offset=10", 200),
    ("detalhe-filtro-busca", f"/stores/{STORE}/?q=LEITE", 200),
    # Defeito conhecido do G10 (card t_1ba11a95): `category_id` estoura 500 na
    # API. A tela não inventa resultado — cai no estado "API indisponível".
    ("detalhe-categoria-erro-api", f"/stores/{STORE}/?limit=10&category_id={DAIRY}", 200),
    ("detalhe-filtro-sem-resultado", f"/stores/{STORE}/?q=xyz", 200),
    ("detalhe-loja-sem-compra", f"/stores/{EMPTY_STORE}/", 200),
    # Loja inexistente: em renderização progressiva o status HTTP já foi enviado
    # quando o erro chega, então o 404 aparece como estado no corpo. O status
    # exato é provado em `tests/store_detail_http_status.sh` com
    # PROGRESSIVE_LOADING=0.
    ("detalhe-loja-inexistente", f"/stores/{MISSING_STORE}/", 200),
]
SHOTS = {
    "lista-lojas": ("desktop-lista-lojas.png", "mobile-lista-lojas.png"),
    "detalhe-loja": ("desktop-detalhe-loja.png", "mobile-detalhe-loja.png"),
    "detalhe-pagina-2": (None, "mobile-detalhe-pagina-2.png"),
    "detalhe-filtro-busca": ("desktop-detalhe-cobertura-recorte-proprio.png", None),
    "detalhe-categoria-erro-api": (None, "mobile-detalhe-categoria-api-500.png"),
    "detalhe-loja-sem-compra": (None, "mobile-detalhe-loja-sem-compra.png"),
}

records = []
errors = []
api_requests = []
external_requests = []


def audit(page, width, name, path):
    page.add_script_tag(path=str(axe_file))
    result = page.evaluate(
        """async () => {
            const r = await axe.run(document, {runOnly: {type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa']}});
            return {violations: r.violations, incomplete: r.incomplete};
        }"""
    )
    records.append(
        {
            "screen": name,
            "width": width,
            "path": path,
            "axe_violations": result["violations"],
            "axe_incomplete": result["incomplete"],
        }
    )
    assert not result["violations"], json.dumps(result["violations"], ensure_ascii=False)
    assert not result["incomplete"], json.dumps(result["incomplete"], ensure_ascii=False)


with sync_playwright() as p:
    browser = p.chromium.launch()
    for width, height in [(320, 812), (390, 844), (768, 1024), (1440, 1000)]:
        context = browser.new_context(viewport={"width": width, "height": height})
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on(
            "request",
            lambda request: api_requests.append(request.url)
            if urlparse(request.url).netloc == urlparse(args.api).netloc
            else None,
        )
        page.on(
            "request",
            lambda request: external_requests.append(request.url)
            if urlparse(request.url).hostname not in LOCAL
            else None,
        )
        for name, path, expected_status in SCREENS:
            response = page.goto(args.url + path, wait_until="networkidle")
            assert response and response.status == expected_status, (
                f"{name} {width}: {response and response.status}"
            )
            expect(page.locator("main h1")).to_have_count(1)
            expect(page.locator('nav a[aria-current="page"]')).to_have_attribute("href", "/stores/")
            assert page.locator("[style]").count() == 0, f"estilo inline em {name}"
            assert page.locator("script").count() == 0, f"<script> encontrado em {name}"
            overflow = page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            assert overflow, f"overflow horizontal em {name} @ {width}px"
            body = page.content()
            assert args.api not in body, f"URL da API no documento de {name}"
            assert not re.search(r"Bearer\s+[A-Za-z0-9._-]{10,}", body), f"token no documento de {name}"

            if expected_status == 200:
                # O esqueleto já saiu de cena: o resultado (ou o vazio) está na frente.
                expect(page.locator(".store-loading")).to_be_hidden()
                expect(page.locator(".store-result, .store-error")).to_have_count(1)

            if name == "lista-lojas":
                expect(page.get_by_text("4 lojas no catálogo")).to_be_visible()
                expect(page.locator(".store-row--link")).to_have_count(4)
                expect(page.get_by_role("link", name=re.compile("Mercado Bom Preço"))).to_be_visible()

            if name == "detalhe-loja":
                # Preço SEMPRE com unidade-base, e a data da observação visível.
                prices = page.locator(".price-tag").all_inner_texts()
                assert len(prices) == 10, f"preços na página 1: {len(prices)}"
                for text in prices:
                    assert re.search(r"/(UN|G|ML)$", text.strip()), f"preço sem unidade: {text!r}"
                expect(page.get_by_text("13 produtos no filtro").first).to_be_visible()
                expect(page.get_by_text(re.compile(r"exibindo 1–10 de 13")).first).to_be_visible()
                # Os quatro insumos de P04 na linha do arroz, e a posição contra a média.
                expect(page.get_by_text("Lojas comparadas").first).to_be_visible()
                expect(page.get_by_text("Média das outras lojas").first).to_be_visible()
                expect(page.get_by_text("R$ 27,40/UN").first).to_be_visible()
                expect(page.get_by_text("Observação mais recente do comparador").first).to_be_visible()
                expect(page.get_by_text("Lojas comparadas (identificadores)").first).to_be_visible()
                # 5 identificadores na página: ARROZ (2), AÇÚCAR (1), CAFÉ (1), LEITE (1).
                assert page.locator(".store-vs__id").count() == 5, "ids das lojas comparadas"
                assert page.locator(".store-delta").count() == 4, "linhas com base comparável"
                expect(page.get_by_text("abaixo da média").first).to_be_visible()
                # Sem base: o rótulo da resposta, nunca zero.
                expect(page.get_by_text("sem base comparável").first).to_be_visible()
                assert "0,0000" not in body and "0 lojas comparadas" not in body
                # Recorte declarado pela resposta, verbatim.
                expect(page.get_by_text(re.compile("media aritmetica simples")).first).to_be_visible()
                expect(page.get_by_text(re.compile("inclusiva nas duas pontas")).first).to_be_visible()
                # Cobertura/fiscal: recorte próprio, com chave e sem chave distintas.
                expect(page.get_by_text("recorte próprio").first).to_be_visible()
                expect(page.get_by_text("Notas com chave de acesso")).to_be_visible()
                expect(page.get_by_text("Notas sem chave de acesso")).to_be_visible()
                expect(page.get_by_text("R$ 238,70")).to_be_visible()
                # Chips de categoria: 8 categorias + "Todas", com a ativa marcada.
                assert page.locator(".store-categories .filter-chip").count() == 9
                expect(page.locator('.filter-chip[aria-current="true"]')).to_have_text("Todas as categorias")

            if name == "detalhe-pagina-2":
                expect(page.get_by_text(re.compile(r"exibindo 11–13 de 13")).first).to_be_visible()
                expect(page.get_by_role("link", name="Página anterior")).to_be_visible()
                assert "Próxima página" not in body, "última página não deve oferecer próxima"
                assert page.locator(".store-product").count() == 3

            if name == "detalhe-filtro-busca":
                expect(page.get_by_text("1 produto no filtro").first).to_be_visible()
                expect(page.get_by_text(re.compile(r"exibindo 1–1 de 1")).first).to_be_visible()
                # A cobertura continua sendo a loja inteira (13 produtos, 14 observações):
                # o filtro da lista não encolhe o bloco de recorte próprio (P08 = A).
                coverage = page.locator(".store-coverage")
                expect(coverage.get_by_text("13", exact=True).first).to_be_visible()
                expect(coverage.get_by_text("14", exact=True).first).to_be_visible()

            if name == "detalhe-categoria-erro-api":
                expect(page.get_by_text("O serviço de preços está indisponível")).to_be_visible()
                assert "R$" not in body, "estado de erro não exibe preço"

            if name == "detalhe-filtro-sem-resultado":
                expect(page.get_by_text("Nenhum produto desta loja para este filtro")).to_be_visible()
                assert page.locator(".store-product").count() == 0

            if name == "detalhe-loja-sem-compra":
                expect(page.get_by_text("ainda não tem produto com preço observado")).to_be_visible()
                expect(page.get_by_text("Notas").first).to_be_visible()
                assert page.locator(".store-product").count() == 0
                # O rótulo de ausência de base só existe onde há produto para rotular.
                assert page.locator(".store-vs__no-base").count() == 0

            if name == "detalhe-loja-inexistente":
                expect(page.get_by_text("não encontrada")).to_be_visible()
                assert "R$" not in body

            audit(page, width, name, path)

            if width in {390, 1440} and name in SHOTS:
                desktop, mobile = SHOTS[name]
                filename = desktop if width == 1440 else mobile
                if filename:
                    page.screenshot(path=str(args.output / filename), full_page=True)

        # Teclado: o primeiro Tab alcança "pular para o conteúdo" e o Enter leva ao main.
        page.goto(args.url + f"/stores/{STORE}/")
        page.keyboard.press("Tab")
        expect(page.locator(".skip-link")).to_be_focused()
        page.keyboard.press("Enter")
        expect(page.locator("main")).to_be_focused()
        # Navegação real por link: lista de lojas → detalhe, sem JavaScript.
        page.goto(args.url + "/stores/")
        page.get_by_role("link", name=re.compile("Mercado Bom Preço")).click()
        expect(page).to_have_url(re.compile(rf"/stores/{STORE}/$"))
        expect(page.get_by_text("13 produtos no filtro").first).to_be_visible()
        context.close()

    # Sem JavaScript: a tela continua completa (HTML puro, servido pelo BFF).
    context = browser.new_context(java_script_enabled=False)
    page = context.new_page()
    page.goto(args.url + f"/stores/{STORE}/", wait_until="networkidle")
    expect(page.get_by_text("13 produtos no filtro").first).to_be_visible()
    expect(page.get_by_text("sem base comparável").first).to_be_visible()
    expect(page.locator(".store-loading")).to_be_hidden()
    context.close()
    browser.close()

assert not errors, errors
assert not api_requests, f"o navegador chamou a API: {api_requests[:3]}"
assert not external_requests, external_requests

report = {
    "screens": records,
    "browser_errors": errors,
    "api_requests_from_browser": api_requests,
    "external_requests": external_requests,
    "checks": {
        "viewport_screen_checks": len(records),
        "axe_violations": sum(len(r["axe_violations"]) for r in records),
        "axe_incomplete": sum(len(r["axe_incomplete"]) for r in records),
        "keyboard": "pular-conteúdo e navegação por link OK",
        "no_javascript": "detalhe renderizado sem JS",
        "no_api_url_or_token_in_document": True,
        "no_script_tag": True,
        "states": {
            "lista": 200,
            "detalhe": 200,
            "pagina_2": 200,
            "filtro_busca": 200,
            "categoria_erro_api": 200,
            "filtro_sem_resultado": 200,
            "loja_sem_compra": 200,
            "loja_inexistente_no_corpo": "404 (estado no corpo; status exato em store_detail_http_status.sh)",
        },
        "known_api_defect": {
            "card": "t_1ba11a95",
            "route": "GET /stores/{store_id}/products?category_id=<uuid>",
            "observed": "500 Internal Server Error (psycopg2: can't adapt type 'UUID')",
            "screen_behaviour": "estado honesto 'API indisponível (503)', sem preço inventado",
        },
    },
}
(args.output / "store-detail-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
print(
    json.dumps(
        {
            "viewport_screen_checks": len(records),
            "axe_violations": report["checks"]["axe_violations"],
            "axe_incomplete": report["checks"]["axe_incomplete"],
            "screenshots": sorted(p.name for p in args.output.glob("*.png")),
            "evidence": str(args.output),
        },
        ensure_ascii=False,
    )
)

"""Evidência de navegador da Tela 2 (comparação de produto) com dado real da API.

Roda contra a prévia local do front-end, que lê a API **no servidor**. O que o
script prova, em navegador de verdade e em quatro larguras:

* a página renderiza o payload real de `GET /products/{id}/prices` (três lojas,
  empate no menor preço, cobertura por loja);
* nenhuma requisição do navegador vai para a API — nenhuma URL de API e nenhum
  token aparecem no documento;
* estado de carregamento, de ausência de observação e de unidades diferentes
  aparecem como estados distintos;
* sem overflow horizontal em 320/390/768/1440, foco por teclado e axe-core
  (WCAG 2 A/AA) sem violações;
* sem `<script>` na página (o único script injetado é o próprio axe do teste).

Uso:
    .venv/bin/python tests/comparison_smoke.py --url http://127.0.0.1:8765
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
parser.add_argument("--url", default="http://127.0.0.1:8765")
parser.add_argument("--api", default="http://127.0.0.1:8010")
parser.add_argument("--output", type=Path, default=ROOT / "evidence")
args = parser.parse_args()
LOCAL = {"127.0.0.1", "localhost", "::1"}
assert urlparse(args.url).hostname in LOCAL, "prévia local apenas"
assert urlparse(args.api).hostname in LOCAL, "API local apenas"
args.output.mkdir(parents=True, exist_ok=True)
axe_file = ROOT / "node_modules/axe-core/axe.min.js"
assert axe_file.exists(), "rode npm ci para instalar axe-core"

PRODUCT = "11111111-2222-4333-8444-555555555555"
S1 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
S4 = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
P2 = "21111111-2222-4333-8444-555555555555"
P3 = "31111111-2222-4333-8444-555555555555"
P4 = "41111111-2222-4333-8444-555555555555"
S3 = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"

SCREENS = [
    ("busca-vazia", "/compare/"),
    ("busca-resultado", "/compare/?q=leite"),
    ("comparacao-empate", f"/compare/{PRODUCT}/"),
    ("recorte-explicito", f"/compare/{PRODUCT}/?store_ids={S1}&store_ids={S4}"),
    ("loja-unica", f"/compare/{P2}/"),
    ("unidades-diferentes", f"/compare/{P3}/"),
    ("sem-preco-fresco", f"/compare/{P4}/?store_ids={S3}"),
]
SHOTS = {
    "comparacao-empate": ("desktop-comparacao-leite.png", "mobile-comparacao-leite.png"),
    "recorte-explicito": ("desktop-recorte-explicito.png", None),
    "unidades-diferentes": (None, "mobile-unidades-diferentes.png"),
    "busca-resultado": ("desktop-busca-produto.png", None),
}

records = []
errors = []
api_requests = []
external_requests = []
script_tags = 0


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
        for name, path in SCREENS:
            response = page.goto(args.url + path, wait_until="networkidle")
            assert response and response.status == 200, f"{name} {width}: {response and response.status}"
            expect(page.locator("main h1")).to_have_count(1)
            expect(page.locator('nav a[aria-current="page"]')).to_have_attribute("href", "/products/")
            assert page.locator("[style]").count() == 0, f"estilo inline em {name}"
            assert page.locator("script").count() == 0, f"<script> encontrado em {name}"
            overflow = page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            assert overflow, f"overflow horizontal em {name} @ {width}px"
            body = page.content()
            assert args.api not in body, f"URL da API no documento de {name}"
            assert not re.search(r"Bearer\s+[A-Za-z0-9._-]{10,}", body), f"token no documento de {name}"
            if name in {"comparacao-empate", "recorte-explicito", "loja-unica", "unidades-diferentes", "sem-preco-fresco"}:
                # Carregamento concluído: o esqueleto não fica visível sobre o resultado.
                assert page.locator(".compare-loading").is_visible() is False, f"esqueleto visível em {name}"
                expect(page.locator(".compare-result, .compare-error")).to_have_count(1)

            if name == "comparacao-empate":
                # Empate real: as duas lojas no menor preço ficam destacadas.
                expect(page.locator(".store-row--best")).to_have_count(2)
                expect(page.locator(".badge--best-price")).to_have_count(3)  # 2 lojas + selo do estado
                expect(page.get_by_text("empate entre 2 lojas")).to_be_visible()
                expect(page.get_by_text("R$ 4,49/UN").first).to_be_visible()
                # Todo preço visível tem unidade-base.
                prices = page.locator(".price-tag").all_inner_texts()
                assert prices, "nenhum preço renderizado"
                for text in prices:
                    assert re.search(r"/(UN|G|ML)$", text.strip()), f"preço sem unidade: {text!r}"
                expect(page.locator(".store-row__name", has_text="Supermercado Central")).to_be_visible()
            if name == "recorte-explicito":
                expect(page.locator(".store-row__name", has_text="Mercearia da Esquina")).to_be_visible()
                expect(page.get_by_text("Nenhuma observação nesta janela").first).to_be_visible()
                expect(page.get_by_text("Preço não disponível nesta janela").first).to_be_visible()
                expect(page.locator('.badge--best-price')).to_have_count(0)
                expect(page.get_by_text("Observação de uma loja")).to_be_visible()
            if name == "unidades-diferentes":
                expect(page.get_by_text("Unidades diferentes entre lojas")).to_be_visible()
                assert "Menor preço" not in body
            if name == "sem-preco-fresco":
                expect(page.get_by_text("Sem preço fresco")).to_be_visible()
                assert "R$" not in body
            if name == "busca-resultado":
                expect(page.get_by_role("link", name=re.compile("Leite Integral 1L"))).to_be_visible()
            if name == "busca-vazia":
                expect(page.get_by_text("Busque um produto para comparar")).to_be_visible()

            audit(page, width, name, path)

            if width in {390, 1440} and name in SHOTS:
                desktop, mobile = SHOTS[name]
                filename = desktop if width == 1440 else mobile
                if filename:
                    page.screenshot(path=str(args.output / filename), full_page=True)

        # Teclado: o primeiro Tab alcança o "pular para o conteúdo" e o Enter leva ao main.
        page.goto(args.url + f"/compare/{PRODUCT}/")
        page.keyboard.press("Tab")
        expect(page.locator(".skip-link")).to_be_focused()
        page.keyboard.press("Enter")
        expect(page.locator("main")).to_be_focused()
        # Navegação por link real, sem JS: da lista de resultados até a comparação.
        page.goto(args.url + "/compare/?q=leite")
        page.get_by_role("link", name=re.compile("Leite Integral 1L")).click()
        expect(page).to_have_url(re.compile(rf"/compare/{PRODUCT}/$"))
        expect(page.locator(".store-row__name", has_text="Mercado Bom Preço")).to_be_visible()
        context.close()

    # Sem JavaScript: a comparação continua funcionando (HTML puro, servidor).
    context = browser.new_context(java_script_enabled=False)
    page = context.new_page()
    page.goto(args.url + f"/compare/{PRODUCT}/", wait_until="networkidle")
    expect(page.locator(".store-row__name", has_text="Mercado Bom Preço")).to_be_visible()
    expect(page.get_by_text("empate entre 2 lojas")).to_be_visible()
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
        "no_javascript": "comparação renderizada sem JS",
        "loading_state_visible": False,
    },
}
(args.output / "comparison-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
print(
    json.dumps(
        {
            "viewport_screen_checks": len(records),
            "axe_violations": report["checks"]["axe_violations"],
            "screenshots": sorted(p.name for p in args.output.glob("*.png")),
            "evidence": str(args.output),
        },
        ensure_ascii=False,
    )
)

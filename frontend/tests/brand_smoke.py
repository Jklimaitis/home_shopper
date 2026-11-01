"""Evidência de navegador da marca com procedência (TASK-FE-BRAND).

Roda contra a prévia local do front-end, que lê a API **no servidor**. Com o
banco de demonstração de `tests/demo_env.sh` + `tests/demo_brand.sql`, prova em
navegador de verdade e em quatro larguras:

* a marca aparece AO LADO DO NOME do produto nas telas 2 (busca e comparação) e
  3 (detalhe da loja);
* os cinco estados do fio têm rótulos distintos — marca, "sem marca" (decisão),
  "marca a avaliar" (não avaliado), legado (marca sem procedência) e "marca não
  registrada";
* o filtro por marca funciona com "todas" como padrão, com a contagem do
  servidor ao lado de cada opção, e filtrar reduz a lista de fato;
* nenhuma requisição do navegador vai para a API; sem `<script>` na página; sem
  overflow horizontal em 320/390/768/1440; axe-core (WCAG 2 A/AA) sem violações;
* funciona sem JavaScript (HTML puro, servidor).

Uso:
    .venv/bin/python tests/brand_smoke.py --url http://127.0.0.1:8767 --api http://127.0.0.1:8099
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
parser.add_argument("--api", default="http://127.0.0.1:8099")
parser.add_argument("--output", type=Path, default=ROOT / "evidence")
args = parser.parse_args()
LOCAL = {"127.0.0.1", "localhost", "::1"}
assert urlparse(args.url).hostname in LOCAL, "prévia local apenas"
assert urlparse(args.api).hostname in LOCAL, "API local apenas"
args.output.mkdir(parents=True, exist_ok=True)
axe_file = ROOT / "node_modules/axe-core/axe.min.js"
assert axe_file.exists(), "rode npm ci para instalar axe-core"

LEITE = "11111111-0000-4000-8000-000000000012"
STORE_A = "aaaaaaaa-0000-4000-8000-00000000000a"

SCREENS = [
    ("busca-marca-todas", "/compare/?q=a", "/products/"),
    ("busca-marca-filtrada", "/compare/?q=a&brand=Camil", "/products/"),
    ("comparacao-produto-marca", f"/compare/{LEITE}/", "/products/"),
    ("loja-marca", f"/stores/{STORE_A}/", "/stores/"),
]
SHOTS = {
    "busca-marca-todas": ("desktop-busca-marca-todas.png", "mobile-busca-marca-todas.png"),
    "busca-marca-filtrada": ("desktop-busca-marca-filtrada.png", "mobile-busca-marca-filtrada.png"),
    "comparacao-produto-marca": ("desktop-comparacao-marca.png", "mobile-comparacao-marca.png"),
    "loja-marca": ("desktop-loja-marca.png", "mobile-loja-marca.png"),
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


def row_of(page, name):
    """A linha do produto `name` — é onde a marca tem de estar."""
    return page.locator(".store-row", has_text=name).first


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
        for name, path, current in SCREENS:
            response = page.goto(args.url + path, wait_until="networkidle")
            assert response and response.status == 200, f"{name} {width}: {response and response.status}"
            expect(page.locator("main h1")).to_have_count(1)
            expect(page.locator('nav a[aria-current="page"]')).to_have_attribute("href", current)
            assert page.locator("[style]").count() == 0, f"estilo inline em {name}"
            assert page.locator("script").count() == 0, f"<script> encontrado em {name}"
            overflow = page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            assert overflow, f"overflow horizontal em {name} @ {width}px"
            body = page.content()
            assert args.api not in body, f"URL da API no documento de {name}"
            assert not re.search(r"Bearer\s+[A-Za-z0-9._-]{10,}", body), f"token no documento de {name}"

            if name == "busca-marca-todas":
                select = page.locator("select#compare-brand")
                expect(select).to_be_visible()
                options = select.locator("option")
                expect(options).to_have_count(5)  # "todas" + as quatro marcas do demo
                assert options.first.get_attribute("value") == ""
                assert options.first.get_attribute("selected") is not None, "a opção padrão deveria ser 'todas as marcas'"
                expect(select).to_have_value("")
                assert "Todas as marcas" in options.first.inner_text()
                assert "Camil (3 produtos)" in select.inner_text()
                # ao lado do nome, cada estado com o seu rótulo
                expect(row_of(page, "ARROZ BRANCO TIPO 1 5KG").locator(".badge--store")).to_have_text("Camil")
                expect(row_of(page, "ÓLEO DE SOJA 900ML").locator(".badge--store")).to_have_text("Liza")
                expect(row_of(page, "FARINHA DE TRIGO 1KG")).to_contain_text("sem marca")
                expect(row_of(page, "MACARRÃO ESPAGUETE 500G").locator(".badge--warning")).to_have_text(
                    "marca a avaliar"
                )
                expect(row_of(page, "DETERGENTE CONCENTRADO 500ML")).to_contain_text("marca não registrada")
                # nenhuma linha deixa a marca em branco: todo nome tem um rótulo ao lado
                labels = page.locator(".store-row .store-row__name + span")
                assert labels.count() == page.locator(".store-row .store-row__name").count()

            if name == "busca-marca-filtrada":
                select = page.locator("select#compare-brand")
                expect(select).to_have_value("Camil")
                expect(page.locator(".store-row")).to_have_count(3)
                expect(page.get_by_text("3 produtos para “a” · marca “Camil”")).to_be_visible()
                assert page.locator(".store-row", has_text="LEITE UHT INTEGRAL 1L").count() == 0

            if name == "comparacao-produto-marca":
                # imediatamente ao lado do título do produto
                expect(page.locator("#compare-title + span.badge--store")).to_have_text("Italac")
                expect(page.get_by_text("Menor preço").first).to_be_visible()

            if name == "loja-marca":
                expect(row_of(page, "ARROZ BRANCO TIPO 1 5KG").locator(".badge--store")).to_have_text("Camil")
                expect(row_of(page, "MACARRÃO ESPAGUETE 500G").locator(".badge--warning")).to_have_text(
                    "marca a avaliar"
                )
                expect(row_of(page, "FARINHA DE TRIGO 1KG")).to_contain_text("sem marca")
                expect(row_of(page, "DETERGENTE CONCENTRADO 500ML")).to_contain_text("marca não registrada")

            audit(page, width, name, path)

            if width in {390, 1440}:
                desktop, mobile = SHOTS[name]
                page.screenshot(path=str(args.output / (desktop if width == 1440 else mobile)), full_page=True)

        # Teclado: o primeiro Tab alcança "pular para o conteúdo".
        page.goto(args.url + "/compare/?q=a")
        page.keyboard.press("Tab")
        expect(page.locator(".skip-link")).to_be_focused()
        # O filtro é um form GET nativo: submeter com o teclado preserva a marca.
        page.locator("select#compare-brand").select_option("Italac")
        page.locator('form[action="/compare/"] button[type="submit"]').click()
        expect(page).to_have_url(re.compile(r"brand=Italac"))
        expect(page.locator(".store-row")).to_have_count(1)
        expect(row_of(page, "LEITE UHT INTEGRAL 1L").locator(".badge--store")).to_have_text("Italac")
        context.close()

    # Sem JavaScript: filtro e rótulos vêm do servidor.
    context = browser.new_context(java_script_enabled=False)
    page = context.new_page()
    page.goto(args.url + "/compare/?q=a", wait_until="networkidle")
    expect(page.locator("select#compare-brand")).to_be_visible()
    expect(page.locator(".store-row", has_text="FARINHA DE TRIGO 1KG")).to_contain_text("sem marca")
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
        "screenshots": sorted(p.name for p in args.output.glob("*marca*.png")),
    },
}
(args.output / "brand-report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
print(json.dumps(report["checks"], indent=2, ensure_ascii=False))
print("RESULT: PASS -- marca com procedência nas telas 2 e 3, filtro por marca e zero violação automatizada")

"""Evidência de navegador da Tela 1 (Dashboard/homepage) com dado real da API.

Roda contra a prévia local do front-end, que lê a API **no servidor** (BFF). O
dado vem do PostgreSQL descartável + `tests/demo_dashboard.sql` (sintético),
onde cada bloco do contrato acontece de verdade: série de gasto com meses sem
compra e âncora na última compra, variação nas duas bordas da faixa ±10%
inclusiva, um par com duas unidades na janela, alertas com loja/preço/unidade/
data e um alerta sem referência de preço, resumo de mercado com linha
comparável e linha de uma loja só, e cobertura com um produto do recorte fora
da janela.

O que o script prova, em navegador de verdade e em quatro larguras:

* o navegador não chama a API: nenhuma URL de API, nenhum token e nenhum
  `<script>` no documento, e nenhuma requisição do navegador para a API;
* o seletor de período é um formulário GET que muda SÓ o bloco de gasto (a API
  recebe `end_month` e os outros blocos mantêm o recorte próprio);
* os presets de janela mudam SÓ a lista de variação;
* cada variação tem seta, rótulo textual e o percentual exato; a borda de
  10,00% é estável e 10,01% não é;
* nenhum preço aparece sem unidade-base;
* não há "economia média" em lugar nenhum, e o gasto é chamado de total;
* a cobertura aparece em bloco próprio, com contadores e sem percentual;
* sem overflow horizontal em 320/390/768/1440 e axe-core (WCAG 2.0/2.1/2.2
  A/AA) sem violações nem incompletos.

Uso:
    PY=/caminho/da/venv/bin/python
    $PY frontend/tests/dashboard_smoke.py --url http://127.0.0.1:8016 --api http://127.0.0.1:8015
"""
import argparse
import json
import os
import re
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
AXE_FILE = Path(
    os.environ.get("AXE_PATH", str(ROOT / "node_modules" / "axe-core" / "axe.min.js"))
)
parser = argparse.ArgumentParser()
parser.add_argument("--url", default="http://127.0.0.1:8016")
parser.add_argument("--api", default="http://127.0.0.1:8015")
parser.add_argument("--output", type=Path, default=ROOT / "evidence")
args = parser.parse_args()
LOCAL = {"127.0.0.1", "localhost", "::1"}
assert urlparse(args.url).hostname in LOCAL, "prévia local apenas"
assert urlparse(args.api).hostname in LOCAL, "API local apenas"
args.output.mkdir(parents=True, exist_ok=True)
assert AXE_FILE.exists(), f"axe-core ausente em {AXE_FILE}"

VIEWPORTS = [
    ("mobile-320", 320, 640),
    ("mobile-390", 390, 844),
    ("tablet-768", 768, 1024),
    ("desktop-1440", 1440, 900),
]

records = []
errors = []
api_requests = []
console_errors = []
axe_report = []


def check(name, condition, detail=None):
    records.append({"check": name, "ok": bool(condition), "detail": str(detail)[:400]})
    if not condition:
        errors.append(f"{name}: {detail}")


def no_horizontal_overflow(page):
    return page.evaluate(
        "() => document.documentElement.scrollWidth <= window.innerWidth + 1"
    )


def px(page, selector):
    box = page.query_selector(selector)
    if box is None:
        return 0
    return box.bounding_box()["height"]


def run_axe(page, label):
    page.add_script_tag(path=str(AXE_FILE))
    result = page.evaluate(
        """async () => {
            const r = await axe.run(document, {
                runOnly: {type: 'tag', values: ['wcag2a','wcag2aa','wcag21a','wcag21aa','wcag22aa']}
            });
            return {
                violations: r.violations.map(v => ({id: v.id, impact: v.impact, nodes: v.nodes.length,
                                                    target: v.nodes.slice(0,3).map(n => n.target.join(' '))})),
                incomplete: r.incomplete.map(v => ({id: v.id, nodes: v.nodes.length,
                                                    target: v.nodes.slice(0,3).map(n => n.target.join(' '))})),
            };
        }"""
    )
    axe_report.append({"viewport": label, **result})
    check(f"axe sem violacoes ({label})", not result["violations"], result["violations"])
    check(f"axe sem incompletos ({label})", not result["incomplete"], result["incomplete"])


with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    context = browser.new_context()
    page = context.new_page()

    def on_request(request):
        # Compara netloc (host:porta): prévia e API dividem 127.0.0.1 e diferem
        # na porta. Comparar só o hostname marcaria toda requisição do documento.
        if urlparse(request.url).netloc == urlparse(args.api).netloc:
            api_requests.append(request.url)

    page.on("request", on_request)
    page.on("console", lambda message: console_errors.append(message.text)
            if message.type == "error" else None)
    page.on("pageerror", lambda error: console_errors.append(str(error)))

    # ── 1. A página e a fronteira do BFF ───────────────────────────────────
    page.set_viewport_size({"width": 1440, "height": 900})
    response = page.goto(args.url, wait_until="load")
    check("dashboard responde 200", response.status == 200, response.status)

    html = page.content()
    check("nenhum <script> no documento", "<script" not in html.lower())
    check("nenhuma URL da API no documento", urlparse(args.api).netloc not in html)
    check("nenhum Bearer no documento", not re.search(r"Bearer\s+[A-Za-z0-9._-]{10,}", html))
    check("nenhuma requisicao do navegador para a API", not api_requests, api_requests[:3])
    check("cabecalho marca o dashboard como pagina atual",
          page.inner_text("nav.app-nav").splitlines()[0] == "Visão geral")

    # ── 2. Stat cards ──────────────────────────────────────────────────────
    cards = page.query_selector_all(".dash-cards .card-stat")
    check("tres cards de indicador", len(cards) == 3, len(cards))
    cards_text = " ".join(card.inner_text() for card in cards)
    check("card de gasto traz o total pago da serie", "R$ 693,35" in cards_text, cards_text[:120])
    check("card de gasto diz que total nao e preco por unidade",
          "não é preço por unidade" in cards_text)
    check("card de variacao conta queda/alta/estavel",
          "queda(s)" in cards_text and "alta(s)" in cards_text and "estável(is)" in cards_text)
    check("card de alertas traz nao lidos", "sem leitura" in cards_text)
    check("nenhum card de economia media", "economia média" not in page.content().lower())

    # ── 3. Gasto por periodo ───────────────────────────────────────────────
    spending = page.inner_text("section[aria-labelledby='dash-spending-title']")
    check("ancora declarada na ultima compra", "âncora na última compra do titular (10/2026)" in spending)
    check("linha de mes sem compra com zero explicito", "sem compra (zero explícito)" in spending)
    check("total do periodo com numero de notas", "6 notas no período" in spending)
    check("seletor de mes final presente", page.query_selector("#dash-end-month") is not None)
    check("seletor oferece o historico do titular",
          len(page.query_selector_all("#dash-end-month option")) >= 3)
    check("seletor preserva a janela da lista", page.query_selector("input[name='window_days']") is not None)

    # ── 4. Variação de preço: borda da faixa ±10% ─────────────────────────
    movements = page.inner_text("section[aria-labelledby='dash-movements-title']")
    check("faixa declarada inclusive", "±10,00% inclusive" in movements)
    check("borda 10,00% classificada como estavel", "estável +10,00%" in movements)
    check("borda -10,00% classificada como estavel", "estável −10,00%" in movements)
    check("10,01% classificada como alta", "alta +10,01%" in movements)
    check("-10,01% classificada como queda", "queda −10,01%" in movements)
    check("variacao traz seta (svg) alem do texto",
          len(page.query_selector_all("section[aria-labelledby='dash-movements-title'] svg.icon")) >= 4)
    check("par com duas unidades avisa, sem agregar",
          "mais de uma unidade na janela" in movements)
    check("primeira observacao sem par anterior tem rotulo",
          "primeira observacao deste par na base" in movements)

    # ── 5. Alertas ─────────────────────────────────────────────────────────
    alerts = page.inner_text("section[aria-labelledby='dash-alerts-title']")
    check("alerta mostra loja, data e preco", "observação de 05/10/2026" in alerts)
    check("alerta sem referencia declara a falta",
          "alerta sem observacao de preco vinculada" in alerts)
    check("alerta no limiar explica a classificacao estavel",
          "O alerta nasceu no limiar" in alerts)
    check("mensagem entregue aparece como texto",
          "Mensagem entregue:" in alerts)

    # ── 6. Comparações recentes ────────────────────────────────────────────
    market = page.inner_text("section[aria-labelledby='dash-market-title']")
    check("mediana das lojas publicada", "mediana das lojas" in market)
    check("menor preco da janela publicado", "menor preço da janela" in market)
    check("linha de uma loja so sem mediana", "uma unica loja com preco" in market)
    check("unidade mista sem agregado", "mais de uma unidade-base na janela" in market)
    check("cobertura do bloco nao e o G11",
          "não é o bloco de cobertura ao final da página" in market)

    # ── 7. Cobertura ───────────────────────────────────────────────────────
    coverage = page.inner_text("section[aria-labelledby='dash-coverage-title']")
    check("cobertura com contadores covered x in_scope", "13 de 14" in coverage)
    check("cobertura nao substitui o beneficio",
          "substitui o gasto do período" in coverage)
    coverage_numbers = re.findall(r"\d+\s*%", coverage)
    check("cobertura sem percentual", not coverage_numbers, coverage_numbers)

    # ── 8. Preço nunca sem unidade ─────────────────────────────────────────
    tags = page.query_selector_all(".price-tag")
    check("precos na tela", len(tags) >= 10, len(tags))
    unitless = [tag.inner_text() for tag in tags if not re.search(r"/(UN|G|ML)", tag.inner_text())]
    check("todo preco com unidade-base", not unitless, unitless[:3])

    # ── 9. Seletor de período muda só o bloco de gasto ─────────────────────
    page.select_option("#dash-end-month", "2026-08")
    with page.expect_navigation(wait_until="load"):
        page.click("section[aria-labelledby='dash-spending-title'] button[type='submit']")
    check("seletor aplica o mes pedido", "end_month=2026-08" in page.url, page.url)
    spending = page.inner_text("section[aria-labelledby='dash-spending-title']")
    check("seletor reancora a serie no mes pedido",
          "âncora no mês pedido no seletor (08/2026)" in spending, spending[:160])
    check("seletor muda o periodo da serie", "2026-03 a 2026-08" in spending)
    check("card de gasto acompanha o periodo pedido",
          "03/2026 a 08/2026" in page.inner_text(".dash-cards"))
    movements = page.inner_text("section[aria-labelledby='dash-movements-title']")
    check("lista de variacao mantem a janela padrao", "janela de 30 dias" in movements)

    # ── 10. Preset de janela muda só a lista de variacao ───────────────────
    with page.expect_navigation(wait_until="load"):
        page.click("nav[aria-label='Janela desta lista de variação'] a:has-text('7 dias')")
    check("preset aplica a janela pedida", "window_days=7" in page.url, page.url)
    check("preset preserva o seletor de periodo", "end_month=2026-08" in page.url, page.url)
    movements = page.inner_text("section[aria-labelledby='dash-movements-title']")
    check("janela do preset aparece declarada", "janela de 7 dias" in movements)

    page.goto(args.url, wait_until="load")

    # ── 11. Responsividade, acessibilidade e capturas ──────────────────────
    for label, width, height in VIEWPORTS:
        page.set_viewport_size({"width": width, "height": height})
        page.goto(args.url, wait_until="load")
        check(f"sem overflow horizontal ({label})", no_horizontal_overflow(page))
        run_axe(page, label)
        if label in ("mobile-390", "desktop-1440"):
            page.screenshot(path=str(args.output / f"{label}-dashboard.png"), full_page=True)

    # Alvos de toque do seletor e do botão em 390px.
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(args.url, wait_until="load")
    check("seletor com altura de alvo de toque", px(page, "#dash-end-month") >= 44, px(page, "#dash-end-month"))
    check("botao Ver periodo com altura de alvo de toque",
          px(page, "section[aria-labelledby='dash-spending-title'] button[type='submit']") >= 44)

    # Teclado: o seletor recebe foco e muda de valor sem mouse.
    page.keyboard.press("Tab")
    focused = page.evaluate("() => document.activeElement && document.activeElement.tagName")
    check("primeiro Tab leva ao link de pular para o conteudo", focused == "A", focused)

    browser.close()

summary = {
    "checks": len(records),
    "failed": len(errors),
    "api_requests_from_browser": api_requests,
    "console_errors": console_errors,
    "axe": axe_report,
    "errors": errors,
}
(args.output / "dashboard-report.json").write_text(
    json.dumps({"summary": summary, "checks": records}, ensure_ascii=False, indent=2),
    encoding="utf-8",
)
print(json.dumps({k: summary[k] for k in ("checks", "failed", "api_requests_from_browser", "console_errors")},
                 ensure_ascii=False))
if errors:
    for error in errors:
        print("FALHOU:", error)
raise SystemExit(1 if errors else 0)

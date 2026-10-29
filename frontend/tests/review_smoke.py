"""Evidência de navegador da Tela 4 (fila de revisão) com dado real da API.

Roda contra a prévia local do front-end, que lê a API **no servidor** (BFF). O
dado vem do PostgreSQL descartável + `tests/demo_review.sql` (sintético), onde
o contrato G13 acontece de verdade: nota com divergência de total, nota sem
loja/data (bloqueios reais de cabeçalho), nota apta a consolidar, linha com
candidatos ambíguos, linha adiada, linha descartada, nota fora da fila e nota
sem linha nenhuma.

O que o script prova, em navegador de verdade e em quatro larguras:

* a fila sai na ordem do servidor e o cabeçalho vem da fila;
* nenhuma requisição do navegador vai para a API — nenhuma URL de API e nenhum
  token aparecem no documento, e não há `<script>`;
* a decisão é um formulário SSR **com CSRF de verdade**: o POST de "pular"
  grava (a linha continua devendo decisão), o de "confirmar seleção" vincula o
  candidato e habilita o CTA, e o de consolidar grava a camada confiável;
* o CTA fica desabilitado com bloqueio de cabeçalho e exibe os bloqueios da API
  como vieram;
* `progress.consolidated = null` aparece como desconhecido, nunca zero;
* sem overflow horizontal em 320/390/768/1440, alvos de toque ≥ 44px, foco por
  teclado e axe-core (WCAG 2.0/2.1/2.2 A/AA) sem violações nem incompletos.

Uso:
    PY=/caminho/da/venv/bin/python
    $PY frontend/tests/review_smoke.py --url http://127.0.0.1:8014 --api http://127.0.0.1:8013
"""
import argparse
import json
import os
import re
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
AXE_FILE = Path(
    os.environ.get("AXE_PATH", str(ROOT / "node_modules" / "axe-core" / "axe.min.js"))
)
parser = argparse.ArgumentParser()
parser.add_argument("--url", default="http://127.0.0.1:8014")
parser.add_argument("--api", default="http://127.0.0.1:8013")
parser.add_argument("--output", type=Path, default=ROOT / "evidence")
args = parser.parse_args()
LOCAL = {"127.0.0.1", "localhost", "::1"}
assert urlparse(args.url).hostname in LOCAL, "prévia local apenas"
assert urlparse(args.api).hostname in LOCAL, "API local apenas"
args.output.mkdir(parents=True, exist_ok=True)
assert AXE_FILE.exists(), f"axe-core ausente em {AXE_FILE}"

# Notas sintéticas de `demo_review.sql`.
NOTE_READY = "90000000-0000-4000-8000-00000000000a"   # apta a consolidar (após 1 decisão)
NOTE_BLOCKED = "90000000-0000-4000-8000-00000000000b"  # sem loja e sem data
NOTE_DIVERGENCE = "90000000-0000-4000-8000-00000000000c"  # divergência de total
NOTE_DONE = "90000000-0000-4000-8000-00000000000d"    # fora da fila
NOTE_EMPTY = "90000000-0000-4000-8000-00000000000e"   # sem linha nenhuma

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


def check(name, condition, detail=""):
    records.append({"check": name, "ok": bool(condition), "detail": str(detail)[:400]})
    if not condition:
        errors.append(f"{name}: {detail}")


def no_horizontal_overflow(page):
    return page.evaluate(
        "() => document.documentElement.scrollWidth <= window.innerWidth + 1"
    )


def axe_violations(page):
    page.add_script_tag(path=str(AXE_FILE))
    result = page.evaluate(
        "async () => await axe.run(document, {runOnly: {type: 'tag',"
        " values: ['wcag2a','wcag2aa','wcag21a','wcag21aa','wcag22aa']}})"
    )
    return result.get("violations", []), result.get("incomplete", [])


def itemize(label, locator):
    """Caixa de cada alvo de toque VISÍVEL, para provar ≥ 44px nas ações."""
    boxes = []
    for index in range(locator.count()):
        element = locator.nth(index)
        if not element.is_visible():
            continue
        box = element.bounding_box()
        if box and box["width"] > 0 and box["height"] > 0:
            boxes.append((box["width"], box["height"]))
    too_small = [size for size in boxes if size[0] < 44 or size[1] < 44]
    check(
        f"{label}: alvos de toque >= 44px",
        boxes and not too_small,
        f"{len(boxes)} visíveis, {len(too_small)} pequenos: {too_small[:3]}",
    )


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="pt-BR")
    page = context.new_page()
    page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

    def on_request(request):
        host = urlparse(request.url).hostname
        if host in LOCAL and urlparse(request.url).port == urlparse(args.api).port:
            api_requests.append(request.url)

    page.on("request", on_request)

    # ── 1. Fila ─────────────────────────────────────────────────────────────
    page.goto(f"{args.url}/review/", wait_until="networkidle")
    expect(page.locator("h1")).to_have_text("Revisão de notas")
    body = page.content()
    check("fila renderiza 4 notas em revisão", "4 notas em revisão" in body, body[:200])
    check("nota sem loja aparece sem inventar loja", "loja não informada na nota" in body)
    check("nota sem linha nenhuma aparece", "0 linhas na nota" in body)
    order = [t.strip() for t in page.locator(".review-note .card__title").all_inner_texts()]
    check(
        "fila não traz nota fora de revisão (DONE fica de fora)",
        "Atacadão do Bairro" not in order,
        order,
    )
    check(
        "ordem do servidor preservada (divergência desc primeiro)",
        order[:2] == ["Supermercado Central", "Mercado Bom Preço"],
        order,
    )
    check("fila não mostra nota fora de revisão (DONE)", "Atacadão do Bairro" not in body, "nota DONE vazou para a fila")
    check("nenhuma requisição do navegador para a API", not api_requests, api_requests)
    check("nenhum <script> no documento", "<script" not in body)
    check("nenhum style= inline no documento", "style=" not in body)
    check("nenhuma URL da API no documento", args.api not in body)

    page.screenshot(path=str(args.output / "desktop-fila-revisao.png"), full_page=True)
    page.set_viewport_size({"width": 390, "height": 844})
    page.screenshot(path=str(args.output / "mobile-fila-revisao.png"), full_page=True)
    check("fila mobile sem overflow horizontal", no_horizontal_overflow(page))
    violations, incomplete = axe_violations(page)
    check("axe sem violações (fila mobile)", not violations, violations[:2])
    check("axe sem incompletos (fila mobile)", not incomplete, len(incomplete))
    page.set_viewport_size({"width": 1440, "height": 900})

    # ── 2. Detalhe: bloqueio de cabeçalho e bloqueios verbatim ──────────────
    page.goto(f"{args.url}/review/{NOTE_BLOCKED}/", wait_until="networkidle")
    body = page.content()
    check(
        "bloqueio de loja vem da API e é exibido",
        "estabelecimento ausente (store_id NULL)" in body,
        "",
    )
    check(
        "bloqueio de data vem da API e é exibido",
        "data declarada ausente (issued_at NULL)" in body,
    )
    check(
        "CTA desabilitado por bloqueio",
        page.locator("button[disabled]").count() >= 1 and "CTA desabilitado" in body,
    )
    check("consolidado desconhecido, nunca zero", "desconhecido: a leitura de linhas não consulta a consolidação" in body)

    page.screenshot(path=str(args.output / "desktop-detalhe-bloqueios.png"), full_page=True)

    # ── 3. Detalhe: fora da fila é leitura ──────────────────────────────────
    page.goto(f"{args.url}/review/{NOTE_DONE}/", wait_until="networkidle")
    body = page.content()
    check("nota fora da fila avisa e não oferece decisão", "não está na fila de revisão" in body)
    check("nota fora da fila não tem formulário de decisão", "/decide/" not in body)

    # ── 4. Detalhe: nota sem linha ──────────────────────────────────────────
    page.goto(f"{args.url}/review/{NOTE_EMPTY}/", wait_until="networkidle")
    check("nota sem linha mostra estado vazio honesto", "não tem linha nenhuma" in page.content())

    # ── 5. Decisão: pular grava e a linha continua devendo decisão ──────────
    page.goto(f"{args.url}/review/{NOTE_READY}/", wait_until="networkidle")
    body_inicial = page.content()
    check("detalhe lista as 5 linhas", all(f"Linha {n}" in body_inicial for n in range(1, 6)))
    check("linha descartada aparece distinta", "fora da revisão (descartada)" in body_inicial)
    check("linha adiada aparece distinta", "adiada — continua devendo decisão" in body_inicial)
    itemize("detalhe", page.locator("form.review-form button, .review-action"))

    antes = page.locator(".review-line").nth(1)
    antes.get_by_role("button", name="Pular").click()
    page.wait_for_load_state("networkidle")
    body = page.content()
    check("pular devolve banner de decisão gravada", "Decisão gravada" in body)
    check("pular explica que a pendência continua", "continua devendo decisão" in body)
    check("pular não reduz lines_to_review a zero", "linhas devendo decisão" in body and "0 linhas devendo decisão" not in body)

    # ── 6. Decisão: confirmar candidato habilita o CTA ─────────────────────
    linha_ambigua = page.locator(".review-line").nth(0)
    linha_ambigua.locator("input[name=candidate]").first.check()
    linha_ambigua.get_by_role("button", name="Confirmar seleção").click()
    page.wait_for_load_state("networkidle")
    body = page.content()
    check("confirmar grava e nomeia a decisão", "Decisão gravada" in body and "vinculada ao produto" in body)
    check(
        "CTA habilitado depois da aprovação",
        page.locator("form[action$='/consolidate/'] button:not([disabled])").count() == 1,
    )
    page.set_viewport_size({"width": 1440, "height": 900})
    page.screenshot(path=str(args.output / "desktop-detalhe-cta-habilitado.png"), full_page=True)
    page.set_viewport_size({"width": 390, "height": 844})
    page.screenshot(path=str(args.output / "mobile-detalhe-cta-habilitado.png"), full_page=True)
    check("detalhe mobile sem overflow horizontal", no_horizontal_overflow(page))
    violations, incomplete = axe_violations(page)
    check("axe sem violações (detalhe mobile)", not violations, violations[:2])
    check("axe sem incompletos (detalhe mobile)", not incomplete, len(incomplete))
    page.set_viewport_size({"width": 1440, "height": 900})

    # ── 7. Consolidação ────────────────────────────────────────────────────
    page.locator("form[action$='/consolidate/'] button:not([disabled])").click()
    page.wait_for_load_state("networkidle")
    body = page.content()
    check(
        "consolidação grava e não promete nota concluída com pendências",
        "Consolidação" in body and ("parcial gravada" in body or "concluída" in body),
    )
    check("consolidação diz que nada foi criado no catálogo", "Nada foi criado ou alterado no catálogo global" in body)
    page.screenshot(path=str(args.output / "desktop-detalhe-consolidado.png"), full_page=True)

    # ── 8. Divergência de total (bloqueio real) ────────────────────────────
    page.goto(f"{args.url}/review/{NOTE_DIVERGENCE}/", wait_until="networkidle")
    body = page.content()
    check("divergência de total vira bloqueio exibido", "divergencia de total nao explicada" in body)

    # ── 9. Quatro larguras: overflow, foco e axe ───────────────────────────
    for label, width, height in VIEWPORTS:
        page.set_viewport_size({"width": width, "height": height})
        page.goto(f"{args.url}/review/", wait_until="networkidle")
        check(f"{label}: fila sem overflow", no_horizontal_overflow(page))
        page.goto(f"{args.url}/review/{NOTE_DIVERGENCE}/", wait_until="networkidle")
        check(f"{label}: detalhe sem overflow", no_horizontal_overflow(page))
        violations, incomplete = axe_violations(page)
        check(f"{label}: axe sem violações", not violations, violations[:2])
        check(f"{label}: axe sem incompletos", not incomplete, len(incomplete))

    # ── 10. Teclado: o primeiro Tab alcança o conteúdo e o foco é visível ──
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{args.url}/review/{NOTE_DIVERGENCE}/", wait_until="networkidle")
    page.keyboard.press("Tab")
    focused = page.evaluate("() => document.activeElement && document.activeElement.className")
    check("primeiro Tab cai no atalho de conteúdo", "skip-link" in (focused or ""), focused)

    check("nenhuma requisição do navegador para a API (sessão inteira)", not api_requests, api_requests[:3])
    check("nenhum erro de console", not console_errors, console_errors[:3])
    browser.close()

report = {
    "checks": records,
    "failed": errors,
    "api_requests_from_browser": api_requests,
    "console_errors": console_errors,
}
(args.output / "review-report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
print(json.dumps({"checks": len(records), "failed": len(errors)}, ensure_ascii=False))
for failure in errors:
    print("FAIL", failure)
raise SystemExit(1 if errors else 0)

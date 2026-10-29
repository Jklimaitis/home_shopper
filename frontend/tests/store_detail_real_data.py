"""Evidência da Tela 3 contra a API real do banco de desenvolvimento do titular.

Diferente de `store_detail_smoke.py` (dados sintéticos, estados controlados),
aqui a página é servida a partir de `GET /stores/{id}/products` sobre o banco de
desenvolvimento já carregado — o estado real do dado hoje: todas as observações
do titular estão em uma loja só, então **todo** produto cai em "sem base
comparável". É exatamente o caso em que a tela não pode escrever zero.

Uso:
    frontend/.venv/bin/python frontend/tests/store_detail_real_data.py \
        --url http://127.0.0.1:8766 --store <uuid-da-loja>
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
parser.add_argument("--url", default="http://127.0.0.1:8766")
parser.add_argument("--store", required=True)
parser.add_argument("--output", type=Path, default=ROOT / "evidence")
args = parser.parse_args()
assert urlparse(args.url).hostname in {"127.0.0.1", "localhost", "::1"}, "prévia local apenas"
args.output.mkdir(parents=True, exist_ok=True)
axe_file = ROOT / "node_modules/axe-core/axe.min.js"
assert axe_file.exists(), "rode npm ci para instalar axe-core"

records = []
with sync_playwright() as p:
    browser = p.chromium.launch()
    for width, height, label in [(390, 844, "mobile"), (1440, 1000, "desktop")]:
        context = browser.new_context(viewport={"width": width, "height": height})
        page = context.new_page()
        for name, path in [
            ("lista-lojas-real", "/stores/"),
            ("detalhe-loja-real", f"/stores/{args.store}/"),
        ]:
            response = page.goto(args.url + path, wait_until="networkidle")
            assert response and response.status == 200, f"{name}: {response and response.status}"
            expect(page.locator("main h1")).to_have_count(1)
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            body = page.content()
            assert "<script" not in body
            assert page.locator("[style]").count() == 0
            page.add_script_tag(path=str(axe_file))
            audit = page.evaluate(
                """async () => {
                    const r = await axe.run(document, {runOnly: {type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa']}});
                    return {violations: r.violations, incomplete: r.incomplete};
                }"""
            )
            assert not audit["violations"], json.dumps(audit["violations"], ensure_ascii=False)
            assert not audit["incomplete"], json.dumps(audit["incomplete"], ensure_ascii=False)
            if name == "detalhe-loja-real":
                prices = page.locator(".price-tag").all_inner_texts()
                assert prices, "nenhum preço renderizado"
                for text in prices:
                    assert re.search(r"/(UN|G|ML)$", text.strip()), f"preço sem unidade: {text!r}"
                assert page.locator(".store-vs__no-base").count() > 0, "dado real com base?"
                total = page.locator(".store-result .badge.badge--store").first.inner_text()
                records.append(
                    {
                        "screen": name,
                        "viewport": label,
                        "price_rows": len(prices),
                        "no_base_rows": page.locator(".store-vs__no-base").count(),
                        "with_base_rows": page.locator(".store-delta").count(),
                        "total_label": total,
                        "axe_violations": len(audit["violations"]),
                        "axe_incomplete": len(audit["incomplete"]),
                    }
                )
            else:
                records.append(
                    {
                        "screen": name,
                        "viewport": label,
                        "stores_listed": page.locator(".store-row--link").count(),
                        "axe_violations": len(audit["violations"]),
                        "axe_incomplete": len(audit["incomplete"]),
                    }
                )
            if width in {390, 1440}:
                page.screenshot(
                    path=str(args.output / f"{label}-{name}.png"), full_page=True
                )
        context.close()
    browser.close()

report = {"url": args.url, "store": args.store, "records": records}
(args.output / "store-detail-real-data.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2)
)
print(json.dumps(report, ensure_ascii=False))

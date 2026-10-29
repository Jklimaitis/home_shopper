"""Run browser checks against a local shell preview and save real evidence.

No authentication, API calls, real purchases or production services are used.
"""
import argparse
import json
import os
from pathlib import Path
from urllib.parse import quote_plus, urlparse

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / ".venv/browsers"))
parser = argparse.ArgumentParser()
parser.add_argument("--url", default="http://127.0.0.1:8765")
parser.add_argument("--output", type=Path, default=ROOT / "evidence")
args = parser.parse_args()
assert urlparse(args.url).hostname in {"127.0.0.1", "localhost", "::1"}, "Local previews only"
args.output.mkdir(parents=True, exist_ok=True)
axe_file = ROOT / "node_modules/axe-core/axe.min.js"
assert axe_file.exists(), "Run npm ci to install axe-core"
records = []
errors = []
external_requests = []
paths = ["/", "/products/", "/stores/", "/review/"]

with sync_playwright() as p:
    browser = p.chromium.launch()
    for width, height in [(320, 812), (390, 844), (768, 1024), (1440, 1000)]:
        context = browser.new_context(viewport={"width": width, "height": height}, java_script_enabled=True)
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda request: external_requests.append(request.url) if urlparse(request.url).hostname not in {"127.0.0.1", "localhost", "::1"} else None)
        for path in paths:
            response = page.goto(args.url + path, wait_until="networkidle")
            assert response and response.status == 200
            expect(page.locator("main h1")).to_have_count(1)
            expect(page.locator('nav a[aria-current="page"]')).to_have_attribute("href", path)
            expect(page.get_by_role("searchbox", name="Buscar produto")).to_be_visible()
            assert page.locator("[style]").count() == 0
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), f"Overflow at {width} {path}"
            for link in page.locator(".app-nav a").all():
                expect(link).to_be_visible()
                box = link.bounding_box()
                assert box and box["height"] >= 40
                assert box["x"] >= 0 and box["x"] + box["width"] <= width
            assert page.locator(".app-search").evaluate("el => getComputedStyle(el).display") == "flex", "Tailwind layout missing"
            assert page.locator(".app-search").evaluate("el => getComputedStyle(el).gap === getComputedStyle(el).getPropertyValue('--space-xs').trim()"), "DS gap not applied"
            assert page.locator("main").evaluate("el => getComputedStyle(el).rowGap === getComputedStyle(el).getPropertyValue('--space-xxl').trim()"), "DS main gap not applied"
            page.add_script_tag(path=str(axe_file))
            audit = page.evaluate("""async () => {
                const result = await axe.run(document, {runOnly: {type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa']}});
                return {violations: result.violations, incomplete: result.incomplete};
            }""")
            record = {"width": width, "height": height, "path": path, "status": response.status,
                      "axe_violations": audit["violations"], "axe_incomplete": audit["incomplete"]}
            records.append(record)
            (args.output / "browser-report.json").write_text(json.dumps({"checks": records}, ensure_ascii=False, indent=2))
            assert not audit["violations"], json.dumps(audit["violations"], ensure_ascii=False)
            assert not audit["incomplete"], json.dumps(audit["incomplete"], ensure_ascii=False)
            if width in {390, 1440}:
                filename = f"{'desktop' if width == 1440 else 'mobile'}-{'dashboard' if path == '/' else path.strip('/')}.png"
                page.screenshot(path=str(args.output / filename), full_page=True)
            # Exercise actual anchor navigation, not just direct URL entry.
            for link_path in paths:
                page.locator(f'.app-nav a[href="{link_path}"]').click()
                expect(page.locator('nav a[aria-current="page"]')).to_have_attribute("href", link_path)
            page.goto(args.url + path)
            page.keyboard.press("Tab")
            expect(page.locator(".skip-link")).to_be_focused()
            page.keyboard.press("Enter")
            expect(page.locator("main")).to_be_focused()
            assert page.locator(".app-header").bounding_box()["y"] == 0
        # Keyboard-only search, including HTML escaping.
        page.goto(args.url)
        page.keyboard.press("Tab")  # skip
        page.keyboard.press("Tab")  # brand
        page.keyboard.press("Tab")  # search
        expect(page.get_by_role("searchbox")).to_be_focused()
        query = '<script>alert("x")</script> leite'
        page.keyboard.type(query)
        page.keyboard.press("Enter")
        expect(page).to_have_url(args.url + "/products/?q=" + quote_plus(query))
        expect(page.get_by_role("searchbox")).to_have_value(query)
        expect(page.locator("#query-title")).to_have_text("Busca solicitada: " + query)
        assert page.locator("script:not([src])").count() == 0
        context.close()
    # Native navigation and search must work with JavaScript disabled too.
    context = browser.new_context(java_script_enabled=False)
    page = context.new_page()
    page.goto(args.url)
    page.get_by_role("link", name="Revisão de notas", exact=True).click()
    expect(page.locator('nav a[aria-current="page"]')).to_have_attribute("href", "/review/")
    page.get_by_role("searchbox").fill("café")
    page.get_by_role("button", name="Buscar", exact=True).click()
    expect(page.locator("#query-title")).to_have_text("Busca solicitada: café")
    context.close()
    browser.close()
assert not errors, errors
assert not external_requests, external_requests
report = {"checks": records, "browser_errors": errors, "external_requests": external_requests,
          "keyboard_search": "passed at all four widths", "no_javascript": "passed"}
(args.output / "browser-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
print(json.dumps({"viewport_route_checks": len(records), "axe_violations": sum(len(r["axe_violations"]) for r in records), "evidence": str(args.output), "keyboard": "passed", "no_javascript": "passed"}, ensure_ascii=False))

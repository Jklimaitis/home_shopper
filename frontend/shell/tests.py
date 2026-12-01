"""Read-only route, template, token and isolation checks; no DB required."""
import re
import subprocess
from pathlib import Path
from django.conf import settings
from django.test import SimpleTestCase
from django.urls import reverse
from .views import SCREENS

ROOT = Path(settings.BASE_DIR)


def _relative_luminance(color):
    """Luminância relativa de uma cor `#rrggbb` (WCAG 2.x)."""
    channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast_ratio(background, foreground):
    high, low = sorted((_relative_luminance(background), _relative_luminance(foreground)), reverse=True)
    return (high + 0.05) / (low + 0.05)


# `/` deixou de ser placeholder: o Dashboard lê cinco rotas no servidor
# (`shell/dashboard_views.py`, testes em `shell/tests_dashboard.py`).
# `/stores/` (TASK-FE-005), `/review/` (TASK-FE-006) e `/products/`
# (comparação) também são BFF. Com as quatro telas integradas, o placeholder
# do shell FE-001 não é mais servido por nenhuma rota — `page()` fica sem uso e
# os laços abaixo ficam vazios de propósito.
INTEGRATED_SCREENS = {"dashboard", "stores", "review", "products"}
PLACEHOLDER_SCREENS = {
    key: screen for key, screen in SCREENS.items() if key not in INTEGRATED_SCREENS
}



class ShellTests(SimpleTestCase):
    # WCAG 2.x AA para texto pequeno: o rótulo do badge é 12px/700.
    BADGE_MIN_RATIO = 4.5
    # Variantes publicadas no guia, todas com a razão medida em DESIGN.md
    # ("Contraste por variante"). Variante nova fora daqui falha o gate.
    BADGE_VARIANTS = {
        "price-drop", "price-rise", "price-stable", "best-price",
        "success", "attention", "warning", "critical", "store",
        "attention-soft", "success-soft", "critical-soft",
    }

    def test_all_screens_render_the_shared_shell_and_one_current_link(self):
        for key, screen in PLACEHOLDER_SCREENS.items():
            with self.subTest(screen=key):
                response = self.client.get(reverse(f"shell:{key}"))
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, "base.html")
                self.assertContains(response, screen["title"])
                self.assertContains(response, 'aria-current="page"', count=1)
                self.assertContains(response, 'class="pill-tab"', count=4)
                self.assertContains(response, 'role="search"')
                self.assertContains(response, 'name="q"')
                self.assertContains(response, '/static/design_system/tokens.css')
                self.assertContains(response, '/static/design_system/design-system.css')
                self.assertNotContains(response, 'style=')
                self.assertNotContains(response, '<script')
                self.assertNotContains(response, 'R$')

    def test_shell_is_read_only(self):
        for key in PLACEHOLDER_SCREENS:
            with self.subTest(screen=key):
                url = reverse(f"shell:{key}")
                self.assertEqual(self.client.head(url).status_code, 200)
                self.assertEqual(self.client.post(url).status_code, 405)

    def test_unknown_route_is_not_silently_routed_to_dashboard(self):
        self.assertEqual(self.client.get("/not-a-screen/").status_code, 404)

    def test_no_database_apps_or_api_coupling(self):
        self.assertEqual(settings.DATABASES["default"]["ENGINE"], "django.db.backends.dummy")
        self.assertEqual(settings.INSTALLED_APPS, ["django.contrib.staticfiles", "shell"])
        source = (ROOT / "shell/views.py").read_text()
        self.assertNotRegex(source, r"import (requests|httpx|psycopg2)|from (api|database)")

    def test_css_uses_existing_tokens_without_visual_literals(self):
        tokens = (ROOT.parent / "design_system/tokens.css").read_text()
        defined = set(re.findall(r"(--[\w-]+)\s*:", tokens))
        for relative in [
            "static/frontend/shell.css",
            "static/frontend/store_detail.css",
            "static/frontend/review.css",
            "static/frontend/dashboard.css",
            "static/frontend/layout.css",
            "styles/layout.css",
        ]:
            with self.subTest(file=relative):
                content = (ROOT / relative).read_text()
                used = set(re.findall(r"var\((--[\w-]+)\)", content))
                self.assertFalse(used - defined, f"Undefined tokens: {used - defined}")
                self.assertNotRegex(content, r"#[0-9a-fA-F]{3,8}\b|(?:rgb|hsl)a?\(")
                without_media = re.sub(r"@media[^{}]+\{", "", content)
                without_media = re.sub(r"--breakpoint-[\w-]+:.*", "", without_media)
                self.assertNotRegex(without_media, r"\b\d+(?:\.\d+)?(?:px|rem|em)\b")

    def test_badge_variants_meet_wcag_aa_contrast(self):
        """O rótulo do badge é 12px/700: texto pequeno, mínimo 4,5:1 (WCAG AA).

        Réguas e decisões em DESIGN.md, seção "Contraste por variante".
        """
        design_system = ROOT.parent / "design_system"
        tokens = dict(re.findall(
            r"(--[\w-]+)\s*:\s*(#[0-9a-fA-F]{6})\b",
            (design_system / "tokens.css").read_text(),
        ))
        css = (design_system / "design-system.css").read_text()

        def declared_tokens(block):
            """Fundo e plano de frente de um bloco, como nomes de token."""
            found = {}
            for prop in ("background", "color"):
                match = re.search(rf"(?<![\w-]){prop}\s*:\s*var\((--[\w-]+)\)", block)
                if match:
                    found[prop] = match.group(1)
            return found

        base = re.search(r"\.badge\s*\{([^}]*)\}", css)
        if base is None:
            self.fail("design-system.css não declara mais a base `.badge`")
        base_declared = declared_tokens(base.group(1))
        variants = {
            name: declared_tokens(block)
            for name, block in re.findall(r"\.badge--([\w-]+)\s*\{([^}]*)\}", css)
        }

        rows = [f"{'variante':16} {'texto':22} {'fundo':22} {'razão':>8}", "-" * 72]
        defects = []
        for name, declared in {"(padrão)": base_declared, **variants}.items():
            merged = {**base_declared, **declared}
            background, foreground = merged.get("background"), merged.get("color")
            if not background or not foreground:
                defects.append(f".badge--{name}: fundo ou plano de frente não declarado em token")
                continue
            if background not in tokens or foreground not in tokens:
                defects.append(f".badge--{name}: token ausente de tokens.css ({background}, {foreground})")
                continue
            ratio = _contrast_ratio(tokens[background], tokens[foreground])
            rows.append(f"{name:16} {foreground:22} {background:22} {ratio:7.2f}:1")
            if ratio < self.BADGE_MIN_RATIO:
                defects.append(
                    f".badge--{name} mede {ratio:.2f}:1 (mínimo {self.BADGE_MIN_RATIO}:1 para texto pequeno)"
                )

        unknown = sorted(set(variants) - self.BADGE_VARIANTS)
        if unknown:
            defects.append(
                "variante nova sem medição publicada: " + ", ".join(f".badge--{n}" for n in unknown)
                + " — medir, registrar em DESIGN.md e incluir em BADGE_VARIANTS"
            )
        missing = sorted(self.BADGE_VARIANTS - set(variants))
        if missing:
            defects.append("variante publicada ausente do CSS: " + ", ".join(f".badge--{n}" for n in missing))

        self.assertEqual(defects, [], "Contraste WCAG AA dos badges:\n" + "\n".join(rows + ["", *defects]))

    def test_protected_trees_are_byte_identical_to_base(self):
        changed = subprocess.check_output([
            "git", "diff", "--name-only", "HEAD", "--", "api/", "design_system/",
        ], cwd=ROOT.parent, text=True)
        untracked = subprocess.check_output([
            "git", "ls-files", "--others", "--exclude-standard", "api/", "design_system/",
        ], cwd=ROOT.parent, text=True)
        self.assertEqual(changed, "")
        self.assertEqual(untracked, "")

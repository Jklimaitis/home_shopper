"""Read-only route, template, token and isolation checks; no DB required."""
import re
import subprocess
from pathlib import Path
from django.conf import settings
from django.test import SimpleTestCase
from django.urls import reverse
from .views import SCREENS

ROOT = Path(settings.BASE_DIR)

# `/stores/` deixou de ser placeholder na TASK-FE-005 (lista de lojas lê a API no
# servidor) e `/review/` deixou de ser na TASK-FE-006 (fila de revisão também é
# BFF). Os testes dessas telas — inclusive os que dispensam a API — estão em
# `shell/tests_store.py` e `shell/tests_review.py`; aqui ficam só as telas
# estáticas do shell FE-001.
INTEGRATED_SCREENS = {"stores", "review"}
PLACEHOLDER_SCREENS = {
    key: screen for key, screen in SCREENS.items() if key not in INTEGRATED_SCREENS
}



class ShellTests(SimpleTestCase):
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

    def test_query_is_preserved_and_escaped_in_text_and_attribute(self):
        query = '\"><script>alert(1)</script>'
        response = self.client.get(reverse("shell:products"), {"q": query})
        self.assertContains(response, '&lt;script&gt;alert(1)&lt;/script&gt;', count=2)
        self.assertNotContains(response, "<script>")
        self.assertContains(response, "Nenhuma consulta foi enviada ao catálogo")

    def test_empty_search_still_shows_honest_placeholder(self):
        response = self.client.get(reverse("shell:products"), {"q": ""})
        self.assertNotContains(response, "Busca solicitada:")
        self.assertContains(response, "Nenhum produto ou preço foi carregado")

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

    def test_protected_trees_are_byte_identical_to_base(self):
        changed = subprocess.check_output([
            "git", "diff", "--name-only", "HEAD", "--", "api/", "design_system/",
        ], cwd=ROOT.parent, text=True)
        untracked = subprocess.check_output([
            "git", "ls-files", "--others", "--exclude-standard", "api/", "design_system/",
        ], cwd=ROOT.parent, text=True)
        self.assertEqual(changed, "")
        self.assertEqual(untracked, "")

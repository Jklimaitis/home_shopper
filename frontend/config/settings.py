"""Local shell preview only. Production hosting/auth belong to later cards."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BASE_DIR.parent
# Public local-preview value: not a credential and never for production use.
SECRET_KEY = "home-shopper-local-shell-preview-not-for-production"
DEBUG = True
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"]
ROOT_URLCONF = "config.urls"
INSTALLED_APPS = ["django.contrib.staticfiles", "shell"]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    # A revisão decide por formulário SSR: sem CSRF, um POST forjado de outro
    # site poderia gravar decisão no nome do titular. O token é o do Django
    # (cookie + campo oculto), não um JS novo.
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": ["django.template.context_processors.request"]},
}]
# No ORM, sessions, authentication backend, or database connection.
DATABASES = {}
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static", ("design_system", REPO_DIR / "design_system")]
LANGUAGE_CODE = "pt-br"
TIME_ZONE = "America/Sao_Paulo"
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ── Fronteira do BFF (Tela 2) ────────────────────────────────────────────────
# O navegador nunca chama a API: estas configurações só existem no processo do
# servidor. O token Bearer é lido do ambiente do servidor e não é assinado,
# ecoado em template, gravado em cookie nem devolvido em resposta.
API_BASE_URL = os.environ.get("HOME_SHOPPER_API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
API_TOKEN = os.environ.get("HOME_SHOPPER_API_TOKEN", "")
API_TIMEOUT_SECONDS = float(os.environ.get("HOME_SHOPPER_API_TIMEOUT_SECONDS", "5"))
# Presets de janela da decisão D10 — a API recusa qualquer outro valor (422).
COMPARISON_WINDOW_PRESETS = (7, 30, 90, 180, 365)
# Renderização progressiva: o esqueleto de carregamento sai antes da leitura da
# API. Desligar (=0) devolve a resposta em bloco, com o status HTTP exato do erro.
PROGRESSIVE_LOADING = os.environ.get("HOME_SHOPPER_PROGRESSIVE_LOADING", "1") != "0"

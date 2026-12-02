"""Shell Django (BFF) do home_shopper.

Preview local por padrão (DEBUG=1, chave pública de preview, hosts de loopback).
Produção é ligada por ambiente — nunca por edição deste arquivo:

    HOME_SHOPPER_DEBUG=0
    HOME_SHOPPER_DJANGO_SECRET_KEY=<aleatório, fora do Git>
    HOME_SHOPPER_ALLOWED_HOSTS=192.168.68.61,home-shopper.lan,localhost,127.0.0.1
    HOME_SHOPPER_CSRF_TRUSTED_ORIGINS=https://192.168.68.61:8443
    HOME_SHOPPER_SECURE_PROXY_SSL=1

Com DEBUG=0 o secret público de preview é recusado: a subida falha em vez de
rodar em produção com chave conhecida.
"""
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BASE_DIR.parent

DEBUG = os.environ.get("HOME_SHOPPER_DEBUG", "1") != "0"

# Public local-preview value: not a credential and never for production use.
_PREVIEW_SECRET = "home-shopper-local-shell-preview-not-for-production"
SECRET_KEY = os.environ.get("HOME_SHOPPER_DJANGO_SECRET_KEY", _PREVIEW_SECRET)
if not DEBUG and SECRET_KEY == _PREVIEW_SECRET:
    raise ImproperlyConfigured(
        "HOME_SHOPPER_DJANGO_SECRET_KEY é obrigatório quando HOME_SHOPPER_DEBUG=0; "
        "recusando subir em produção com a chave pública de preview."
    )


def _csv_env(name: str, default: str) -> list:
    """Lista a partir de env var separada por vírgula, sem itens vazios."""
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


# Prefixo de montagem no hub público (Opção A — paths). Vazio = servido na raiz
# (LAN/preview). No hub: HOME_SHOPPER_SCRIPT_NAME=/home-shopper; o Caddy usa
# handle_path (remove o prefixo antes do app) e o FORCE_SCRIPT_NAME re-adiciona
# na geração de URLs ({% url %} e {% static %}).
SCRIPT_NAME = os.environ.get("HOME_SHOPPER_SCRIPT_NAME", "").strip()
FORCE_SCRIPT_NAME = SCRIPT_NAME or None


# Preview: só loopback. Produção: o ambiente declara os hosts da LAN.
ALLOWED_HOSTS = _csv_env("HOME_SHOPPER_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]")

ROOT_URLCONF = "config.urls"
INSTALLED_APPS = ["django.contrib.staticfiles", "shell"]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Serve os estáticos coletados (STATIC_ROOT) quando DEBUG=0; em DEBUG=1 o
    # runserver continua servindo STATICFILES_DIRS e o WhiteNoise não interfere.
    "whitenoise.middleware.WhiteNoiseMiddleware",
    # Sessão do BFF: resolve o cookie opaco uma vez por requisição e publica o
    # access token no contexto (nunca no cookie). Fica antes do CSRF/Common
    # para que a tela pessoal sem sessão seja barrada antes de qualquer API.
    "shell.session_middleware.BffSessionMiddleware",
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
STATIC_URL = f"{SCRIPT_NAME}/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"  # collectstatic em produção (fora do Git)
STATICFILES_DIRS = [BASE_DIR / "static", ("design_system", REPO_DIR / "design_system")]
LANGUAGE_CODE = "pt-br"
TIME_ZONE = "America/Sao_Paulo"
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Atrás do Caddy (TLS na 8443), o Django recebe X-Forwarded-Proto https do
# proxy e o navegador enxerga https://192.168.68.61:8443. Só o Caddy alcança o
# app (loopback), então esses dois ajustes são seguros e ficam desligados no
# preview/runserver local.
if os.environ.get("HOME_SHOPPER_SECURE_PROXY_SSL", "0") != "0":
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
CSRF_TRUSTED_ORIGINS = _csv_env("HOME_SHOPPER_CSRF_TRUSTED_ORIGINS", "")

# ── Fronteira do BFF (Tela 2) ────────────────────────────────────────────────
# O navegador nunca chama a API: estas configurações só existem no processo do
# servidor. O token Bearer é lido do ambiente do servidor e não é assinado,
# ecoado em template, gravado em cookie nem devolvido em resposta.
API_BASE_URL = os.environ.get("HOME_SHOPPER_API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
API_TOKEN = os.environ.get("HOME_SHOPPER_API_TOKEN", "")
API_TIMEOUT_SECONDS = float(os.environ.get("HOME_SHOPPER_API_TIMEOUT_SECONDS", "5"))
# Envio de nota: ler e casar 70+ linhas leva mais que uma leitura de catálogo.
API_UPLOAD_TIMEOUT_SECONDS = float(os.environ.get("HOME_SHOPPER_API_UPLOAD_TIMEOUT_SECONDS", "30"))
# Teto do PDF aceito na tela de envio. A API aceita no maximo
# min(MAX_UPLOAD_MB, MAX_PDF_BYTES) = 10 MiB (services/nfce_pdf.py); anunciar
# mais que isso faria o formulario prometer o que a API recusa.
RECEIPT_MAX_MB = min(int(os.environ.get("HOME_SHOPPER_RECEIPT_MAX_MB", "10")), 10)
# Presets de janela da decisão D10 — a API recusa qualquer outro valor (422).
COMPARISON_WINDOW_PRESETS = (7, 30, 90, 180, 365)

# ── Sessão do BFF (db/025) ───────────────────────────────────────────────────
# O navegador guarda só a chave opaca em `__Host-hs_session`; o access token
# fica cifrado em `sess.bff_session`, alcançável apenas pelas quatro funções
# SECURITY DEFINER de `db/025` com o papel `hs_session`. Nada de token em
# template, log ou resposta.
SESSION_COOKIE_NAME = "__Host-hs_session"
SESSION_MAX_MINUTES = 30          # espelha ACCESS_TOKEN_MAX_MINUTES da API (ADR-0007)
LOGIN_PATH = f"{SCRIPT_NAME}/auth/login/" if SCRIPT_NAME else "/auth/login/"
SESSION_STORE_DSN = os.environ.get("HOME_SHOPPER_SESSION_DSN", "").strip()
SESSION_ENCRYPTION_KEY = os.environ.get("HOME_SHOPPER_SESSION_KEY", "").strip()
SESSION_ENABLED = bool(SESSION_STORE_DSN and SESSION_ENCRYPTION_KEY)
if not DEBUG and not SESSION_ENABLED:
    # Falha fechado: em produção o shell não pode subir sem o depósito de sessão
    # e sem a chave de envelope, porque o caminho alternativo seria autenticar
    # com token estático de ambiente — que não é sessão de ninguém.
    raise ImproperlyConfigured(
        "HOME_SHOPPER_SESSION_DSN e HOME_SHOPPER_SESSION_KEY são obrigatórios "
        "quando HOME_SHOPPER_DEBUG=0."
    )

# P4 = A (decisão de 2026-11-27): CSRF no cookie padrão do Django, sem
# CSRF_USE_SESSIONS. O registro de `db/025` é mínimo (não tem coluna de
# payload) e a sessão só existe depois do login; guardar o segredo CSRF nele
# exigiria outra migração e criaria sessão para visitante anônimo. O shell é
# SSR sem AJAX, então o token pode ser HttpOnly: nenhum JS precisa lê-lo.
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"
if not DEBUG:
    CSRF_COOKIE_SECURE = True
    CSRF_COOKIE_NAME = "__Host-csrftoken"
# Renderização progressiva: o esqueleto de carregamento sai antes da leitura da
# API. Desligar (=0) devolve a resposta em bloco, com o status HTTP exato do erro.
PROGRESSIVE_LOADING = os.environ.get("HOME_SHOPPER_PROGRESSIVE_LOADING", "1") != "0"

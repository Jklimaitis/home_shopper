"""WSGI entry point para o servidor de aplicação (gunicorn) em produção.

O `manage.py runserver` continua sendo o caminho de preview; em produção o
gunicorn carrega este módulo com `config.wsgi:application`.
"""
import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

application = get_wsgi_application()

"""P3: a API tem de subir com `api/` como diretório de trabalho.

A unidade systemd roda `uvicorn main:app` com `WorkingDirectory=api` e sem
PYTHONPATH. `api/main.py` insere a raiz do repositório no `sys.path`; quando
essa ordem quebrou, `auth` importava `services.catalog_access` antes do ajuste
e o processo morria no boot com `ModuleNotFoundError: No module named
'services'`. Os testes da suíte rodam a partir da raiz do repositório, então
nunca exercitavam esse caminho.
"""
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class ApiBootTests(unittest.TestCase):
    def test_imports_with_api_as_working_directory(self):
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": os.environ.get("HOME", "/tmp"),
            # Configuração mínima que `auth` exige no import. Nenhum banco é tocado.
            "AUTH_PEPPER": "pepper-sintetico-de-teste",
            "JWT_SECRET_KEY": "0123456789abcdef0123456789abcdef",
            "PYTHONPATH": "",
        }
        result = subprocess.run(
            [sys.executable, "-c", "import sys; sys.path.insert(0, ''); import main; print('BOOT OK')"],
            cwd=str(ROOT / "api"),
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertIn("BOOT OK", result.stdout)


class AuthModuleBootTests(unittest.TestCase):
    def test_auth_imports_from_api_directory_without_the_app(self):
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": os.environ.get("HOME", "/tmp"),
            "AUTH_PEPPER": "pepper-sintetico-de-teste",
            "JWT_SECRET_KEY": "0123456789abcdef0123456789abcdef",
            "CATALOG_ADMIN_USER_IDS": "11111111-1111-4111-8111-111111111111",
            "PYTHONPATH": "",
        }
        result = subprocess.run(
            [sys.executable, "-c",
             "import sys; sys.path.insert(0, ''); import auth; "
             "print('ADMIN', sorted(auth.CATALOG_ADMIN_IDS))"],
            cwd=str(ROOT / "api"),
            env=env, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertIn("ADMIN ['11111111-1111-4111-8111-111111111111']", result.stdout)


class CatalogAccessTests(unittest.TestCase):
    """`is_catalog_admin`: ator inválido ou ausente nunca é admin."""

    def setUp(self):
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))

    def test_invalid_or_missing_actor_is_not_admin(self):
        from services.catalog_access import is_catalog_admin

        with patch.dict(os.environ, {
            "CATALOG_ADMIN_USER_IDS": "11111111-1111-4111-8111-111111111111",
        }):
            self.assertFalse(is_catalog_admin("nao-e-uuid"))
            self.assertFalse(is_catalog_admin(None))
            self.assertTrue(is_catalog_admin("11111111-1111-4111-8111-111111111111"))
            self.assertFalse(is_catalog_admin("22222222-2222-4222-8222-222222222222"))

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

# `services/` vive na raiz do repositorio. A API entra por `main.py`, que já
# ajusta o caminho, mas scripts e sondas importam `auth` direto a partir de
# `api/`; sem esta linha o import de `services.catalog_access` falha e o módulo
# deixa de ser utilizável fora do servidor HTTP.
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from fastapi import HTTPException, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
import jwt
from jwt import InvalidTokenError
import bcrypt

# ─── Configurações ───────────────────────────────────────────────────────────

def _required_setting(name: str) -> str:
    value = os.environ.get(name)
    if value is None or not value.strip():
        raise RuntimeError(f"Configuracao obrigatoria ausente ou vazia: {name}")
    return value


# Validate at import, before the application can serve any request.
PEPPER = _required_setting("AUTH_PEPPER")
SECRET_KEY = _required_setting("JWT_SECRET_KEY")
if len(SECRET_KEY.encode("utf-8")) < 32:
    raise RuntimeError("JWT_SECRET_KEY deve ter no minimo 32 bytes")
if len(PEPPER.encode("utf-8")) >= 72:
    raise RuntimeError("AUTH_PEPPER deve deixar espaco para a senha no limite do bcrypt")
ALGORITHM = "HS256"


def _catalog_admin_ids() -> frozenset[str]:
    # Import tardio de proposito: `services/` vive na raiz do repositorio e a
    # API roda com `api/` como diretorio de trabalho. A raiz entra em sys.path
    # por `api/main.py` ANTES deste import; quando ela entrava depois, o boot
    # morria com ModuleNotFoundError: No module named 'services'.
    from services.catalog_access import configured_catalog_admin_ids
    return configured_catalog_admin_ids()


# Lido no import de proposito: allowlist invalida tem de abortar a subida,
# nao falhar so na primeira escrita (fail-closed).
CATALOG_ADMIN_IDS = _catalog_admin_ids()

# Durações
#
# O access token vale 30 minutos por decisão de produto P10(b)
# (DEC-HS-FRONTEND-20261029-01 r1): o logout do BFF é local e não revoga JWT
# copiado, então esta janela é a mitigação aceita e o teto de vida da sessão no
# shell. Não aumentar sem nova decisão registrada e sem revisar
# `services/session_expiry.py`, que repete este teto de propósito -- o teste
# `test_session_ceiling_matches_api_access_token_ttl` quebra se os dois
# divergirem.
ACCESS_TOKEN_EXPIRE_MINUTES = 30        # 30 minutos
ACCESS_TOKEN_TTL = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
REFRESH_TOKEN_EXPIRE_DAYS = 30          # 30 dias

# ─── Hash de senha (bcrypt + salt automático + pepper) ──────────────────────

def _password_bytes(password: str) -> bytes:
    if not isinstance(password, str) or not password:
        raise ValueError("Senha deve ser uma string nao vazia")
    # Preserve the encoding of existing bcrypt(password + pepper) hashes.
    encoded = (password + PEPPER).encode("utf-8")
    if len(encoded) > 72:
        raise ValueError("Senha e pepper excedem o limite de 72 bytes do bcrypt")
    return encoded


def hash_password(password: str) -> str:
    return bcrypt.hashpw(_password_bytes(password), bcrypt.gensalt(rounds=12)).decode("ascii")


def verify_password(password: str, hashed: str) -> bool:
    if not isinstance(hashed, str):
        return False
    try:
        return bcrypt.checkpw(_password_bytes(password), hashed.encode("ascii"))
    except ValueError:
        # Invalid input/hash is an authentication failure, never a leaked backend error.
        return False


# ─── Criação de tokens ──────────────────────────────────────────────────────


def create_access_token(user_id: str) -> str:
    #Gera um JWT de acesso de 30 minutos (P10(b)).
    expire = datetime.now(timezone.utc) + ACCESS_TOKEN_TTL
    payload = {
        "sub": user_id,
        "exp": expire,
        "type": "access",
    }
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def create_refresh_token(user_id: str) -> str:
    #Gera um JWT de refresh (30 dias).
    expire = datetime.now(timezone.utc) + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)
    payload = {
        "sub": user_id,
        "exp": expire,
        "type": "refresh",
    }
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


# ─── Validação de tokens ────────────────────────────────────────────────────


def _verify_token(token: str, expected_type: str) -> str:
    try:
        payload = jwt.decode(
            token, SECRET_KEY, algorithms=[ALGORITHM],
            options={"require": ["exp", "sub"]},
        )
        if payload.get("type") != expected_type:
            raise InvalidTokenError("Unexpected token type")
        return str(UUID(payload["sub"]))
    except (InvalidTokenError, ValueError, TypeError, OverflowError):
        raise HTTPException(
            status_code=401, detail="Token invalido ou expirado",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None


def verify_access_token(token: str) -> str:
    return _verify_token(token, "access")


def verify_refresh_token(token: str) -> str:
    return _verify_token(token, "refresh")


# ─── Dependência do FastAPI ─────────────────────────────────────────────────

security = HTTPBearer(auto_error=False)


def get_current_user_id(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
) -> str:
    if credentials is None:
        raise HTTPException(
            status_code=401, detail="Autenticacao obrigatoria", headers={"WWW-Authenticate": "Bearer"},
        )
    return verify_access_token(credentials.credentials)


def require_catalog_admin(user_id: str = Depends(get_current_user_id)) -> str:
    # Authentication alone must not grant write access to the shared catalogue.
    if user_id not in CATALOG_ADMIN_IDS:
        raise HTTPException(status_code=403, detail="Escrita no catalogo nao autorizada")
    return user_id

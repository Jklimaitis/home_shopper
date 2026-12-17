# Remoção de `GET /price_refs/product/{product_id}` (P7 = A) e do refresh token do login (P8 = A)

Data: 2026-12-17 · Decisões de Jonas: **P7 = A** e **P8 = A**
Branch: `fix/p7-p8-20261217`
Precedente: [remoção da superfície morta de produto (D1 = A)](2026-12-04-remocao-superficie-morta-produtos.md).

## 1. P7 = A — a rota órfã de `price_refs` por produto saiu

| Operação removida | Antes | Por que sai |
|---|---|---|
| `GET /price_refs/product/{product_id}` | leitura crua de **todas** as `price_refs` do produto para o titular, sem janela, sem recorte de lojas, sem paginação (`has_more` sempre `false`); docstring "LEGADO" | nenhum consumidor: o shell (`frontend/shell/api_client.py`), os serviços e os scripts não a chamam. Era a única rota órfã de verdade depois de D1 |

Também saiu o handler `get_price_refs_by_product` de `api/main.py`. Ficam
`PriceRef`, `PriceRefPage` e `PRICE_REF_COLUMNS`, que são o formato de
`GET /price_refs`.

### O que responde no lugar

| Necessidade | Superfície que responde hoje |
|---|---|
| preços de um produto por loja, numa janela, com recorte e nº de amostras | `GET /products/{product_id}/prices` ([contrato](2026-10-29-product-prices-contract.md)) |
| todas as referências do titular, paginadas (keyset) | `GET /price_refs` |
| exportação das referências do titular | `GET /export/price-refs` |

Nenhuma dessas rotas mudou de contrato nesta entrega.

### Consumidores auditados antes de remover

`grep -rn 'price_refs/product' tests/ frontend/ docs/` (e `api/`, `services/`,
`scripts/`): fora da definição da rota, só havia **testes** e documentação.
Cada prova foi reancorada numa rota que sobrou com a mesma dependência
(`get_current_user_id`):

| Teste | Antes (rota removida) | Agora |
|---|---|---|
| `tests/test_route_table.py` | estava no pin de 42 rotas | pin de **41** rotas; teste novo `test_orphan_price_refs_product_route_stays_removed` reprova se ela voltar |
| `tests/test_api_price_refs.py` | publicação/401 das duas rotas; leitura, 422 do driver e isolamento por outro titular na rota por produto | publicação/401 de `GET /price_refs`; 404 da rota removida (com e sem token); isolamento por outro titular e 422 do driver fechando a conexão reproduzidos em `GET /price_refs` |
| `tests/test_api_erros_de_dominio.py` | leitura do titular e 422 de UUID inválido vindo do driver | leitura do titular em `GET /price_refs` (`WHERE user_id = %s`, `(user_id, limit+1)`) e 422 do driver no ramo keyset (`?cursor=`) |

`tests/test_api_security.py` e `tests/test_session_expiry.py` não usavam esta
rota (as provas de 401/403 e de "admin chega ao handler" já estavam em rotas
de curadoria).

## 2. P8 = A — o login não emite mais refresh token

`POST /login` respondia `{access_token, refresh_token, token_type}`. O refresh
(JWT de 30 dias, `type=refresh`) **não tinha uso**: não existe rota de refresh,
não existe revogação, e o BFF já o descartava sem persistir (ADR-0007). Era
uma credencial de vida longa emitida sem nenhuma forma de ser revogada.

Resposta atual de `POST /login` (200):

```json
{"access_token": "<JWT type=access, exp = emissão + 30 min>", "token_type": "bearer"}
```

Os erros não mudaram (401 credencial errada, 403 e-mail não confirmado, 429
com `Retry-After`, 422 redigido).

Saíram de `api/auth.py`: `create_refresh_token`, `verify_refresh_token` e
`REFRESH_TOKEN_EXPIRE_DAYS`; e de `api/main.py`, o import e a geração no
login. `create_access_token`, `verify_access_token` e `_verify_token` ficam
intactos — `_verify_token` continua recusando qualquer `type` diferente de
`access`, inclusive um `type=refresh` forjado com a chave certa.

**Quando o refresh volta:** só junto de uma sessão longa de verdade, com rota
`/refresh` **e** revogação (denylist ou rotação com detecção de reuso). Isso é
decisão nova, não reverter este commit.

### Testes ajustados

| Teste | Antes | Agora |
|---|---|---|
| `test_api_security.py::test_valid_login_issues_only_the_access_token` | afirmava e verificava `refresh_token` | corpo é exatamente `{access_token, token_type}` |
| `test_api_security.py::test_refresh_token_surface_is_gone` | `verify_refresh_token` recusava access token | `auth` não expõe mais `create_refresh_token`, `verify_refresh_token` nem `REFRESH_TOKEN_EXPIRE_DAYS` |
| `test_api_security.py::test_access_token_requires_expiration_and_subject` / `test_non_uuid_subject_is_rejected` | access e refresh | só access |
| `test_api_security.py::test_expired_or_wrong_token_type_is_rejected` | tipo errado vinha de `create_refresh_token` | tipo errado é JWT forjado com `type=refresh` (e um sem `type`), bem assinado e no prazo |
| `test_api_login_rls.py::test_login_works_with_the_application_role_and_rls_on` | `assertIn("refresh_token")` | `assertNotIn("refresh_token")` e corpo `{access_token, token_type}` |
| `test_session_expiry.py::test_no_long_lived_token_outlives_the_access_ttl` | refresh de 30 dias não era encurtado pelo TTL | não há token de vida longa; o único `exp` é o de 30 minutos |

Os stubs do shell em `frontend/shell/tests_*.py` que ainda devolvem
`refresh_token` continuam válidos: o BFF só lê `access_token` e ignora o resto.

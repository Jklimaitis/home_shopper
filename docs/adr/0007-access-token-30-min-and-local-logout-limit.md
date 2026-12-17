---
status: aceita
numero: 7
criado: 2026-10-29
---

# ADR-0007: Access token de 30 minutos e o limite do logout local

> **Atualização 2026-12-17 (decisão P8 = A):** `POST /login` **não emite mais
> refresh token**; a resposta é só `{access_token, token_type}` e `api/auth.py`
> não tem mais `create_refresh_token`/`verify_refresh_token`. As menções ao
> refresh abaixo descrevem o estado de 2026-10-29. Refresh volta só com rota
> `/refresh` e revogação, junto de uma sessão longa de verdade. Registro em
> `docs/api/2026-12-17-remocao-price-refs-produto-e-refresh-token.md`.

Este registro implementa a decisão de produto **P10(b)**, aceita por Jonas em
2026-10-29 (`DEC-HS-FRONTEND-20261029-01 r1`, commit `30774aa`), no ponto em que
ela toca o código da API: **o access token passa a valer 30 minutos** e essa
janela é o teto de vida da sessão do shell. Ele também fixa, de forma explícita,
o que o logout **não** faz — porque o risco residual é parte da decisão, não uma
omissão dela.

Contexto documental: contrato de origem e sessão do shell (P10/G12, §§4 e 6).
Esse contrato **não está versionado neste repositório**: o texto de referência é o
anexo 77 de `t_6d171567` (SHA-256
`c5a4870176c9b9810027f7da092056967eff01aa2d98b90cb258ca1e2add8dc0`, conferido em
2026-10-29). Versioná-lo é dívida do `t_6d171567`, fora deste ADR. Este ADR não
reescreve aquele documento; registra o limite como consequência aceita.

## Contexto

A API é JWT **stateless**: `api/auth.py` valida assinatura, `exp`, `sub` e `type`
e não mantém denylist. Não existe rota de refresh HTTP nem revogação de token —
o contrato aprovado descarta refresh HTTP de propósito.

O shell/BFF guarda o access token apenas no registro de sessão do servidor e
entrega ao browser um cookie opaco `__Host-hs_session`. Quando o titular sai, o
BFF encerra **a sua** sessão e remove o cookie.

Isso deixa três coisas de pé, e é melhor dizê-las do que descobri-las depois:

1. um access token **copiado** (log, proxy mal configurado, extensão, devtools)
   continua válido até o `exp`, mesmo depois do logout;
2. **outras** sessões/dispositivos do mesmo titular não são encerradas;
3. o **refresh token** de 30 dias não é revogado pelo BFF; ele apenas não é
   persistido nem usado (não há refresh HTTP, e o contrato proíbe introduzi-lo).
   *Desde 2026-12-17 (P8 = A) este ponto deixou de existir: o login não emite
   refresh token.*

A decisão de produto foi aceitar esses três pontos e reduzir o pior deles — a
janela de uso de um token copiado — a **30 minutos**.

## Decisão

### 1. `exp` do access token = 30 minutos

`api/auth.py` define `ACCESS_TOKEN_EXPIRE_MINUTES = 30` e `ACCESS_TOKEN_TTL`, e
`create_access_token` usa o TTL. ~~O refresh continua com 30 dias, sem alteração.~~
(2026-12-17, P8 = A: o refresh token foi removido; o access token é o único emitido.)

Isso é verificado no token emitido, não só na constante:
`tests/test_session_expiry.py::AccessTokenTtlTests` decodifica o `exp` e compara
com o relógio; o mesmo teste falha se o valor divergir para qualquer lado
(mutação de 30 → 60 medida em 2026-10-29: 2 falhas).

Não aumentar esta janela sem nova decisão de produto registrada. O teto é
repetido em `services/session_expiry.py` (`ACCESS_TOKEN_MAX_MINUTES`) de
propósito: um teste amarra os dois lados e quebra se só um mudar.

### 2. Sessão do BFF nunca vive além do token nem além de 30 minutos

`services/session_expiry.py::session_deadline` calcula o vencimento absoluto
como `min(exp do token, emissão + 30 minutos)`. Um `exp` ausente, de tipo
inválido ou já vencido **não** cria sessão (falha fechado). A expiração é imposta
em cada leitura (`is_session_expired`), não apenas por job de limpeza.

Nada nesse módulo fala HTTP ou banco: são as regras que o shell aplica. O shell
Django/BFF **não está neste repositório** — aterrissar o pacote FE-001 é decisão
separada e segue não autorizada. Até lá, a parte testável do contrato é esta.

### 3. Status da API → ação sobre a sessão

| Status da API | Ação | Sessão |
|---|---|---|
| 200–2xx | seguir | preservada |
| **401** (token vencido/inválido) | **encerrar sessão, remover o cookie opaco, pedir novo login** | encerrada |
| 403 (sem permissão) | mostrar falta de permissão | **preservada** |
| 404 | não encontrado, sem revelar titular | preservada |
| 400/422 | validação sanitizada | preservada |
| 5xx/503 | falha temporária, tentar de novo | **preservada** |

O `Set-Cookie` de remoção é `__Host-hs_session=; Max-Age=0; Path=/; Secure;
HttpOnly; SameSite=Lax`, sem `Domain` (exigência de `__Host-`). Consequência
prática: 503 não pode ser tratado como sessão expirada — trocar "tente de novo"
por "faça login de novo" esconde indisponibilidade, e 403 não pode apagar a
identidade, senão um problema de autorização vira logout.

## O que o logout NÃO faz (limite conhecido, aceito)

- **Não revoga** access token já emitido nem cópia dele; a validade residual é de
  **até 30 minutos** a partir da emissão.
- **Não encerra outras sessões** nem outros dispositivos do mesmo titular.
- ~~**Não revoga o refresh token**: não há refresh HTTP (descartado no contrato) e
  o BFF não o persiste.~~ Desde 2026-12-17 (P8 = A) não há refresh token emitido.
- **Não é "sair de todos os dispositivos"** e não deve ser anunciado assim na
  interface.
- **Não apaga retroativamente** conteúdo já renderizado em outra aba, em
  BFCache ou offline — a ressalva T11 do contrato segue aberta, com mecanismo e
  parecer próprios, fora deste ADR.

Revogação imediata, denylist global, refresh automático ou logout como revogação
de credencial são **mudança de política/arquitetura**: exigem decisão separada de
Jonas/Robotinik, não uma alteração silenciosa deste código.

## Consequências

- Toda sessão do shell dura no máximo 30 minutos; depois disso, novo login. Não
  há renovação silenciosa, por desenho.
- `exp` mais curto piora a experiência em uso contínuo e não muda a fronteira de
  segurança além do já aceito; não reduzir sem decisão.
- Quem operar a implantação precisa saber que o limite é 30 minutos ao calibrar
  alertas de 401 e ao explicar logout ao titular.
- Os testes de aceite vivem em `tests/test_session_expiry.py` (13 casos) e não
  precisam de banco.

## Referências

- Decisão: `DEC-HS-FRONTEND-20261029-01 r1` (P10(b) aceito).
- Contrato: anexo 77 de `t_6d171567` §4 e §6, **não versionado neste
  repositório** (nenhum arquivo do repo contém esse contrato) — SHA-256
  `c5a4870176c9b9810027f7da092056967eff01aa2d98b90cb258ca1e2add8dc0`.
- Código: `api/auth.py`, `services/session_expiry.py`,
  `tests/test_session_expiry.py`.
- Ver [ADR-0004](0004-shared-catalogue-and-data-isolation.md) (fronteira entre
  catálogo compartilhado e dados pessoais) e
  [ADR-0005](0005-privacy-minimisation-and-erasure.md) (minimização e expurgo).

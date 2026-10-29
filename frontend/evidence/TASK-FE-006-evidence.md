# TASK-FE-006 — Tela 4: fila de revisão (staging) — evidência

Base: main `66634ae`. Worktree `/home/hermes/projects/home_shopper/.worktrees/t_ac8518ec`,
branch `home_shopper/t_ac8518ec-fila-revisao-staging`. Nada commitado, nada enviado a
remoto, nada implantado.

## Como a evidência foi produzida (execução real)

1. PostgreSQL 16 descartável `hs-fe006-demo` (`tests/demo_review_env.sh`): `db/*.sql` +
   `seeds/` + `tests/demo_store_detail.sql` + `tests/demo_review.sql`. Senhas de banco
   geradas por execução; nenhum container canônico e nenhum `.env` do repositório tocados.
2. API real em `127.0.0.1:8013` (`uvicorn main:app --app-dir api`), autenticada pelo
   titular sintético criado por `tests/demo_review_credentials.py` (bcrypt + pepper do
   próprio `api/auth.py`).
3. Prévia SSR em `127.0.0.1:8014` lendo a API **no servidor** (BFF); o navegador nunca
   recebe URL de API nem bearer.
4. `frontend/tests/review_smoke.py` (Playwright + axe-core 4.11) executando o fluxo
   inteiro em cima desse dado — inclusive as escritas reais.

Comandos e resultado:

```
manage.py check                         -> System check identified no issues
manage.py test shell                    -> Ran 102 tests ... OK   (63 herdados + 39 novos)
tests/review_smoke.py --url 8014 --api 8013
                                        -> {"checks": 54, "failed": 0}
                                           api_requests_from_browser: []
                                           console_errors: []
tests/review_contrast.py                -> todas as cores da tela PASS em AA
git diff --stat -- api/ design_system/ db/  -> vazio (árvores protegidas intactas)
```

## Critérios de aceite → prova

| # | Critério | Prova |
|---|---|---|
| 1 | BFF no servidor; decisão e consolidação por formulário SSR com CSRF, sem `fetch` e sem JS novo | 54/54 no navegador: `nenhum <script> no documento`, `nenhuma URL da API no documento`, `nenhuma requisição do navegador para a API (sessão inteira) = []`. Formulários carregam `csrfmiddlewaretoken` (`test_forms_carry_a_csrf_token`) e POST sem token é rejeitado (`test_post_without_csrf_token_is_rejected`) |
| 2 | Fila na ordem do servidor; cabeçalho/totais da fila | `ordem do servidor preservada (divergência desc primeiro)` = Supermercado Central, Mercado Bom Preço…; `test_queue_keeps_the_server_order_and_never_reorders`, `test_header_comes_from_the_queue_not_from_the_detail` |
| 3 | Dois níveis (revisão da linha/candidato + confirmação como etapa do detalhe, com resumo e CTA "Consolidar itens aprovados") | Componentes `review_line_card.html` + `review_confirmation.html`; checagens `confirmar grava e nomeia a decisão`, `CTA habilitado depois da aprovação`; `test_only_one_form_per_decidable_line_and_no_bulk_action` |
| 4 | Bloqueios vêm de `GET .../consolidation`; CTA só com `blockers` vazio e recusa do servidor exibida como veio | `bloqueio de loja/data vem da API e é exibido`, `CTA desabilitado por bloqueio`, `divergência de total vira bloqueio exibido`; `test_blockers_disable_the_cta_and_are_shown_verbatim`, `test_blocked_consolidation_shows_the_server_message_and_blockers`. **Desvio declarado** (ver abaixo) |
| 5 | Sem ação em massa por confiança; sem descarte implícito; `discarded` distinto de pendente | `linha descartada aparece distinta`; `test_discarded_line_is_distinct_and_takes_no_decision`, `test_only_one_form_per_decidable_line_and_no_bulk_action` |
| 6 | "Pular" grava `SKIPPED` (D1) e a linha continua devendo decisão | `pular devolve banner de decisão gravada`, `pular explica que a pendência continua`, `pular não reduz lines_to_review a zero`; `test_skip_persists_and_the_line_still_owes_a_decision` |
| 7 | `progress.consolidated = null` é desconhecido, nunca zero | `consolidado desconhecido, nunca zero`; `test_consolidated_null_is_unknown_and_never_zero` |
| 8 | Nenhuma promoção ao catálogo global (D3/§13.9) | `consolidação diz que nada foi criado no catálogo`; `test_review_views_never_touch_the_catalog`, `test_only_review_functions_of_the_client_are_used`, árvores `api/`, `design_system/`, `db/` sem diff |
| 9 | `401` → novo login; `403` e `409` distintos; erro de API não vira tela vazia | `test_unauthorized_points_to_a_new_login`, `test_conflict_and_forbidden_are_distinct_states`, `test_consolidation_forbidden_is_distinct_from_conflict`, `test_api_unavailable_is_a_503_with_its_own_text`, `test_consolidation_unavailable_is_503` |
| 10 | Testes de decisão por linha, pular preservando `lines_to_review`, CTA bloqueado | Os três acima, em `shell/tests_review.py` (39 testes) |
| 11 | Screenshots mobile + desktop | `evidence/desktop-fila-revisao.png`, `mobile-fila-revisao.png`, `desktop-detalhe-bloqueios.png`, `desktop-detalhe-cta-habilitado.png`, `mobile-detalhe-cta-habilitado.png`, `desktop-detalhe-consolidado.png` |

Sem overflow horizontal e sem violação/incompleto do axe em 320, 390, 768 e 1440.

## Desvios e achados declarados

1. **Critério 4, redação literal é inalcançável.** No contrato, `complete` só é verdadeiro
   *depois* da consolidação (`confirmed == consolidated`). Exigir `complete` para habilitar
   o CTA deixaria a primeira consolidação impossível. Implementado: CTA habilitado com
   `blockers` vazio **e** linha aprovada ainda fora da camada confiável
   (`confirmed_lines > consolidated_line_count`); `complete` aparece como texto de
   conclusão. Documentado no docstring de `shell/review_views.py` e coberto por
   `test_cta_is_enabled_with_no_blockers_and_an_approved_line_waiting` e
   `test_cta_is_disabled_when_there_is_nothing_approved_to_consolidate`. **Requer aval do
   Robotinik/tails**, porque é ajuste de leitura do critério, não de contrato de API.
2. **CSRF sob renderização progressiva.** O corpo é gerado depois de `process_response`;
   sem `get_token(request)` antes da resposta o formulário saía com token e sem cookie, e
   todo POST viraria 403. Corrigido na view e coberto por teste.
3. **Badges preenchidos do design system reprovam WCAG AA**: branco sobre
   `--color-attention` = 2,01:1 e sobre `--color-success` = 3,28:1 (medido por axe e por
   `tests/review_contrast.py`). A tela usa as variantes claras do próprio sistema com
   `--color-ink-deep` (16,4–17,7:1). `design_system/` **não** foi alterado — o defeito é do
   guia e fica registrado para o dono do design system.
4. **`tests/demo_review_reset.sql`** foi adicionado para a evidência poder rodar de novo do
   mesmo ponto: `demo_review.sql` usa `ON CONFLICT DO NOTHING`, então as escritas de uma
   execução anterior (SKIPPED/CONFIRMED/consolidação) continuariam valendo. O reset toca só
   ids `90000000-*`.

## Limites

- Dado sintético em container descartável; nada de produção, nada de banco canônico.
- A API de prévia roda com token de desenvolvimento deste host; o token nunca chega ao
  navegador.
- Nada commitado, nenhum push/merge/deploy (fora do meu domínio).

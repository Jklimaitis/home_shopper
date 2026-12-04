# Exportação do titular — plano de implementação (M-04)

Data: 2026-12-04 · **Status: plano, nenhuma linha de código escrita**
Base: [`2026-12-04-export-portabilidade-spec.md`](./2026-12-04-export-portabilidade-spec.md) (G-04).
Depende de decisão explícita de Jonas: este plano não autoriza implementação.

## Ordem e por quê

O backend sai inteiro antes da tela: sem `GET /export/price-refs` funcionando e provado com RLS,
um botão na interface é promessa sem lastro. A tela (T6) é a última porque é a única parte que
muda o que o usuário vê.

## Tarefas

### T1 — Serviço de leitura (`services/price_export.py`)

- Função `iter_price_refs(conn, user_id, de=None, ate=None)` que devolve linhas já normalizadas
  (decimal como string, data ISO, marca vazia como `None`), com o `user_id` **como parâmetro do
  SQL** — nunca filtro em Python depois de ler.
- **Aceite:** teste unitário com cursor dublê provando (a) `WHERE user_id = %s` e parâmetro
  correto, (b) forma de cada campo, (c) `de`/`ate` inclusivos.
- **Risco:** duplicar o `SELECT` de `GET /price_refs`. Mitigação: a rota antiga não muda nesta
  entrega; se as duas divergirem depois, o teste de fio da rota antiga
  (`tests/test_api_price_refs.py`, M-02) acusa.

### T2 — CSV

- Serializador com quoting RFC 4180, UTF-8 sem BOM, decimal com ponto e a **guarda de fórmula**
  (célula iniciando em `= + - @` recebe `'`).
- **Aceite:** testes para vírgula, aspas, quebra de linha, acento, `=1+1`, `-3.5` (decimal
  negativo **não** é fórmula: só a primeira coluna textual recebe a guarda) e campo vazio.
- **Risco:** a guarda de fórmula comer um preço negativo. Mitigação: guarda só em colunas de
  texto (`produto`, `marca`, `loja`); numéricas passam cruas, e o teste fixa isso.

### T3 — JSON e NDJSON

- `json.dumps` por linha quando NDJSON; envelope único quando couber.
- **Aceite:** `total` é o tamanho do recorte inteiro; decimais como string; `null` para
  `price_change_pct` ausente; JSON válido nos dois modos (parse do corpo no teste).

### T4 — Rota `GET /export/price-refs`

- Parâmetros: `formato` (`csv` padrão, `json`), `de`, `ate`; `user_id` vem do token.
- Resposta em stream, `Content-Disposition: attachment; filename=...`,
  `Cache-Control: no-store`.
- **Aceite:** ASGI — 401 sem token; 200 com cabeçalho na primeira linha do CSV; 422 para data
  inválida e para `de > ate`, **antes** de abrir conexão; nome de arquivo com a data do dia e os
  8 primeiros caracteres do uuid do titular.
- **Integração com RLS:** dois titulares com observações no mesmo produto; o export do A traz só
  as linhas do A, e o `total` confere com `count(*)` do recorte.
- **Risco:** rota nova esquecida no `GRANT`/RLS. Mitigação: a prova de integração usa o papel da
  aplicação com `app.user_id`, como a rota de detalhe de loja já faz.

### T5 — Auditoria da exportação

- Uma linha em `audit_log` por exportação: ator, recorte, `total`, sem conteúdo.
- **Aceite:** teste de integração conta +1 linha e confere que nenhum preço/nome de produto
  aparece no registro.
- **Risco:** `hs_app` pode não ter `INSERT` em `audit_log`. Verificar antes: se não tiver, a
  escrita vai por função `SECURITY DEFINER` com assinatura mínima — **não** dar INSERT amplo ao
  papel da aplicação por causa disto.

### T6 — Entrada na interface

- Link discreto "Baixar meus dados (CSV · JSON)" na tela de revisão/Conta, com `download`
  explícito e aviso de que é o histórico completo.
- **Aceite:** teste do shell confere o link, o rótulo e que **a renderização não chama a API de
  exportação** (só o clique baixa); `collectstatic` quando houver CSS novo.

### T7 — Documentação

- `docs/lgpd/titular-rights.md`: portabilidade deixa de ser "não implementada" na seção 3 e passa
  a apontar a rota e o formato.
- `docs/lgpd/retention-policy.md`: o item "ciclo de vida da conta" ganha a nota de que a
  portabilidade existe — pré-requisito de D2.
- **Aceite:** nenhuma frase do documento diz "não implementado" sobre o que existe.

## Aceite de fechamento (a entrega só está pronta com os seis)

1. Titular exporta **CSV e JSON** do mesmo recorte, e o `total` confere com o banco.
2. Nenhuma linha de outro titular aparece — provado por integração com RLS, não por leitura de
   código.
3. Cabeçalhos corretos (`attachment`, `no-store`, charset) e arquivo nomeado.
4. Uma linha em `audit_log` por exportação, sem conteúdo pessoal.
5. Gate verde, com os testes novos contando no total.
6. Documentos de LGPD sem afirmação vencida.

## Riscos do conjunto

| risco | gravidade | mitigação |
|---|---|---|
| recorte grande derrubar a API por memória | média | stream (NDJSON/CSV linha a linha) e `total` calculado por `count(*)` antes do stream |
| vazamento entre titulares | **alta** | `user_id` no SQL + RLS na conexão + teste de integração com dois titulares |
| injeção de fórmula no CSV | média | guarda em coluna textual, provada por teste |
| rota de leitura escrevendo auditoria | baixa | função com assinatura mínima; nunca `INSERT` amplo para `hs_app` |
| exportação virar "backup" e mascarar retenção | baixa | a política de retenção continua valendo: exportar não estende prazo nem mantém cópia no servidor |

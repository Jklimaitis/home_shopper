# Plano de Sprints — home_shopper

> **Data:** 2026-10-02
> **Autor:** Sonic (Scrum Master)
> **Status:** Proposta para alinhamento com o time
>
> **Revisão 2026-10-05:** contagens revalidadas por leitura direta do banco (`precos`).
> Notas: 15 · linhas de item: 573 · cadastros de loja: 7 (7 CNPJs distintos). A unidade de
> contagem é o **cadastro de loja** (linha em `stores`), não "rede" — ver nota na seção 1.

---

## 1. Estado atual

| Componente | Status |
|---|---|
| Schema PostgreSQL 16 | **Pronto** — 20 tabelas, 8 views, 67 indexes, 22 triggers, 8 enums |
| ADRs | 0001 aceita; 0002 proposta; 0003–0006 rascunho |
| Dados de teste | 15 notas fiscais reais (573 linhas de item, 7 cadastros de loja) |
| API | **Inexistente** |
| Frontend | **Inexistente** |
| Worker assíncrono | **Inexistente** |
| Matcher de produtos | **Inexistente** |

> **Vocabulário — "cadastro de loja" ≠ "rede".** A unidade de contagem usada neste
> documento é o **cadastro de loja**: uma linha em `stores`, identificada pelo CNPJ do
> emitente (7 cadastros, 7 CNPJs distintos na revisão de 2026-10-05). **"Rede"** (bandeira
> ou grupo econômico) não é rastreada pelo banco: CNPJs distintos podem pertencer ao mesmo
> grupo, então o número de redes não é derivável de `stores`. Por isso nenhuma contagem
> deste documento é expressa em "redes"; onde antes se lia "6 redes", lê-se "cadastros de
> loja".

---

## 2. Visão geral dos sprints

```
Sprint 1 ──► Sprint 2 ──► Sprint 3 ──► Sprint 4 ──► Sprint 5
Ingestão    Matching     Revisão      Analytics    Produção
```

| Sprint | Objetivo | Entregável |
|---|---|---|
| 1 | Ingestão de notas fiscais | API + parser + worker + banco populado |
| 2 | Matching de produtos | Algoritmo de equivalência funcional |
| 3 | Revisão e consolidação | Tela de revisão + fluxo de confirmação |
| 4 | Analytics e dashboard | Painel de comparação de preços |
| 5 | Refinamento e produção | Performance, testes, LGPD |

---

## 3. Sprint 1 — Fundação de Ingestão

### Objetivo
Permitir que uma nota fiscal (NFC-e) seja enviada, parseada e armazenada no banco de dados, com todos os itens extrasíveis e prontos para matching.

### Entregáveis
1. **API FastAPI** com endpoint `POST /receipts/upload`
2. **Parser de NFC-e** (XML) — extrai cabeçalho + itens
3. **Worker assíncrono** (Celery + Redis) — processa upload fora do ciclo da requisição
4. **Banco populado** com as 15 notas fiscais reais (573 linhas de item, 7 cadastros de loja)

### Critérios de aceite
- [ ] Upload de uma nota real retorna `202 Accepted` com job_id
- [ ] Worker processa a nota e popula `staging_receipts` + `staging_lines`
- [ ] Checksum fecha (divergence_cents = 0) para notas sem desconto
- [ ] Notas com desconto não reportam divergência falsa
- [ ] Reprocessamento da mesma nota não duplica (idempotência)
- [ ] 15 notas reais estão no banco com todos os itens extraídos

### Dependências
- Schema (pronto)
- Knuckles: população do banco

### Riscos
- Parser de NFC-e pode não cobrir todos os formatos (QRCode, SEFAZ, OCR)
- Worker pode falhar silenciosamente

---

## 4. Sprint 2 — Matching de Produtos

### Objetivo
Reconhecer quando duas descrições de cupom referem-se ao mesmo produto canônico, e distinguir quando são produtos diferentes.

### Entregáveis
1. **Normalização textual** — lowercase, remoção de acentos, normalização de espaços
2. **Extração de quantidade + unidade** — regex para `1 kg`, `500 ml`, `12 un`
3. **Extração de marca e tipo de embalagem** — lista de marcas conhecidas + padrões
4. **Busca de candidatos** — `match_key` exato + `pg_trgm` para similaridade
5. **Verificação de atributos por categoria** — regras para laticínios, carnes, mercearia, bebidas, hortifruti, padaria
6. **Decisão** — automático (match único) vs pendente (ambiguidade ou não encontrado)

### Critérios de aceite
- [ ] `LEITE UHT HERC CX 12UN` e `LEITE INTEGRAL HERC 1L` → mesmo produto canônico
- [ ] `LEITE UHT INTEGRAL` e `LEITE UHT DESNATADO` → produtos distintos
- [ ] `COXA FRANGO` e `COXA DE FRANGO SWIFT 1 kg` → equivalentes
- [ ] `CUPIM COMBO` e `CUPIM` → produtos distintos
- [ ] `EXTRATO DE TOMATE` e `MOLHO DE TOMATE` → produtos distintos
- [ ] `COXA FRG` com contexto desconhecido → pendente
- [ ] `LEITE UHT HERC CX 12UN` sem informação de tipo → pendente
- [ ] Sistema nunca força associação apenas para produzir comparação
- [ ] Pendências não bloqueiam outras linhas da mesma nota

### Dependências
- Sprint 1 (staging populado)
- ADR-0001 (aceita)
- ADR-0002 (proposta — precisa ser revisada)

### Riscos
- Algoritmo pode ter falso positivo (associa produtos diferentes)
- Algoritmo pode ter falso negativo (não associa produtos equivalentes)
- Performance da busca por similaridade pode ser lenta

---

## 5. Sprint 3 — Revisão e Consolidação

### Objetivo
Permitir que o usuário revise os itens pendentes, confirme associações e consolide a nota parcialmente (itens resolvidos entram, pendentes ficam para depois).

### Entregáveis
1. **Tela de revisão** — lista de itens pendentes com candidatos sugeridos
2. **Fluxo de confirmação** — resumo da nota com valores originais + interpretações propostas
3. **Consolidação parcial** — itens aprovados entram em `purchase_notes` + `line_items`
4. **Reutilização de associações** — associações confirmadas viram apresentações reutilizáveis

### Critérios de aceite
- [ ] Usuário vê lista de itens pendentes com candidatos e diferenças destacadas
- [ ] Usuário pode selecionar candidato, confirmar que não é nenhum, ou pular
- [ ] Consolidação parcial cria `purchase_notes` + `line_items` apenas para itens resolvidos
- [ ] Itens pendentes permanecem em `staging_lines` para revisão posterior
- [ ] Tela mostra progresso (resolvidos / consolidados / pendentes)
- [ ] Não chama de concluída uma nota com pendências
- [ ] Associações confirmadas são reutilizáveis dentro do escopo válido

### Dependências
- Sprint 2 (matcher funcional)
- ADR-0002 (proposta — precisa ser revisada)

### Riscos
- Tela de revisão pode ser complexa demais para o usuário
- Consolidação parcial pode gerar inconsistências se mal implementada

---

## 6. Sprint 4 — Analytics e Dashboard

### Objetivo
Mostrar ao usuário a comparação de preços entre lojas, com alertas de queda de preço e cesta equivalente.

### Entregáveis
1. **Painel de comparação** — preço atual por produto em cada loja
2. **Melhor preço** — loja mais barata por produto
3. **Alertas de queda** — notificação quando preço cai
4. **Cesta equivalente** — comparação de cesta entre lojas
5. **Gasto mensal** — inflação pessoal por loja

### Critérios de aceite
- [ ] Dashboard mostra preço atual de cada produto nos 7 cadastros de loja
- [ ] Dashboard indica qual loja tem o melhor preço por produto
- [ ] Alerta de queda é disparado quando preço cai X%
- [ ] Cesta equivalente compara preços entre lojas
- [ ] Gasto mensal mostra total por loja
- [ ] Dashboard indica cobertura incompleta quando há pendências

### Dependências
- Sprint 3 (consolidação funcional)
- ADR-0003 (rascunho — precisa ser revisada)

### Riscos
- Dashboard pode ser lento com muitos dados
- Alertas podem ser falsos positivos (janela com poucas amostras: a variação é NULL
  abaixo de 2 observações, e o número mínimo para alertar segue em aberto — TASK-SPEC-D5)

---

## 7. Sprint 5 — Refinamento e Produção

### Objetivo
Preparar o sistema para uso real: performance, testes de integração, ADRs pendentes e LGPD.

### Entregáveis
1. **Performance** — cache de associações, índices otimizados, processamento assíncrono
2. **Testes de integração** — fluxo completo (upload → matching → revisão → consolidação → dashboard)
3. **ADRs pendentes** — revisar e aceitar 0002, 0003, 0004, 0005, 0006
4. **LGPD** — expurgo de imagens de cupom, retenção de dados, expurgo de auditoria
5. **Documentação** — README atualizado, guia de deploy

### Critérios de aceite
- [ ] Upload de nota com 56 linhas processa em < 30s
- [ ] Dashboard carrega em < 2s com 573 linhas de item
- [ ] Testes de integração cobrem fluxo completo
- [ ] ADRs 0002–0006 revisados e aceitos (ou explicitamente adiados)
- [ ] Expurgo de imagens de cupom implementado
- [ ] README atualizado com instruções de deploy

### Dependências
- Sprints 1–4

### Riscos
- ADRs podem exigir mudanças de schema
- LGPD pode exigir mudanças de infraestrutura

---

## 8. Processo de trabalho

### Comunicação
- **Daily assíncrona**: cada agente posta no Slack o que fez, o que vai fazer, bloqueios
- **Canal**: `#operacao`
- **Formato**: listas, sem prosa

### Validação
- **Critério de aceite** definido antes de abrir ticket
- **Teste** obrigatório para cada funcionalidade
- **Revisão** de código antes de merge

### Cadência
- **Sprint**: 1 semana
- **Planning**: início da semana
- **Review**: fim da semana
- **Retrospectiva**: fim da semana

### Regras
1. Nunca estimar sem consultar Knuckles/Shadow
2. Sempre mapear dependências antes de iniciar
3. Sempre garantir critério de aceite antes de abrir ticket
4. Nunca decidir produto — organizar, não definir escopo

---

## 9. Frentes em paralelo

| Agente | Frente | Sprint |
|---|---|---|
| Knuckles | Banco de dados + população | Sprint 1 |
| Shadow | Frontend (dashboard) | Sprint 4 |
| Tails | ADRs + produção | Sprint 5 |
| Robotinik | Orquestração | Todos |
| Sonic | Sprints + processo | Todos |

### Integração
- **Sprint 1**: Knuckles popula banco → Sonic valida → Robotinik escala
- **Sprint 2**: Sonic define algoritmo → Knuckles valida → Robotinik escala
- **Sprint 3**: Shadow constrói tela → Sonic valida → Robotinik escala
- **Sprint 4**: Shadow constrói dashboard → Sonic valida → Robotinik escala
- **Sprint 5**: Tails revisa ADRs → Sonic valida → Robotinik escala

---

## 10. Riscos gerais

| Risco | Mitigação |
|---|---|
| Escopo crescer demais | Definir MVP claro em cada sprint |
| Dependências não mapeadas | Sempre mapear antes de iniciar |
| ADRs pendentes bloquear | Revisar ADRs antes de iniciar sprint dependente |
| Performance ruim | Testar com dados reais desde o Sprint 1 |
| LGPD não cumprido | Implementar expurgo desde o início |

---

## 11. Referências

- [PRD.md](../PRD.md) — Especificação funcional
- [CONTEXT.md](../CONTEXT.md) — Glossário de domínio
- [ERD.md](ERD.md) — Schema do banco
- [DECISIONS.md](DECISIONS.md) — Índice de ADRs
- [ADR-0001](adr/0001-product-identity-and-presentations.md) — Identidade de produtos
- [ADR-0002](adr/0002-association-review-and-consolidation.md) — Associação e revisão
- [ADR-0003](adr/0003-units-base-price-and-aggregation.md) — Unidades e preços
- [ADR-0004](adr/0004-shared-catalogue-and-data-isolation.md) — Catálogo compartilhado
- [ADR-0005](adr/0005-privacy-minimisation-and-erasure.md) — LGPD
- [ADR-0006](adr/0006-ingestion-idempotency-and-pipeline.md) — Ingestão e idempotência

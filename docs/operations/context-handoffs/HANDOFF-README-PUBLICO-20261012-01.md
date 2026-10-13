# Briefing — README de vitrine para o repositório público `home-shopper`

```yaml
id: HANDOFF-README-PUBLICO-20261012-01
revisao: 1
modo: operacional
origem: default
destinatario: robotinik
pedido_origem: "Jonas, 2026-10-12: publicar cópia curada do home_shopper como projeto de portfólio (licença MIT, nome home-shopper); README reescrito em voz de vitrine"
projeto: home_shopper
checkout: /home/jonask/Projects/home_shopper
branch_base: fix/ingestao-nfce-onda-20261012
nota_canonica: /mnt/c/Users/Jonas/segundo-cerebro/projetos/home-shopper.md
coordenador: robotinik
executor: tails
board: home_shopper
card_id: null
idempotencia: home_shopper:readme-publico-20261012
canal_retorno: slack #operacao (C0C4SQUTH8A)
prazo: null
limite_runtime: null
limite_tentativas: null
```

## Objetivo

Escrever o **README do repositório público** `home-shopper` — o texto que um recrutador ou outro
engenheiro lê primeiro. Hoje o `README.md` do repositório privado diz *"the API does not exist yet"*,
o que deixou de ser verdade: a API existe, com rotas de catálogo e de staging da fila de revisão.
Resultado observável: um README que descreve o que o projeto é, o que **funciona hoje** (com número
verificável), as decisões de engenharia que valem mostrar e como rodar — sem nenhuma afirmação que o
código não sustente.

## Entregável

**Um arquivo de texto**, em inglês (é o idioma do repositório e o de quem vai ler no GitHub):

`/home/jonask/.local/share/home_shopper/fixes/2026-10-12-copia-publica/README-proposto.md`

Ele será aplicado na cópia pública pelo default. **Não alterar o `README.md` do repositório** — o
repositório privado fica como está e a cópia pública ainda não existe.

## O que o texto precisa cobrir

1. **O problema** — por que comparar preço do mesmo produto entre lojas falha, e o que o projeto faz.
2. **Estado real, com número**: schema com 19 migrations aplicadas, **221 testes automatizados
   passando**, API FastAPI (catálogo + login + rotas de staging), ingestão de NFC-e com matcher,
   guard textual de dados sensíveis, 6 ADRs. Confira cada número na fonte antes de escrever; número
   inventado em portfólio é o pior defeito possível.
3. **Decisões que valem mostrar** (escolha as mais fortes, não liste todas): a separação
   staging × camada confiável; a máquina de estados da revisão (`PENDING`/`CONFIRMED`/`NO_MATCH`/
   `SKIPPED`) com as regras de coerência no banco; o tratamento de ambiguidade — quando dois
   candidatos existem, a linha fica **sem vínculo** e vai para revisão, porque preço no produto
   errado é pior que "não sei"; o código impresso pela loja virar **candidato** só quando passa no
   crivo GS1; o isolamento por titular nas consultas.
4. **Como rodar**: `docker compose` para o banco e o comando da suíte de testes. O repositório público
   não terá os documentos de operação internos; se o README citar algum caminho, ele precisa existir
   na cópia (ver o manifesto em anexo).
5. **O que NÃO está pronto** — consolidar compras, tela de revisão, painel. Dizer isso com clareza
   vende melhor que esconder: mostra que você sabe onde está.

## Fora de escopo

- Escrever qualquer arquivo dentro do repositório (nem `README.md`, nem docs).
- Publicar, criar repositório, push, merge, deploy.
- Mencionar processo interno, nomes de agentes, cards, briefings ou o repositório privado.
- Dado real: nome de estabelecimento, CNPJ, data ou valor de compra de pessoa real. Exemplos são
  sintéticos.

## Fontes

- Manifesto da cópia pública (fronteira + critérios):
  `/home/jonask/.local/share/home_shopper/fixes/2026-10-12-copia-publica/manifesto-copia-publica.md`
- Código e docs no checkout: `api/`, `services/`, `scripts/`, `tests/`, `db/`, `docs/adr/`,
  `docs/decisions/`, `PRD.md`, `CONTEXT.md`
- `README.md` atual (para preservar o que continua verdadeiro)
- Contagem de testes: a última evidência de suíte no canônico

## Critérios de aceite

1. O arquivo existe no caminho indicado, em inglês, pronto para ser o `README.md` da cópia.
2. Todo número e toda afirmação de estado conferem com o repositório (o revisor vai conferir um a um).
3. Nenhuma menção a processo interno, agente, card ou caminho absoluto local.
4. Nenhum dado real de compra; exemplos sintéticos.
5. O texto diz explicitamente o que não está pronto.

## Autorizações

| Ação | Estado |
|---|---|
| Leitura | autorizado |
| Escrever o arquivo de entrega no caminho indicado | autorizado |
| Alterar o repositório, publicar, push, deploy | **não autorizado** |

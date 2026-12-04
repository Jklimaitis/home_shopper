# Exportação de dados do titular — spec do formato (G-04)

Data: 2026-12-04 · Autor: Hermes Agent para Jonas · **Status: proposta, nada implementado**
Origem: fila noturna, item G-04. Decisão que a origina: `GET /price_refs` fica **sem tela** e
vira feed da exportação/portabilidade (Jonas, 2026-12-04). Ciclo de vida da conta depende
disto (D2 = A: portabilidade primeiro).

## 1. O que a lei pede, e o que esta spec entrega

- **Art. 18, V (portabilidade):** os dados do titular em formato interoperável.
- **Art. 19, §3º:** fornecimento em formato claro e completo — não basta "acesso", tem de sair
  legível e conferível.

Esta spec trata da **exportação de leitura**: o titular baixa o que é dele, no estado em que
está. Não apaga, não corrige, não consolida nada.

## 2. Fonte: `price_refs`

A rota `GET /price_refs` já devolve exatamente esse conjunto, com `user_id` como parâmetro do
SQL e RLS por `app.user_id` como segunda barreira. A exportação não inventa uma fonte nova:
usa a mesma consulta, com os mesmos filtros de titular.

| campo exportado | origem |
|---|---|
| `ref_date` | `price_refs.ref_date` (data da observação) |
| `produto` | `products.name` |
| `marca` | `products.brand` (vazio quando não declarada) |
| `loja` | `COALESCE(stores.trade_name, stores.name)` |
| `base_price` | `price_refs.base_price` (preço por unidade-base) |
| `base_unit` | `price_refs.base_unit` (`UN`, `G` ou `ML`) |
| `price_change_pct` | `price_refs.price_change_pct` (vazio quando não há par anterior) |
| `observado_em` | `price_refs.updated_at` (quando a linha entrou/foi corrigida) |

## 3. Formatos

### 3.1 CSV — o formato de conferência

- UTF-8 **sem BOM**, separador `,`, quebra `\n`, cabeçalho na primeira linha.
- Decimal com **ponto** e sem separador de milhar (`1.93`), porque o arquivo não é planilha
  localizada: quem abre no Excel escolhe o separador.
- Data em **ISO 8601** (`2026-10-23`), sem hora.
- Valores com `"` quando contêm vírgula/aspas/quebra; aspas duplas duplicadas (RFC 4180).
- **Proteção contra fórmula:** célula que comece em `=`, `+`, `-` ou `@` recebe `'` na frente.
  Nome de produto vem de cupom de terceiro; planilha que executa fórmula é execução remota.

### 3.2 JSON — o formato de máquina

```json
{
  "titular": {"id": "<uuid>", "exportado_em": "2026-12-04T18:00:00-03:00"},
  "janela": {"de": null, "ate": null, "regra": "histórico completo do titular"},
  "unidade": {"preco": "por unidade-base", "moeda": "BRL"},
  "total": 549,
  "dados": [
    {"ref_date": "2026-10-23", "produto": "pera willians kg", "marca": null,
     "loja": "Sacolão Vila Carrão", "base_price": "0.017990", "base_unit": "G",
     "price_change_pct": null, "observado_em": "2026-10-23T12:00:00-03:00"}
  ]
}
```

- `base_price` e `price_change_pct` saem como **string decimal** (mesma decisão do resto da API:
  `-10.00` é `-10.00`, não `-9.999999`).
- `total` é o tamanho do conjunto inteiro no recorte, não o da página.
- `dados` pode vir em NDJSON (`application/x-ndjson`, uma linha por observação) quando o
  conjunto passar de ~5 000 linhas: memória constante no servidor e leitura por stream.

## 4. Recorte e janela

- **Titular:** sempre o do token. Sem parâmetro de `user_id` — a exportação de outro titular não
  é uma opção do formulário, é um bug se acontecer.
- **Janela padrão:** histórico completo (nada some por omissão). Parâmetros opcionais
  `de`/`ate` (ISO 8601) para quem quer um período; ambos inclusivos.
- **Sem filtro por loja/produto na v1:** recorte mais fino é a tela de comparação, não o direito
  de acesso. Filtrar aqui esconde dado de quem pediu tudo.
- **Estado do dado:** exporta o que existe, inclusive preço que veio de cupom sem produto
  vinculado? **Não**: linha sem `product_id` não entra (não há produto a declarar); sai no
  relatório de exclusão (item 6).

## 5. Nome do arquivo e transporte

```
home-shopper-precos-2026-12-04-<8 primeiros do uuid do titular>.csv
home-shopper-precos-2026-12-04-<8 primeiros do uuid do titular>.json
```

- `Content-Disposition: attachment`, `Content-Type: text/csv; charset=utf-8` ou
  `application/json`.
- `Cache-Control: no-store` (é dado pessoal; proxy e navegador não guardam).
- Geração em **stream**: nunca montar 30 mil linhas em memória para depois responder.
- Sem link público, sem URL assinada, sem e-mail com anexo: o arquivo sai na resposta
  autenticada, na sessão de quem pediu.

## 6. O que NÃO entra, e por quê

| fora | motivo |
|---|---|
| PDF/payload bruto da NFC-e e a chave de acesso | é documento fiscal de terceiro (emitente) e o payload não é dado do titular; a chave identifica a nota inteira, inclusive o que não é dele |
| dados de outro titular (mesmo na mesma nota ou no mesmo produto) | RLS por `app.user_id`; o recorte é individual, sempre |
| `audit_log`, sessões, tentativas de login | são registros de segurança do controlador, não dado pessoal do titular no sentido do art. 18 |
| preço de comparação de terceiros ("média das outras lojas") | agregação que pode identificar a cesta de outra pessoa em base pequena |
| `line_items`, `purchase_notes` e a nota em si | o direito aqui é sobre as **observações de preço**; a nota fiscal completa é entregue pela SEFAZ, não por nós — e o recorte de linha já está na tela de revisão |
| identificadores internos que não significam nada para o titular | `staging_line.id`, `price_ref.id` e afins: ruído que atrapalha a conferência |

Se o titular pedir **também** as notas (art. 18, II — acesso), o caminho é outro documento: a
tela de revisão dele já mostra as linhas; a exportação de nota fiscal completa é decisão de
produto separada.

## 7. Erros e limites

| situação | resposta |
|---|---|
| sem token | 401 |
| token válido, sem observação no recorte | 200 com cabeçalho e `dados: []` — vazio é resposta, não erro |
| recorte maior que o limite de streaming | 200 em NDJSON, com `total` no início do stream |
| `de` > `ate` ou data inválida | 422 com a mensagem do campo, antes de tocar no banco |

## 8. Rastro

Toda exportação grava **uma linha em `audit_log`** (ator, `exported_at`, recorte, `total`),
sem conteúdo dos dados. É o que permite responder "quem exportou o quê" se o titular
questionar depois — e não é cópia do dado, é registro do evento.

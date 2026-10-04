# Critérios de conciliação — PILOT-C

Documento que define os critérios verificáveis que PILOT-D aplicará ao comparar as
fontes preservadas por PILOT-B com a carga existente no banco de desenvolvimento.
Não altera schema, código nem decisões de produto. Não propõe ADR.

## 1. Classificação obrigatória de cada comparação

Toda comparação entre campo da fonte e campo do banco recebe exatamente uma das
quatro classificações abaixo. Não existe quinta categoria.

| Classificação | Critério verificável |
|---|---|
| `match` | Valores comparados são exatamente iguais após conversão de tipo explícita (Decimal para monetário, string normalizada para texto). Diferença absoluta = 0. |
| `rounding_warning` | Valores monetários com diferença absoluta > 0 e ≤ R$ 0,01 por linha (meio centavo). A diferença é registrada no relatório e permanece visível mesmo quando dentro da tolerância. Não bloqueia a conclusão. |
| `mismatch` | Diferença absoluta > R$ 0,01 em qualquer campo monetário, ou divergência estrutural (campo obrigatório ausente no banco, tipo incompatível, contagem divergente, referência inválida). |
| `missing_source` | Fonte esperada para uma compra ou linha não foi preservada no manifesto de PILOT-B, ou o arquivo está ilegível. Não é `mismatch` — é ausência de evidência. |

Regras de atribuição:

1. Cada linha da fonte é comparada com a linha correspondente do banco **por posição**. Se a ordem das linhas divergir entre fonte e banco, a divergência de ordem é registrada e a comparação é feita por identificador de linha (`product_id` + `unit`) quando disponível; caso contrário, a linha recebe `mismatch` com registro da divergência de ordem.
2. Cada campo monetário recebe uma classificação independente.
3. A classificação da linha é a pior classificação entre seus campos:
   - `missing_source` > `mismatch` > `rounding_warning` > `match`.
4. A classificação da compra é a pior classificação entre suas linhas.
5. A classificação global é a pior classificação entre as compras.

## 2. Separação explícita de conceitos

Os cinco conceitos abaixo são comparados **separadamente**. Nenhum é derivado do
outro durante a conciliação. Se a fonte não declara um conceito, o campo fica
`null` e a lacuna é registrada — nunca é calculado para "fechar" a diferença.

| Conceito | Rótulo na fonte | Observação |
|---|---|---|
| Soma das linhas | `sum(line_total)` ou "Total dos itens" | Soma aritmética dos totais de cada linha. |
| Total bruto | `total` ou "Total" | Valor total antes de descontos, conforme declarado. |
| Desconto | `discount` ou "Desconto" | Valor subtraído do total bruto. Pode ser zero ou ausente. |
| Meios de pagamento | `payment_methods` ou "Forma de pagamento" | Identificação do meio (dinheiro, cartão, etc.). |
| Valor pago | `amount_paid` ou "Valor pago" | Valor efetivamente pago pelo consumidor. |

Critério de verificação para cada conceito:

- `match`: fonte e banco declaram o mesmo valor para o mesmo conceito.
- `rounding_warning`: diferença absoluta ≤ R$ 0,01 em campo monetário.
- `mismatch`: diferença absoluta > R$ 0,01 ou ausência de declaração em um lado.
- `missing_source`: conceito não declarado na fonte.

A relação `total_bruto - desconto = valor_pago` é **verificada**, não assumida. Se a
fonte declara os três valores e a relação não fecha, a diferença é registrada como
`mismatch` com a descrição da divergência — nunca classificada automaticamente como
desconto.

## 3. Regra de arredondamento por linha

Aplicada quando a fonte permite calcular o total da linha a partir de quantidade e
preço unitário:

```
calculado = round(quantity * unit_price - discount_line, 2)
```

| Diferença `line_total - calculado` | Classificação | Ação |
|---|---|---|
| = 0 | `match` | Nenhuma. |
| > 0 e ≤ R$ 0,01 | `rounding_warning` | Registrar a diferença absoluta e a direção (fonte maior ou menor que o calculado). Não ajustar nenhum valor. |
| > R$ 0,01 | `mismatch` | Registrar a divergência. Investigar causa sem alterar dados. |

A diferença de arredondamento **permanece visível** no relatório de conciliação
mesmo quando dentro da tolerância. Ela não é descartada nem considerada
irrelevante.

## 4. Referência de origem, unidade de venda e fator de conversão

### 4.1 Referência de origem (`source_ref`, `access_key`, `receipt_label`)

| Situação | Classificação | Ação |
|---|---|---|
| Referência ausente na fonte e no banco | `match` (ambos nulos) | Nenhuma. |
| Referência presente em ambos e idêntica | `match` | Nenhuma. |
| Referência presente em um lado e ausente no outro | `mismatch` | Registrar qual lado tem a referência. |
| Referência truncada na fonte | `mismatch` | Registrar o comprimento esperado (44 dígitos para chave de acesso NFC-e) e o obtido. Não completar. |
| Referência inválida (DV mod-11 não confere) | `mismatch` | Registrar o motivo da invalidade. Não corrigir. |

### 4.2 Unidade de venda

| Situação | Classificação | Ação |
|---|---|---|
| Unidade declarada na fonte e idêntica à do banco | `match` | Nenhuma. |
| Unidade declarada na fonte e diferente da do banco | `mismatch` | Registrar ambas as unidades. Não converter. |
| Unidade ausente na fonte e presente no banco | `mismatch` | Registrar que a fonte não declara unidade. Não inferir. |
| Unidade ausente em ambos | `mismatch` | Registrar lacuna de evidência. |

A unidade de venda é lida da fonte. Se a fonte não declara unidade para um item,
o campo do banco não é considerado correspondente automaticamente — a ausência
é registrada como lacuna e a linha recebe `mismatch`.

### 4.3 Fator de conversão

| Situação | Classificação | Ação |
|---|---|---|
| Fator declarado na fonte e idêntico ao do banco | `match` | Nenhuma. |
| Fator declarado na fonte e diferente do banco | `mismatch` | Registrar ambos os fatores. |
| Fator ausente na fonte | `mismatch` | Registrar que a fonte não declara fator. Não aplicar conversão. |
| Fator aplicado no banco sem evidência na fonte | `mismatch` | Registrar que o banco usa fator sem suporte na fonte. |

Nenhuma conversão é aplicada durante a conciliação. O fator é registrado como
evidência ou ausência de evidência. A decisão de aplicar ou não o fator pertence
ao loader, não à conciliação.

### 4.4 Campos não monetários

Campos não monetários são comparados por igualdade exata (após normalização de
string quando aplicável). Não existe tolerância de arredondamento para esses
campos.

| Campo | Situação | Classificação | Ação |
|---|---|---|---|
| `quantity` | Valores exatamente iguais | `match` | Nenhuma. |
| `quantity` | Valores divergentes | `mismatch` | Registrar ambos os valores. Não ajustar. |
| `quantity` | Ausente na fonte | `mismatch` | Registrar que a fonte não declara quantidade. |
| `unit_price` | Valores exatamente iguais | `match` | Nenhuma. |
| `unit_price` | Valores divergentes | `mismatch` | Registrar ambos os valores. Não ajustar. |
| `unit_price` | Ausente na fonte | `mismatch` | Registrar que a fonte não declara preço unitário. |
| `product_id` / `product_name` | Presentes em ambos e equivalentes | `match` | Nenhuma. |
| `product_id` / `product_name` | Presentes em ambos e divergentes | `mismatch` | Registrar ambas as identificações. |
| `product_id` / `product_name` | Ausente na fonte | `mismatch` | Registrar que a fonte não declara produto. |
| `store_id` / `store_name` | Presentes em ambos e equivalentes | `match` | Nenhuma. |
| `store_id` / `store_name` | Presentes em ambos e divergentes | `mismatch` | Registrar ambas as identificações. |
| `store_id` / `store_name` | Ausente na fonte | `mismatch` | Registrar que a fonte não declara loja. |
| `troco` | Presente na fonte e no banco, valores iguais | `match` | Nenhuma. |
| `troco` | Presente na fonte e no banco, valores divergentes | `mismatch` | Registrar ambos os valores. |
| `troco` | Ausente na fonte | `mismatch` | Registrar que a fonte não declara troco. |
| `troco` | Ausente em ambos | `match` (ambos nulos) | Nenhuma. |
| `tributos` | Presente na fonte e no banco, valores iguais | `match` | Nenhuma. |
| `tributos` | Presente na fonte e no banco, valores divergentes | `mismatch` | Registrar ambos os valores. |
| `tributos` | Ausente na fonte | `mismatch` | Registrar que a fonte não declara tributos. |
| `tributos` | Ausente em ambos | `match` (ambos nulos) | Nenhuma. |

`troco` e `tributos` não são conceitos monetários dos cinco comparados na seção 2,
mas são dados que podem estar na fonte. Quando ausentes no banco, a lacuna é
registrada como `mismatch` com a descrição do campo ausente.

### 4.5 Desconto por linha vs. desconto total

A fonte pode declarar desconto por linha (`discount_line`) ou apenas no total da
compra (`discount`). Os dois são conciliados separadamente.

| Situação | Classificação | Ação |
|---|---|---|
| `discount_line` presente na fonte e no banco, valores iguais | `match` | Nenhuma. |
| `discount_line` presente na fonte e no banco, valores divergentes | `mismatch` | Registrar ambos os valores. |
| `discount_line` ausente na fonte, presente no banco | `mismatch` | Registrar que a fonte não declara desconto por linha. |
| `discount_line` presente na fonte, ausente no banco | `mismatch` | Registrar que o banco não declara desconto por linha. |
| `discount` (total) presente na fonte e no banco, valores iguais | `match` | Nenhuma. |
| `discount` (total) presente na fonte e no banco, valores divergentes | `mismatch` | Registrar ambos os valores. |
| `discount` (total) ausente na fonte, presente no banco | `mismatch` | Registrar que a fonte não declara desconto total. |
| `discount` (total) presente na fonte, ausente no banco | `mismatch` | Registrar que o banco não declara desconto total. |

Se a fonte declara desconto apenas no total e o banco o aplica por linha (ou
vice-versa), a diferença de distribuição é registrada como `mismatch` com a
descrição de onde o desconto está declarado em cada lado. Nenhum valor é
recalculado para fechar a diferença.

## 5. Cobertura parcial e conclusão `validated`

PILOT-D só pode concluir `validated` se **todas** as condições abaixo forem
verdadeiras:

1. 100% das compras do manifesto de PILOT-B têm fonte preservada e legível.
2. 100% das linhas de cada compra têm correspondência por posição no banco.
3. Nenhuma linha recebe `missing_source`.
4. Nenhuma linha recebe `mismatch` sem explicação documentada no relatório.
5. A contagem de compras e linhas do banco é igual à contagem do manifesto.
6. Todas as consultas foram executadas em transação `READ ONLY`.

Se qualquer condição não for atendida:

- Se a cobertura é parcial mas as divergências são explicadas e não bloqueiam a
  interpretação dos dados: conclusão `partial`.
- Se a cobertura é insuficiente para interpretar os dados (fonte crítica ausente,
  contagem divergente sem explicação, ou `mismatch` em campo obrigatório):
  conclusão `blocked`.

A conclusão `validated` **nunca** é atribuída quando há cobertura parcial, mesmo que
as linhas conciliadas individualmente estejam corretas.

## 6. Decisões abertas que não pertencem a este piloto

As questões abaixo estão registradas em `docs/DECISIONS.md` e no Segundo Cérebro.
Não são resolvidas por este piloto e não bloqueiam a conciliação:

1. **`purchase_date` ausente em 11 das 15 notas** — a data oficial está no portal;
   a ausência é declarada, não inferida. (ADR-0006)
2. **Divergência de contagem: 480 linhas no inventário vs 573 no banco** — a
   seleção do SQL privado inclui notas de 2025 e outros emissores. A diferença
   precisa ser explicada, não assumida como duplicação.
3. **5 notas com soma das linhas diferente de `amount_paid`** — a diferença pode
   envolver descontos. Só é classificada como desconto com apoio da fonte.
4. **0 dos 15 JSONs referenciados no caminho privado de entrada** — não comprova
   perda definitiva; as fontes podem estar em outro local.
5. **Mapeamentos de unidade não se propagam entre emissores** — CNPJ diferente
   exige revisão separada. (ADR-0003)
6. **`price_refs.min_30d` / `max_30d` sem número mínimo de amostras** — alerta de
   queda sobre uma única compra é ficção. (ADR-0003)
7. **Exclusão LGPD deixa resíduo** — a imagem do cupom vive no disco e o `DELETE
   FROM users` não a apaga. (ADR-0005)
8. **`audit_log` retém JSONB sem política de expurgo**. (ADR-0005)
9. **Isolamento por `user_id` é disciplina, não restrição** — nenhuma view nova é
   impedida de omitir o filtro. (ADR-0004)
10. **Peso drenado é um caso nomeado, não uma classe** — `ERVILHA 1KG` ≠ `ERVILHA
    800G`, e nada mais. (ADR-0001)

## 7. Critérios de aceite deste documento

- [x] Cada classificação tem critério verificável, não descrição vaga.
- [x] Nenhuma regra autoriza ajuste de dado de origem para fechar diferença.
- [x] Nenhuma chave de acesso, CPF, URL de consulta ou segredo no documento.
- [x] Os cinco conceitos (soma das linhas, total bruto, desconto, meios de
      pagamento, valor pago) são comparados separadamente.
- [x] A regra de arredondamento permanece visível mesmo dentro da tolerância.
- [x] Cobertura parcial impede conclusão `validated`.
- [x] Decisões abertas estão listadas e não pertencem a este piloto.

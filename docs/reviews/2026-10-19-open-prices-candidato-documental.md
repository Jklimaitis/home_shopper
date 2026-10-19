# Open Prices: candidato documental para preços externos

**Data:** 19/10/2026, horário de Brasília.  
**Natureza:** indicação e estudo documental, não escolha de fornecedor nem autorização de integração.  
**Contexto:** Jonas confirmou que apenas abriu a documentação Rappi, sem aprovação de integração, e pediu indicação de alternativa. A página Rappi examinada trata de parceiros/restaurantes; não foi obtido acesso a preços de supermercados de terceiros.

## Parecer

**Proposta:** avaliar o **Open Prices**, projeto de preços do ecossistema Open Food Facts, como fonte complementar possível. A documentação descreve recuperação de preços por produto, lojas e períodos.[3] Isso é diferente de obter apenas dados cadastrais/nutricionais de produtos e é mais alinhado à necessidade de um comparador.

Não há evidência nesta revisão de que a base cubra as redes, filiais e produtos usados por Jonas, nem de que seus preços sejam recentes. Não recomendar a fonte como dependência essencial antes de medir esse recorte.

## Acesso documentado

O guia oficial aponta a documentação de produção em `https://prices.openfoodfacts.org/api/docs` e separa produção de pré-produção, recomendando testar scripts nesta última.[1] Alguns endpoints requerem autenticação; o fluxo descrito usa conta Open Food Facts e geração de token, não aprovação de parceiro restaurante.[1]

A revisão abriu apenas documentação e esquema OpenAPI: ambos responderam HTTP 200. Não foram executadas consultas de preços/produtos, criados usuários/tokens, baixadas provas/imagens ou feitas contribuições. Existência do esquema não comprova cobertura brasileira nem execução dos endpoints de dados.

O projeto também publica exports de preços, provas e locais, regenerados diariamente.[2] Export diário é geração de snapshot: não comprova nova observação diária para cada produto, loja ou país.

## Licença e limites do projeto

O guia de uso aponta a licença ODbL, atribuição da fonte e cuidados ao combinar com dados que não possam ser disponibilizados como dados abertos.[1][2] Não interpretar “aberto” como ausência de obrigações ou como permissão para publicar o histórico familiar do usuário.

A integração de enriquecimento Open Food Facts consta como **On Hold** em `docs/DECISIONS.md:65–75`, com retomada dependente de decisão de Jonas. Open Prices é um serviço de preços distinto; sua indicação documental não reativa a integração anterior nem autoriza mistura de dados no banco do home_shopper. Por cautela de escopo, esta revisão ficou em documentação, sem novas consultas de produtos/preços.

## Condições de uma avaliação futura

Antes de escolher uma fonte, verificar separadamente:

1. **Cobertura:** redes/filiais e produtos relevantes em território brasileiro; moeda BRL isoladamente não comprova localização no Brasil.
2. **Atualidade:** datas de observação e densidade de atualizações por produto/loja, não só data de exportação.
3. **Identidade:** produto/apresentação/unidade compatíveis com as regras do home_shopper, sem confirmar equivalência por texto ou categoria.
4. **Licença:** atribuição, condições de reutilização e compatibilidade com o desenho privado/público do projeto; não importar automaticamente para a camada confiável.
5. **Acesso:** limites, requisitos de autenticação e ambientes de teste, usando somente os direitos concedidos pelo provedor.

A avaliação de cobertura e eventual ensaio precisam respeitar os gates já existentes. Não foram medidas cobertura ou atualidade, nem aprovada ou implementada integração. A leitura das orientações ODbL não substitui uma revisão da compatibilidade da licença com o desenho do projeto.

## Recomendação para a sequência do produto

Manter busca/comparação como primeira entrega e encartes como evolução posterior, conforme decisão de Jonas. Open Prices pode ser estudado como fonte complementar, não como garantia de preços completos e atuais dos mercados locais. API/feed autorizado diretamente por uma rede continua sendo outra via a negociar, sem assumir que tal acesso já existe.

O estudo anterior de APIs de varejo continua em `2026-10-18-viabilidade-fontes-precos-online.md`. A revisão atual não muda banco, código, fornecedor escolhido, cards, alertas, agendamento ou produção.

## Sources

[1] https://openfoodfacts.github.io/open-prices/guides/API — API - Open Prices
    > "Some endpoints require authentication"
    > "Make sure you comply with the OdBL licence, mentioning the source of your data, and ensuring to avoid combining non free data you can't release legally as open data."
[2] https://openfoodfacts.github.io/open-prices/guides/data — Data - Open Prices
    > "These files are regenerated daily by the `dump_db_task` task, see the [export script](https://github.com/openfoodfacts/open-prices/blob/main/open_prices/common/export_data.py)."
[3] https://openfoodfacts.github.io/documentation/docs/Open-prices — Open Prices API
    > "Retrieve price information for products across different stores and time periods"

# Viabilidade de fontes de preços online para o home_shopper

**Pesquisa:** 18/10/2026, horário de Brasília.  
**Natureza:** estudo de viabilidade, não especificação aprovada nem implementação.  
**Origem:** proposta apresentada por Jonas sobre APIs usadas pelos sites de supermercados, cookies/CEP, coleta diária e Rappi como agregador.  
**Base local lida:** checkout `/home/jonask/Projects/home_shopper`, `main` em `d9b6fa7`; a árvore tinha mudanças alheias em `docs/SPRINTS.md` e um handoff não rastreado, preservados. A `main` remota da comunicação é contexto separado, não o código ensaiado nesta pesquisa.

## 1. Parecer

**Proposta:** considerar preços online uma fonte complementar futura, começando por uma integração documentada e autorizada. A técnica de consultar JSON é viável em certos sites; isso não comprova permissão de coleta recorrente, estabilidade, preço local ou equivalência com loja física.

Uma consulta anônima pontual ao catálogo público do Mambo retornou JSON com produto, SKU, EAN, vendedor e oferta. Foi recebida resposta **HTTP 206**, não 200, com um item. Não houve login nem envio de cookies nessa chamada, e nenhum CEP foi explicitamente selecionado. O teste comprova somente disponibilidade técnica pontual daquela resposta.[41]

Há obstáculos concretos: os termos do Carrefour proíbem spiders, mineração e outras formas de automação; os termos brasileiros da Rappi também proíbem coleta e scraping. O caminho recomendado para essas fontes é esclarecer autorização/API/feed apropriado, não reproduzir sessões pessoais nem contornar bloqueios.[8][44]

## 2. Avaliação das premissas recebidas

| Premissa | Resultado da análise |
|---|---|
| Sites modernos oferecem dados estruturados | Parcialmente comprovada: há endpoints de busca documentados na VTEX e uma resposta JSON do Mambo foi observada. Isso não demonstra que todas as redes citadas tenham a mesma arquitetura ou contrato.[3][41] |
| Basta copiar uma URL e fazer GET | Simplificação. O endpoint observado aceita GET, mas localização, vendedor, canal, perfil e campanhas podem participar das condições comerciais. Não foi auditado o fluxo de cada rede.[35] |
| Basta copiar cookies uma vez | Não é garantia de integração durável: cookies têm condições de expiração/sessão; o estado comercial pode conter região, canal e tabelas de preço do perfil.[40][35] |
| Escolher o CEP resolve preço da região | É parte do contexto. A regionalização VTEX considera sellers que atendem a região; isso não identifica automaticamente uma filial física ou seu preço de gôndola.[17][35] |
| Uma URL de imagem permite reutilizá-la | Não foi comprovada licença de reutilização. Disponibilidade técnica e direito de exibição são verificações diferentes. A decisão anterior sobre fotos confiáveis permanece. |
| Um Rappi substitui os conectores das redes | Não demonstrado. A documentação examinada é de parceiros/restaurantes, com aprovação e credenciais; não foi comprovado contrato público de consulta a preços de supermercados independentes numa chamada.[45] |
| O projeto deveria usar SQLite ou JSON/CSV como banco | Não se aplica como substituição da arquitetura existente: o projeto já usa PostgreSQL/FastAPI/psycopg2. Criar uma segunda fonte de estado aumenta a reconciliação necessária. |
| Rodar uma vez por dia torna os preços sempre atuais | Não. A coleta registra o que foi observado naquele instante; falha, mudança de oferta ou estoque posterior não são descartados por uma execução anterior. Frequência não equivale a garantia de cotação. |
| Telegram e WhatsApp são ambos APIs de bots gratuitas | Não assumir isso para WhatsApp Business: a página oficial prevê cobrança por mensagens entregues, conforme categoria/mercado, com exceções. Não foi feita estimativa de custo.[42] |

## 3. Prova técnica pontual: Mambo

Endpoint consultado no navegador, como leitura anônima limitada:

```text
https://www.mambo.com.br/api/catalog_system/pub/products/search?ft=leite&_from=0&_to=0
```

Resultado registrado: `206`, `application/json; charset=utf-8`, um item, `credentials: 'omit'`, sem CEP explicitamente configurado. O retorno continha `productId`, `productName`, `brand`, `itemId`, `ean`, `measurementUnit`, `unitMultiplier`, `sellerId` e `commertialOffer`.[41]

A busca por `leite` retornou **Doce de Leite Tradicional Momento Mambo 350g**, produto `29587`, SKU `285775`, EAN `7898702154953`.[41] Isso exemplifica por que pesquisa textual não confirma identidade: uma automação que aceitasse qualquer resultado de “leite” poderia registrar outro produto.

A resposta trouxe `measurementUnit=un` e `unitMultiplier=1`, enquanto o nome indicava 350g.[41] Recomendação de domínio: não converter isso automaticamente em preço por grama; conferir apresentação e quantidade de conteúdo, seguindo as regras existentes do projeto.

Limites do teste:

- Não foi validada região/endereço do Jonas nem o vínculo entre seller e filial física.
- Não houve prova de preço no checkout, estoque em loja física, permissão de uso recorrente ou licença de imagem.
- Não houve ensaio de atualização diária, expiração, carga, quota, paginação integral ou estabilidade ao longo de dias.
- A primeira tentativa teve erro local na persistência da evidência por uma variável inexistente; a consulta foi repetida para registrar o resultado. Não tratar isso como duas validações independentes ou prova de estabilidade.
- Uma quantidade ou validade genérica retornada por API não deve ser rotulada como estoque físico ou vigência promocional confirmada sem verificar sua semântica.

## 4. Região, canal e atualização

A documentação de sessões VTEX distingue sessão individual e segmento comercial. O segmento pode incluir canal, campanhas, tabelas de preço e região; o perfil também pode ter tabelas elegíveis específicas.[35] A regionalização restringe resultados aos produtos disponíveis em sellers que atendem ao CEP, inclusive em cenários de supermercados.[17]

Portanto, “loja” precisa representar o contexto observado, e não apenas o nome da rede. Uma associação com CNPJ/filial física requer evidência própria; CEP não autoriza fabricar essa associação.

Preço online não comprova preço físico. O Pão de Açúcar declara no rodapé oficial que preços, ofertas e condições são exclusivos para internet e podem mudar sem aviso.[29] O Mambo também informa que disponibilidade da plataforma não se confunde com disponibilidade das lojas físicas.[38] Não foi medida uma diferença de preço entre canais; não presumir igualdade, sobrepreço fixo ou fator de correção.

A data e hora da coleta, quando implementada, devem ser distintas de validade anunciada, data da compra e data de processamento. Falha de coleta não deve atualizar o horário do último sucesso nem reapresentar dado antigo como cotação recém-confirmada.

## 5. Acesso técnico, contrato e manutenção

A Search API VTEX documenta consultas GET de produtos, ofertas e filtros.[3] A documentação de Intelligent Search legada já orienta novas integrações headless para a API v1, com regionalização explícita, ilustrando que os contratos evoluem.[22] Isso é evidência sobre a plataforma VTEX, não prova de disponibilidade/autorização de cada API em toda rede citada.

Para cookies, o padrão documenta expiração por `Expires`/`Max-Age` e cookies de sessão.[40] A duração e renovação de cookies de consumidor das redes citadas não foram testadas. Não copiar uma sessão pessoal para transformá-la em credencial de serviço; preferir acesso anônimo permitido ou autenticação oficial de integração quando aplicável.

Nos termos do Carrefour, a cláusula 4.17 proíbe software spider, mineração e automação inclusive para outras finalidades que não operações massificadas.[8] Na Rappi, a seção 24 proíbe robôs, scraping, extração, monitoramento e cópia de dados.[44] Essas são restrições textuais verificadas, não um parecer jurídico sobre validade das cláusulas ou qualificação legal de toda conduta.

**Recomendação:** obter autorização/contrato adequado antes de um conector recorrente quando a fonte impõe essas restrições. Não contornar CAPTCHA, 401/403, autenticação, assinatura de requisição ou limitação de acesso; não sugerir proxies rotativos ou reaproveitamento de tokens como solução.

O Mambo respondeu à consulta anônima e seus termos públicos foram lidos, mas não foi obtida autorização específica para coleta contínua. Ausência de proibição identificada no texto examinado não é concessão de licença.

## 6. Rappi como hub e atualidade de Cornershop/Uber

O portal oficial Rappi explica integração de restaurantes, contato direto, aprovação e credenciais de desenvolvimento.[45] Não foi comprovada uma API pública documentada para o consumidor consultar preços de supermercados independentes em uma única chamada. Isso não prova inexistência de outro produto/API ou acordo comercial.

Agregação na interface não comprova número de chamadas, cobertura de todas as redes, compatibilidade de identificadores ou direito de extrair o conjunto. Os termos de scraping são um impedimento concreto para recomendar a abordagem recebida como atalho autorizado.[44]

A indicação Cornershop/Uber deve ser atualizada: houve anúncio de integração da marca/app Cornershop à Uber em 2023; a Uber comunicou encerramento da antiga aba Mercado a partir de 16/06/2025.[47][48] Posteriormente, anunciou integração com o iFood e expansão prevista até janeiro de 2026.[46] Não foi testada a conclusão desse cronograma ou cobertura em endereço específico; encerramento da aba antiga não prova ausência de todo delivery posterior dentro do app.

O guia global Uber Eats também é de parceiros e exige requisitos comerciais/licenciamento para a integração documentada; não comprova acesso brasileiro a um catálogo multi-mercados de consumidor.[49]

**Proposta:** classificar Rappi e a via Uber/iFood como possibilidades dependentes de acesso comercial e cobertura, não como substitutas já disponíveis dos conectores individuais. Não usar um suposto acréscimo percentual para converter preço de delivery em preço físico.

## 7. Encaixe no home_shopper

O código lido usa `FastAPI` (`api/main.py:1–20`) e conexão PostgreSQL via `psycopg2` (`api/database.py:1–50`). `db/002_schema.sql:115–173` descreve compras/itens; `:179–200` descreve referências de preço por titular/produto/loja/data. A análise é do código, não uma auditoria de banco vivo.

**Proposta de evolução, sem DDL nesta etapa:** separar observações de natureza diferente:

- Preço efetivamente pago, sustentado pela compra.
- Oferta anunciada em encarte, com origem/validade/condições.
- Cotação online observada, com canal, região e vendedor identificados.

Uma cotação não deve gerar `purchase_notes`, gasto mensal ou nota fiscal fictícia. Também não deve entrar automaticamente nas amostras, alertas e rankings atuais: misturar canais, promoções de clube ou coletas repetidas pode criar variação aparente que não representa mudança comparável.

Informações a discutir no modelo futuro, sem assumir nomes de colunas finais: fonte/URL, identificador externo/GTIN, produto/apresentação revisados, vendedor e relação comprovada com loja, canal, contexto regional, horário de observação, moeda, unidade/preço, condições da oferta, disponibilidade e validade quando conhecidas. Dado ausente permanece desconhecido, não zero nem valor inferido.

A organização existente favorece módulos importáveis em `services/`, comandos em `scripts/` e exposição pela API, preservando PostgreSQL como estado do produto. JSON pode servir como evidência controlada da coleta; não se recomenda criar SQLite/CSV como segundo banco canônico. Esta é recomendação de arquitetura para discutir, não código ou plano de execução aprovado.

URLs de imagem encontradas não revogam a decisão de P05: é preciso verificar origem, licença e correspondência de variante/apresentação antes de exibir fotos.

## 8. Agendamento, alertas e custos

Um coletor autorizado poderia futuramente ter periodicidade, cache e registros de erro, respeitando limites do provedor. Nesta pesquisa não foi escolhido GitHub Actions, cron, servidor ou qualquer intervalo de execução; nenhum agendamento foi criado.

Não há evidência de custo total zero: manutenção, autenticação, infraestrutura, acesso a feeds e mensagens dependem das escolhas. A página oficial do WhatsApp Business descreve cobrança conforme entrega/categoria/mercado e hipóteses gratuitas; não é correto generalizar “API gratuita” para alertas proativos.[42]

A decisão vigente de P01 preserva alertas dentro do aplicativo. Telegram/WhatsApp como novos canais seriam escopo próprio, com consentimento, silêncio e deduplicação; não foram ativados por este estudo.

## 9. Sequência recomendada e critérios de eventual ensaio

**Recomendação, ainda não decisão de Jonas:** não ampliar a primeira entrega nem trocar os encartes de prioridade por causa desta hipótese. Primeiro concluir busca/comparação; em paralelo ao planejamento futuro, procurar API/feed documentado e autorizado ou contato com as redes.

Depois de confirmar acesso apropriado, um ensaio descartável poderia validar uma lista pequena e fixa de produtos em uma fonte, antes de automatizar várias redes. Critérios propostos:

1. Permissão para consulta, retenção de histórico, comparação e exibição compatível com o uso pretendido.
2. Identidade correta do item e apresentação, sem aceitar o primeiro resultado de texto.
3. Contexto regional/canal/vendedor reproduzível, sem inventar filial física.
4. Preço interpretado com unidade, desconto e condições; imagem não é prova suficiente.
5. Repetição temporal e tratamento de indisponibilidade sem fingir atualização.
6. Custos, quotas e suporte conhecidos; descarte do ensaio verificado.
7. Nenhuma escrita na produção ou nos dados pessoais durante a viabilidade.

Um conector direto autorizado pode ser mais sustentável que um hub com acesso incerto. Mambo é candidato técnico demonstrado pontualmente, não fonte aprovada ou integração homologada. Carrefour/Rappi precisam resolver primeiro a restrição de uso documentada.

## 10. Limites de cobertura e autorização

Não foram auditadas APIs operacionais de Pão de Açúcar, Carrefour, Extra, Rappi, Uber ou iFood. A única prova de API de varejo neste estudo é a consulta anônima limitada do Mambo. A FAQ física do Carrefour deu 403; foram usadas as condições oficiais acessíveis, sem contornar o bloqueio.

Não houve teste com CEP/endereço pessoal, conta, carrinho, compra, preço de checkout, coleta em massa ou automação diária. Não foram criados cards, workers do time, notificações ou serviços; a pesquisa auxiliar foi exclusivamente documental. Não houve migration, mudança no banco, criação de SQLite, deploy ou push.

As conclusões são estudo de viabilidade; nenhum provedor foi escolhido pelo Jonas e nenhum conector recebeu autorização de implementação. A decisão de deixar encartes para evolução posterior da busca/comparação permanece vigente.

## 11. Evidências locais e reprodução da verificação documental

- [Ledger das fontes citadas, com trechos literais](evidence/2026-10-18-fontes-precos-online-citacoes.json).
- [Resposta resumida da sonda anônima do Mambo](evidence/2026-10-18-fontes-precos-online-sonda-mambo.json), sem cookies, credenciais ou endereço pessoal. O JSON preserva os valores observados; não representa preço físico validado.
- A verificação das citações exige que cada fonte citada exista no ledger e tenha evidência. O ledger entregue preserva os IDs originais, incluindo apenas as fontes usadas no relatório.

A verificação roda com o script de conferência de fontes citadas, mantido fora deste
repositório:

```bash
python3 sources.py verify docs/reviews/2026-10-18-viabilidade-fontes-precos-online.md \
  --ledger docs/reviews/evidence/2026-10-18-fontes-precos-online-citacoes.json \
  --strict --evidence
```

Essa verificação é documental. Não executa um coletor nem substitui ensaios de regionalização, autorização de uso ou testes funcionais da aplicação.

## Sources

[3] https://developers.vtex.com/docs/api-reference/search-api — Legacy Search API - developers.vtex.com
    > "Search for products with filter, order and pagination"
[8] https://secure.mercado.carrefour.com.br/termos-de-uso — Termos e Condições de Uso - secure.mercado.carrefour.com.br
    > "No PORTAL CARREFOUR, é proibida a utilização de softwares spider, ou de mineração de dados, de qualquer tipo ou espécie, além de outro aqui não tipificado, mas que atue de modo automatizado, tanto para realizar operações massificadas como para quaisquer outras finalidades."
[17] https://developers.vtex.com/docs/guides/faststore/storefront-features-implementing-regionalization-features — Implementing regionalization features - United States
    > "With the Regionalization feature enabled, if a customer enters their Postal Code while browsing the store (before checkout), only products available in the corresponding region will be displayed in the search results."
[22] https://developers.vtex.com/docs/api-reference/intelligent-search-api — Intelligent Search API (Legacy) - developers.vtex.com
    > "All new headless integrations must use Intelligent Search API v1."
[29] https://www.paodeacucar.com/especial/hs_ofertas — Ofertas Especiais | Pão de Açúcar
    > "Preços, ofertas e condições exclusivas para internet e válidos durante o dia de hoje, podendo sofrer alterações sem prévia notificação."
[35] https://developers.vtex.com/docs/guides/sessions-system-overview — Sessions System Overview
    > "The Sessions System also creates the `vtex_segment` cookie, which contains the information of the commercial conditions to be applied to a session."
[38] https://www.mambo.com.br/termos-de-uso — Termos de uso do site | Supermercado Mambo
    > "a disponibilidade de estoque das Plataformas não se confunde com a disponibilidade de estoque das Lojas MAMBO"
[40] https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Set-Cookie — Set-Cookie header
    > "Permanent cookies are removed at a specific date (`Expires`) or after a specific length of time (`Max-Age`) and not when the client is closed."
[41] https://www.mambo.com.br/api/catalog_system/pub/products/search?ft=leite&_from=0&_to=0 — Sonda anônima pontual Mambo — 206 JSON, sem CEP explicitamente selecionado
    > "Doce de Leite Tradicional Momento Mambo 350g"
[42] https://whatsappbusiness.com/products/platform-pricing — WhatsApp Business Platform Pricing | WhatsApp API Pricing
    > "We charge when a message is **delivered** (not sent)."
[44] https://legal.rappi.com.co/brazil/termos-e-condicoes-de-uso-da-plataforma-rappi — Legal | Rappi Brazil | Termos E Condições De Uso Da Plataforma “Rappi”
    > "usar qualquer tipo de robô, processo ou meio automático/manual de dispositivo, ou métodos/atos similares de coleta dados, raspagem ou *scraping*, remoção, extração, monitoramento, cópia de dados ou de qualquer material contido na Plataforma;"
[45] https://dev-portal.rappi.com/en/api-reference — Developer Portal | Rappi
    > "Since integrating with our API requires direct contact with our team, follow these steps to get started."
[46] https://www.uber.com/br/pt-br/newsroom/ifood-e-uber-iniciam-parceria-que-conecta-apps-e-programas-de-fidelidade — iFood e Uber iniciam parceria que conecta apps e programas de fidelidade
    > "A novidade chegará a todas as cidades em que as duas empresas estão presentes até janeiro de 2026."
[47] https://www.uber.com/br/pt-br/newsroom/comunicado-sobre-a-cornershop-by-uber — Comunicado sobre a Cornershop by Uber
    > "Nosso próximo passo será integrar o aplicativo e a marca Cornershop no aplicativo da Uber."
[48] https://help.uber.com/pt-BR/riders/article/a-aba-mercado-n%C3%A3o-est%C3%A1-mais-dispon%C3%ADvel?nodeId=1a6c009f-9582-4895-9d4f-c0a9da75ecdc — A aba Mercado não está mais disponível | Usuários | Ajuda da Uber
    > "Isso significa que não será mais possível pedir entregas de mercado e outras lojas pelo aplicativo da Uber a partir do dia 16 de Junho deste ano (2025)."
[49] https://developer.uber.com/docs/eats/guides/getting-started — Uber Developers
    > "For additional use-cases outside of order fulfillment, please ensure you have an aligned business agreement with Uber ahead of beginning development."

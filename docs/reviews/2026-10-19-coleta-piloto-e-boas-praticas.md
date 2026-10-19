# Coleta de preços para um piloto: scraping, encartes e grupos de promoções

**Pesquisa:** 19/10/2026, horário de Brasília.
**Natureza:** parecer documental e navegação pública limitada, não implementação ou desenho aprovado.
**Objetivo declarado por Jonas:** obter mais preços e atualizá-los sem depender apenas de cadastro manual, de compras anteriores ou da aprovação comercial de uma grande rede. Avaliar scraping responsável, folhetos e a origem das ofertas divulgadas por grupos.
**Contexto preservado:** busca/comparação continua sendo a primeira experiência; encartes permanecem evolução posterior. Esta pesquisa não reordena entregas.

## 1. Parecer

**Recomendação:** estudar aquisição automatizada como parte do piloto, com escopo pequeno, fontes substituíveis e revisão de dados ambíguos. Cadastro manual pode servir como correção/contingência, mas não atende sozinho ao objetivo de descobrir novos preços. Não colocar negociação com grande rede como requisito de conclusão do projeto.

O controle de carga sugerido por Jonas é pertinente. Contudo, pausa fixa e execução diária são parâmetros de engenharia, não garantia de impacto zero, de permissão ou de preço estável. A documentação do Scrapy combina concorrência por domínio e ajuste adaptativo de velocidade; o AutoThrottle não deixa respostas de erro rápidas reduzirem a pausa.[1][2]

Há alternativas concretas além de APIs comerciais: a página de tabloide do Chama expõe material de ofertas em imagens; a página de ofertas do Negreiros liga ao seu “Jornal da Semana”. Essas referências foram conferidas em navegação anônima, sem escolher CEP/loja nem realizar compra.[11][12] Acesso público foi observado; permissão de coleta recorrente/republicação não foi homologada. Isso não implica que todo acesso precise de contrato individual: avaliar os termos e a finalidade de cada fonte, sem generalizar a restrição de uma empresa para todas as outras.

## 2. Opções e esforço relativo para um desenvolvedor júnior

As classificações de esforço e prioridade abaixo são avaliação de engenharia, não medições de um coletor executado.

| Caminho | O que automatiza | Dificuldade/limite | Avaliação para o piloto |
|---|---|---|---|
| HTTP/JSON ou HTML de uma fonte pública adequada | Busca e leitura dos preços publicados; normalização do resultado | JSON tende a exigir menos parsing; HTML/JavaScript e regionalização podem aumentar manutenção. A compatibilidade do uso é por fonte. | Primeiro ensaio possível: lista curta, uma fonte e contexto reproduzível. |
| Folhetos oficiais publicados em página, imagem ou PDF | Detecção de material novo e extração de várias ofertas por documento | Exige identificar vigência, filiais, condições e produto/apresentação; imagem demanda OCR e revisão. | Segunda forma de aquisição promissora. Preservar a prioridade posterior já decidida. |
| Contribuição de link/foto de oferta | Extração automática do material enviado, em vez de digitar cada preço | Ainda há participação humana para enviar; cobertura e adesão não estão comprovadas | Complementar, não substituta da coleta automática. |
| Grupos/canais de promoções | Podem indicar links, cupons e materiais a verificar na origem | Repostagens, links afiliados, validade, privacidade e origem incerta precisam de controle | Pesquisa de pistas; não copiar conversas ou importar toda a base de um grupo. |
| Programa de afiliados/feed comercial | Conteúdo disponibilizado conforme contrato do programa; divulgação comissionada | Elegibilidade e licença podem impor restrições incompatíveis com um comparador | Não tornar obrigatório para o primeiro projeto. |

### 2.1 Scraping limitado, aproveitando o que já foi observado

O [estudo anterior](2026-10-18-viabilidade-fontes-precos-online.md) preserva a única prova de endpoint de varejo deste trabalho: resposta JSON anônima do Mambo, HTTP 206, um item e sem CEP explicitamente selecionado. Não foi feita nova consulta de produto/CEP nesta pesquisa.

A resposta anterior não valida preço regional ou coleta contínua. Também mostrou o problema de identidade: a busca por “leite” trouxe doce de leite. O primeiro ensaio regionalizado precisaria confirmar contexto e correspondência, não apenas obter HTTP de sucesso.

Não há necessidade demonstrada de adotar um framework de crawling para poucos itens. Primeiro avaliar HTTP/JSON; usar parsing HTML ou navegador quando necessários à fonte. A referência ao Scrapy neste parecer serve para fundamentar os controles, não para aprovar instalação, troca de stack ou implementação.

### 2.2 Folhetos: dois candidatos concretos

**Chama:** a página oficial “Tabloide de Ofertas Supermercado Chama” disponibiliza referências a JPGs do material. Foi confirmado pelo pesquisador principal no DOM o vínculo com imagem de tabloide; não foi extraído um catálogo de preços.[11] A revisão auxiliar inspecionou visualmente um rodapé, mas este parecer não homologa cada preço, vigência ou elegibilidade de filial. Em uma prova futura, ler os avisos do próprio documento; data no caminho/nome do arquivo não substitui validade impressa.

**Negreiros:** a página oficial de ofertas expõe o link “Jornal da Semana” para uma pasta do Google Drive.[12] A pesquisa auxiliar observou arquivo com extensão `.pdf` na pasta pública, mas não abriu o PDF; camada textual, validade impressa, filiais e condições internas permanecem não verificadas. O pesquisador principal reconfirmou o vínculo na página oficial, não o conteúdo do documento. Link da pasta observado: `https://drive.google.com/drive/folders/1FkHwIEIsgFMzU2KbK9fNr8k5dm7Wh7ML`.

Uma implementação futura poderia verificar a página, identificar material novo, extrair texto e encaminhar itens ambíguos para revisão. Se o PDF já tiver camada textual, priorizar extração desse texto antes de OCR; caso seja imagem, uma opção local é Tesseract, cujo manual documenta extração de texto impresso por linha de comando/API.[13] Tesseract não foi instalado nem executado nesta pesquisa; qualidade/custo de processamento não foram medidos.

Receber ou descobrir um único folheto e extrair ofertas dele reduz digitação por item, mas não elimina revisão. Não republicar automaticamente as imagens ou descrições; acesso aos fatos de preço e licença do material completo são questões distintas.

## 3. Boas práticas: mais que um `sleep`

| Controle proposto | Aplicação no piloto |
|---|---|
| Lista e orçamento limitados | Uma fonte e poucos itens. Limitar páginas, requisições, bytes e tentativas por execução; não varrer o catálogo ou vários CEPs. |
| Concorrência por domínio | Um processo coletor e uma requisição de cada vez por domínio como ponto de partida. Scrapy documenta limite específico por domínio.[2] |
| Pausa ajustável | `time.sleep(3)` pode espaçar chamadas síncronas, mas não limita sozinho outras tarefas, paginações ou recursos carregados por navegador. Aplicar o controle às requisições efetivas, não apenas ao loop de nomes de produtos. |
| Redução de velocidade e tentativas finitas | Usar timeout e espera crescente diante de falha transitória. Para HTTP 429, respeitar `Retry-After` quando enviado; o status indica excesso de requisições segundo o servidor.[4] O AutoThrottle documenta por que erros rápidos não devem acelerar a coleta.[1] |
| Cache e transferência condicional | Quando suportado pela fonte, usar ETag/`If-None-Match`; uma resposta 304 pode evitar baixar o conteúdo não alterado.[5] Ainda é uma requisição e continua contando no orçamento. Chavear contexto para não confundir regiões, canais ou vendedores. |
| Regras e identificação | Consultar `robots.txt`, termos e limites publicados; identificação honesta do coletor. O padrão de robots esclarece que essas regras não são uma forma de autorização de acesso.[3] Não inferir licença de reutilização de um resultado 200/206. |
| Parada explícita | Sem contorno de autenticação, CAPTCHA, bloqueio ou identidade rotativa. Pausar a fonte que não estiver adequada e avaliar outra, sem declarar o projeto inteiro inviável. |
| Observabilidade e qualidade | Registrar sucesso/falha, fonte, duração, contagem de requisições e horário da última confirmação. Falha não renova artificialmente a data de um preço antigo. |

**Frequência:** uma coleta diária é um orçamento inicial possível, não uma regra universal de atualização do varejo. Não foram medidos horários de atualização nem de menor carga. O Pão de Açúcar informa que preços/ofertas podem mudar sem aviso, portanto não se deve prometer validade até a próxima madrugada.[6] Não há evidência para “não pesa em nada no servidor”: volume, tamanho das respostas, endpoint e estado do serviço importam.

Nenhum intervalo, horário, delay ou orçamento operacional foi aprovado/implantado por este estudo.

## 4. Como ofertas chegam a grupos e o que um bot faz

Não foi examinado um grupo específico de WhatsApp/Telegram; não é possível afirmar como os grupos vistos por Jonas operam internamente. Os mecanismos documentados abaixo podem ajudar a desenhar um sistema próprio, mas não constituem auditoria desses grupos.

### 4.1 Origem humana e curadoria

O Promobit documenta uma comunidade em que usuários compartilham ofertas encontradas na internet e a moderação verifica o conteúdo. Admite, para ofertas físicas, fotos do local e informações divulgadas pela loja como evidência, sem exigir que o contribuinte tenha comprado.[7]

**Aplicação proposta:** aceitar link original, foto própria de etiqueta/encarte ou material do lojista; extrair campos automaticamente e revisar ambiguidades. “Contribuição” não precisa significar digitar toda uma lista. Não foi confirmada licença para importar a base do Promobit: seu modelo de participação serve de referência, não de autorização de coleta.

### 4.2 Afiliação: incentivo de divulgação, não garantia da origem do preço

As políticas Amazon dizem que links especiais permitem rastrear e acumular comissões.[8] Isso explica um mecanismo comercial possível para divulgar ofertas; não demonstra como um grupo específico encontra promoções nem fornece licença geral de preços.

Para o home_shopper, há uma restrição concreta no programa consultado: salvo aprovação da Amazon, o site não pode ter recurso de rastreamento/alerta de preços.[8] Não generalizar essa cláusula para todo programa; também não recomendar uma API de afiliados como atalho sem ler o contrato. Não foram solicitadas contas, credenciais ou afiliação.

### 4.3 Bot pode integrar coleta e divulgação, mas precisa de origem

Um desenho possível é `fonte → coleta → normalização/revisão → publicação`. O bot pode executar o coletor, receber contribuições ou apenas publicar resultados. Scraping e bot não são alternativas excludentes; o bot não garante, por si só, que o preço exista, esteja vigente ou seja comparável.

Telegram documenta que bots em grupos usam por padrão modo de privacidade e recebem apenas mensagens/comandos pertinentes.[9] Para um eventual canal próprio de contribuição, preferir submissões dirigidas ao bot em vez de ler indiscriminadamente todas as conversas. Não foi criado ou testado bot, canal ou webhook.

**WhatsApp:** a documentação atual da Meta já oferece Groups API; exige Official Business Account (OBA), informa máximo de oito participantes e usa cobrança por mensagem.[10] Portanto, não afirmar que a API oficial “não tem grupos”, nem tratá-la como acesso simples a grandes grupos preexistentes. Elegibilidade/custo para Jonas e acesso a grupos de terceiros não foram comprovados. Para este piloto, recomendação de baixa prioridade como integração de coleta, não uma impossibilidade universal.

## 5. Contrato de dados e encaixe no projeto

A leitura local confirma FastAPI (`api/main.py`) e PostgreSQL/psycopg2 (`api/database.py`). `db/002_schema.sql` modela staging de comprovantes, compras/itens e referências analíticas; não é correto tratar anúncio ou cotação como nova compra. Nenhum banco vivo foi consultado nesta pesquisa.

**Proposta de evolução, sem tabela ou DDL nesta etapa:** preservar origem/URL, produto e apresentação, preço/unidade, loja/vendedor/região, canal, condições, momento de observação, validade declarada e estado de revisão. Dados ausentes permanecem desconhecidos.

- Não criar compra/gasto pessoal para cadastrar oferta.
- Não alimentar automaticamente as amostras/alertas atuais com cotações de outro canal.
- Uma oferta de clube ou quantidade mínima não se torna preço irrestrito.
- Repostar um mesmo folheto em vários grupos não cria novas fontes independentes nem observações de compra.
- Remover dados pessoais desnecessários de eventual material contribuído; não importar conversas, participantes ou telefones para formar catálogo.
- Manter PostgreSQL como estado do produto. JSON pode servir à evidência do ensaio, não a um segundo banco definitivo.

## 6. Próximo passo recomendado, ainda não aprovado

**Primeiro ensaio sugerido:** um coletor descartável de uma fonte, poucos itens e execução manual, para medir campos aproveitáveis, acerto de produto, contexto regional, quantidade de chamadas e restrições. O candidato Mambo já tem evidência técnica inicial, mas o novo ensaio de CEP ainda não foi realizado/autorizado. Se a fonte não for adequada, trocar de fonte, não exigir que Jonas obtenha parceria comercial para continuar o projeto.

**Outro ensaio possível, preservando a prioridade posterior:** uma página de folheto oficial, extração local e conferência de produtos/preços/rodapé, medindo o trabalho de revisão. Só depois discutir conector recorrente e ampliação de cobertura.

Deixar bots/grupos como canal complementar ou distribuição posterior. O valor principal da próxima validação é provar aquisição e qualidade do dado, não construir mensageria.

## 7. Limites e evidências

Não foi criado ou executado um coletor de preços. Não houve seleção de CEP, leitura de grupos, autenticação, postagem, agendamento, instalação de OCR/framework, mudança de código funcional/banco, criação de cards, acionamento do time ou push. Houve leitura de documentação/páginas públicas, confirmação de links e pesquisa auxiliar de folhetos/grupos. Nenhum preço novo foi homologado ou importado. A sonda Mambo citada é do estudo anterior, não execução atual.

Evidências literais e IDs usados neste relatório: `evidence/2026-10-19-coleta-piloto-citacoes.json`. Artefatos de trabalho e relatórios auxiliares: `/home/jonask/.hermes/cache/scratch/hs-coleta-piloto-20261019/`. Sucesso de verificação de citações é prova documental, não ensaio de um coletor ou parecer jurídico.

## Sources

[1] https://docs.scrapy.org/en/latest/topics/autothrottle.html — AutoThrottle extension — Scrapy 2.19.0 documentation
    > "latencies of non-200 responses are not allowed to decrease the delay;"
[2] https://docs.scrapy.org/en/latest/topics/settings.html — Settings — Scrapy 2.19.0 documentation
    > "The maximum number of concurrent (i.e. simultaneous) requests that will be performed to any single domain."
[3] https://www.rfc-editor.org/info/rfc9309 — RFC 9309: Robots Exclusion Protocol | RFC Editor
    > "These rules are not a form of access authorization."
[4] https://www.rfc-editor.org/info/rfc6585 — RFC 6585: Additional HTTP Status Codes | RFC Editor
    > "The 429 status code indicates that the user has sent too many requests in a given amount of time ("rate limiting")."
    > "MAY include a Retry-After header indicating how long to wait before making a new request."
[5] https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/If-None-Match — If-None-Match header
    > "The server returns the requested resource in GET and HEAD methods with a 200 status, only if it doesn't have an ETag matching the ones in the If-None-Match header."
[6] https://www.paodeacucar.com/especial/hs_ofertas — Ofertas Especiais | Pão de Açúcar
    > "Preços, ofertas e condições exclusivas para internet e válidos durante o dia de hoje, podendo sofrer alterações sem prévia notificação."
[7] https://www.promobit.com.br/institucional/criterios-de-moderacao — Critérios da Moderação do Promobit
    > "O Promobit é uma comunidade onde os próprios membros, usuários da plataforma, compartilham ofertas que encontram na internet."
    > "Provas podem ser fotos do local, que mostrem a promoção, bem como informações sobre a oferta divulgadas pela loja."
[8] https://associados.amazon.com.br/help/operating/policies — Portal de Associados da Amazon.com.br
    > "Os Links Especiais possibilitam o rastreamento, relatório e acúmulo precisos de comissões."
    > "Salvo se de outra forma aprovado pela Amazon, seu Site não poderá ter recurso de rastreamento de preços e/ou de alerta de preços."
[9] https://core.telegram.org/bots/features — Telegram Bot Features
    > "By default, all bots added to groups run in Privacy Mode and only see relevant messages and commands:"
[10] https://developers.facebook.com/documentation/business-messaging/whatsapp/groups — Groups API
    > "The Groups API is now open to all businesses with an Official Business Account (OBA)."
    > "Max group participants: 8"
    > "The Groups API uses per-message pricing."
[11] https://www.grupochama.com.br/tabloide-de-ofertas-supermercado-chama — Tabloide de Ofertas Supermercado Chama - Grupo Chama Supermercados - Completo de Verdade
    > "Tabloide de Ofertas Supermercado Chama"
[12] https://www.supermercadosnegreiros.com.br/ofertas — Ofertas - Supermercados Negreiros o seu supermercado online
    > "Jornal da Semana"
[13] https://tesseract-ocr.github.io/tessdoc — Tesseract User Manual
    > "to extract printed text from images."

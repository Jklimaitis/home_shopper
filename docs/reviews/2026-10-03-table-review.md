# Revisão de tabelas: stores, categories e presentations

**Estado:** regras de domínio aprovadas por Jonas na revisão de 02–03/10/2026.
**Limite:** este registro não aplica DDL, migrações, matcher, integração externa ou alterações
nos dados. A representação final das apresentações ainda está em discussão.

Este documento registra as decisões da revisão guiada. Quando documentos anteriores
mantiverem o escopo de seis categorias ou a apresentação fundida ao reconhecimento da loja,
considere as decisões abaixo como atualização de domínio. Os arquivos de schema continuam
representando o comportamento implantado, não esta proposta de mudança.

## stores

### Aprovado

- `name` representa a razão social/nome empresarial; `trade_name`, o nome fantasia.
- A exibição padrão usa `trade_name`; se ausente, usa `name`.
- Impedir nome vazio ou formado apenas por espaços em branco, mantendo `NOT NULL`.
- Retirar `ibge_code` do escopo do MVP. A retirada não foi aplicada ao schema.
- Permitir apelido pessoal sem alterar o cadastro compartilhado da loja.
- A proposta de `user_store_preferences` usa o par usuário–loja para identificar uma
  preferência. A ausência da linha significa usar o nome padrão; não há apelido obrigatório.
- A exibição personalizada segue: apelido do usuário, nome fantasia, razão social.
- Remover o apelido remove somente a preferência, não a loja nem suas compras.

### Ainda precisa de decisão técnica

- Escolher e testar a validação local de CNPJ, cobrindo formato e dígitos verificadores,
  separada da confirmação cadastral. O CHECK numérico legado não aceita o formato
  alfanumérico oficial.
- Definir a fonte de consulta cadastral. Receita/REDESIM, SERPRO e espelhos têm condições
  distintas; uma consulta indisponível não comprova CNPJ inválido.
- Não adotar Minha Receita self-hosted no MVP sem necessidade demonstrada: carga,
  atualização e operação da base são responsabilidades adicionais. Nenhuma integração
  cadastral foi implementada nesta revisão.

## categories

### Aprovado

- Catálogo canônico administrado pelo sistema/responsável, não editável livremente por
  usuários comuns.
- Categorias principais: **Laticínios, Carnes, Mercearia, Bebidas, Hortifruti, Padaria,
  Limpeza e Higiene**. Limpeza e Higiene ampliam o escopo alimentar anterior.
- Higiene inclui higiene pessoal e cuidados corporais; Limpeza inclui limpeza e cuidado
  doméstico. Repelente corporal fica em Higiene; repelente de ambiente, inclusive de
  tomada, fica em Limpeza. Odorizador de ambiente fica em Limpeza.
- Preservar a grafia e a acentuação do português. A unicidade ignora caixa e espaços nas
  pontas, mas não remove acentos. Impedir nome vazio com CHECK nomeado.
- Manter `parent_id`, com categorias e subcategorias na mesma tabela. Começar com esses
  níveis sem criar profundidade adicional sem necessidade.
- Classificar o produto na categoria mais específica conhecida, permitindo classificação
  mais ampla provisória quando a subcategoria ainda não estiver resolvida.
- Filtrar uma categoria inclui seus descendentes e produtos diretamente vinculados.
- Impedir autorreferência e ciclos. A FK garante a existência do pai, mas não essas regras.
- Indexar `parent_id`.
- Bloquear exclusão enquanto houver produtos ou subcategorias vinculados; reorganizar
  os vínculos primeiro. O `SET NULL` atual ainda não foi substituído por `RESTRICT`.

### Classificação e revisão

- Reutilizar classificações confirmadas de produtos conhecidos.
- Para produtos novos, iniciar com sugestão automática e confirmação humana. Descrição
  ambígua mantém a classificação pendente; não criar "Outros" apenas para ocultar lacunas.
- O usuário pode sugerir classificação e apontar erro inclusive após uma associação
  automática. Sua sugestão não muda imediatamente um produto do catálogo global.
- Registrar uma solicitação para o responsável: produto, categoria no momento do pedido,
  categoria sugerida, solicitante, data e justificativa; resolução com responsável, data,
  motivo e status pendente/aprovada/rejeitada.
- Na aprovação, conferir se a sugestão ficou obsoleta e aplicar mudança e resolução na
  mesma transação. O usuário acompanha suas próprias solicitações.
- A fila administrativa do catálogo é distinta da revisão da importação de notas.
- Classificação ausente não invalida a compra nem autoriza descartar sua linha.

## presentations e mapeamento de origem

### Ponto A: separação aprovada

- A apresentação descreve a forma comercial: conteúdo, embalagem e configuração do pacote.
- Um mapeamento de origem vincula a identificação de uma loja à apresentação confirmada.
- Descrições diferentes de lojas diferentes podem apontar para a mesma apresentação;
  não duplicar a forma comercial apenas porque a descrição mudou.
- O nome definitivo e as colunas da tabela de mapeamento ainda serão definidos.

### Ponto B: unidades e conversão aprovados

- Separar rótulo bruto, unidade de venda reconhecida e unidade-base de comparação.
- Preservar o rótulo publicado na nota. `UN`, `CX`, `FRC`, `BJ` e outras siglas comerciais
  não determinam conteúdo nem fator por si.
- Usar vocabulário controlado e interpretações confirmadas no escopo apropriado de
  emissor/apresentação; uma confirmação isolada não cria alias global automaticamente.
- Interpretar a unidade efetiva de cobrança em conjunto com o conteúdo confirmado.
- Distinguir quantidade comprada de fator por unidade de cobrança. O fator deve ser
  positivo; o schema atual já tem essa proteção. Fator positivo não comprova conversão.
- Não converter massa em volume por suposição nem deduzir cobrança apenas pelo tamanho
  escrito na descrição.
- Rótulos e conversões ambíguos ficam pendentes para usuário/responsável, preservando a
  compra. Só calcular preço normalizado quando a interpretação estiver resolvida.
- A constraint legada de 1–4 letras rejeita rótulos como `CX10`, `FRASCO` e `BANDEJ`;
  deverá ser revista sem transformar uma tabela fiscal em validação universal.

### Ponto C: reconhecimento aprovado

- Preservar `description_raw` sem substituições.
- Manter uma representação derivada de busca, proposta como `description_search`, em vez
  de versões redundantes sem finalidades distintas.
- Centralizar Unicode, caixa e whitespace; aplicar o mesmo tratamento à consulta e ao índice.
- Oferecer busca sem distinção de acentos, sem remover acentos da evidência ou da exibição.
- Preservar números, separadores decimais, concentrações e qualificadores relevantes.
- Abreviações e sinônimos exigem associações confirmadas e com escopo; `LT`, por exemplo,
  não vira automaticamente leite ou litro.
- Extrair medidas e configurações em etapa separada, como informações candidatas a validação.
- Similaridade, medida equivalente ou texto de busca igual não comprovam identidade.
- Uma busca pode produzir vários candidatos; ambiguidade vai para revisão.
- Não tornar o texto de busca uma chave única global de produtos/apresentações.

### Conteúdo: distinção aprovada

Representar conteúdo fixo conhecido, conteúdo variável e conteúdo ainda desconhecido como
situações diferentes. Quantidade efetivamente comprada pertence à linha da compra; não
inventar peso fixo para apresentações variáveis nem usar zero para informação ausente.

## Referências externas

- NCM e NCM × uTrib de exportação: referências fiscais opcionais, não conversores universais
  de embalagem ou substitutos das categorias funcionais.
- GPC: referência candidata para organizar subcategorias e atributos; sem importação
  obrigatória de toda a árvore ou equivalência automática entre códigos externos e locais.
- Open Food Facts: referência externa avaliada por dump local. A análise offline não é
  autorização de incorporação ao catálogo ou redistribuição dos dados.
- **API do Open Food Facts: On Hold.** Não fazer novas consultas de produtos, iniciar a
  integração ou enviar solicitação ao fornecedor enquanto o usuário não decidir retomar.
  Declaração de uso/autorização e licença permanecem pendentes para a integração.

A análise local está sintetizada em [Recorte brasileiro do Open Food Facts](../research/2026-10-03-openfoodfacts-brazil.md).

## Próximo ponto da revisão

Fechar os campos da apresentação comercial: conteúdo e unidade, embalagem individual e
configuração de multipack. Distinguir componentes físicos do recipiente do agrupamento
comercial; o array `packagings` da fonte não comprova número de unidades de produto.

Depois, definir colunas e unicidade do mapeamento, coerência das FKs e política de correção
que preserve a interpretação das compras históricas. Material, tampa e selo não precisam
ser obrigatórios ou aparecer na interface; essa proposta de UX ainda não é um contrato
final de colunas. O comparador deve explicar os resultados a leigos sem ocultar incertezas.

Não aplicar migração ou atualizar dados com base apenas na aprovação deste registro.

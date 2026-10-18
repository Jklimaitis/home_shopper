# Decisões de produto e autorização de ensaio — 2026-10-17

- **Autor:** Jonas Klimaitis.
- **Estado:** decisões de produto aceitas; ensaio isolado autorizado; produção não autorizada.
- **Fonte:** aprovação explícita na conversa com o Hermes default WSL em 2026-10-17.
- **Registro:** DEC-HS-PRODUTO-ENSAIO-20261017-01, revisão 1.

## 1. Alertas de preço — decisão aceita

Manter o mínimo de **3 observações em 30 dias para notificar** e **2 para exibir a variação**, conforme a regra apresentada e aprovada. Outras condições de elegibilidade, deduplicação e silêncio permanecem inalteradas. Isso ratifica a política da fatia de comunicação; não autoriza automaticamente seu deploy.

Card de origem: `t_868975d7`.

## 2. Mapeamentos entre lojas — decisão aceita

Cada loja exige validação de seu próprio vínculo entre identificação do emissor, produto, apresentação e unidade. **Não propagar automaticamente** mapeamentos para outras lojas, inclusive filiais. O nome da rede ou a raiz comum do CNPJ não confirma que códigos internos e unidades tenham o mesmo significado.

Card de origem: `t_bef51dcf`.

## 3. Peso drenado e foco do produto — decisão de escopo

Jonas não considera peso drenado uma funcionalidade relevante ao público pretendido neste momento. **Peso drenado fica fora do escopo atual**; não criar campo, classe, fator adicional nem fluxo de interface para ele a partir da proposta anterior. A alternativa de usar peso drenado confirmado no rótulo foi apresentada pelo assistente, mas **não foi aprovada**.

O produto deve permitir que pessoas de diferentes níveis de familiaridade tecnológica e poder aquisitivo consultem melhores preços e comparem os mercados que frequentam. A experiência principal não exige conhecimento técnico; usuários avançados também podem usá-la, sem orientar o desenho da jornada básica.

**Limite técnico:** simplificar a experiência não autoriza presumir equivalência entre produtos/apresentações diferentes, fabricar conteúdo faltante ou apresentar comparações incompatíveis como equivalentes. As regras vigentes de unidade e apresentação continuam valendo; esta decisão não altera cálculos nem declara conservas de tamanhos distintos equivalentes.

Card de origem: `t_593f94a5`.

## 4. Restauração e expurgo — autorização limitada

Jonas autorizou **ensaio isolado de restauração e expurgo, preservando os registros LGPD e sem alterar produção**.

Inclui:

- restaurar o dump existente em ambiente descartável no WSL, separado do banco de desenvolvimento e do Proxmox;
- copiar em leitura os registros LGPD e a política de retenção necessários para testar a preservação, em diretório privado fora do Git;
- verificar sobreposição entre dados restaurados e titulares com exclusão executada, sem expor identificadores pessoais nos relatórios;
- testar os scripts reais de expurgo com dados vencidos/não vencidos controlados, inclusive idempotência e contenção de arquivos;
- limpar os recursos criados pelo ensaio e conservar somente evidência sanitizada e materiais privados necessários.

Exclui:

- restore, migration, DDL/DML, purge, mudança de senha ou deploy no Proxmox/produção;
- alterar o banco de desenvolvimento existente ou arquivos reais de cupons;
- instalar agendamento/cron, enviar dados para serviços externos ou iniciar execução concorrente no servidor;
- publicar o dump, registros LGPD ou evidências com dados pessoais no Git.

A cópia dos registros de exclusão não basta para evitar reintrodução: o ensaio deve verificar também o conteúdo do snapshot. Um ensaio aprovado não é autorização de execução em produção.

Card relacionado: `t_1488ebc4`. O card executável de expurgo/agendamento em produção permanece sujeito a autorização própria.

# PILOT-B — Localizar e inventariar as fontes privadas existentes

Owner: `knuckles`. Pai: PILOT-A.

## Objetivo

Localizar os arquivos de origem já existentes citados pelos scripts, manifests e
registros de extração, preservá-los em área privada durável e descrever a cobertura
por compra e por grupo de seleção.

## Fontes e limites da busca

Procurar apenas nos caminhos já registrados: o checkout do projeto, o cache privado
`home_shopper_private_receipt_probe/` do Hermes no Windows, e o scratch indicado de
Knuckles no WSL. Não ampliar para Downloads, Google Drive ou o portal fiscal. Não
executar o loader.

## Workspace

`/mnt/c/Users/Jonas/Projects/home_shopper` para leitura dos documentos;
escrita somente na área privada e em `docs/operations/receipt-source-inventory.md`.

## Entregáveis

1. Cópias verificadas em `/home/jonask/.local/share/home_shopper/private/receipt-audit/sources/` com os originais preservados.
2. `/home/jonask/.local/share/home_shopper/private/receipt-audit/manifest.json` no formato do contrato comum, com `sha256` calculado
   antes e depois da cópia e `source_group` (`briefing`, `loader`, `unclassified`)
   atribuído apenas com evidência.
3. `docs/operations/receipt-source-inventory.md`, sanitizado: cobertura por nota,
   campos disponíveis e ausentes, contagens calculadas por código, e lacunas.
4. `/home/jonask/.local/share/home_shopper/private/receipt-audit/checkpoints/PILOT-B.json`.

## Regras

- Preservar os originais; não criar valores substitutos para fazer a conciliação passar.
- Não inferir data, quantidade, produto, unidade, chave ou desconto ausente.
- Contar notas distintas por identidade conferida, não por nome de arquivo.
- Preservar linhas por posição; não deduplicar por descrição ou produto.
- Testar os formatos `items` e `lines` e containers de múltiplas notas realmente
  encontrados nas fontes.
- Diferenciar ausência de fonte, arquivo ilegível, nota não selecionada pelo loader
  e divergência de contagem. Cobertura parcial vira bloqueio; D não é liberado como
  se o inventário estivesse completo.
- Nenhuma chave de acesso, CPF, URL de consulta ou segredo em qualquer relatório,
  comentário ou metadado.

## Critérios de aceite

- Hashes da origem e da cópia coincidem para cada arquivo aceito.
- As contagens vêm de código, com o comando registrado.
- Todo campo ausente aparece na lista de lacunas, não descartado em silêncio.
- Relatório do repositório passa em `python3 scripts/guard_dados_sensiveis.py`.

## Fora de escopo

Interrogação do banco, conciliação com a carga, DML/DDL, loader, alteração de ADRs,
commit e push.

## Handoff

`kanban_request_review` com `reviewer="robotinik"`, apontando o inventário, o caminho
privado do manifesto e o checkpoint. Ausência de fontes necessárias deve gerar
`kanban_block` com a cobertura verificada, não conclusão.
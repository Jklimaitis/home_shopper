# Loaders recuperados (histórico) — superseded

Estes dois arquivos **não são o caminho de carga atual**. Eles estão aqui como
registro de procedência: são o código que populou a base `precos` em 2026-09 e
que existia **apenas no scratch do agente**, até ser destruído pela poda de 24h
de inatividade. A cópia durável está em
`/home/jonask/.local/share/home_shopper/private/recovered-loader/` (0700/0600);
esta cópia no repositório existe para que o histórico não dependa de um
diretório privado.

| Arquivo | Origem | Linhas | sha256 |
|---|---|---|---|
| `populate_db.py` | session `20260929_182305_5941f5`, msg id 10401 | 213 | `7c70e3439022726017d1dbf5eddf9ec12021dfdb9a1e7f11bacd508ccaa55933` |
| `generate_sql.py` | state.db do perfil `knuckles`, msg id 319 | 155 | `ce62c5c22b50c7290348c5728f7721cb62d080c4ad65a5aa82dd9ad7f15c920d` |

Os arquivos são cópias **byte a byte** (os hashes acima conferem com os da área
privada). Não foram alterados: ajustá-los quebraria essa conferência.

## Por que superseded

- Apontam para `PROBE_DIR = .../cache/scratch/home_shopper_private_receipt_probe`,
  que **não existe mais**. Rodar hoje falha no primeiro `open()`.
- O DSN é fixo: `dbname=precos user=precos host=localhost`.
- O formato de entrada deles (`source_ref`, `purchase_date`) difere do formato
  preservado em `private/receipt-audit/sources` (`access_key`, `emission`).

O caminho versionado e parametrizado é [`../load_receipts.py`](../load_receipts.py).

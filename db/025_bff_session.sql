-- =============================================================================
-- 025 -- ARMAZENAMENTO DA SESSÃO DO BFF: schema, papel e tabela próprios
-- =============================================================================
--
-- O QUE ESTA MIGRAÇÃO ENTREGA -- E O QUE ELA NÃO ENTREGA
--
--   Entrega a infraestrutura de armazenamento server-side da sessão do
--   shell Django/BFF, decidida em DEC-HS-FRONTEND-20261029-01 r1 (P10a) e
--   sustentada pelo contrato aprovado do card t_6d171567
--   (`docs/reviews/2026-10-18-p10-session-origin-contract.md`, §4): banco
--   lógico segregado (schema `sess`) com papel próprio (`hs_session`), sessão
--   opaca server-side, expiração absoluta e invalidação local.
--
--   NÃO entrega login, cookie `__Host-hs_session`, CSRF, middleware, view,
--   backend de sessão do Django nem cliente HTTP para a API. Isso é
--   implementação do BFF em card próprio. Aqui só existe o depósito -- e as
--   provas de que ele não vira porta de entrada para o domínio de preços.
--
-- POR QUE SCHEMA SEPARADO + PAPEL SEPARADO, E NÃO `public`
--
--   O contrato (§1, §4.6) exige que o shell não leia tabelas de compras,
--   credenciais ou catálogo, e que a sessão não use as credenciais de
--   `hs_app`. Segregar por schema e por papel dá uma fronteira que o próprio
--   PostgreSQL impõe: `hs_session` nasce sem nenhum privilégio em `public`, e
--   o `search_path` do papel não inclui `public`, então nem a resolução de
--   nome chega lá. Um `GRANT` acidental no futuro é uma decisão explícita,
--   não um efeito colateral de `PUBLIC`.
--
--   Segregação física (cluster/instância separada, `pg_hba` próprio) é
--   controle operacional e continua necessária; esta migração não a substitui
--   e não mexe em `CONNECT` do banco para não quebrar o deploy vigente.
--
-- POR QUE O ÚNICO CAMINHO É UM CONJUNTO FECHADO DE FUNÇÕES
--
--   `hs_session` NÃO recebe `SELECT/INSERT/UPDATE/DELETE` na tabela. Recebe
--   `EXECUTE` em quatro funções estreitas, todas `SECURITY DEFINER` com
--   `search_path` fixo (mesmo padrão de `db/024`, pelo mesmo motivo: a função
--   é a pergunta, a tabela continua fora de alcance). Consequências:
--
--     * a expiração é imposta em TODA leitura (`sess.resolve` filtra
--       `expires_at > now()`), e não só pelo job de limpeza -- contrato §4.7;
--     * não existe caminho de leitura que devolva token vencido, nem query
--       livre para `SELECT *` da tabela de sessões;
--     * `sess.destroy` é o logout: a linha some, e uma resposta em voo não
--       consegue ressuscitá-la (§4.8);
--     * a limpeza tem um único ponto auditável (`sess.purge_expired`).
--
-- SEM SEGREDO EM TEXTO CLARO ALÉM DA CHAVE OPACA
--
--   `session_key` é a chave opaca que o BFF põe no cookie; é o único segredo
--   que o banco guarda em claro, e é o que o contrato §4.1,§4.5 admite.
--   `token_ciphertext` é `bytea`, não `text`: o registro guarda bytes opacos
--   (envelope do BFF), nunca o JWT legível. O `CHECK ck_bff_session_token_opaque`
--   recusa um valor que comece com `eyJ` -- o prefixo base64url do cabeçalho
--   JSON de um JWT. É um arame farpado contra o erro óbvio (gravar o token
--   cru), não uma prova de criptografia: cifragem/gestão de chave continuam
--   obrigação do BFF e da operação (§4.6).
--
--   `user_id` NÃO tem FK para `public.users`: a sessão guarda o titular já
--   confirmado pela API, e uma FK faria o papel de sessão depender do schema
--   de domínio. Apagar o usuário não apaga a sessão; `expires_at` é o limite
--   absoluto e a sessão morre no vencimento.
--
-- PRAZO
--
--   `ck_bff_session_ttl_max` fecha o teto em 30 minutos, o prazo do access
--   token aceito em P10b (DEC-HS-FRONTEND-20261029-01 r1). O contrato proíbe
--   "nunca 30 dias, nunca renovado por navegação"; um teto no banco faz o
--   erro falhar fechado na escrita em vez de virar sessão longa silenciosa.
--   Elevar esse teto exige decisão e migração próprias -- é de propósito.
--
-- POLÍTICA DE LIMPEZA
--
--   Validade é decidida por `expires_at`, em cada leitura. Linha vencida que
--   ainda não foi expurgada continua inválida: não há janela de graça.
--   `sess.purge_expired()` apaga `expires_at <= now()` e devolve a contagem;
--   o agendamento (cron do deploy, card próprio) deve rodar com folga menor
--   que o menor prazo de sessão aceito. Backups com sessão viva carregam
--   token com validade residual até `expires_at`; a retenção de sessão NÃO
--   herda a retenção de notas/credenciais (contrato §4.7).
--
-- IDEMPOTENTE: papel, schema, tabela, índice e funções usam
-- `IF NOT EXISTS`/`CREATE OR REPLACE`, e os `GRANT`/`REVOKE` são declarativos.
-- Reaplicar o arquivo é no-op verificado pelos self-checks no fim.
--
-- NÃO TOCA tabelas de domínio de preços (`price_refs`, `price_alerts`,
-- `v_*` de preço, `staging_*`). Tudo aqui vive em `sess`.
-- =============================================================================

BEGIN;

-- -----------------------------------------------------------------------------
-- PAPEL: hs_session (login, NOSUPERUSER, NOBYPASSRLS, sem senha versionada)
-- A senha é definida no deploy a partir do canal de secrets -- nunca aqui.
-- -----------------------------------------------------------------------------

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hs_session') THEN
        CREATE ROLE hs_session LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
                              NOREPLICATION NOBYPASSRLS;
    END IF;
END
$$;

-- Sem `public` no search_path do papel: um nome não qualificado não resolve
-- tabela de domínio nem por engano de digitação.
ALTER ROLE hs_session SET search_path = sess, pg_catalog;

-- -----------------------------------------------------------------------------
-- SCHEMA: sess (fora de `public`, sem privilégio para PUBLIC)
-- -----------------------------------------------------------------------------

CREATE SCHEMA IF NOT EXISTS sess;

REVOKE ALL ON SCHEMA sess FROM PUBLIC;
GRANT USAGE ON SCHEMA sess TO hs_session;

-- -----------------------------------------------------------------------------
-- TABELA: sess.bff_session
--   session_key       chave opaca do cookie (único segredo em claro)
--   user_id           titular já confirmado por GET /users na API
--   token_ciphertext  access token como bytes opacos (nunca JWT legível)
--   generation        geração da sessão; nova autenticação = nova chave
--   created_at        criação do registro (aceita valor no create: ver função)
--   expires_at        vencimento absoluto; validade é decidida por ele
-- -----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS sess.bff_session (
    session_key      text        NOT NULL,
    user_id          uuid        NOT NULL,
    token_ciphertext bytea       NOT NULL,
    generation       integer     NOT NULL DEFAULT 1,
    created_at       timestamptz NOT NULL DEFAULT now(),
    expires_at       timestamptz NOT NULL,

    CONSTRAINT pk_bff_session PRIMARY KEY (session_key),

    -- Chave opaca: base64url/hex, tamanho de segredo real, nada de "1", "abc".
    CONSTRAINT ck_bff_session_key_format
        CHECK (session_key ~ '^[A-Za-z0-9_-]{32,128}$'),

    -- Bytes opacos, não texto. Recusa o prefixo `eyJ` de um JWT cru.
    CONSTRAINT ck_bff_session_token_opaque
        CHECK (octet_length(token_ciphertext) BETWEEN 16 AND 8192
               AND substring(token_ciphertext FROM 1 FOR 3) <> '\x65794a'::bytea),

    CONSTRAINT ck_bff_session_generation CHECK (generation > 0),

    -- Vencimento absoluto, sempre depois da criação: sessão não nasce vencida.
    CONSTRAINT ck_bff_session_expiry CHECK (expires_at > created_at),

    -- Teto do contrato/P10b: nunca além de 30 minutos de vida.
    CONSTRAINT ck_bff_session_ttl_max
        CHECK (expires_at <= created_at + interval '30 minutes')
);

-- Índice do expurgo e do vencimento: `sess.purge_expired()` e qualquer
-- varredura por validade passam por aqui.
CREATE INDEX IF NOT EXISTS ix_bff_session_expires_at
    ON sess.bff_session (expires_at);

COMMENT ON SCHEMA sess IS
    'Armazenamento da sessão do BFF (P10a). Fora de public: o papel de sessão '
    'não tem privilégio algum nas tabelas de domínio.';
COMMENT ON TABLE sess.bff_session IS
    'Sessão opaca server-side do shell/BFF. Acesso só por sess.create/resolve/'
    'destroy/purge_expired; a tabela não é legível pelo papel de sessão.';
COMMENT ON COLUMN sess.bff_session.session_key IS
    'Chave opaca que o BFF põe no cookie __Host-hs_session. Único segredo em '
    'claro admitido no registro.';
COMMENT ON COLUMN sess.bff_session.user_id IS
    'Titular confirmado pela API (GET /users). Sem FK para public.users: o '
    'papel de sessão não depende do schema de domínio.';
COMMENT ON COLUMN sess.bff_session.token_ciphertext IS
    'Access token como bytes opacos (envelope do BFF). Nunca o JWT legível; '
    'cifragem e gestão de chave são do BFF/operação, não do banco.';
COMMENT ON COLUMN sess.bff_session.expires_at IS
    'Vencimento absoluto. Imposto em cada leitura por sess.resolve(), não só '
    'pelo expurgo.';

-- -----------------------------------------------------------------------------
-- FUNÇÕES: o único caminho do papel de sessão até os dados
-- -----------------------------------------------------------------------------

-- Cria a sessão. `p_created_at` existe para backfill e para teste
-- determinístico: o CHECK continua proibindo registro que nasce vencido, e o
-- teste de expiração cria uma linha válida na escrita e vencida na leitura.
CREATE OR REPLACE FUNCTION sess.create(
    p_key        text,
    p_user_id    uuid,
    p_token      bytea,
    p_expires_at timestamptz,
    p_generation integer     DEFAULT 1,
    p_created_at timestamptz DEFAULT now()
) RETURNS void
LANGUAGE sql
SECURITY DEFINER
SET search_path = sess, pg_temp
AS $$
    INSERT INTO sess.bff_session
        (session_key, user_id, token_ciphertext, generation, created_at, expires_at)
    VALUES
        (p_key, p_user_id, p_token, p_generation, p_created_at, p_expires_at)
$$;

COMMENT ON FUNCTION sess.create(text, uuid, bytea, timestamptz, integer, timestamptz) IS
    'Cria a sessão. Chave repetida viola a PK: nova autenticação usa chave nova.';

-- Leitura com expiração imposta. Devolve no máximo uma linha, e nenhuma
-- quando vencida -- mesmo que o expurgo ainda não tenha passado.
CREATE OR REPLACE FUNCTION sess.resolve(p_key text)
RETURNS TABLE (
    user_id          uuid,
    token_ciphertext bytea,
    generation       integer,
    expires_at       timestamptz
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = sess, pg_temp
AS $$
    SELECT s.user_id, s.token_ciphertext, s.generation, s.expires_at
      FROM sess.bff_session s
     WHERE s.session_key = p_key
       AND s.expires_at > now()
$$;

COMMENT ON FUNCTION sess.resolve(text) IS
    'Sessão viva por chave opaca. Filtra expires_at > now(): sessão vencida '
    'não é devolvida, purgada ou não.';

-- Logout local: apaga a linha. `true` quando havia o que apagar.
CREATE OR REPLACE FUNCTION sess.destroy(p_key text)
RETURNS boolean
LANGUAGE sql
SECURITY DEFINER
SET search_path = sess, pg_temp
AS $$
    WITH gone AS (
        DELETE FROM sess.bff_session s
         WHERE s.session_key = p_key
        RETURNING 1
    )
    SELECT EXISTS (SELECT 1 FROM gone)
$$;

COMMENT ON FUNCTION sess.destroy(text) IS
    'Invalida a sessão deste navegador no BFF (logout local). Não revoga JWT '
    'já copiado nem outras sessões.';

-- Expurgo das vencidas. Devolve quantas linhas saíram.
CREATE OR REPLACE FUNCTION sess.purge_expired()
RETURNS integer
LANGUAGE sql
SECURITY DEFINER
SET search_path = sess, pg_temp
AS $$
    WITH gone AS (
        DELETE FROM sess.bff_session s
         WHERE s.expires_at <= now()
        RETURNING 1
    )
    SELECT count(*)::integer FROM gone
$$;

COMMENT ON FUNCTION sess.purge_expired() IS
    'Apaga sessões vencidas e devolve a contagem. Agendar no deploy; a '
    'validade não depende dele.';

-- -----------------------------------------------------------------------------
-- GRANTS MÍNIMOS
--   PUBLIC: nada. hs_session: USAGE no schema + EXECUTE nas quatro funções.
--   Nenhum privilégio de tabela para hs_session (nem SELECT).
-- -----------------------------------------------------------------------------

REVOKE ALL ON TABLE sess.bff_session FROM PUBLIC;
REVOKE ALL ON TABLE sess.bff_session FROM hs_session;

REVOKE ALL ON FUNCTION sess.create(text, uuid, bytea, timestamptz, integer, timestamptz) FROM PUBLIC;
REVOKE ALL ON FUNCTION sess.resolve(text) FROM PUBLIC;
REVOKE ALL ON FUNCTION sess.destroy(text) FROM PUBLIC;
REVOKE ALL ON FUNCTION sess.purge_expired() FROM PUBLIC;

GRANT EXECUTE ON FUNCTION sess.create(text, uuid, bytea, timestamptz, integer, timestamptz) TO hs_session;
GRANT EXECUTE ON FUNCTION sess.resolve(text) TO hs_session;
GRANT EXECUTE ON FUNCTION sess.destroy(text) TO hs_session;
GRANT EXECUTE ON FUNCTION sess.purge_expired() TO hs_session;

-- -----------------------------------------------------------------------------
-- SELF-CHECKS -- rodam em qualquer banco da cadeia, e de novo na reaplicação.
-- Falham alto se alguém alargar o acesso depois.
-- -----------------------------------------------------------------------------

DO $$
DECLARE
    n            integer;
    bad_tables   text;
    fn           text;
BEGIN
    -- Papel com os atributos certos.
    SELECT count(*) INTO n
      FROM pg_roles
     WHERE rolname = 'hs_session'
       AND rolcanlogin
       AND NOT rolsuper
       AND NOT rolbypassrls
       AND NOT rolcreatedb
       AND NOT rolcreaterole;
    IF n <> 1 THEN
        RAISE EXCEPTION 'hs_session ausente ou com atributo perigoso (super/bypassrls/createdb/createrole)';
    END IF;

    -- search_path do papel sem `public`.
    IF NOT EXISTS (
        SELECT 1 FROM pg_roles
         WHERE rolname = 'hs_session'
           AND rolconfig::text LIKE '%search_path=sess, pg_catalog%'
    ) THEN
        RAISE EXCEPTION 'hs_session sem search_path fixo em sess, pg_catalog';
    END IF;

    -- Schema existe, e o privilégio é só USAGE para o papel de sessão.
    IF NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'sess') THEN
        RAISE EXCEPTION 'schema sess ausente';
    END IF;
    IF NOT has_schema_privilege('hs_session', 'sess', 'USAGE') THEN
        RAISE EXCEPTION 'hs_session sem USAGE no schema sess';
    END IF;
    IF has_schema_privilege('public', 'sess', 'USAGE') THEN
        RAISE EXCEPTION 'PUBLIC nao pode ter USAGE no schema sess';
    END IF;

    -- Tabela, PK e índice.
    IF NOT EXISTS (
        SELECT 1 FROM pg_class c JOIN pg_namespace ns ON ns.oid = c.relnamespace
         WHERE ns.nspname = 'sess' AND c.relname = 'bff_session' AND c.relkind = 'r'
    ) THEN
        RAISE EXCEPTION 'tabela sess.bff_session ausente';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'pk_bff_session') THEN
        RAISE EXCEPTION 'PK pk_bff_session ausente';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_indexes
                    WHERE schemaname = 'sess' AND indexname = 'ix_bff_session_expires_at') THEN
        RAISE EXCEPTION 'indice ix_bff_session_expires_at ausente';
    END IF;

    -- Nenhum privilégio de tabela para o papel de sessão nem para PUBLIC: o
    -- ACL da tabela só pode conter o próprio dono. (`REVOKE ... FROM PUBLIC`
    -- materializa o ACL, então "nulo" não é o critério; a ausência de
    -- concedente externo é.)
    SELECT count(*) INTO n
      FROM pg_class c
      JOIN pg_namespace ns ON ns.oid = c.relnamespace,
      LATERAL aclexplode(c.relacl) a
     WHERE ns.nspname = 'sess'
       AND c.relname = 'bff_session'
       AND a.grantee <> c.relowner;
    IF n > 0 THEN
        RAISE EXCEPTION 'sess.bff_session tem privilegio concedido a papel externo ao dono: o acesso deve ser so pelas funcoes';
    END IF;

    -- Nenhuma tabela/view de domínio é alcançável pelo papel de sessão.
    SELECT string_agg(format('%s.%s', ns.nspname, c.relname), ', ')
      INTO bad_tables
      FROM pg_class c
      JOIN pg_namespace ns ON ns.oid = c.relnamespace
     WHERE ns.nspname = 'public'
       AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
       AND (   has_table_privilege('hs_session', c.oid, 'SELECT')
            OR has_table_privilege('hs_session', c.oid, 'INSERT')
            OR has_table_privilege('hs_session', c.oid, 'UPDATE')
            OR has_table_privilege('hs_session', c.oid, 'DELETE')
            OR has_table_privilege('hs_session', c.oid, 'TRUNCATE')
            OR has_table_privilege('hs_session', c.oid, 'REFERENCES')
            OR has_table_privilege('hs_session', c.oid, 'TRIGGER'));
    IF bad_tables IS NOT NULL THEN
        RAISE EXCEPTION 'hs_session alcanca objeto de dominio em public: %', bad_tables;
    END IF;

    -- Funções: SECURITY DEFINER, search_path fixo, EXECUTE só para hs_session.
    FOREACH fn IN ARRAY ARRAY[
        'sess.create(text,uuid,bytea,timestamp with time zone,integer,timestamp with time zone)',
        'sess.resolve(text)',
        'sess.destroy(text)',
        'sess.purge_expired()'
    ] LOOP
        IF NOT EXISTS (
            SELECT 1 FROM pg_proc p
             WHERE p.oid = fn::regprocedure
               AND p.prosecdef
               AND p.proconfig::text LIKE '%search_path%'
        ) THEN
            RAISE EXCEPTION '% ausente, nao SECURITY DEFINER ou sem search_path fixo', fn;
        END IF;
        IF has_function_privilege('public', fn::regprocedure, 'EXECUTE') THEN
            RAISE EXCEPTION 'PUBLIC nao pode ter EXECUTE em %', fn;
        END IF;
        IF NOT has_function_privilege('hs_session', fn::regprocedure, 'EXECUTE') THEN
            RAISE EXCEPTION 'hs_session sem EXECUTE em %', fn;
        END IF;
    END LOOP;

    RAISE NOTICE 'RESULT: PASS -- sess/hs_session no lugar; zero privilegio em public; acesso so por 4 funcoes SECURITY DEFINER';
END
$$;

COMMIT;

-- =============================================================================
-- 028 -- LOGIN: verificação dentro do banco e limite de tentativas
-- =============================================================================
--
-- O QUE ESTA MIGRAÇÃO ENTREGA -- E O QUE ELA NÃO ENTREGA
--
--   Entrega uma única função de login, `app.login_authenticate`, que faz o
--   trabalho inteiro dentro do banco:
--
--     1. conta as falhas recentes do titular e da origem e responde
--        `throttled` (com os segundos de espera) quando o limite estoura;
--     2. busca a credencial sem abrir `user_credentials` para o papel da
--        aplicação;
--     3. confere a senha com bcrypt (pgcrypto) contra o hash guardado;
--     4. registra a tentativa (só o digest do e-mail, nunca o e-mail);
--     5. devolve APENAS `user_id`, `email` e `status` quando a senha confere.
--
--   O hash de senha deixa de sair do banco: `app.login_credential(email)` era
--   SECURITY DEFINER e devolvia `password_hash` para `hs_app`; com esta
--   migração o EXECUTE dela é revogado do papel da aplicação. Quem conseguir
--   rodar SQL como `hs_app` (injeção, credencial vazada) passa a não ter como
--   ler hash nenhum -- no máximo consegue tentar senha pela função, que agora
--   é limitada.
--
--   Não entrega troca de formato dos hashes existentes: os hashes gravados
--   pelo Python usam o prefixo `$2b$` e o pgcrypto só confere `$2a$`. A função
--   converte o prefixo na hora da comparação. A diferença entre `$2a$` e `$2b$`
--   aparece só em senhas acima de 72 bytes ou com byte nulo, e a API já recusa
--   ambos (`_password_bytes` em api/auth.py) -- por isso a conversão é segura
--   neste sistema.
--
--   Não entrega revogação de sessão nem bloqueio permanente: a janela é
--   deslizante, o bloqueio expira sozinho.
--
-- POLÍTICA (valores no corpo da função, para ajuste em uma linha)
--
--   * 5 falhas por titular em 15 minutos  -> `throttled`
--   * 20 falhas por origem em 15 minutos  -> `throttled`
--   * tentativas bem-sucedidas não contam para o bloqueio
--   * `retry_after_seconds` = quanto falta para a falha mais antiga da janela
--     sair
--
--   O e-mail nunca é gravado: a chave é `sha256(lower(btrim(email)))`, que
--   serve para contar tentativas do mesmo endereço sem guardar o endereço.
--
-- CUSTO CONSTANTE
--
--   O bcrypt roda sempre, inclusive quando o e-mail não existe, contra um hash
--   descartável de custo 12. Sem isso o ramo "sem conta" responde em ~18 ms e o
--   ramo "senha errada" em ~244 ms (medido em 2026-11-27), o que revela quais
--   endereços têm conta.
--
-- ORDEM DE APLICAÇÃO
--
--   Depois do db/027. Idempotente (CREATE ... IF NOT EXISTS / OR REPLACE).
--   ATENÇÃO: reaplicar o db/024 depois desta migração devolve o EXECUTE de
--   `login_credential` ao `hs_app`; se isso acontecer, reaplique o 028.
-- =============================================================================

BEGIN;

-- -----------------------------------------------------------------------------
-- Registro de tentativas. Só o dono toca nesta tabela: a função é SECURITY
-- DEFINER e o papel da aplicação não recebe GRANT nenhum.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS login_attempt (
    id                    BIGSERIAL PRIMARY KEY,
    principal_fingerprint TEXT        NOT NULL,
    source                TEXT        NOT NULL,
    attempted_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    succeeded             BOOLEAN     NOT NULL,
    CONSTRAINT ck_login_attempt_fingerprint
        CHECK (principal_fingerprint ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_login_attempt_source
        CHECK (length(source) BETWEEN 1 AND 100)
);

CREATE INDEX IF NOT EXISTS ix_login_attempt_principal
    ON login_attempt (principal_fingerprint, attempted_at DESC);

CREATE INDEX IF NOT EXISTS ix_login_attempt_source
    ON login_attempt (source, attempted_at DESC);

-- A limpeza por idade roda a cada tentativa; sem este índice ela varreria a
-- tabela inteira.
CREATE INDEX IF NOT EXISTS ix_login_attempt_recent
    ON login_attempt (attempted_at);

COMMENT ON TABLE login_attempt IS
    'Tentativas de login para limite por titular e por origem. Guarda apenas '
    'sha256 do e-mail normalizado, nunca o e-mail. Leitura e escrita só pela '
    'função app.login_authenticate.';

-- -----------------------------------------------------------------------------
-- A função de login.
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION app.login_authenticate(
    p_email    TEXT,
    p_password TEXT,
    p_pepper   TEXT,
    p_source   TEXT DEFAULT 'unknown'
)
RETURNS TABLE (status TEXT, user_id UUID, email TEXT, retry_after_seconds INTEGER)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_window            CONSTANT INTERVAL := interval '15 minutes';
    v_principal_limit   CONSTANT INTEGER  := 5;
    v_source_limit      CONSTANT INTEGER  := 20;
    v_retention         CONSTANT INTERVAL := interval '1 day';
    -- Hash descartável, custo 12, de um texto que nunca é uma senha válida.
    v_dummy_hash        CONSTANT TEXT :=
        '$2a$12$KpqgTQF4G1uUXP9FtEXmU.K8lUBq8T3VBiTl5/97XKJxEMFBCHuDy';

    v_fingerprint       TEXT;
    v_source            TEXT;
    v_failures          INTEGER;
    v_source_failures   INTEGER;
    v_retry             INTEGER;
    v_row               RECORD;
    v_hash              TEXT;
    v_ok                BOOLEAN := false;
BEGIN
    v_fingerprint := encode(digest(lower(btrim(coalesce(p_email, ''))), 'sha256'), 'hex');
    v_source := left(coalesce(nullif(btrim(coalesce(p_source, '')), ''), 'unknown'), 100);

    -- Retenção curta: a tabela só existe para as janelas de bloqueio.
    DELETE FROM login_attempt WHERE attempted_at < now() - v_retention;

    SELECT count(*),
           coalesce(ceil(extract(epoch FROM (min(attempted_at) + v_window - now()))), 0)::INTEGER
      INTO v_failures, v_retry
      FROM login_attempt
     WHERE principal_fingerprint = v_fingerprint
       AND NOT succeeded
       AND attempted_at > now() - v_window;

    SELECT count(*)
      INTO v_source_failures
      FROM login_attempt
     WHERE source = v_source
       AND NOT succeeded
       AND attempted_at > now() - v_window;

    IF v_failures >= v_principal_limit OR v_source_failures >= v_source_limit THEN
        RETURN QUERY SELECT 'throttled'::TEXT, NULL::UUID, NULL::TEXT,
                            greatest(coalesce(v_retry, extract(epoch FROM v_window)::INTEGER), 1);
        RETURN;
    END IF;

    SELECT u.id AS id, u.email AS email, uc.password_hash AS password_hash
      INTO v_row
      FROM users u
      JOIN user_credentials uc ON uc.user_id = u.id
     WHERE lower(u.email) = lower(btrim(coalesce(p_email, '')))
     LIMIT 1;

    v_hash := coalesce(v_row.password_hash, v_dummy_hash);
    -- pgcrypto confere $2a$; os hashes gravados pelo Python são $2b$.
    IF v_hash LIKE '$2b$%' THEN
        v_hash := '$2a$' || substr(v_hash, 5);
    END IF;

    v_ok := (crypt(coalesce(p_password, '') || coalesce(p_pepper, ''), v_hash) = v_hash)
            AND v_row.id IS NOT NULL;

    INSERT INTO login_attempt (principal_fingerprint, source, succeeded)
    VALUES (v_fingerprint, v_source, v_ok);

    IF v_ok THEN
        RETURN QUERY SELECT 'ok'::TEXT, v_row.id, v_row.email, 0;
    ELSE
        RETURN QUERY SELECT 'denied'::TEXT, NULL::UUID, NULL::TEXT, 0;
    END IF;
END
$$;

COMMENT ON FUNCTION app.login_authenticate(TEXT, TEXT, TEXT, TEXT) IS
    'Login completo no banco: limite por titular/origem, bcrypt em pgcrypto com '
    'custo constante, registro por digest de e-mail. Devolve user_id/email só '
    'quando a senha confere. EXECUTE apenas para hs_app.';

REVOKE ALL ON FUNCTION app.login_authenticate(TEXT, TEXT, TEXT, TEXT) FROM PUBLIC;

-- O hash deixa de ser alcançável pelo papel da aplicação.
REVOKE ALL ON FUNCTION app.login_credential(TEXT) FROM hs_app;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hs_app') THEN
        GRANT EXECUTE ON FUNCTION app.login_authenticate(TEXT, TEXT, TEXT, TEXT) TO hs_app;
    END IF;
END $$;

-- -----------------------------------------------------------------------------
-- Self-check: roda em qualquer banco da cadeia.
-- -----------------------------------------------------------------------------
DO $$
DECLARE
    n INTEGER;
    public_execute BOOLEAN;
    app_execute BOOLEAN;
    hash_execute BOOLEAN;
    app_select BOOLEAN;
BEGIN
    SELECT count(*) INTO n
      FROM pg_proc p
      JOIN pg_namespace ns ON ns.oid = p.pronamespace
     WHERE ns.nspname = 'app'
       AND p.proname = 'login_authenticate'
       AND p.prosecdef
       AND p.proconfig::text LIKE '%search_path%';
    IF n <> 1 THEN
        RAISE EXCEPTION 'app.login_authenticate ausente, nao SECURITY DEFINER ou sem search_path fixo';
    END IF;

    SELECT has_function_privilege('public', 'app.login_authenticate(text,text,text,text)', 'EXECUTE')
      INTO public_execute;
    IF public_execute THEN
        RAISE EXCEPTION 'PUBLIC nao pode ter EXECUTE em app.login_authenticate';
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hs_app') THEN
        SELECT has_function_privilege('hs_app', 'app.login_authenticate(text,text,text,text)', 'EXECUTE')
          INTO app_execute;
        IF NOT app_execute THEN
            RAISE EXCEPTION 'hs_app sem EXECUTE em app.login_authenticate';
        END IF;

        SELECT has_function_privilege('hs_app', 'app.login_credential(text)', 'EXECUTE')
          INTO hash_execute;
        IF hash_execute THEN
            RAISE EXCEPTION 'hs_app ainda pode ler hash por app.login_credential';
        END IF;

        SELECT has_table_privilege('hs_app', 'login_attempt', 'SELECT') INTO app_select;
        IF app_select THEN
            RAISE EXCEPTION 'hs_app nao deve ler login_attempt direto';
        END IF;
    END IF;

    RAISE NOTICE 'RESULT: PASS -- login no banco, hash fora do alcance de hs_app, tentativas limitadas';
END $$;

COMMIT;

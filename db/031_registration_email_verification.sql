-- =============================================================================
-- 031 -- CADASTRO: criação de conta com verificação de e-mail
-- =============================================================================
--
-- O QUE ESTA MIGRAÇÃO ENTREGA -- E O QUE ELA NÃO ENTREGA
--
--   Entrega o caminho de criação de conta que hoje não existe (o sistema nasceu
--   single-user, provisionado por `scripts/provision_owner.py`):
--
--     1. `users.email_verified_at` -- quando o titular provou posse do e-mail.
--        A coluna nasce preenchida para quem já existe: o provisionamento
--        manual é ato administrativo, não cadastro pendente. A verificação só
--        roda na primeira aplicação (guarda pelo `information_schema`), então
--        reaplicar a migração não "verifica" conta criada depois.
--     2. `app.register_user(...)` -- cria `users` + `user_credentials` na mesma
--        transação, com o hash calculado **dentro** do banco (`crypt` +
--        `gen_salt('bf', 12)`, o mesmo custo do Python) e um token de
--        confirmação válido por 24 h. O token em claro nunca entra no banco:
--        o chamador manda só o SHA-256.
--     3. `app.verify_email(...)` -- consome o token uma vez e marca a conta.
--        Token desconhecido, vencido e já usado são estados distintos.
--     4. `app.resend_verification(...)` -- novo token para conta ainda não
--        verificada, invalidando o anterior.
--     5. `app.login_authenticate(...)` reescrita (era do `db/028`) para
--        devolver `unverified` quando a senha confere mas o e-mail não foi
--        confirmado. Senha errada continua `denied`, e a mensagem genérica do
--        login não muda.
--
--   Não entrega envio de e-mail: o transporte é do processo da API
--   (`services/mailer.py`). O banco não fala SMTP.
--
--   Não entrega "esqueci minha senha": reset de senha é outra frente.
--
--   Não entrega exclusão de conta nem reenvio automático.
--
-- POR QUE ASSIM
--
--   * O hash de senha não sai do banco (mesma razão do `db/028`): `hs_app` não
--     tem EXECUTE em `crypt` sobre tabela de credencial nenhuma, só nas funções
--     que recebem senha e devolvem veredito.
--   * Enumeração de e-mail é tratada **na API**: `register_user` distingue
--     `created` de `email_taken` porque o envio do e-mail é diferente nos dois
--     casos (link de confirmação vs. "essa conta já existe"), mas a resposta
--     HTTP é a mesma 202 para os dois. A distinção não chega ao cliente.
--   * Limite de cadastro é por origem (5 por hora), tabela própria
--     (`registration_attempt`): contar cadastro na mesma janela do login
--     misturaria duas coisas diferentes e um erro de digitação no cadastro
--     bloquearia a entrada.
--   * Token de uso único com impressão digital: vazamento da tabela não dá
--     link válido a ninguém. É o mesmo princípio do digest de e-mail em
--     `login_attempt`.
--
-- ORDEM DE APLICAÇÃO
--
--   Depois do `db/030`. Idempotente (CREATE ... IF NOT EXISTS / OR REPLACE e
--   guarda por `information_schema`).
--   ATENÇÃO: reaplicar o `db/028` depois desta migração devolve a versão antiga
--   de `app.login_authenticate`, que aceita conta não verificada. Se isso
--   acontecer, reaplique o `031`.
-- =============================================================================

BEGIN;

-- -----------------------------------------------------------------------------
-- 1. Marca de e-mail verificado
-- -----------------------------------------------------------------------------
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
         WHERE table_schema = 'public'
           AND table_name = 'users'
           AND column_name = 'email_verified_at'
    ) THEN
        ALTER TABLE users ADD COLUMN email_verified_at TIMESTAMPTZ;

        -- Quem já existia foi criado por ato administrativo (provision_owner):
        -- já é titular verificado. Só roda nesta primeira aplicação.
        UPDATE users SET email_verified_at = now() WHERE email_verified_at IS NULL;
    END IF;
END $$;

COMMENT ON COLUMN users.email_verified_at IS
    'Quando o titular provou posse do e-mail. NULL = conta criada por cadastro '
    'e ainda não confirmada; login recusa até confirmar (db/031).';

-- -----------------------------------------------------------------------------
-- 2. Tabelas
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS email_verification (
    id                BIGSERIAL,
    user_id           UUID        NOT NULL,
    token_fingerprint TEXT        NOT NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at        TIMESTAMPTZ NOT NULL,
    used_at           TIMESTAMPTZ,
    CONSTRAINT pk_email_verification PRIMARY KEY (id),
    CONSTRAINT fk_email_verification_users
        FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
    CONSTRAINT uk_email_verification_token UNIQUE (token_fingerprint),
    CONSTRAINT ck_email_verification_fingerprint
        CHECK (token_fingerprint ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_email_verification_expiry
        CHECK (expires_at > created_at)
);

CREATE INDEX IF NOT EXISTS ix_email_verification_user_pending
    ON email_verification (user_id)
 WHERE used_at IS NULL;

CREATE TABLE IF NOT EXISTS registration_attempt (
    id           BIGSERIAL,
    source       TEXT        NOT NULL,
    attempted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT pk_registration_attempt PRIMARY KEY (id),
    CONSTRAINT ck_registration_attempt_source
        CHECK (length(source) BETWEEN 1 AND 100)
);

CREATE INDEX IF NOT EXISTS ix_registration_attempt_source_time
    ON registration_attempt (source, attempted_at);

-- -----------------------------------------------------------------------------
-- 3. Cadastro
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION app.register_user(
    p_email       TEXT,
    p_name        TEXT,
    p_password    TEXT,
    p_pepper      TEXT,
    p_fingerprint TEXT,
    p_source      TEXT DEFAULT 'unknown'
)
RETURNS TABLE (status TEXT, user_id UUID, retry_after_seconds INTEGER)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_window          CONSTANT INTERVAL := interval '1 hour';
    v_source_limit    CONSTANT INTEGER  := 5;
    v_retention       CONSTANT INTERVAL := interval '1 day';
    v_ttl             CONSTANT INTERVAL := interval '24 hours';

    v_email           TEXT;
    v_name            TEXT;
    v_source          TEXT;
    v_fingerprint     TEXT;
    v_attempts        INTEGER;
    v_retry           INTEGER;
    v_existing        UUID;
    v_user_id         UUID;
BEGIN
    v_email := lower(btrim(coalesce(p_email, '')));
    v_name := btrim(coalesce(p_name, ''));
    v_fingerprint := lower(btrim(coalesce(p_fingerprint, '')));
    v_source := left(coalesce(nullif(btrim(coalesce(p_source, '')), ''), 'unknown'), 100);

    -- Mesmo formato do CHECK de `users.email`, mais o limite de bytes do bcrypt
    -- (senha + pepper). Recusar aqui evita criar conta que nunca loga.
    IF v_email = ''
       OR v_email !~ '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$'
       OR octet_length(v_email) > 254
       OR v_name = ''
       OR octet_length(v_name) > 120
       OR v_fingerprint !~ '^[0-9a-f]{64}$'
       OR octet_length(coalesce(p_password, '')) < 12
       OR octet_length(coalesce(p_password, '') || coalesce(p_pepper, '')) > 72
    THEN
        RETURN QUERY SELECT 'invalid'::TEXT, NULL::UUID, 0;
        RETURN;
    END IF;

    DELETE FROM registration_attempt WHERE attempted_at < now() - v_retention;

    SELECT count(*),
           coalesce(ceil(extract(epoch FROM (min(attempted_at) + v_window - now()))), 0)::INTEGER
      INTO v_attempts, v_retry
      FROM registration_attempt
     WHERE source = v_source
       AND attempted_at > now() - v_window;

    IF v_attempts >= v_source_limit THEN
        RETURN QUERY SELECT 'throttled'::TEXT, NULL::UUID,
                            greatest(coalesce(v_retry, extract(epoch FROM v_window)::INTEGER), 1);
        RETURN;
    END IF;

    INSERT INTO registration_attempt (source) VALUES (v_source);

    SELECT u.id INTO v_existing FROM users u WHERE lower(u.email) = v_email LIMIT 1;
    IF v_existing IS NOT NULL THEN
        -- A API responde o mesmo 202; o e-mail enviado é que muda.
        RETURN QUERY SELECT 'email_taken'::TEXT, v_existing, 0;
        RETURN;
    END IF;

    INSERT INTO users (name, email) VALUES (v_name, v_email) RETURNING id INTO v_user_id;

    INSERT INTO user_credentials (user_id, password_hash)
    VALUES (v_user_id, crypt(coalesce(p_password, '') || coalesce(p_pepper, ''), gen_salt('bf', 12)));

    INSERT INTO email_verification (user_id, token_fingerprint, expires_at)
    VALUES (v_user_id, v_fingerprint, now() + v_ttl);

    RETURN QUERY SELECT 'created'::TEXT, v_user_id, 0;
END
$$;

COMMENT ON FUNCTION app.register_user(TEXT, TEXT, TEXT, TEXT, TEXT, TEXT) IS
    'Cria conta + credencial na mesma transação, hash bcrypt dentro do banco, '
    'token de confirmação por impressão digital. Devolve created/email_taken/'
    'throttled/invalid. EXECUTE apenas para hs_app.';

-- -----------------------------------------------------------------------------
-- 4. Confirmação do e-mail
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION app.verify_email(p_fingerprint TEXT)
RETURNS TABLE (status TEXT, user_id UUID)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_fingerprint TEXT := lower(btrim(coalesce(p_fingerprint, '')));
    v_row         RECORD;
BEGIN
    IF v_fingerprint !~ '^[0-9a-f]{64}$' THEN
        RETURN QUERY SELECT 'invalid'::TEXT, NULL::UUID;
        RETURN;
    END IF;

    SELECT ev.id, ev.user_id, ev.expires_at, ev.used_at
      INTO v_row
      FROM email_verification ev
     WHERE ev.token_fingerprint = v_fingerprint
     LIMIT 1;

    IF v_row.id IS NULL THEN
        RETURN QUERY SELECT 'invalid'::TEXT, NULL::UUID;
    ELSIF v_row.used_at IS NOT NULL THEN
        RETURN QUERY SELECT 'already'::TEXT, v_row.user_id;
    ELSIF v_row.expires_at <= now() THEN
        RETURN QUERY SELECT 'expired'::TEXT, v_row.user_id;
    ELSE
        UPDATE email_verification SET used_at = now() WHERE id = v_row.id;
        UPDATE users SET email_verified_at = coalesce(email_verified_at, now())
         WHERE id = v_row.user_id;
        RETURN QUERY SELECT 'verified'::TEXT, v_row.user_id;
    END IF;
END
$$;

COMMENT ON FUNCTION app.verify_email(TEXT) IS
    'Consome um token de confirmação uma única vez e marca users.email_verified_at. '
    'Devolve verified/already/expired/invalid. EXECUTE apenas para hs_app.';

-- -----------------------------------------------------------------------------
-- 5. Reenvio da confirmação
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION app.resend_verification(
    p_email       TEXT,
    p_fingerprint TEXT,
    p_source      TEXT DEFAULT 'unknown'
)
RETURNS TABLE (status TEXT, user_id UUID, retry_after_seconds INTEGER)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_window        CONSTANT INTERVAL := interval '1 hour';
    v_source_limit  CONSTANT INTEGER  := 5;
    v_retention     CONSTANT INTERVAL := interval '1 day';
    v_ttl           CONSTANT INTERVAL := interval '24 hours';

    v_email         TEXT;
    v_fingerprint   TEXT;
    v_source        TEXT;
    v_attempts      INTEGER;
    v_retry         INTEGER;
    v_row           RECORD;
BEGIN
    v_email := lower(btrim(coalesce(p_email, '')));
    v_fingerprint := lower(btrim(coalesce(p_fingerprint, '')));
    v_source := left(coalesce(nullif(btrim(coalesce(p_source, '')), ''), 'unknown'), 100);

    IF v_email = '' OR v_fingerprint !~ '^[0-9a-f]{64}$' THEN
        RETURN QUERY SELECT 'invalid'::TEXT, NULL::UUID, 0;
        RETURN;
    END IF;

    DELETE FROM registration_attempt WHERE attempted_at < now() - v_retention;

    SELECT count(*),
           coalesce(ceil(extract(epoch FROM (min(attempted_at) + v_window - now()))), 0)::INTEGER
      INTO v_attempts, v_retry
      FROM registration_attempt
     WHERE source = v_source
       AND attempted_at > now() - v_window;

    IF v_attempts >= v_source_limit THEN
        RETURN QUERY SELECT 'throttled'::TEXT, NULL::UUID,
                            greatest(coalesce(v_retry, extract(epoch FROM v_window)::INTEGER), 1);
        RETURN;
    END IF;

    INSERT INTO registration_attempt (source) VALUES (v_source);

    SELECT u.id, u.email_verified_at INTO v_row
      FROM users u
     WHERE lower(u.email) = v_email
     LIMIT 1;

    IF v_row.id IS NULL THEN
        RETURN QUERY SELECT 'unknown'::TEXT, NULL::UUID, 0;
    ELSIF v_row.email_verified_at IS NOT NULL THEN
        RETURN QUERY SELECT 'already_verified'::TEXT, v_row.id, 0;
    ELSE
        -- Token novo invalida o anterior: um link antigo não pode continuar vivo.
        UPDATE email_verification SET used_at = now()
         WHERE user_id = v_row.id AND used_at IS NULL;
        INSERT INTO email_verification (user_id, token_fingerprint, expires_at)
        VALUES (v_row.id, v_fingerprint, now() + v_ttl);
        RETURN QUERY SELECT 'created'::TEXT, v_row.id, 0;
    END IF;
END
$$;

COMMENT ON FUNCTION app.resend_verification(TEXT, TEXT, TEXT) IS
    'Novo token de confirmação para conta ainda não verificada, invalidando os '
    'anteriores. Devolve created/unknown/already_verified/throttled/invalid.';

-- -----------------------------------------------------------------------------
-- 6. Login recusa conta não verificada
-- -----------------------------------------------------------------------------
-- Mesma função do db/028, com uma mudança única: a conta cuja senha confere mas
-- cujo e-mail não foi confirmado devolve `unverified`, não `ok`. A tentativa
-- continua registrada como bem-sucedida -- a senha estava certa; o que falta é
-- outro fato, não credencial.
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

    SELECT u.id AS id, u.email AS email, u.email_verified_at AS email_verified_at,
           uc.password_hash AS password_hash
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

    IF v_ok AND v_row.email_verified_at IS NULL THEN
        RETURN QUERY SELECT 'unverified'::TEXT, v_row.id, v_row.email, 0;
    ELSIF v_ok THEN
        RETURN QUERY SELECT 'ok'::TEXT, v_row.id, v_row.email, 0;
    ELSE
        RETURN QUERY SELECT 'denied'::TEXT, NULL::UUID, NULL::TEXT, 0;
    END IF;
END
$$;

COMMENT ON FUNCTION app.login_authenticate(TEXT, TEXT, TEXT, TEXT) IS
    'Login completo no banco: limite por titular/origem, bcrypt em pgcrypto com '
    'custo constante, registro por digest de e-mail e recusa de conta com e-mail '
    'nao confirmado (unverified). EXECUTE apenas para hs_app.';

-- -----------------------------------------------------------------------------
-- 7. Privilégios
-- -----------------------------------------------------------------------------
REVOKE ALL ON FUNCTION app.register_user(TEXT, TEXT, TEXT, TEXT, TEXT, TEXT) FROM PUBLIC;
REVOKE ALL ON FUNCTION app.verify_email(TEXT) FROM PUBLIC;
REVOKE ALL ON FUNCTION app.resend_verification(TEXT, TEXT, TEXT) FROM PUBLIC;
REVOKE ALL ON FUNCTION app.login_authenticate(TEXT, TEXT, TEXT, TEXT) FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hs_app') THEN
        GRANT EXECUTE ON FUNCTION app.register_user(TEXT, TEXT, TEXT, TEXT, TEXT, TEXT) TO hs_app;
        GRANT EXECUTE ON FUNCTION app.verify_email(TEXT) TO hs_app;
        GRANT EXECUTE ON FUNCTION app.resend_verification(TEXT, TEXT, TEXT) TO hs_app;
        GRANT EXECUTE ON FUNCTION app.login_authenticate(TEXT, TEXT, TEXT, TEXT) TO hs_app;

        -- As tabelas novas não são visíveis ao papel da aplicação: só as
        -- funções acima falam com elas.
        REVOKE ALL ON email_verification FROM hs_app;
        REVOKE ALL ON registration_attempt FROM hs_app;
    END IF;
END $$;

-- -----------------------------------------------------------------------------
-- Self-check: roda em qualquer banco da cadeia.
-- -----------------------------------------------------------------------------
DO $$
DECLARE
    n                    INTEGER;
    has_column           BOOLEAN;
    register_exec        BOOLEAN;
    verify_exec          BOOLEAN;
    resend_exec          BOOLEAN;
    login_exec           BOOLEAN;
    public_exec          BOOLEAN;
    table_select         BOOLEAN;
BEGIN
    SELECT EXISTS (
        SELECT 1 FROM information_schema.columns
         WHERE table_schema = 'public' AND table_name = 'users'
           AND column_name = 'email_verified_at'
    ) INTO has_column;
    IF NOT has_column THEN
        RAISE EXCEPTION 'users.email_verified_at ausente';
    END IF;

    SELECT count(*) INTO n
      FROM pg_proc p
      JOIN pg_namespace ns ON ns.oid = p.pronamespace
     WHERE ns.nspname = 'app'
       AND p.proname IN ('register_user', 'verify_email', 'resend_verification',
                         'login_authenticate')
       AND p.prosecdef
       AND p.proconfig::text LIKE '%search_path%';
    IF n <> 4 THEN
        RAISE EXCEPTION 'funcoes de cadastro/login ausentes, nao SECURITY DEFINER ou sem search_path fixo (encontradas %)', n;
    END IF;

    SELECT has_function_privilege('public',
               'app.register_user(text,text,text,text,text,text)', 'EXECUTE')
        OR has_function_privilege('public', 'app.verify_email(text)', 'EXECUTE')
        OR has_function_privilege('public',
               'app.resend_verification(text,text,text)', 'EXECUTE')
      INTO public_exec;
    IF public_exec THEN
        RAISE EXCEPTION 'PUBLIC nao pode ter EXECUTE nas funcoes de cadastro';
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hs_app') THEN
        SELECT has_function_privilege('hs_app',
                   'app.register_user(text,text,text,text,text,text)', 'EXECUTE')
          INTO register_exec;
        SELECT has_function_privilege('hs_app', 'app.verify_email(text)', 'EXECUTE')
          INTO verify_exec;
        SELECT has_function_privilege('hs_app',
                   'app.resend_verification(text,text,text)', 'EXECUTE')
          INTO resend_exec;
        SELECT has_function_privilege('hs_app',
                   'app.login_authenticate(text,text,text,text)', 'EXECUTE')
          INTO login_exec;
        IF NOT (register_exec AND verify_exec AND resend_exec AND login_exec) THEN
            RAISE EXCEPTION 'hs_app sem EXECUTE em alguma funcao de cadastro/login';
        END IF;

        SELECT has_table_privilege('hs_app', 'email_verification', 'SELECT')
            OR has_table_privilege('hs_app', 'registration_attempt', 'SELECT')
          INTO table_select;
        IF table_select THEN
            RAISE EXCEPTION 'hs_app nao deve ler as tabelas de cadastro direto';
        END IF;
    END IF;

    RAISE NOTICE 'RESULT: PASS -- cadastro com e-mail verificado, token por impressao digital, login recusa conta nao confirmada';
END $$;

COMMIT;

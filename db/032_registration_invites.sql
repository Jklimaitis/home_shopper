-- =============================================================================
-- 032 -- CADASTRO POR CONVITE
-- =============================================================================
--
-- POR QUE ESTA MIGRAÇÃO EXISTE
--
--   O `db/031` deixou o cadastro aberto: qualquer pessoa que descobrisse a URL
--   criava conta e confirmava o e-mail. Com o hub público no ar, "aberto"
--   significa estranho cadastrando. Jonas decidiu (2026-11-29) trocar por
--   **convite**: a conta nasce só com um código emitido por quem administra.
--
-- O QUE ELA ENTREGA
--
--   1. `registration_invite` -- convite com código guardado **só** como SHA-256
--      (uso único, validade, e opcionalmente amarrado a um e-mail).
--   2. `app.create_registration_invite(...)` -- emissão pela administração.
--   3. `app.register_user(...)` reescrita com um argumento novo
--      (`p_invite_fingerprint`): sem convite válido, não cria conta. O convite
--      é consumido na mesma transação que cria o usuário -- não existe janela
--      em que a conta nasce e o convite continua válido.
--   4. `app.revoke_registration_invite(...)` -- cancelar um convite pendente
--      sem esperar o vencimento.
--
-- O QUE ELA NÃO ENTREGA
--
--   * não entrega convite por e-mail (o código é entregue por quem convidou --
--     `scripts/criar_convite.py` imprime o link uma única vez);
--   * não entrega listagem na interface; a lista é do CLI.
--
-- DECISÕES DE DESENHO
--
--   * **Código como impressão digital**, igual ao token de confirmação do
--     `db/031`: vazamento da tabela não dá convite utilizável a ninguém.
--   * **Amarração opcional ao e-mail**: um convite para `esposa@exemplo.com`
--     não serve para outro endereço. Convite sem e-mail (NULL) serve uma vez,
--     para qualquer endereço -- útil quando a pessoa ainda não informou qual
--     vai usar.
--   * **A versão sem convite é REMOVIDA** (`DROP FUNCTION` da assinatura de 6
--     argumentos). Deixá-la viva seria manter a porta aberta por outra chamada
--     -- e `hs_app` tem EXECUTE nela.
--
-- ORDEM DE APLICAÇÃO
--
--   Depois do `db/031`. Idempotente: `CREATE TABLE IF NOT EXISTS`,
--   `CREATE OR REPLACE` e `DROP ... IF EXISTS` na assinatura antiga.
--   ATENÇÃO: reaplicar o `db/031` depois desta migração recria a função de 6
--   argumentos (sem convite). Se isso acontecer, reaplique o `032`.
-- =============================================================================

BEGIN;

-- -----------------------------------------------------------------------------
-- 1. Convites
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS registration_invite (
    id               BIGSERIAL,
    code_fingerprint TEXT        NOT NULL,
    email            TEXT,
    note             TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at       TIMESTAMPTZ NOT NULL,
    used_at          TIMESTAMPTZ,
    used_by          UUID,
    CONSTRAINT pk_registration_invite PRIMARY KEY (id),
    CONSTRAINT uk_registration_invite_code UNIQUE (code_fingerprint),
    CONSTRAINT fk_registration_invite_used_by
        FOREIGN KEY (used_by) REFERENCES users (id) ON DELETE SET NULL,
    CONSTRAINT ck_registration_invite_fingerprint
        CHECK (code_fingerprint ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_registration_invite_expiry
        CHECK (expires_at > created_at),
    CONSTRAINT ck_registration_invite_email
        CHECK (email IS NULL OR email ~ '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$')
);

CREATE INDEX IF NOT EXISTS ix_registration_invite_pending
    ON registration_invite (code_fingerprint)
 WHERE used_at IS NULL;

-- -----------------------------------------------------------------------------
-- 2. Emissão de convite (administração)
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION app.create_registration_invite(
    p_fingerprint TEXT,
    p_email       TEXT DEFAULT NULL,
    p_note        TEXT DEFAULT NULL,
    p_ttl         INTERVAL DEFAULT interval '7 days'
)
RETURNS TABLE (status TEXT, invite_id BIGINT)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_fingerprint TEXT := lower(btrim(coalesce(p_fingerprint, '')));
    v_email       TEXT := nullif(lower(btrim(coalesce(p_email, ''))), '');
    v_note        TEXT := left(nullif(btrim(coalesce(p_note, '')), ''), 200);
    v_id          BIGINT;
BEGIN
    IF v_fingerprint !~ '^[0-9a-f]{64}$' THEN
        RETURN QUERY SELECT 'invalid'::TEXT, NULL::BIGINT;
        RETURN;
    END IF;
    IF v_email IS NOT NULL
       AND v_email !~ '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$' THEN
        RETURN QUERY SELECT 'invalid'::TEXT, NULL::BIGINT;
        RETURN;
    END IF;
    IF p_ttl IS NULL OR p_ttl <= interval '0' OR p_ttl > interval '90 days' THEN
        RETURN QUERY SELECT 'invalid'::TEXT, NULL::BIGINT;
        RETURN;
    END IF;
    IF EXISTS (SELECT 1 FROM registration_invite WHERE code_fingerprint = v_fingerprint) THEN
        RETURN QUERY SELECT 'duplicate'::TEXT, NULL::BIGINT;
        RETURN;
    END IF;

    INSERT INTO registration_invite (code_fingerprint, email, note, expires_at)
    VALUES (v_fingerprint, v_email, v_note, now() + p_ttl)
    RETURNING id INTO v_id;

    RETURN QUERY SELECT 'created'::TEXT, v_id;
END
$$;

COMMENT ON FUNCTION app.create_registration_invite(TEXT, TEXT, TEXT, INTERVAL) IS
    'Emite convite de cadastro guardando apenas o SHA-256 do codigo. Devolve '
    'created/duplicate/invalid. EXECUTE apenas para hs_app.';

-- -----------------------------------------------------------------------------
-- 3. Cancelamento de convite pendente
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION app.revoke_registration_invite(p_fingerprint TEXT)
RETURNS TABLE (status TEXT)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_fingerprint TEXT := lower(btrim(coalesce(p_fingerprint, '')));
    v_rows        INTEGER;
BEGIN
    IF v_fingerprint !~ '^[0-9a-f]{64}$' THEN
        RETURN QUERY SELECT 'invalid'::TEXT;
        RETURN;
    END IF;

    UPDATE registration_invite
       SET used_at = now(),
           note = coalesce(note || ' ', '') || '[cancelado]'
     WHERE code_fingerprint = v_fingerprint
       AND used_at IS NULL;
    GET DIAGNOSTICS v_rows = ROW_COUNT;

    RETURN QUERY SELECT CASE WHEN v_rows > 0 THEN 'revoked' ELSE 'unknown' END::TEXT;
END
$$;

COMMENT ON FUNCTION app.revoke_registration_invite(TEXT) IS
    'Cancela um convite ainda nao usado. Devolve revoked/unknown/invalid.';

-- -----------------------------------------------------------------------------
-- 4. Cadastro exige convite válido
-- -----------------------------------------------------------------------------
-- A assinatura antiga (sem convite) é derrubada de propósito: mantê-la viva
-- seria manter a porta que esta migração fecha.
DROP FUNCTION IF EXISTS app.register_user(TEXT, TEXT, TEXT, TEXT, TEXT, TEXT);

CREATE OR REPLACE FUNCTION app.register_user(
    p_email       TEXT,
    p_name        TEXT,
    p_password    TEXT,
    p_pepper      TEXT,
    p_fingerprint TEXT,
    p_invite      TEXT,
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
    v_invite          TEXT;
    v_attempts        INTEGER;
    v_retry           INTEGER;
    v_existing        UUID;
    v_invite_row      RECORD;
    v_user_id         UUID;
BEGIN
    v_email := lower(btrim(coalesce(p_email, '')));
    v_name := btrim(coalesce(p_name, ''));
    v_fingerprint := lower(btrim(coalesce(p_fingerprint, '')));
    v_invite := lower(btrim(coalesce(p_invite, '')));
    v_source := left(coalesce(nullif(btrim(coalesce(p_source, '')), ''), 'unknown'), 100);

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

    -- Convite: antes do limite por origem, para não gastar cota de quem não
    -- tem convite nenhum.
    IF v_invite !~ '^[0-9a-f]{64}$' THEN
        RETURN QUERY SELECT 'invite_required'::TEXT, NULL::UUID, 0;
        RETURN;
    END IF;

    SELECT ri.id, ri.email, ri.expires_at, ri.used_at
      INTO v_invite_row
      FROM registration_invite ri
     WHERE ri.code_fingerprint = v_invite
       FOR UPDATE;

    IF v_invite_row.id IS NULL
       OR v_invite_row.used_at IS NOT NULL
       OR v_invite_row.expires_at <= now()
       OR (v_invite_row.email IS NOT NULL AND lower(v_invite_row.email) <> v_email)
    THEN
        RETURN QUERY SELECT 'invite_invalid'::TEXT, NULL::UUID, 0;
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
        -- A API responde o mesmo 202; o e-mail enviado é que muda. O convite
        -- NÃO é consumido: a pessoa já tem conta, o código dela continua valendo.
        RETURN QUERY SELECT 'email_taken'::TEXT, v_existing, 0;
        RETURN;
    END IF;

    INSERT INTO users (name, email) VALUES (v_name, v_email) RETURNING id INTO v_user_id;

    INSERT INTO user_credentials (user_id, password_hash)
    VALUES (v_user_id, crypt(coalesce(p_password, '') || coalesce(p_pepper, ''), gen_salt('bf', 12)));

    INSERT INTO email_verification (user_id, token_fingerprint, expires_at)
    VALUES (v_user_id, v_fingerprint, now() + v_ttl);

    -- Consumo do convite na mesma transação que cria a conta.
    UPDATE registration_invite
       SET used_at = now(), used_by = v_user_id
     WHERE id = v_invite_row.id;

    RETURN QUERY SELECT 'created'::TEXT, v_user_id, 0;
END
$$;

COMMENT ON FUNCTION app.register_user(TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT) IS
    'Cria conta + credencial somente com convite valido (uso unico, validade e '
    'e-mail amarrado opcional), hash bcrypt dentro do banco, token de confirmacao '
    'por impressao digital. Devolve created/email_taken/invite_required/'
    'invite_invalid/throttled/invalid. EXECUTE apenas para hs_app.';

-- -----------------------------------------------------------------------------
-- 5. Privilégios
-- -----------------------------------------------------------------------------
REVOKE ALL ON FUNCTION app.create_registration_invite(TEXT, TEXT, TEXT, INTERVAL) FROM PUBLIC;
REVOKE ALL ON FUNCTION app.revoke_registration_invite(TEXT) FROM PUBLIC;
REVOKE ALL ON FUNCTION app.register_user(TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT) FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hs_app') THEN
        GRANT EXECUTE ON FUNCTION app.create_registration_invite(TEXT, TEXT, TEXT, INTERVAL) TO hs_app;
        GRANT EXECUTE ON FUNCTION app.revoke_registration_invite(TEXT) TO hs_app;
        GRANT EXECUTE ON FUNCTION app.register_user(TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT) TO hs_app;

        REVOKE ALL ON registration_invite FROM hs_app;
    END IF;
END $$;

-- -----------------------------------------------------------------------------
-- Self-check
-- -----------------------------------------------------------------------------
DO $$
DECLARE
    n                  INTEGER;
    legacy_count       INTEGER;
    create_exec        BOOLEAN;
    register_exec      BOOLEAN;
    table_select       BOOLEAN;
BEGIN
    SELECT count(*) INTO legacy_count
      FROM pg_proc p
      JOIN pg_namespace ns ON ns.oid = p.pronamespace
     WHERE ns.nspname = 'app'
       AND p.proname = 'register_user'
       AND p.pronargs = 6;
    IF legacy_count > 0 THEN
        RAISE EXCEPTION 'app.register_user sem convite (6 argumentos) ainda existe';
    END IF;

    SELECT count(*) INTO n
      FROM pg_proc p
      JOIN pg_namespace ns ON ns.oid = p.pronamespace
     WHERE ns.nspname = 'app'
       AND ((p.proname = 'register_user' AND p.pronargs = 7)
            OR p.proname IN ('create_registration_invite', 'revoke_registration_invite'))
       AND p.prosecdef
       AND p.proconfig::text LIKE '%search_path%';
    IF n <> 3 THEN
        RAISE EXCEPTION 'funcoes de convite ausentes, nao SECURITY DEFINER ou sem search_path (encontradas %)', n;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hs_app') THEN
        SELECT has_function_privilege('hs_app',
                   'app.create_registration_invite(text,text,text,interval)', 'EXECUTE')
          INTO create_exec;
        SELECT has_function_privilege('hs_app',
                   'app.register_user(text,text,text,text,text,text,text)', 'EXECUTE')
          INTO register_exec;
        IF NOT (create_exec AND register_exec) THEN
            RAISE EXCEPTION 'hs_app sem EXECUTE nas funcoes de convite/cadastro';
        END IF;

        SELECT has_table_privilege('hs_app', 'registration_invite', 'SELECT')
          INTO table_select;
        IF table_select THEN
            RAISE EXCEPTION 'hs_app nao deve ler registration_invite direto';
        END IF;
    END IF;

    RAISE NOTICE 'RESULT: PASS -- cadastro por convite: codigo em SHA-256, uso unico, versao sem convite removida';
END $$;

COMMIT;

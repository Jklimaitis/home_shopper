-- P3: limite de login atômico por conta e origem. Preserva a assinatura e a
-- verificação de e-mail da 031. Somente DDL; sem alteração de contas/tentativas.
-- Idempotente. Reaplicar após 028/031 se essas migrações históricas forem usadas.
BEGIN;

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
    v_source_retry      INTEGER;
    v_retry             INTEGER;
    v_row               RECORD;
    v_hash              TEXT;
    v_principal_lock    BIGINT;
    v_source_lock       BIGINT;
    v_ok                BOOLEAN := false;
BEGIN
    v_fingerprint := encode(digest(lower(btrim(coalesce(p_email, ''))), 'sha256'), 'hex');
    v_source := left(coalesce(nullif(btrim(coalesce(p_source, '')), ''), 'unknown'), 100);

    -- A contagem e o INSERT pertencem à mesma seção crítica. Ordenar as duas
    -- chaves evita deadlock quando contas/origens se cruzam. Locks são liberados
    -- pelo commit/rollback da tentativa, nunca por comando de sessão separado.
    v_principal_lock := hashtextextended('hs.login.principal:' || v_fingerprint, 0);
    v_source_lock := hashtextextended('hs.login.source:' || v_source, 0);
    PERFORM pg_advisory_xact_lock(least(v_principal_lock, v_source_lock));
    IF v_principal_lock <> v_source_lock THEN
        PERFORM pg_advisory_xact_lock(greatest(v_principal_lock, v_source_lock));
    END IF;

    DELETE FROM login_attempt WHERE attempted_at < now() - v_retention;

    SELECT count(*),
           coalesce(ceil(extract(epoch FROM (min(attempted_at) + v_window - now()))), 0)::INTEGER
      INTO v_failures, v_retry
      FROM login_attempt
     WHERE principal_fingerprint = v_fingerprint
       AND NOT succeeded
       AND attempted_at > now() - v_window;

    SELECT count(*),
           coalesce(ceil(extract(epoch FROM (min(attempted_at) + v_window - now()))), 0)::INTEGER
      INTO v_source_failures, v_source_retry
      FROM login_attempt
     WHERE source = v_source
       AND NOT succeeded
       AND attempted_at > now() - v_window;

    IF v_failures >= v_principal_limit OR v_source_failures >= v_source_limit THEN
        RETURN QUERY SELECT 'throttled'::TEXT, NULL::UUID, NULL::TEXT,
                            greatest(coalesce(v_retry, 0), coalesce(v_source_retry, 0), 1);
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

REVOKE ALL ON FUNCTION app.login_authenticate(TEXT, TEXT, TEXT, TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.login_authenticate(TEXT, TEXT, TEXT, TEXT) TO hs_app;

DO $$
DECLARE definition TEXT;
BEGIN
    SELECT pg_get_functiondef('app.login_authenticate(text,text,text,text)'::regprocedure)
      INTO definition;
    IF position('pg_advisory_xact_lock' IN definition) = 0
       OR position('email_verified_at' IN definition) = 0 THEN
        RAISE EXCEPTION 'P3: login sem lock transacional ou verificacao de e-mail';
    END IF;
    RAISE NOTICE 'RESULT: PASS -- P3 login com limite atomico; contrato e verificacao preservados';
END $$;
COMMIT;

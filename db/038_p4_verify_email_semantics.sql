-- ============================================================================
-- 038 -- P4: `app.verify_email` só diz "já confirmada" quando a conta está
-- ============================================================================
--
-- O QUE MUDA
--   Um token já consumido passa a reportar `already` somente quando
--   `users.email_verified_at` está preenchido. Se o token foi invalidado por um
--   reenvio (`used_at` marcado) e a conta continua sem confirmação, a resposta é
--   `invalid` — "peça um link novo" — em vez de "sua conta já está confirmada".
--
-- POR QUE
--   `app.resend_verification` invalida o token anterior marcando `used_at`. Como
--   a função antiga só olhava o token, clicar no link velho anunciava sucesso
--   para quem ainda não tinha confirmado o e-mail, enquanto o login seguia
--   bloqueando por falta de verificação. Era rótulo errado, não bypass.
--
-- ORDEM E IDEMPOTÊNCIA
--   Depende da `031` (tabela `email_verification` e a assinatura original).
--   `CREATE OR REPLACE` com a mesma assinatura: reaplicar devolve o mesmo
--   resultado. Não altera dados, não mexe em RLS nem em grants de tabela.
-- ============================================================================
BEGIN;

CREATE OR REPLACE FUNCTION app.verify_email(p_fingerprint TEXT)
RETURNS TABLE (status TEXT, user_id UUID)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_fingerprint TEXT := lower(btrim(coalesce(p_fingerprint, '')));
    v_row         RECORD;
    v_verified    BOOLEAN;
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
        -- Token consumido não prova conta confirmada: o reenvio invalida o
        -- anterior sem verificar nada. Só o estado do titular decide.
        SELECT u.email_verified_at IS NOT NULL INTO v_verified
          FROM users u
         WHERE u.id = v_row.user_id;

        IF coalesce(v_verified, FALSE) THEN
            RETURN QUERY SELECT 'already'::TEXT, v_row.user_id;
        ELSE
            RETURN QUERY SELECT 'invalid'::TEXT, NULL::UUID;
        END IF;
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
    'Devolve verified/already/expired/invalid; already exige conta confirmada, não apenas '
    'token já usado. EXECUTE apenas para hs_app.';

REVOKE ALL ON FUNCTION app.verify_email(TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.verify_email(TEXT) TO hs_app;

DO $$
DECLARE
    definicao TEXT;
BEGIN
    SELECT pg_get_functiondef('app.verify_email(text)'::regprocedure) INTO definicao;
    IF position('email_verified_at' IN definicao) = 0
       OR position('already' IN definicao) < position('email_verified_at' IN definicao) THEN
        RAISE EXCEPTION 'P4: verify_email sem a checagem de email_verified_at antes de already';
    END IF;
    RAISE NOTICE 'RESULT: PASS -- P4 verify_email distingue token usado de conta confirmada';
END $$;

COMMIT;

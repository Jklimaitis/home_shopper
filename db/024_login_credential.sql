-- =============================================================================
-- 024 -- CREDENCIAL DE LOGIN: a leitura que acontece ANTES de haver identidade
-- =============================================================================
--
-- O DEFEITO, MEDIDO EM 2026-10-17 (banco descartavel, cadeia 001-023 as hs_app)
--
--   `users` NAO tem RLS (e catalogo global, decisao do db/020). `user_credentials`
--   TEM `FORCE ROW LEVEL SECURITY` com quatro policies `TO hs_app` cuja condicao e
--   `user_id = app.current_user_id()`.
--
--   O login le a credencial por `WHERE user_id = <id>` numa conexao aberta SEM
--   `app.user_id` -- e nao poderia ser de outra forma: a identidade e justamente
--   o que ainda se esta provando. Com `DB_APP_USER=hs_app` (a configuracao
--   vigente, local e no servidor), a policy nunca e verdadeira e a leitura
--   devolve ZERO linhas. Medido:
--
--       hs_app sem app.user_id -> users=2, user_credentials=0  -> HTTP 401
--       hs_app com app.user_id -> users=2, user_credentials=1
--
--   Consequencia: `POST /login` responde 401 para todo mundo, sempre, enquanto a
--   API conectar como o papel da aplicacao. `users` e o catalogo publico
--   continuam respondendo 200, entao a API "parece" saudavel.
--
-- A CORRECAO: uma funcao estreita, SECURITY DEFINER, que faz exatamente a
-- pergunta do login -- "para este e-mail, existe credencial?" -- sem abrir a
-- tabela para o papel da aplicacao.
--
--   * SECURITY DEFINER: executa como o dono (o papel das migracoes), que a RLS
--     nao filtra. A tabela continua protegida para consulta direta.
--   * `search_path` fixo (`public, pg_temp`): sem isso, um schema plantado por
--     outro papel poderia sequestrar `users` ou `user_credentials` na resolucao.
--   * REVOKE ALL FROM PUBLIC: o EXECUTE vai SO para `hs_app`. Sem o REVOKE, a
--     funcao nasce executavel por qualquer papel -- um oraculo de hashes.
--   * Retorna tres colunas e no maximo uma linha: e o que o login consome, nada
--     mais. Nao existe variante "por id" nem "listar".
--
--   Alternativas descartadas, com o motivo:
--     - conectar o login como o papel administrativo: desfaz a separacao de
--       papeis que o HARD-3 fechou de proposito;
--     - policy de SELECT liberando a tabela para a autenticacao: liberaria a
--       tabela inteira, nao a pergunta;
--     - guardar o e-mail em `user_credentials` para casar a policy: duplica a
--       identidade e cria um segundo lugar onde o e-mail pode divergir.
--
-- Nota de escopo: esta funcao NAO substitui as policies nem reduz o isolamento
-- de `price_refs`, `staging_receipts` e `purchase_notes` -- continua valendo que
-- cada consulta de titular passa por `app.user_id`. Ela cobre o unico ponto do
-- sistema que legitimamente roda antes da identidade existir.
-- =============================================================================

BEGIN;

CREATE OR REPLACE FUNCTION app.login_credential(p_email TEXT)
RETURNS TABLE (user_id UUID, email TEXT, password_hash TEXT)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
    SELECT u.id, u.email, uc.password_hash
      FROM users u
      JOIN user_credentials uc ON uc.user_id = u.id
     WHERE lower(u.email) = lower(btrim(p_email))
     LIMIT 1
$$;

COMMENT ON FUNCTION app.login_credential(TEXT) IS
    'Credencial de login por e-mail exato (case-insensitive, espaco nas pontas '
    'ignorado). SECURITY DEFINER de proposito: o login roda antes de existir '
    'app.user_id e a policy de user_credentials devolveria zero linhas. '
    'EXECUTE apenas para hs_app. Devolve no maximo uma linha.';

REVOKE ALL ON FUNCTION app.login_credential(TEXT) FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hs_app') THEN
        GRANT EXECUTE ON FUNCTION app.login_credential(TEXT) TO hs_app;
    END IF;
END $$;

-- -----------------------------------------------------------------------------
-- Self-check: a funcao existe, e SECURITY DEFINER, tem search_path fixo e nao
-- e executavel por PUBLIC. Roda em qualquer banco da cadeia.
-- -----------------------------------------------------------------------------

DO $$
DECLARE
    n INTEGER;
    public_execute BOOLEAN;
BEGIN
    SELECT count(*) INTO n
      FROM pg_proc p
      JOIN pg_namespace ns ON ns.oid = p.pronamespace
     WHERE ns.nspname = 'app'
       AND p.proname = 'login_credential'
       AND p.prosecdef
       AND p.proconfig::text LIKE '%search_path%';
    IF n <> 1 THEN
        RAISE EXCEPTION 'app.login_credential ausente, nao SECURITY DEFINER ou sem search_path fixo';
    END IF;

    SELECT has_function_privilege('public', 'app.login_credential(text)', 'EXECUTE')
      INTO public_execute;
    IF public_execute THEN
        RAISE EXCEPTION 'PUBLIC nao pode ter EXECUTE em app.login_credential';
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hs_app') THEN
        IF NOT has_function_privilege('hs_app', 'app.login_credential(text)', 'EXECUTE') THEN
            RAISE EXCEPTION 'hs_app sem EXECUTE em app.login_credential';
        END IF;
    END IF;

    RAISE NOTICE 'RESULT: PASS -- app.login_credential SECURITY DEFINER, search_path fixo, EXECUTE so para hs_app';
END $$;

COMMIT;

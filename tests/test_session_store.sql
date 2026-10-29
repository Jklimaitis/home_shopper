-- test_session_store.sql
-- Prova de armazenamento e de fronteira da sessão do BFF (db/025, P10a).
--
-- Execução (a CI faz igual, com senha do papel no banco descartável):
--   ALTER ROLE hs_session PASSWORD '...';                       -- como home_shopper
--   psql -h 127.0.0.1 -U hs_session -d home_shopper \
--        -v ON_ERROR_STOP=1 -f tests/test_session_store.sql
--
-- Precisa rodar COMO hs_session, e não como superuser: superuser ignora
-- privilégio, então o teste passaria no vácuo justamente nas asserções que
-- provam a fronteira. As asserções de escrita usam as quatro funções de
-- db/025; a tabela `sess.bff_session` não é legível por este papel.
--
-- O que se prova aqui:
--   * o papel de sessão existe com os atributos certos e sem `public` no
--     search_path;
--   * nenhuma tabela/view de domínio de preços (nem credencial, nem staging)
--     é alcançável -- nem por SELECT, nem por INSERT;
--   * a tabela de sessão não é alcançável diretamente;
--   * validade: sessão viva resolve, sessão vencida NÃO resolve (mesmo sem
--     expurgo), e o expurgo remove só as vencidas;
--   * logout (`sess.destroy`) apaga a linha e a segunda chamada devolve false;
--   * as constraints recusam chave fraca, token com cara de JWT cru, sessão
--     que nasce vencida, prazo acima do teto e geração inválida.
--
-- Formato: cada asserção vira uma linha `test | result` com PASS/FAIL, para o
-- gate da CI contar e reprovar sem depender de NOTICE.

\set ON_ERROR_STOP on

CREATE TEMP TABLE t_assert (
    ord    integer,
    test   text,
    result text
);

-- Asserção simples.
CREATE FUNCTION pg_temp.ok(p_ord integer, p_test text, p_cond boolean)
RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO t_assert
    VALUES (p_ord, p_test, CASE WHEN p_cond THEN 'PASS' ELSE 'FAIL' END);
END
$$;

-- Asserção de recusa: o SQL TEM de falhar com o SQLSTATE esperado.
--   42501 insufficient_privilege · 23505 unique_violation
--   23514 check_violation        · 42883 undefined_function
CREATE FUNCTION pg_temp.raises(p_ord integer, p_test text, p_sql text, p_state text)
RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    BEGIN
        EXECUTE p_sql;
        INSERT INTO t_assert VALUES (p_ord, p_test, 'FAIL: nao levantou erro');
    EXCEPTION WHEN OTHERS THEN
        INSERT INTO t_assert
        VALUES (p_ord, p_test,
                CASE WHEN SQLSTATE = p_state THEN 'PASS'
                     ELSE 'FAIL: SQLSTATE ' || SQLSTATE || ' em vez de ' || p_state END);
    END;
END
$$;

-- ============================================================
-- A. Papel e schema
-- ============================================================

SELECT pg_temp.ok(1, 'A1: current_user e hs_session (rodou como o papel de sessao)',
                  current_user = 'hs_session');

SELECT pg_temp.ok(2, 'A2: hs_session existe, LOGIN, NOSUPERUSER, NOBYPASSRLS',
                  (SELECT rolcanlogin AND NOT rolsuper AND NOT rolbypassrls
                          AND NOT rolcreatedb AND NOT rolcreaterole
                     FROM pg_roles WHERE rolname = 'hs_session'));

SELECT pg_temp.ok(3, 'A3: search_path do papel nao inclui public',
                  NOT ('public' = ANY (current_schemas(false)))
                  AND 'sess' = ANY (current_schemas(false)));

SELECT pg_temp.ok(4, 'A4: USAGE no schema sess',
                  has_schema_privilege(current_user, 'sess', 'USAGE'));

SELECT pg_temp.ok(5, 'A5: PUBLIC nao tem USAGE no schema sess',
                  NOT has_schema_privilege('public', 'sess', 'USAGE'));

SELECT pg_temp.ok(6, 'A6: nome nao qualificado nao resolve tabela de dominio',
                  to_regclass('price_refs') IS NULL
                  AND to_regclass('purchase_notes') IS NULL);

-- ============================================================
-- B. Fronteira: o dominio de precos e o resto de public ficam fora
-- ============================================================

SELECT pg_temp.ok(7, 'B1: has_table_privilege nega SELECT em price_refs',
                  NOT has_table_privilege(current_user, 'public.price_refs', 'SELECT'));

SELECT pg_temp.ok(8, 'B2: has_table_privilege nega SELECT em price_alerts',
                  NOT has_table_privilege(current_user, 'public.price_alerts', 'SELECT'));

SELECT pg_temp.ok(9, 'B3: has_table_privilege nega SELECT em staging_receipts/staging_lines',
                  NOT has_table_privilege(current_user, 'public.staging_receipts', 'SELECT')
                  AND NOT has_table_privilege(current_user, 'public.staging_lines', 'SELECT'));

SELECT pg_temp.ok(10, 'B4: has_table_privilege nega SELECT em purchase_notes/line_items',
                  NOT has_table_privilege(current_user, 'public.purchase_notes', 'SELECT')
                  AND NOT has_table_privilege(current_user, 'public.line_items', 'SELECT'));

SELECT pg_temp.ok(11, 'B5: has_table_privilege nega SELECT em user_credentials',
                  NOT has_table_privilege(current_user, 'public.user_credentials', 'SELECT'));

SELECT pg_temp.ok(12, 'B6: has_table_privilege nega SELECT nas views de preco',
                  NOT has_table_privilege(current_user, 'public.v_current_prices', 'SELECT')
                  AND NOT has_table_privilege(current_user, 'public.v_price_window', 'SELECT'));

SELECT pg_temp.raises(13, 'B7: SELECT em public.price_refs e recusado de fato',
                      'SELECT count(*) FROM public.price_refs', '42501');

SELECT pg_temp.raises(14, 'B8: SELECT em public.price_alerts e recusado de fato',
                      'SELECT count(*) FROM public.price_alerts', '42501');

SELECT pg_temp.raises(15, 'B9: SELECT em public.v_current_prices e recusado de fato',
                      'SELECT count(*) FROM public.v_current_prices', '42501');

SELECT pg_temp.raises(16, 'B10: SELECT em public.user_credentials e recusado de fato',
                      'SELECT count(*) FROM public.user_credentials', '42501');

SELECT pg_temp.raises(17, 'B11: INSERT em public.price_refs e recusado',
                      'INSERT INTO public.price_refs (id, user_id, product_id, store_id, ref_date, base_price, base_unit) '
                      'VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), CURRENT_DATE, 1, ''UN'')',
                      '42501');

-- ============================================================
-- C. A tabela de sessao nao e porta de entrada: so as funcoes
-- ============================================================

SELECT pg_temp.ok(18, 'C1: nenhum privilegio de tabela em sess.bff_session',
                  NOT has_table_privilege(current_user, 'sess.bff_session', 'SELECT')
                  AND NOT has_table_privilege(current_user, 'sess.bff_session', 'INSERT')
                  AND NOT has_table_privilege(current_user, 'sess.bff_session', 'UPDATE')
                  AND NOT has_table_privilege(current_user, 'sess.bff_session', 'DELETE'));

SELECT pg_temp.raises(19, 'C2: SELECT direto em sess.bff_session e recusado',
                      'SELECT count(*) FROM sess.bff_session', '42501');

SELECT pg_temp.raises(20, 'C3: INSERT direto em sess.bff_session e recusado',
                      'INSERT INTO sess.bff_session (session_key, user_id, token_ciphertext, expires_at) '
                      'VALUES (repeat(''k'', 43), gen_random_uuid(), ''\x00''::bytea, now() + interval ''10 minutes'')',
                      '42501');

-- ============================================================
-- D. Ciclo de vida: cria, resolve, vence, apaga
-- ============================================================

-- Chave opaca de teste (43 chars base64url, formato de segredo real).
\set key_live 'K7pQ2mZx9vTb4Rc1Yh6Ln3Wa8Sd5Fg0Jk2Mn7Bq4Vt9'

SELECT sess.create(:'key_live',
                   '11111111-1111-1111-1111-111111111111'::uuid,
                   decode('00a1b2c3d4e5f60718293a4b5c6d7e8f', 'hex'),
                   now() + interval '20 minutes');

SELECT pg_temp.ok(21, 'D1: sessao viva resolve com o titular e o token guardado',
                  (SELECT user_id = '11111111-1111-1111-1111-111111111111'::uuid
                          AND token_ciphertext = decode('00a1b2c3d4e5f60718293a4b5c6d7e8f', 'hex')
                          AND generation = 1
                     FROM sess.resolve(:'key_live')));

SELECT pg_temp.ok(22, 'D2: chave desconhecida nao resolve',
                  NOT EXISTS (SELECT 1 FROM sess.resolve('chave-que-nao-existe-0000000000000000')));

-- Sessao vencida que o expurgo ainda nao visitou: nasce valida na escrita
-- (created_at no passado, expires_at depois dele) e esta vencida na leitura.
SELECT sess.create('ExpiredKey0000000000000000000000000000000001',
                   '11111111-1111-1111-1111-111111111111'::uuid,
                   decode('00112233445566778899aabbccddeeff', 'hex'),
                   now() - interval '5 minutes',
                   1,
                   now() - interval '25 minutes');

SELECT pg_temp.ok(23, 'D3: sessao vencida NAO resolve (expiracao na leitura, sem depender do expurgo)',
                  NOT EXISTS (SELECT 1 FROM sess.resolve('ExpiredKey0000000000000000000000000000000001')));

-- Logout.
SELECT pg_temp.ok(24, 'D4: sess.destroy devolve true e apaga a sessao',
                  sess.destroy(:'key_live'));

SELECT pg_temp.ok(25, 'D5: depois do logout a chave nao resolve mais',
                  NOT EXISTS (SELECT 1 FROM sess.resolve(:'key_live')));

SELECT pg_temp.ok(26, 'D6: segundo destroy devolve false (nada a apagar)',
                  NOT sess.destroy(:'key_live'));

-- Expurgo: duas vencidas + uma viva.
SELECT sess.create('ExpiredKey0000000000000000000000000000000002',
                   '11111111-1111-1111-1111-111111111111'::uuid,
                   decode('00112233445566778899aabbccddeeff', 'hex'),
                   now() - interval '5 minutes', 1, now() - interval '25 minutes');
SELECT sess.create('ExpiredKey0000000000000000000000000000000003',
                   '11111111-1111-1111-1111-111111111111'::uuid,
                   decode('00112233445566778899aabbccddeeff', 'hex'),
                   now() - interval '1 minute', 1, now() - interval '21 minutes');
SELECT sess.create('LiveKey000000000000000000000000000000000004',
                   '22222222-2222-2222-2222-222222222222'::uuid,
                   decode('00112233445566778899aabbccddeeff', 'hex'),
                   now() + interval '15 minutes');

SELECT pg_temp.ok(27, 'D7: sess.purge_expired apaga so as vencidas (>= 3) e devolve a contagem',
                  sess.purge_expired() >= 3);

SELECT pg_temp.ok(28, 'D8: sessao viva sobrevive ao expurgo',
                  EXISTS (SELECT 1 FROM sess.resolve('LiveKey000000000000000000000000000000000004')));

SELECT pg_temp.ok(29, 'D9: reaplicar o expurgo nao apaga a sessao viva',
                  sess.purge_expired() = 0
                  AND EXISTS (SELECT 1 FROM sess.resolve('LiveKey000000000000000000000000000000000004')));

SELECT pg_temp.ok(30, 'D10: destroy limpa o resto do fixture',
                  sess.destroy('LiveKey000000000000000000000000000000000004'));

-- ============================================================
-- E. Constraints: o que nao pode entrar, nao entra
-- ============================================================

SELECT pg_temp.raises(31, 'E1: chave fraca (curta) e recusada',
                      'SELECT sess.create(''abc'', gen_random_uuid(), decode(''00112233445566778899aabbccddeeff'', ''hex''), now() + interval ''5 minutes'')',
                      '23514');

SELECT pg_temp.raises(32, 'E2: chave com caractere fora de base64url e recusada',
                      'SELECT sess.create(''chave com espacos 0000000000000000000000000000'', gen_random_uuid(), decode(''00112233445566778899aabbccddeeff'', ''hex''), now() + interval ''5 minutes'')',
                      '23514');

SELECT pg_temp.raises(33, 'E3: token com prefixo de JWT cru (eyJ) e recusado',
                      'SELECT sess.create(''JwtLikeKey00000000000000000000000000000001'', gen_random_uuid(), convert_to(''eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ4In0.c2ln'', ''UTF8''), now() + interval ''5 minutes'')',
                      '23514');

SELECT pg_temp.raises(34, 'E4: sessao que nasce vencida e recusada',
                      'SELECT sess.create(''BornExpired000000000000000000000000000001'', gen_random_uuid(), decode(''00112233445566778899aabbccddeeff'', ''hex''), now() - interval ''1 minute'')',
                      '23514');

SELECT pg_temp.raises(35, 'E5: prazo acima do teto de 30 minutos e recusado',
                      'SELECT sess.create(''TooLongKey00000000000000000000000000000001'', gen_random_uuid(), decode(''00112233445566778899aabbccddeeff'', ''hex''), now() + interval ''45 minutes'')',
                      '23514');

SELECT pg_temp.raises(36, 'E6: geracao zero e recusada',
                      'SELECT sess.create(''BadGeneration00000000000000000000000000001'', gen_random_uuid(), decode(''00112233445566778899aabbccddeeff'', ''hex''), now() + interval ''5 minutes'', 0)',
                      '23514');

SELECT sess.create('DupKey0000000000000000000000000000000000001',
                   '11111111-1111-1111-1111-111111111111'::uuid,
                   decode('00112233445566778899aabbccddeeff', 'hex'),
                   now() + interval '10 minutes');

SELECT pg_temp.raises(37, 'E7: chave repetida e recusada (nova autenticacao usa chave nova)',
                      'SELECT sess.create(''DupKey0000000000000000000000000000000000001'', gen_random_uuid(), decode(''00112233445566778899aabbccddeeff'', ''hex''), now() + interval ''10 minutes'')',
                      '23505');

SELECT pg_temp.raises(38, 'E8: token curto demais (menos de 16 bytes) e recusado',
                      'SELECT sess.create(''ShortToken00000000000000000000000000000001'', gen_random_uuid(), ''\x0011223344556677''::bytea, now() + interval ''5 minutes'')',
                      '23514');

SELECT pg_temp.ok(39, 'E9: fixture final limpo',
                  sess.destroy('DupKey0000000000000000000000000000000000001'));

-- ============================================================
-- Resultado
-- ============================================================

SELECT test, result FROM t_assert ORDER BY ord;

SELECT count(*) AS assertions,
       count(*) FILTER (WHERE result = 'PASS') AS passed,
       count(*) FILTER (WHERE result <> 'PASS') AS failed
  FROM t_assert;

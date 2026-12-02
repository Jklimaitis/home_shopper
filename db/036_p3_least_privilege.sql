-- P3: revogações pontuais, sem substituir revisão pessoal por papel admin.
-- Aplicar após 034. Idempotente; reaplicar após qualquer migração antiga que
-- devolva grants amplos (020/032). Sem alteração de dados de domínio.
BEGIN;

REVOKE EXECUTE ON FUNCTION app.create_registration_invite(TEXT, TEXT, TEXT, INTERVAL)
    FROM PUBLIC, hs_app;
REVOKE EXECUTE ON FUNCTION app.revoke_registration_invite(TEXT) FROM PUBLIC, hs_app;

-- Cadastro/login/verificação escrevem por funções SECURITY DEFINER. Não há
-- endpoint público de mutação direta de users/credenciais/política de retenção.
REVOKE INSERT, UPDATE, DELETE ON users, user_credentials, retention_policy FROM hs_app;
-- Os triggers e a reabertura ainda registram eventos; evento passado não é editável
-- nem apagável pelo papel de aplicação.
REVOKE UPDATE, DELETE ON audit_log FROM hs_app;

-- Catálogo não é revogado em bloco: CRUD administrativo de produto ainda usa
-- hs_app e P2 usa SELECT FOR SHARE da apresentação. Autorização de aprendizado
-- global fica no serviço via allowlist de admin, não em flag enviada pelo cliente.
-- Separação de papéis de escrita do catálogo é uma migração de fronteira própria.

DO $$
DECLARE
    tbl TEXT;
    privilege TEXT;
    sig TEXT;
BEGIN
    FOREACH tbl IN ARRAY ARRAY['users', 'user_credentials', 'retention_policy'] LOOP
        FOREACH privilege IN ARRAY ARRAY['INSERT', 'UPDATE', 'DELETE'] LOOP
            IF has_table_privilege('hs_app', tbl, privilege) THEN
                RAISE EXCEPTION 'P3: hs_app conserva % em %', privilege, tbl;
            END IF;
        END LOOP;
    END LOOP;
    IF has_table_privilege('hs_app', 'audit_log', 'UPDATE')
       OR has_table_privilege('hs_app', 'audit_log', 'DELETE') THEN
        RAISE EXCEPTION 'P3: hs_app nao pode editar/apagar audit_log';
    END IF;
    FOREACH sig IN ARRAY ARRAY[
        'app.create_registration_invite(text,text,text,interval)',
        'app.revoke_registration_invite(text)'
    ] LOOP
        IF has_function_privilege('hs_app', sig, 'EXECUTE')
           OR has_function_privilege('public', sig, 'EXECUTE') THEN
            RAISE EXCEPTION 'P3: emissao/cancelamento de convite nao e operacao de hs_app/PUBLIC';
        END IF;
    END LOOP;
    FOREACH sig IN ARRAY ARRAY[
        'app.login_authenticate(text,text,text,text)',
        'app.register_user(text,text,text,text,text,text,text)',
        'app.verify_email(text)',
        'app.resend_verification(text,text,text)'
    ] LOOP
        IF NOT has_function_privilege('hs_app', sig, 'EXECUTE') THEN
            RAISE EXCEPTION 'P3: funcao legitima indisponivel para hs_app: %', sig;
        END IF;
    END LOOP;
    RAISE NOTICE 'RESULT: PASS -- P3 menor privilegio: convites administrativos, credenciais e auditoria protegidos';
END $$;

COMMIT;

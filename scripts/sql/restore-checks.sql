-- Absolute security checks on a RESTORED copy (Stage 12c, scripts/restore-test.sh). Run only inside
-- the disposable restore container. One row per check: name|t or f|detail. Variables:
-- :service_roles  text[] literal of the four service roles (migrations 0010, 0014)
-- :assistant_role the assistant's role (ASSISTANT_DB_USER at backup time)
-- The comparison with the source (ownership, every ACL, role attributes, LOGIN/NOLOGIN) is the
-- fingerprint diff; these rows check invariants that must hold whatever the source said.
SET search_path = pg_catalog;
\pset fieldsep '|'

SELECT 'service roles exist',
       count(r.rolname) = cardinality(:'service_roles'::text[]),
       coalesce(string_agg(s.name, ',') FILTER (WHERE r.rolname IS NULL), '')
FROM unnest(:'service_roles'::text[]) AS s(name)
LEFT JOIN pg_roles r ON r.rolname = s.name;

SELECT 'service roles not elevated (superuser/createrole/createdb/replication/bypassrls)',
       NOT coalesce(bool_or(r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication OR r.rolbypassrls), false),
       coalesce(string_agg(r.rolname, ',') FILTER (WHERE r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication OR r.rolbypassrls), '')
FROM pg_roles r
WHERE r.rolname = ANY (:'service_roles'::text[]);

SELECT 'service roles are members of no role',
       count(*) = 0, coalesce(string_agg(m.member::regrole::text || '->' || m.roleid::regrole::text, ','), '')
FROM pg_auth_members m
WHERE m.member::regrole::text = ANY (:'service_roles'::text[]);

SELECT 'service roles own no object',
       count(*) = 0, coalesce(string_agg(DISTINCT o.owner, ','), '')
FROM (
    SELECT c.relowner::regrole::text AS owner FROM pg_class c
    UNION ALL SELECT p.proowner::regrole::text FROM pg_proc p
    UNION ALL SELECT n.nspowner::regrole::text FROM pg_namespace n
    UNION ALL SELECT t.typowner::regrole::text FROM pg_type t
    UNION ALL SELECT d.datdba::regrole::text FROM pg_database d
) o
WHERE o.owner = ANY (:'service_roles'::text[]);

SELECT 'service roles: no CREATE/TEMPORARY on the database, no CREATE on schema public',
       NOT coalesce(bool_or(has_database_privilege(s.name, current_database(), 'CREATE')
                         OR has_database_privilege(s.name, current_database(), 'TEMPORARY')
                         OR has_schema_privilege(s.name, 'public', 'CREATE')), false),
       coalesce(string_agg(s.name, ',') FILTER (WHERE has_database_privilege(s.name, current_database(), 'CREATE')
                         OR has_database_privilege(s.name, current_database(), 'TEMPORARY')
                         OR has_schema_privilege(s.name, 'public', 'CREATE')), '')
FROM unnest(:'service_roles'::text[]) AS s(name);

-- 0015: a database ACL that was NOT restored is NULL, and NULL means PUBLIC may create temp objects.
SELECT '0015: PUBLIC has no TEMPORARY on the database (ACL restored)',
       d.datacl IS NOT NULL AND NOT EXISTS (
           SELECT 1 FROM aclexplode(d.datacl) a WHERE a.grantee = 0 AND a.privilege_type = 'TEMPORARY'),
       CASE WHEN d.datacl IS NULL THEN 'database ACL is NULL (default: PUBLIC has TEMPORARY)' ELSE '' END
FROM pg_database d WHERE d.datname = current_database();

SELECT '0014: partition functions exist and are SECURITY DEFINER',
       count(*) FILTER (WHERE p.prosecdef) = 2,
       string_agg(p.proname || ':secdef=' || p.prosecdef::text, ',')
FROM pg_proc p
WHERE p.pronamespace = 'public'::regnamespace
  AND p.proname IN ('aegis_ensure_metric_partitions', 'aegis_drop_old_metric_partitions');

SELECT '0015: every SECURITY DEFINER function pins search_path with pg_temp last',
       count(*) > 0 AND bool_and(coalesce('search_path=pg_catalog, public, pg_temp' = ANY (p.proconfig), false)),
       coalesce(string_agg(p.oid::regprocedure::text, ',')
                FILTER (WHERE NOT coalesce('search_path=pg_catalog, public, pg_temp' = ANY (p.proconfig), false)), '')
FROM pg_proc p
WHERE p.prosecdef AND p.pronamespace NOT IN ('pg_catalog'::regnamespace, 'information_schema'::regnamespace);

SELECT 'SECURITY DEFINER functions: no EXECUTE for PUBLIC',
       NOT coalesce(bool_or(p.proacl IS NULL OR EXISTS (
           SELECT 1 FROM aclexplode(p.proacl) a WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE')), false),
       ''
FROM pg_proc p
WHERE p.prosecdef AND p.pronamespace NOT IN ('pg_catalog'::regnamespace, 'information_schema'::regnamespace);

SELECT 'audit_logs append-only triggers present and enabled',
       count(*) FILTER (WHERE t.tgenabled = 'O') = 2,
       coalesce(string_agg(t.tgname || '=' || t.tgenabled::text, ','), 'none')
FROM pg_trigger t
WHERE t.tgrelid = 'public.audit_logs'::regclass
  AND t.tgname IN ('trg_audit_logs_append_only', 'trg_audit_logs_no_truncate');

SELECT 'assistant role is read-only by default',
       coalesce('default_transaction_read_only=on' = ANY (r.rolconfig), false), ''
FROM pg_roles r WHERE r.rolname = :'assistant_role';

SELECT 'assistant role cannot write any table',
       NOT coalesce(bool_or(has_table_privilege(:'assistant_role', c.oid, 'INSERT')
                         OR has_table_privilege(:'assistant_role', c.oid, 'UPDATE')
                         OR has_table_privilege(:'assistant_role', c.oid, 'DELETE')
                         OR has_table_privilege(:'assistant_role', c.oid, 'TRUNCATE')), false),
       ''
FROM pg_class c
WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p', 'v');

-- Secret columns (migration 0014; CLAUDE.md: no assistant tool reads them). Password and agent-token
-- hashes: only the backend (it authenticates). Link-code hashes: backend and responder (the
-- responder redeems codes over Telegram), never the analyzer or the assistant.
SELECT 'secret columns hidden from the roles that must not read them',
       NOT coalesce(bool_or(has_column_privilege(x.role, x.tbl, x.col, 'SELECT')), false),
       coalesce(string_agg(x.role || ':' || x.tbl || '.' || x.col, ',')
                FILTER (WHERE has_column_privilege(x.role, x.tbl, x.col, 'SELECT')), '')
FROM (VALUES ('aegis_analyzer', 'public.users', 'password_hash'),
             ('aegis_responder', 'public.users', 'password_hash'),
             (:'assistant_role', 'public.users', 'password_hash'),
             ('aegis_analyzer', 'public.servers', 'agent_token_hash'),
             ('aegis_responder', 'public.servers', 'agent_token_hash'),
             (:'assistant_role', 'public.servers', 'agent_token_hash'),
             ('aegis_analyzer', 'public.telegram_link_codes', 'code_hash'),
             (:'assistant_role', 'public.telegram_link_codes', 'code_hash')) AS x(role, tbl, col);

-- Functional: the append-only triggers really refuse (subtransactions; nothing is kept).
DO $$
BEGIN
    BEGIN
        TRUNCATE public.audit_logs;
        RAISE EXCEPTION 'audit_logs TRUNCATE was allowed';
    EXCEPTION WHEN restrict_violation THEN NULL;
    END;
    IF EXISTS (SELECT 1 FROM public.audit_logs) THEN
        BEGIN
            UPDATE public.audit_logs SET actor_type = actor_type
             WHERE ctid = (SELECT ctid FROM public.audit_logs LIMIT 1);
            RAISE EXCEPTION 'audit_logs UPDATE was allowed';
        EXCEPTION WHEN restrict_violation THEN NULL;
        END;
    END IF;
END $$;
SELECT 'audit_logs refuses TRUNCATE and UPDATE (functional)', true, '';

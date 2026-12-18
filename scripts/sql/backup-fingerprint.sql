-- Ownership / privilege / schema fingerprint of one database and the cluster's roles (Stage 12c).
-- One fact per line, unsorted (the caller sorts). No secrets: pg_roles never shows passwords.
-- backup.sh runs it on the source (stored as privileges.txt), restore-test.sh on the restored copy;
-- both outputs must be identical. :exclude_role = the restore cluster's bootstrap user ('' on the
-- source). Read-only: only catalog SELECTs, and a session-local search_path so names are qualified.
SET search_path = pg_catalog;

SELECT 'role ' || r.rolname
    || ' super=' || r.rolsuper::text || ' inherit=' || r.rolinherit::text
    || ' createrole=' || r.rolcreaterole::text || ' createdb=' || r.rolcreatedb::text
    || ' login=' || r.rolcanlogin::text || ' replication=' || r.rolreplication::text
    || ' bypassrls=' || r.rolbypassrls::text || ' connlimit=' || r.rolconnlimit::text
    || ' valid_until=' || coalesce(to_char(r.rolvaliduntil AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS'), '-')
    || ' config=' || coalesce(array_to_string(ARRAY(SELECT c FROM unnest(r.rolconfig) c ORDER BY c), ';'), '-')
FROM pg_roles r
WHERE r.rolname !~ '^pg_' AND r.rolname <> :'exclude_role'

UNION ALL
SELECT 'member ' || m.member::regrole::text || ' of ' || m.roleid::regrole::text
    || ' admin=' || m.admin_option::text || ' inherit=' || m.inherit_option::text
    || ' set=' || m.set_option::text
FROM pg_auth_members m
WHERE m.member::regrole::text <> :'exclude_role'

UNION ALL
SELECT 'database ' || d.datname || ' owner=' || d.datdba::regrole::text
    || ' encoding=' || pg_encoding_to_char(d.encoding) || ' collate=' || d.datcollate
    || ' ctype=' || d.datctype || ' allowconn=' || d.datallowconn::text
    || ' connlimit=' || d.datconnlimit::text
    || ' acl=' || CASE WHEN d.datacl IS NULL THEN 'NULL' ELSE array_to_string(ARRAY(SELECT a::text FROM unnest(d.datacl) a ORDER BY 1), ',') END
FROM pg_database d
WHERE d.datname = current_database()

UNION ALL
SELECT 'dbsetting role=' || coalesce(nullif(s.setrole, 0)::regrole::text, '-')
    || ' ' || array_to_string(ARRAY(SELECT c FROM unnest(s.setconfig) c ORDER BY c), ';')
FROM pg_db_role_setting s
JOIN pg_database d ON d.oid = s.setdatabase AND d.datname = current_database()

UNION ALL
SELECT 'extension ' || e.extname || ' version=' || e.extversion
    || ' schema=' || e.extnamespace::regnamespace::text
FROM pg_extension e

UNION ALL
SELECT 'schema ' || n.nspname || ' owner=' || n.nspowner::regrole::text
    || ' acl=' || CASE WHEN n.nspacl IS NULL THEN 'NULL' ELSE array_to_string(ARRAY(SELECT a::text FROM unnest(n.nspacl) a ORDER BY 1), ',') END
FROM pg_namespace n
WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'

UNION ALL
SELECT 'relation ' || n.nspname || '.' || c.relname || ' kind=' || c.relkind::text
    || ' owner=' || c.relowner::regrole::text
    || ' partition_of=' || coalesce((SELECT i.inhparent::regclass::text FROM pg_inherits i WHERE i.inhrelid = c.oid), '-')
    || ' rls=' || c.relrowsecurity::text || ' force_rls=' || c.relforcerowsecurity::text
    || ' acl=' || CASE WHEN c.relacl IS NULL THEN 'NULL' ELSE array_to_string(ARRAY(SELECT a::text FROM unnest(c.relacl) a ORDER BY 1), ',') END
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
  AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f', 'i', 'I')

UNION ALL
SELECT 'column ' || n.nspname || '.' || c.relname || '.' || a.attname
    || ' acl=' || array_to_string(ARRAY(SELECT x::text FROM unnest(a.attacl) x ORDER BY 1), ',')
FROM pg_attribute a
JOIN pg_class c ON c.oid = a.attrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
  AND a.attnum > 0 AND NOT a.attisdropped AND a.attacl IS NOT NULL

UNION ALL
SELECT 'constraint ' || c.conrelid::regclass::text || ' ' || c.conname
    || ' type=' || c.contype::text || ' validated=' || c.convalidated::text
FROM pg_constraint c
JOIN pg_namespace n ON n.oid = c.connamespace
WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema' AND c.conrelid <> 0

UNION ALL
SELECT 'function ' || p.oid::regprocedure::text || ' owner=' || p.proowner::regrole::text
    || ' secdef=' || p.prosecdef::text
    || ' config=' || coalesce(array_to_string(p.proconfig, ';'), '-')
    || ' acl=' || CASE WHEN p.proacl IS NULL THEN 'NULL' ELSE array_to_string(ARRAY(SELECT a::text FROM unnest(p.proacl) a ORDER BY 1), ',') END
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'

UNION ALL
SELECT 'type ' || t.typnamespace::regnamespace::text || '.' || t.typname || ' kind=' || t.typtype::text
    || ' owner=' || t.typowner::regrole::text
    || ' acl=' || CASE WHEN t.typacl IS NULL THEN 'NULL' ELSE array_to_string(ARRAY(SELECT a::text FROM unnest(t.typacl) a ORDER BY 1), ',') END
FROM pg_type t
JOIN pg_namespace n ON n.oid = t.typnamespace
WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
  AND t.typrelid = 0 AND t.typcategory <> 'A'

UNION ALL
SELECT 'trigger ' || t.tgrelid::regclass::text || ' ' || t.tgname
    || ' enabled=' || t.tgenabled::text || ' type=' || t.tgtype::text
    || ' function=' || t.tgfoid::regprocedure::text
FROM pg_trigger t
JOIN pg_class c ON c.oid = t.tgrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE NOT t.tgisinternal AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'

UNION ALL
SELECT 'default_acl role=' || d.defaclrole::regrole::text
    || ' schema=' || coalesce(nullif(d.defaclnamespace, 0)::regnamespace::text, '-')
    || ' type=' || d.defaclobjtype::text
    || ' acl=' || array_to_string(ARRAY(SELECT a::text FROM unnest(d.defaclacl) a ORDER BY 1), ',')
FROM pg_default_acl d;

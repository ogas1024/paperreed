-- psql runs this once on a fresh volume. Keep passwords out of command lines.
\set ON_ERROR_STOP on
\getenv app_password PAPERREED_DB_PASSWORD
\getenv admin_password POSTGRES_PASSWORD
SELECT length(:'app_password') >= 32 AND length(:'admin_password') >= 32
       AND :'app_password' <> :'admin_password' AS valid_credentials \gset
\if :valid_credentials
\else
    DO $$ BEGIN RAISE EXCEPTION 'Use independent random database passwords of at least 32 characters'; END $$;
\endif

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE ROLE paperreed_owner NOLOGIN;
CREATE ROLE paperreed_ops NOLOGIN BYPASSRLS;
CREATE ROLE paperreed_app LOGIN PASSWORD :'app_password';
\unset app_password
\unset admin_password

GRANT CREATE, USAGE ON SCHEMA public TO paperreed_owner;
GRANT USAGE ON SCHEMA public TO paperreed_ops, paperreed_app;
ALTER DEFAULT PRIVILEGES FOR ROLE paperreed_owner IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO paperreed_app;

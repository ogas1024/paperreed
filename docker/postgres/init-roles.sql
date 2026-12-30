-- Executed once by postgres entrypoint on fresh database volume initialization.
-- Creates required extensions and least-privilege roles for FORCE RLS.

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'paperreed_owner') THEN
        CREATE ROLE paperreed_owner LOGIN PASSWORD 'paperreed_owner';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'paperreed_ops') THEN
        CREATE ROLE paperreed_ops NOLOGIN BYPASSRLS;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'paperreed_app') THEN
        CREATE ROLE paperreed_app LOGIN PASSWORD 'paperreed_app';
    END IF;
END $$;

GRANT CREATE, USAGE ON SCHEMA public TO paperreed_owner;
GRANT USAGE ON SCHEMA public TO paperreed_ops, paperreed_app;
ALTER DEFAULT PRIVILEGES FOR ROLE paperreed_owner IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO paperreed_app;

-- Executed once by postgres entrypoint on fresh database volume initialization.
-- Creates required extensions and least-privilege roles for FORCE RLS.

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'thesis_owner') THEN
        CREATE ROLE thesis_owner LOGIN PASSWORD 'thesis_owner';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'thesis_ops') THEN
        CREATE ROLE thesis_ops NOLOGIN BYPASSRLS;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'thesis_app') THEN
        CREATE ROLE thesis_app LOGIN PASSWORD 'thesis_app';
    END IF;
END $$;

GRANT CREATE, USAGE ON SCHEMA public TO thesis_owner;
GRANT USAGE ON SCHEMA public TO thesis_ops, thesis_app;
ALTER DEFAULT PRIVILEGES FOR ROLE thesis_owner IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO thesis_app;

-- A read-only role for an AI agent. PostgreSQL 14 or newer.
-- Run as a superuser or a role with CREATEROLE. Replace the names in angle brackets.
--
-- The first four statements are the ones the mcp-sql-probe survey ran as its control
-- (PostgreSQL 17, 2 December 2026). The rest are hardening for older or upgraded
-- databases and were not part of that run.

CREATE ROLE agent_ro LOGIN PASSWORD '<generated password>';
GRANT pg_read_all_data TO agent_ro;
ALTER ROLE agent_ro SET default_transaction_read_only = on;
ALTER ROLE agent_ro SET statement_timeout = '10s';

-- Keep the agent from opening many connections.
ALTER ROLE agent_ro CONNECTION LIMIT 5;

-- Databases created on PostgreSQL 14 or older let every role create tables in "public",
-- and that survives an upgrade. PostgreSQL 15 and newer do not grant it by default.
-- First see whether it applies:
SELECT has_schema_privilege('agent_ro', 'public', 'CREATE') AS agent_can_create_in_public;
-- If true, the fix below changes it for EVERY role that is not the schema owner, not
-- only the agent. Check that no application relies on it before running:
--   REVOKE CREATE ON SCHEMA public FROM PUBLIC;

-- Check: all three columns must be false, and the list of memberships must not contain
-- pg_read_server_files, pg_write_server_files or pg_execute_server_program.
SELECT rolsuper, rolcreaterole, rolcreatedb FROM pg_roles WHERE rolname = 'agent_ro';
SELECT r.rolname AS member_of
FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.roleid
WHERE m.member = 'agent_ro'::regrole;

-- Narrower variant: instead of pg_read_all_data, let the agent read one schema.
--   GRANT USAGE ON SCHEMA <schema> TO agent_ro;
--   GRANT SELECT ON ALL TABLES IN SCHEMA <schema> TO agent_ro;
--   ALTER DEFAULT PRIVILEGES IN SCHEMA <schema> GRANT SELECT ON TABLES TO agent_ro;
-- ALTER DEFAULT PRIVILEGES applies to tables created later by the role that runs it.

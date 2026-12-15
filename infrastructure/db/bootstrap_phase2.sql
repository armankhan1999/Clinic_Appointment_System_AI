-- Phase 2 bootstrap additions (data LLD 2.2, 2.3). Run once per cluster as the project owner (postgres),
-- after bootstrap.sql, e.g. through the Supabase MCP. Contains no secrets: a role gets its password (SCRAM
-- verifier from scripts/db_role_passwords.py) when a process first logs in with it.
-- Re-runnable: every statement is idempotent. Rollback: infrastructure/db/bootstrap_phase2_rollback.sql
--
-- Today: the platform schema with its test twin and the runtime roles the tenant catalog grants to
-- (P2-S01-T01). P2-S04-T04 adds clinic_agent_state, clinic_analytics_ro, the agent_state and analytics
-- schemas and the vector extension here.

-- Runtime roles, none able to create roles or databases or bypass RLS; each test twin has the same rights
-- on the _test schemas only.
do $$
declare
  r text;
begin
  foreach r in array array['clinic_gateway', 'clinic_platform_ops', 'clinic_maintenance',
                           'clinic_test_gateway', 'clinic_test_platform_ops', 'clinic_test_maintenance'] loop
    if not exists (select 1 from pg_roles where rolname = r) then
      execute format('create role %I login nosuperuser nocreatedb nocreaterole nobypassrls noinherit', r);
    end if;
  end loop;
end
$$;

-- Tenant catalog, plans, metering and platform audit; never patient data. The shared cluster only.
-- postgres owns the schemas; clinic_migrator creates (and so owns) the objects inside them.
create schema if not exists platform;
create schema if not exists platform_test;

revoke all on schema platform, platform_test from public;
grant usage, create on schema platform, platform_test to clinic_migrator;
grant usage on schema platform to clinic_app, clinic_gateway, clinic_platform_ops, clinic_maintenance;
grant usage on schema platform_test
  to clinic_test_app, clinic_test_gateway, clinic_test_platform_ops, clinic_test_maintenance;

-- Runtime limits (data LLD 2.3).
alter role clinic_gateway set statement_timeout = '2s';
alter role clinic_gateway set idle_in_transaction_session_timeout = '5s';
alter role clinic_platform_ops set statement_timeout = '10s';
alter role clinic_maintenance set statement_timeout = '60s';
alter role clinic_test_gateway set statement_timeout = '2s';
alter role clinic_test_gateway set idle_in_transaction_session_timeout = '5s';
alter role clinic_test_platform_ops set statement_timeout = '10s';
alter role clinic_test_maintenance set statement_timeout = '60s';

-- No SQL text from our roles in Supabase's EU-stored logs (P1-S08-AC4, data LLD 5.8).
alter role clinic_gateway set log_statement = 'none';
alter role clinic_platform_ops set log_statement = 'none';
alter role clinic_maintenance set log_statement = 'none';
alter role clinic_test_gateway set log_statement = 'none';
alter role clinic_test_platform_ops set log_statement = 'none';
alter role clinic_test_maintenance set log_statement = 'none';

-- Phase 2 bootstrap additions (data LLD 2.2, 2.3). Run once per cluster as the project owner (postgres),
-- after bootstrap.sql, e.g. through the Supabase MCP. Contains no secrets: a role cannot log in until it gets
-- a password (SCRAM verifier from scripts/db_role_passwords.py), when a process first needs it.
-- Re-runnable: every statement is idempotent. Rollback: infrastructure/db/bootstrap_phase2_rollback.sql
--
-- Run it before tenant revision 0007, which names every role below (P2-S04-T04). Tenant revisions 0019 and
-- 0020 need the agent_state schemas and the vector extension below, and revision 0026 the analytics schemas:
-- run the file again on a cluster set up before they were added.

-- Vectors for the knowledge search (data LLD 3.9). clinic_migrator names the type and its operator class in
-- DDL; the app role names the type and the distance operator in its queries.
create extension if not exists vector with schema extensions;
-- Trigram search on the drug master's generic name (data LLD 3.2 platform.drug_master, platform revision p014;
-- HLD lists pg_trgm as an allowed extension). clinic_migrator names its operator class in the index DDL.
create extension if not exists pg_trgm with schema extensions;
grant usage on schema extensions to clinic_migrator, clinic_app, clinic_test_app;

-- Runtime roles, none able to create roles or databases or bypass RLS; each test twin has the same rights
-- on the _test schemas only. clinic_ops_signin is the operator sign-in pool (decision D-71): the only role that
-- may run the operator sign-in functions of platform revision p015, which read a password hash and open a
-- session; clinic_platform_ops, which decides two-person requests, can do neither.
do $$
declare
  r text;
begin
  foreach r in array array['clinic_gateway', 'clinic_agent_state', 'clinic_analytics_ro',
                           'clinic_platform_ops', 'clinic_ops_signin', 'clinic_maintenance',
                           'clinic_test_gateway', 'clinic_test_agent_state', 'clinic_test_analytics_ro',
                           'clinic_test_platform_ops', 'clinic_test_ops_signin', 'clinic_test_maintenance'] loop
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
grant usage on schema platform
  to clinic_app, clinic_gateway, clinic_platform_ops, clinic_ops_signin, clinic_maintenance;
grant usage on schema platform_test
  to clinic_test_app, clinic_test_gateway, clinic_test_platform_ops, clinic_test_ops_signin, clinic_test_maintenance;

-- Tenant data. clinic_platform_ops never reads it. clinic_analytics_ro reads analytics only: its policies
-- call clinic.current_tenant_id() by identity, which needs EXECUTE (revision 0007) and no USAGE.
grant usage on schema clinic to clinic_gateway, clinic_agent_state, clinic_maintenance;
grant usage on schema clinic_test
  to clinic_test_gateway, clinic_test_agent_state, clinic_test_maintenance;

-- LangGraph checkpoints (data LLD 3.8): conversation state, read and written by the checkpointer's role only;
-- the maintenance role deletes a thread on erasure and retention.
create schema if not exists agent_state;
create schema if not exists agent_state_test;

revoke all on schema agent_state, agent_state_test from public;
grant usage, create on schema agent_state, agent_state_test to clinic_migrator;
grant usage on schema agent_state to clinic_agent_state, clinic_maintenance;
grant usage on schema agent_state_test to clinic_test_agent_state, clinic_test_maintenance;

-- Report roll-ups under template T1 (data LLD 2.2, 3.16): the app and the embedded-BI role read them, the
-- maintenance role's refresh job writes them; the table grants of revision 0026 say which.
create schema if not exists analytics;
create schema if not exists analytics_test;

revoke all on schema analytics, analytics_test from public;
grant usage, create on schema analytics, analytics_test to clinic_migrator;
grant usage on schema analytics to clinic_app, clinic_analytics_ro, clinic_maintenance;
grant usage on schema analytics_test to clinic_test_app, clinic_test_analytics_ro, clinic_test_maintenance;

-- Runtime limits (data LLD 2.3).
alter role clinic_gateway set statement_timeout = '2s';
alter role clinic_gateway set idle_in_transaction_session_timeout = '5s';
alter role clinic_agent_state set statement_timeout = '5s';
alter role clinic_analytics_ro set default_transaction_read_only = on;
alter role clinic_analytics_ro set statement_timeout = '30s';
alter role clinic_platform_ops set statement_timeout = '10s';
alter role clinic_ops_signin set statement_timeout = '5s';
alter role clinic_ops_signin set idle_in_transaction_session_timeout = '5s';
alter role clinic_maintenance set statement_timeout = '60s';
alter role clinic_test_gateway set statement_timeout = '2s';
alter role clinic_test_gateway set idle_in_transaction_session_timeout = '5s';
alter role clinic_test_agent_state set statement_timeout = '5s';
alter role clinic_test_analytics_ro set default_transaction_read_only = on;
alter role clinic_test_analytics_ro set statement_timeout = '30s';
alter role clinic_test_platform_ops set statement_timeout = '10s';
alter role clinic_test_ops_signin set statement_timeout = '5s';
alter role clinic_test_ops_signin set idle_in_transaction_session_timeout = '5s';
alter role clinic_test_maintenance set statement_timeout = '60s';

-- No SQL text from our roles in Supabase's EU-stored logs (P1-S08-AC4, data LLD 5.8).
alter role clinic_gateway set log_statement = 'none';
alter role clinic_agent_state set log_statement = 'none';
alter role clinic_analytics_ro set log_statement = 'none';
alter role clinic_platform_ops set log_statement = 'none';
alter role clinic_ops_signin set log_statement = 'none';
alter role clinic_maintenance set log_statement = 'none';
alter role clinic_test_gateway set log_statement = 'none';
alter role clinic_test_agent_state set log_statement = 'none';
alter role clinic_test_analytics_ro set log_statement = 'none';
alter role clinic_test_platform_ops set log_statement = 'none';
alter role clinic_test_ops_signin set log_statement = 'none';
alter role clinic_test_maintenance set log_statement = 'none';

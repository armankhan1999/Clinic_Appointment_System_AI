-- Reverses infrastructure/db/bootstrap_phase2.sql. DESTRUCTIVE: deletes every platform table and row,
-- including the tenant catalog and the platform audit log, every LangGraph checkpoint and every report
-- roll-up. Run only with explicit approval, as the project owner. The Phase 1 schemas and roles are left as
-- they are.
--
-- First take both tenant schemas back to revision 0003 (alembic --name tenant ... downgrade 0003): a role that
-- a policy or a grant still names cannot be dropped. One transaction, so a refused drop deletes nothing.
begin;

drop schema if exists platform cascade;
drop schema if exists platform_test cascade;
drop schema if exists agent_state cascade;
drop schema if exists agent_state_test cascade;
drop schema if exists analytics cascade;
drop schema if exists analytics_test cascade;
-- No cascade: refused while a column still has a vector type.
drop extension if exists vector;
-- No cascade: refused while an index still uses a trigram operator class.
drop extension if exists pg_trgm;
revoke usage on schema extensions from clinic_migrator, clinic_app, clinic_test_app;

do $$
declare
  r text;
begin
  foreach r in array array['clinic_gateway', 'clinic_agent_state', 'clinic_analytics_ro',
                           'clinic_platform_ops', 'clinic_ops_signin', 'clinic_maintenance',
                           'clinic_test_gateway', 'clinic_test_agent_state', 'clinic_test_analytics_ro',
                           'clinic_test_platform_ops', 'clinic_test_ops_signin', 'clinic_test_maintenance'] loop
    if exists (select 1 from pg_roles where rolname = r) then
      execute format('revoke usage on schema clinic, clinic_test from %I', r);
      execute format('drop role %I', r);
    end if;
  end loop;
end
$$;

commit;

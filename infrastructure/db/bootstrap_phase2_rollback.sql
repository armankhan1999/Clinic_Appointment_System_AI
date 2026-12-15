-- Reverses infrastructure/db/bootstrap_phase2.sql. DESTRUCTIVE: deletes every platform table and row,
-- including the tenant catalog and the platform audit log. Run only with explicit approval, as the
-- project owner. The Phase 1 schemas and roles are left as they are.
drop schema if exists platform cascade;
drop schema if exists platform_test cascade;
drop role if exists clinic_gateway;
drop role if exists clinic_platform_ops;
drop role if exists clinic_maintenance;
drop role if exists clinic_test_gateway;
drop role if exists clinic_test_platform_ops;
drop role if exists clinic_test_maintenance;

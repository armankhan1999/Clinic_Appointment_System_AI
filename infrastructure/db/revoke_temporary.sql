-- NEEDS THE OWNER'S APPROVAL; NOT APPLIED. No revision, test or other script depends on this file.
--
-- Takes the right to create temporary objects from PUBLIC (security review of P2-S04). Postgres gives it to every
-- role by default, and a temporary table or type is found before a real one of the same name unless search_path
-- puts pg_temp last, so a runtime role could shadow a name that other code reads.
--
-- It changes the rights of every role in the database, Supabase's service roles included; the database owner,
-- superusers and roles with a grant of their own keep the right. Our code, scripts, migrations and tests create
-- no temporary object. Run it as the database owner (postgres). Safe to run again.
--
-- Undo, as the same owner, with the database's name:
--   grant temporary on database postgres to public;

do $$
declare
  holders text;
begin
  execute format('revoke temporary on database %I from public', current_database());
  -- REVOKE by a role that does not own the database only warns, so check the result.
  select string_agg(rolname, ', ' order by rolname) into holders
    from pg_roles
   where rolname like 'clinic\_%' and has_database_privilege(oid, current_database(), 'TEMPORARY');
  if holders is not null then
    raise exception 'these roles can still create temporary objects: %', holders;
  end if;
end
$$;

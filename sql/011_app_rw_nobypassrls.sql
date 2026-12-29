BEGIN;
ALTER ROLE app_rw NOBYPASSRLS;
SELECT rolname, rolbypassrls FROM pg_roles WHERE rolname = 'app_rw';
COMMIT;

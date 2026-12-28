-- =============================================================================
-- AetherSpace — Scoped Rollback for aetherspace_digest_worker Admin Column Grant
-- File: docs/sql/aetherspace_digest_worker_rollback_admin_cols.sql
-- STATUS: REVIEW ONLY — DO NOT EXECUTE AGAINST SUPABASE WITHOUT OWNER APPROVAL
-- =============================================================================
--
-- Purpose:
--   Reverses ONLY `docs/sql/aetherspace_digest_worker_upgrade_admin_cols.sql`
--   by revoking column-level SELECT on `accounts_user.role` and
--   `accounts_user.is_superuser` from `aetherspace_digest_worker`.
--
-- Guarantees:
--   * Does NOT drop or recreate `aetherspace_digest_worker`.
--   * Does NOT revoke any base schema or pre-existing table/column grants.
--   * Fails safely if `aetherspace_digest_worker` does not exist.
--   * Bounded transaction-local lock_timeout ('5s') and statement_timeout ('30s').

BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'aetherspace_digest_worker') THEN
        RAISE EXCEPTION 'ABORT: Role "aetherspace_digest_worker" does not exist.';
    END IF;
END
$$;

REVOKE SELECT (role, is_superuser)
    ON TABLE public.accounts_user FROM aetherspace_digest_worker;

COMMIT;

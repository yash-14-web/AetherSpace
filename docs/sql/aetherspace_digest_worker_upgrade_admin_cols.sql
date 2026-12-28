-- =============================================================================
-- AetherSpace — Additive Upgrade for Existing aetherspace_digest_worker Role
-- File: docs/sql/aetherspace_digest_worker_upgrade_admin_cols.sql
-- STATUS: REVIEW ONLY — DO NOT EXECUTE AGAINST SUPABASE WITHOUT OWNER APPROVAL
-- =============================================================================
--
-- Purpose (PR #7 Codex #8):
--   Grant strictly READ-ONLY column-level SELECT on `accounts_user.role` and
--   `accounts_user.is_superuser` to the EXISTING `aetherspace_digest_worker`
--   role so `_revalidate_item_access()` can preserve legitimate Platform Admin
--   and superuser workspace authorization semantics during digest dispatch.
--
-- Guarantees:
--   * Does NOT recreate or drop the existing role.
--   * Does NOT alter LOGIN, password, RLS policies, or any other grant.
--   * Fails safely if `aetherspace_digest_worker` does not exist.
--   * Bounded transaction-local lock_timeout ('5s') and statement_timeout ('30s').

BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'aetherspace_digest_worker') THEN
        RAISE EXCEPTION 'ABORT: Role "aetherspace_digest_worker" does not exist. Apply base role script first.';
    END IF;
END
$$;

GRANT SELECT (role, is_superuser)
    ON TABLE public.accounts_user TO aetherspace_digest_worker;

COMMIT;

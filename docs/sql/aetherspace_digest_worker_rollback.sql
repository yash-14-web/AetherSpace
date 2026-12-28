-- =============================================================================
-- AetherSpace — Scoped Rollback Script for aetherspace_digest_worker Role
-- File: docs/sql/aetherspace_digest_worker_rollback.sql
-- STATUS: REVIEW ONLY — DO NOT EXECUTE AGAINST SUPABASE WITHOUT OWNER APPROVAL
-- =============================================================================
--
-- Safety Design:
--   * Bounded transaction-local lock_timeout ('5s') and statement_timeout ('30s').
--   * Verifies role identity & attributes before removal.
--   * Aborts if role owns database objects (never cascades/drops unrelated data).
--   * Drops ONLY policies explicitly assigned to aetherspace_digest_worker.
--   * Revokes ONLY the exact grants introduced by aetherspace_digest_worker_role.sql
--     (NO schema-wide REVOKE ALL ON ALL TABLES / SEQUENCES).

BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';

-- 1. Verify role identity, attributes, and zero owned dependencies
DO $$
DECLARE
    v_oid oid;
    v_super bool;
    v_bypass bool;
    v_createdb bool;
    v_createrole bool;
    v_owned int;
    pol record;
BEGIN
    SELECT oid, rolsuper, rolbypassrls, rolcreatedb, rolcreaterole
      INTO v_oid, v_super, v_bypass, v_createdb, v_createrole
      FROM pg_roles
     WHERE rolname = 'aetherspace_digest_worker';

    IF v_oid IS NULL THEN
        RAISE NOTICE 'Role "aetherspace_digest_worker" does not exist; nothing to roll back.';
        RETURN;
    END IF;

    IF v_super OR v_bypass OR v_createdb OR v_createrole THEN
        RAISE EXCEPTION 'ABORT: Role "aetherspace_digest_worker" has unexpected elevated attributes; inspect manually.';
    END IF;

    SELECT count(*) INTO v_owned
      FROM pg_shdepend
     WHERE refobjid = v_oid AND deptype = 'o';

    IF v_owned > 0 THEN
        RAISE EXCEPTION 'ABORT: Role "aetherspace_digest_worker" owns % object(s); refusing automatic drop.', v_owned;
    END IF;

    -- 2. Drop ONLY the exact 14 policies created exclusively for aetherspace_digest_worker
    FOR pol IN
        SELECT * FROM (VALUES
            ('notifications_emaildigestitem', 'digest_worker_rw_items'),
            ('notifications_emaildigestrun', 'digest_worker_rw_runs'),
            ('notifications_emaildeliverylog', 'digest_worker_sel_deliverylog'),
            ('notifications_emaildeliverylog', 'digest_worker_ins_deliverylog'),
            ('accounts_user', 'digest_worker_sel_user'),
            ('accounts_userprofile', 'digest_worker_sel_userprofile'),
            ('workspaces_workspace', 'digest_worker_sel_workspace'),
            ('workspaces_workspacemembership', 'digest_worker_sel_wsmembership'),
            ('tasks_task', 'digest_worker_sel_task'),
            ('tasks_codereviewrequest', 'digest_worker_sel_cr'),
            ('bugs_bug', 'digest_worker_sel_bug'),
            ('chat_channel', 'digest_worker_sel_channel'),
            ('chat_channelmembership', 'digest_worker_sel_channel_mem'),
            ('chat_directmessageconversation', 'digest_worker_sel_dm')
        ) AS t(tablename, policyname)
    LOOP
        IF EXISTS (
            SELECT 1 FROM pg_policies
            WHERE schemaname = 'public'
              AND tablename = pol.tablename
              AND policyname = pol.policyname
              AND roles = ARRAY['aetherspace_digest_worker']::name[]
        ) THEN
            EXECUTE format('DROP POLICY %I ON public.%I', pol.policyname, pol.tablename);
        END IF;
    END LOOP;
END
$$;

-- 3. Revoke ONLY exact grants introduced by aetherspace_digest_worker_role.sql
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'aetherspace_digest_worker') THEN
        REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLE public.notifications_emaildigestitem FROM aetherspace_digest_worker;
        REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLE public.notifications_emaildigestrun FROM aetherspace_digest_worker;

        REVOKE SELECT (id, event_type, status, sent_at, idempotency_key)
            ON TABLE public.notifications_emaildeliverylog FROM aetherspace_digest_worker;
        REVOKE INSERT (id, recipient_email, event_type, subject, idempotency_key, status, error_message, sent_at)
            ON TABLE public.notifications_emaildeliverylog FROM aetherspace_digest_worker;

        REVOKE SELECT (id, email, full_name, first_name, last_name, timezone, is_active, approval_status, role, is_superuser)
            ON TABLE public.accounts_user FROM aetherspace_digest_worker;
        REVOKE SELECT (id, user_id, preferences) ON TABLE public.accounts_userprofile FROM aetherspace_digest_worker;
        REVOKE SELECT (id, name, slug, owner_id) ON TABLE public.workspaces_workspace FROM aetherspace_digest_worker;
        REVOKE SELECT (id, workspace_id, user_id, role, status) ON TABLE public.workspaces_workspacemembership FROM aetherspace_digest_worker;
        REVOKE SELECT (id, workspace_id) ON TABLE public.tasks_task FROM aetherspace_digest_worker;
        REVOKE SELECT (id, task_id) ON TABLE public.tasks_codereviewrequest FROM aetherspace_digest_worker;
        REVOKE SELECT (id, workspace_id) ON TABLE public.bugs_bug FROM aetherspace_digest_worker;
        REVOKE SELECT (id, workspace_id, is_private) ON TABLE public.chat_channel FROM aetherspace_digest_worker;
        REVOKE SELECT (id, channel_id, user_id) ON TABLE public.chat_channelmembership FROM aetherspace_digest_worker;
        REVOKE SELECT (id, participant1_id, participant2_id) ON TABLE public.chat_directmessageconversation FROM aetherspace_digest_worker;

        REVOKE USAGE ON SCHEMA public FROM aetherspace_digest_worker;

        DROP ROLE aetherspace_digest_worker;
    END IF;
END
$$;

COMMIT;

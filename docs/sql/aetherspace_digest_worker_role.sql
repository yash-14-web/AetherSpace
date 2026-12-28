-- =============================================================================
-- AetherSpace — Phase 1D Least-Privilege Email Digest Worker Role (Reviewed)
-- File: docs/sql/aetherspace_digest_worker_role.sql
-- STATUS: REVIEW ONLY — DO NOT EXECUTE AGAINST SUPABASE WITHOUT OWNER APPROVAL
-- =============================================================================
--
-- Security Design:
--   * Fails loudly if role `aetherspace_digest_worker` already exists (never reuses).
--   * Fails loudly if any target RLS policy name already exists (never overwrites).
--   * Uses NOLOGIN with NO plaintext password in tracked SQL.
--   * Bounded transaction-local lock_timeout ('5s') and statement_timeout ('30s').
--   * ZERO UPDATE/INSERT/DELETE on accounts_user (uses pg_try_advisory_xact_lock).
--   * Column-level SELECT on notifications_emaildeliverylog hides recipient_email,
--     subject, and error_message from reads while preserving quota counting.
--   * RLS INSERT WITH CHECK (event_type = 'EMAIL_DIGEST') restricts inserts.
--   * NOTE on accounts_userprofile: PostgreSQL JSONB cannot isolate sub-keys via
--     column grants; read-only SELECT (id, user_id, preferences) is the minimal
--     working grant required to read email_frequency/day/time/category toggles.
--
-- Secure Separate Provisioning Procedure (run privately AFTER this script):
--   1. Connect via psql as DB admin over TLS (?sslmode=require).
--   2. Set password interactively (never written to SQL files or shell history):
--        \password aetherspace_digest_worker
--   3. Enable login:
--        ALTER ROLE aetherspace_digest_worker WITH LOGIN;
--   (Or in Supabase SQL Editor, generate a random password outside Git and run
--    ALTER ROLE with LOGIN; immediately clear the editor tab afterward.)

BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';

-- 1. Fail safely if role already exists (do NOT silently reuse)
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'aetherspace_digest_worker') THEN
        RAISE EXCEPTION 'ABORT: Role "aetherspace_digest_worker" already exists. Refusing to reuse or overwrite.';
    END IF;
END
$$;

-- 2. Fail safely if any target policy name already exists (do NOT silently replace)
DO $$
DECLARE
    pol record;
BEGIN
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
        ) THEN
            RAISE EXCEPTION 'ABORT: Policy "%.%" already exists on public.% — refusing to overwrite.',
                pol.tablename, pol.policyname, pol.tablename;
        END IF;
    END LOOP;
END
$$;

-- 3. Create role as NOLOGIN (no plaintext password in tracked SQL)
CREATE ROLE aetherspace_digest_worker
    WITH NOLOGIN
    NOSUPERUSER
    NOCREATEDB
    NOCREATEROLE
    NOREPLICATION
    NOBYPASSRLS
    NOINHERIT
    CONNECTION LIMIT 5;

ALTER ROLE aetherspace_digest_worker SET statement_timeout = '30s';
ALTER ROLE aetherspace_digest_worker SET idle_in_transaction_session_timeout = '30s';

-- 4. Base schema usage only (no CREATE / DDL)
GRANT USAGE ON SCHEMA public TO aetherspace_digest_worker;

-- 5. Digest queue & run ledger (CRUD needed for claiming, retries, and retention cleanup)
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.notifications_emaildigestitem TO aetherspace_digest_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.notifications_emaildigestrun TO aetherspace_digest_worker;

-- 6. Delivery audit log (minimized append-only):
--    * SELECT omits recipient_email, subject, error_message (only fields needed
--      for quota counting and idempotency_key crash recovery).
--    * INSERT restricted by RLS WITH CHECK (event_type = 'EMAIL_DIGEST').
GRANT SELECT (id, event_type, status, sent_at, idempotency_key)
    ON TABLE public.notifications_emaildeliverylog TO aetherspace_digest_worker;
GRANT INSERT (id, recipient_email, event_type, subject, idempotency_key, status, error_message, sent_at)
    ON TABLE public.notifications_emaildeliverylog TO aetherspace_digest_worker;

-- 7. accounts_user: strictly READ-ONLY minimal column SELECT (excludes password, last_login, etc.)
--    ZERO UPDATE privilege needed because _claim_next_recipient_batch() uses
--    transaction-scoped PostgreSQL advisory locks (pg_try_advisory_xact_lock).
GRANT SELECT (id, email, full_name, first_name, last_name, timezone, is_active, approval_status, role, is_superuser)
    ON TABLE public.accounts_user TO aetherspace_digest_worker;

-- 8. Read-only lookup tables for preference & permission revalidation (minimal columns only)
GRANT SELECT (id, user_id, preferences) ON TABLE public.accounts_userprofile TO aetherspace_digest_worker;
GRANT SELECT (id, name, slug, owner_id) ON TABLE public.workspaces_workspace TO aetherspace_digest_worker;
GRANT SELECT (id, workspace_id, user_id, role, status) ON TABLE public.workspaces_workspacemembership TO aetherspace_digest_worker;
GRANT SELECT (id, workspace_id) ON TABLE public.tasks_task TO aetherspace_digest_worker;
GRANT SELECT (id, task_id) ON TABLE public.tasks_codereviewrequest TO aetherspace_digest_worker;
GRANT SELECT (id, workspace_id) ON TABLE public.bugs_bug TO aetherspace_digest_worker;
GRANT SELECT (id, workspace_id, is_private) ON TABLE public.chat_channel TO aetherspace_digest_worker;
GRANT SELECT (id, channel_id, user_id) ON TABLE public.chat_channelmembership TO aetherspace_digest_worker;
GRANT SELECT (id, participant1_id, participant2_id) ON TABLE public.chat_directmessageconversation TO aetherspace_digest_worker;

-- 9. Targeted RLS policies (required because NOBYPASSRLS is enforced)
-- Ensure RLS is active on notifications_emaildeliverylog so WITH CHECK is enforced
ALTER TABLE public.notifications_emaildeliverylog ENABLE ROW LEVEL SECURITY;

CREATE POLICY digest_worker_rw_items ON public.notifications_emaildigestitem
    FOR ALL TO aetherspace_digest_worker
    USING (true) WITH CHECK (true);

CREATE POLICY digest_worker_rw_runs ON public.notifications_emaildigestrun
    FOR ALL TO aetherspace_digest_worker
    USING (true) WITH CHECK (true);

CREATE POLICY digest_worker_sel_deliverylog ON public.notifications_emaildeliverylog
    FOR SELECT TO aetherspace_digest_worker
    USING (true);

CREATE POLICY digest_worker_ins_deliverylog ON public.notifications_emaildeliverylog
    FOR INSERT TO aetherspace_digest_worker
    WITH CHECK (event_type = 'EMAIL_DIGEST');

CREATE POLICY digest_worker_sel_user ON public.accounts_user
    FOR SELECT TO aetherspace_digest_worker
    USING (true);

CREATE POLICY digest_worker_sel_userprofile ON public.accounts_userprofile
    FOR SELECT TO aetherspace_digest_worker USING (true);

CREATE POLICY digest_worker_sel_workspace ON public.workspaces_workspace
    FOR SELECT TO aetherspace_digest_worker USING (true);

CREATE POLICY digest_worker_sel_wsmembership ON public.workspaces_workspacemembership
    FOR SELECT TO aetherspace_digest_worker USING (true);

CREATE POLICY digest_worker_sel_task ON public.tasks_task
    FOR SELECT TO aetherspace_digest_worker USING (true);

CREATE POLICY digest_worker_sel_cr ON public.tasks_codereviewrequest
    FOR SELECT TO aetherspace_digest_worker USING (true);

CREATE POLICY digest_worker_sel_bug ON public.bugs_bug
    FOR SELECT TO aetherspace_digest_worker USING (true);

CREATE POLICY digest_worker_sel_channel ON public.chat_channel
    FOR SELECT TO aetherspace_digest_worker USING (true);

CREATE POLICY digest_worker_sel_channel_mem ON public.chat_channelmembership
    FOR SELECT TO aetherspace_digest_worker USING (true);

CREATE POLICY digest_worker_sel_dm ON public.chat_directmessageconversation
    FOR SELECT TO aetherspace_digest_worker USING (true);

COMMIT;

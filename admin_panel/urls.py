from django.urls import path
from . import views

app_name = 'admin_panel'

urlpatterns = [
    # 1. Dashboard / System Overview (Screens 04, 67)
    path('', views.admin_dashboard, name='dashboard'),
    path('system/', views.system_overview, name='system_overview'),

    # 2. User Management & Details (Screens 59, 60)
    path('users/', views.user_list, name='user_list'),
    path('users/<uuid:user_id>/', views.user_details, name='user_details'),
    path('users/<uuid:user_id>/status/', views.toggle_user_status, name='toggle_user_status'),
    path('users/<uuid:user_id>/role/', views.update_user_role, name='update_user_role'),
    path('users/<uuid:user_id>/approve/', views.approve_user, name='approve_user'),
    path('users/<uuid:user_id>/reject/', views.reject_user, name='reject_user'),
    path('users/<uuid:user_id>/internal-docs/', views.toggle_internal_docs_access, name='toggle_internal_docs_access'),

    # 3. Roles & Permissions (Screen 61)
    path('roles/', views.roles_permissions, name='roles_permissions'),

    # 4. Invitations (Screen 62)
    path('invitations/', views.invitations_list, name='invitations_list'),
    path('invitations/<uuid:invite_id>/resend/', views.resend_invitation, name='resend_invitation'),
    path('invitations/<uuid:invite_id>/revoke/', views.revoke_invitation, name='revoke_invitation'),

    # 5. Workspace Management (Screen 63)
    path('workspaces/', views.workspace_list, name='workspace_list'),
    path('workspaces/<slug:slug>/', views.workspace_details, name='workspace_details'),
    path('workspaces/<slug:slug>/status/', views.toggle_workspace_status, name='toggle_workspace_status'),
    path('workspaces/<slug:slug>/quota/', views.update_workspace_quota, name='update_workspace_quota'),

    # 6. Workspace Requests (Screen 64)
    path('requests/', views.workspace_requests, name='workspace_requests'),
    path('requests/<uuid:request_id>/decision/', views.decide_workspace_request, name='decide_workspace_request'),

    # 7. Member Management (Screen 65)
    path('members/', views.member_management, name='member_management'),
    path('members/<uuid:membership_id>/revoke/', views.revoke_workspace_membership, name='revoke_workspace_membership'),

    # 8. Audit Logs (Screen 66)
    path('audit-logs/', views.audit_logs, name='audit_logs'),

    # 9. Integrations (Screen 68)
    path('integrations/', views.integrations, name='integrations'),
    path('integrations/brevo/refresh/', views.refresh_brevo_stats, name='refresh_brevo_stats'),
    path('integrations/<str:key>/test/', views.test_integration, name='test_integration'),

    # 10. Storage & Files — Real Sync (Screen 69)
    path('storage/', views.storage_files, name='storage_files'),
    path('storage/sync/', views.storage_sync_audit, name='storage_sync_audit'),
    path('storage/purge/<uuid:file_id>/', views.purge_file, name='purge_file'),

    # 11. Security (Screen 70)
    path('security/', views.security_overview, name='security_overview'),

    # 12. Backup & Restore (Screen 71)
    path('backup/', views.backup_restore, name='backup_restore'),
    path('backup/export/', views.export_data, name='export_data'),
    path('backup/workspace/export/', views.export_workspace_backup, name='export_workspace_backup'),
    path('backup/workspace/preview/', views.preview_backup_restore, name='preview_backup_restore'),
    path('backup/workspace/confirm/', views.confirm_backup_restore, name='confirm_backup_restore'),

    # 13. Activity Monitor (Screen 72)
    path('activity/', views.activity_monitor, name='activity_monitor'),

    # 14. Performance (Screen 73)
    path('performance/', views.performance_overview, name='performance_overview'),

    # 15. Alerts (Screen 74)
    path('alerts/', views.alerts_list, name='alerts_list'),
    path('alerts/sync/', views.sync_alerts, name='sync_alerts'),
    path('alerts/<uuid:alert_id>/resolve/', views.resolve_alert, name='resolve_alert'),

    # 16. Module & Feature Status Management
    path('modules/', views.module_status_list, name='module_status_list'),
    path('modules/<str:module_key>/update/', views.update_module_status, name='update_module_status'),

    # Search-First People Search API
    path('api/people-search/', views.api_people_search, name='api_people_search'),

    # 17. Email System Previews (Phase B Developer & Admin QA)
    path('emails/preview/', views.email_preview_index, name='email_preview_index'),
    path('emails/preview/<str:template_key>/', views.email_preview_detail, name='email_preview_detail'),
    path('emails/preview/<str:template_key>/render/', views.email_preview_render, name='email_preview_render'),

    # 18. Internal Engineering Documentation (Admin-Only HTML Viewer)
    path('docs/', views.internal_docs_index, name='internal_docs_index'),
    path('docs/<path:doc_path>/', views.internal_docs_detail, name='internal_docs_detail'),

    # 19. Platform Support Requests Triage
    path('support/', views.support_requests_list, name='support_requests'),
    path('support/<str:ticket_code>/', views.support_request_detail, name='support_request_detail'),

    # 20. Meet Service Governance & Analytics (ASP-PROP-MEET-001)
    path('meet-governance/', views.meet_governance_dashboard, name='meet_governance'),
    path('meet-governance/restrict/', views.meet_governance_restrict, name='meet_governance_restrict'),
    path('meet-governance/restore/<uuid:restriction_id>/', views.meet_governance_restore, name='meet_governance_restore'),
    path('meet-governance/violations/<uuid:violation_id>/decide/', views.meet_governance_violation_decide, name='meet_governance_violation_decide'),
    path('meet-governance/appeals/<uuid:appeal_id>/decide/', views.meet_governance_appeal_decide, name='meet_governance_appeal_decide'),
]


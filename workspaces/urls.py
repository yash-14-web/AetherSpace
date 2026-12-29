from django.urls import path
from . import views

app_name = 'workspaces'

urlpatterns = [
    path('', views.dashboard_router, name='dashboard_router'),
    path('dashboard/', views.dashboard_router, name='dashboard'),
    path('master/', views.master_dashboard, name='master_dashboard'),
    path('create/', views.create_workspace, name='create'),
    path('join/<str:token>/', views.accept_invitation, name='accept_invitation'),
    path('w/<slug:slug>/', views.workspace_dashboard, name='workspace_dashboard'),
    path('w/<slug:slug>/team/', views.workspace_team, name='team'),
    path('w/<slug:slug>/team/invite/', views.invite_member, name='invite_member'),
    path('w/<slug:slug>/team/direct-add/', views.direct_add_member, name='direct_add_member'),
    path('w/<slug:slug>/team/api/people-search/', views.api_workspace_people_search, name='api_workspace_people_search'),
    path('w/<slug:slug>/api/members-search/', views.api_workspace_members_search, name='api_workspace_members_search'),
    path('w/<slug:slug>/api/mentions/', views.api_workspace_mentions, name='api_workspace_mentions'),
    path('w/<slug:slug>/team/members/<uuid:member_id>/role/', views.update_member_role, name='update_member_role'),
    path('w/<slug:slug>/team/members/<uuid:member_id>/remove/', views.remove_member, name='remove_member'),
    path('w/<slug:slug>/settings/', views.workspace_settings, name='settings'),
    path('w/<slug:slug>/delete/', views.delete_workspace, name='delete'),
    path('w/<slug:slug>/project/', views.workspace_project_details, name='project_details'),
    path('w/<slug:slug>/chat/', views.workspace_chat, name='workspace_chat'),
    path('w/<slug:slug>/modules/', views.workspace_modules_view, name='modules'),
    path('w/<slug:slug>/modules/create/', views.workspace_module_create, name='module_create'),
    path('w/<slug:slug>/modules/<uuid:module_id>/edit/', views.workspace_module_edit, name='module_edit'),
    path('w/<slug:slug>/modules/<uuid:module_id>/delete/', views.workspace_module_delete, name='module_delete'),
    path('w/<slug:slug>/support/', views.workspace_support_list, name='support_requests'),
    path('w/<slug:slug>/support/<str:ticket_code>/', views.workspace_support_detail, name='support_request_detail'),
    path('w/<slug:slug>/request-access/', views.request_access, name='request_access'),
    path('access-request/submit/', views.submit_access_request, name='submit_access_request'),
    path('access-request/<uuid:request_id>/evidence/', views.access_request_evidence_view, name='access_request_evidence'),
]

from django.urls import path
from . import views

app_name = 'meetings'

urlpatterns = [
    # Global entry routers
    path('', views.meet_router, name='meet_router'),
    path('appeal/', views.meeting_appeal_submit_view, name='meeting_appeal_submit'),
    path('join/', views.meeting_join_global_view, name='meeting_join_global'),
    path('room/<str:meeting_code>/', views.meeting_room_global_view, name='meeting_room_global'),

    # Workspace scoped views
    path('w/<slug:slug>/', views.meet_hub_view, name='meet_hub'),
    path('w/<slug:slug>/start/', views.meeting_start_view, name='meeting_start'),
    path('w/<slug:slug>/chat-call/', views.meeting_chat_call_view, name='meeting_chat_call'),
    path('w/<slug:slug>/chat-call/<str:target_type>/<str:target_id>/<str:call_mode>/', views.meeting_chat_call_view, name='meeting_chat_call_routed'),
    path('w/<slug:slug>/join/', views.meeting_join_view, name='meeting_join'),
    path('w/<slug:slug>/schedule/', views.meeting_schedule_view, name='meeting_schedule'),
    path('w/<slug:slug>/history/', views.meeting_history_view, name='meeting_history'),
    path('w/<slug:slug>/room/<str:meeting_code>/', views.meeting_room_view, name='meeting_room'),
    path('w/<slug:slug>/<str:meeting_code>/', views.meeting_detail_view, name='meeting_detail'),
    path('w/<slug:slug>/<str:meeting_code>/edit/', views.meeting_edit_view, name='meeting_edit'),
    path('w/<slug:slug>/<str:meeting_code>/cancel/', views.meeting_cancel_view, name='meeting_cancel'),
    path('w/<slug:slug>/<str:meeting_code>/reopen/', views.meeting_reopen_view, name='meeting_reopen'),
    path('w/<slug:slug>/<str:meeting_code>/rsvp/', views.meeting_rsvp_view, name='meeting_rsvp'),

    # Real-time room session APIs
    path('w/<slug:slug>/<str:meeting_code>/api/ping/', views.meeting_ping_api, name='meeting_ping_api'),
    path('w/<slug:slug>/<str:meeting_code>/api/end/', views.meeting_end_api, name='meeting_end_api'),
    path('w/<slug:slug>/<str:meeting_code>/api/remove-participant/', views.meeting_remove_participant_api, name='meeting_remove_participant_api'),
    path('w/<slug:slug>/<str:meeting_code>/api/remove-participant/<uuid:user_id>/', views.meeting_remove_participant_api, name='meeting_remove_participant_api_param'),

    # Meet Hub M1 — Global Call Session APIs
    path('w/<slug:slug>/api/calls/initiate/', views.call_initiate_api, name='call_initiate_api'),
    path('w/<slug:slug>/api/calls/<uuid:call_id>/accept/', views.call_accept_api, name='call_accept_api'),
    path('w/<slug:slug>/api/calls/<uuid:call_id>/decline/', views.call_decline_api, name='call_decline_api'),
    path('w/<slug:slug>/api/calls/<uuid:call_id>/cancel/', views.call_cancel_api, name='call_cancel_api'),
    path('w/<slug:slug>/api/calls/<uuid:call_id>/status/', views.call_status_api, name='call_status_api'),
]

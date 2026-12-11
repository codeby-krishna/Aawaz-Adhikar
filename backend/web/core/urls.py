from django.urls import path

from . import views

urlpatterns = [
    path('', views.home, name='home'),

    # Complaint System
    path(
        'complaint/',
        views.submit_complaint,
        name='submit_complaint'
    ),
    path(
        'track-complaint/',
        views.track_complaint,
        name='track_complaint'
    ),
    path(
        'my-complaints/',
        views.my_complaints,
        name='my_complaints'
    ),
    path(
        'my-complaints/read-notifications/',
        views.mark_notifications_read,
        name='mark_notifications_read'
    ),
    path(
        'feedback/<uuid:tracking_id>/',
        views.submit_feedback,
        name='submit_feedback'
    ),

    # Admin Dashboard
    path(
        'admin-dashboard/',
        views.admin_dashboard,
        name='admin_dashboard'
    ),
    path(
        'admin-dashboard/export/',
        views.export_complaints_csv,
        name='export_complaints_csv'
    ),
    path(
        'admin-dashboard/analytics/',
        views.analytics_overview,
        name='analytics_overview'
    ),
    path(
        'admin-dashboard/analytics/report/',
        views.export_analytics_report,
        name='export_analytics_report'
    ),
    path(
        'admin-dashboard/live/',
        views.live_dashboard_stats,
        name='live_dashboard_stats'
    ),
    path(
        'assign-department/<int:complaint_id>/',
        views.assign_department,
        name='assign_department'
    ),
    path(
        'assign-officer/<int:complaint_id>/',
        views.assign_officer,
        name='assign_officer'
    ),
    path(
        'reanalyze/<int:complaint_id>/',
        views.reanalyze_complaint,
        name='reanalyze_complaint'
    ),
    path(
        'bulk-update/',
        views.bulk_update_complaints,
        name='bulk_update_complaints'
    ),
    path(
        'update-status/<int:complaint_id>/',
        views.update_complaint_status,
        name='update_complaint_status'
    ),

    # AI Legal Assistant
    path(
        'legal-assistant/',
        views.legal_assistant,
        name='legal_assistant'
    ),
    path(
        'legal-assistant/chat/',
        views.assistant_chat,
        name='assistant_chat'
    ),
    path(
        'legal-assistant/reset/',
        views.assistant_reset,
        name='assistant_reset'
    ),

    # Citizen Authentication
    path(
        'citizen/register/',
        views.citizen_register,
        name='citizen_register'
    ),
    path(
        'citizen/login/',
        views.citizen_login,
        name='citizen_login'
    ),
    path(
        'citizen/logout/',
        views.citizen_logout,
        name='citizen_logout'
    ),

    # Emergency Contacts
    path(
        'emergency-contacts/',
        views.emergency_contacts,
        name='emergency_contacts'
    ),

    path(
        'delete-emergency-contact/<int:contact_id>/',
        views.delete_emergency_contact,
        name='delete_emergency_contact'
    ),

    # Live Location Sharing
    path(
        'live-location/start/',
        views.start_live_location,
        name='start_live_location'
    ),
    path(
        'live-location/update/<uuid:token>/',
        views.update_live_location,
        name='update_live_location'
    ),
    path(
        'live-location/stop/<int:location_id>/',
        views.stop_live_location,
        name='stop_live_location'
    ),
    path(
        'live-location/view/<uuid:token>/',
        views.view_live_location,
        name='view_live_location'
    ),
]

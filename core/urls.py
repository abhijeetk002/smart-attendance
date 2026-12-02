from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("seed-demo/", views.seed_demo_view, name="seed_demo"),

    # Self-service Password Reset
    path(
        "password-reset/",
        auth_views.PasswordResetView.as_view(template_name="registration/password_reset_form.html"),
        name="password_reset",
    ),
    path(
        "password-reset/done/",
        auth_views.PasswordResetDoneView.as_view(template_name="registration/password_reset_done.html"),
        name="password_reset_done",
    ),
    path(
        "reset/<uidb64>/<token>/",
        auth_views.PasswordResetConfirmView.as_view(template_name="registration/password_reset_confirm.html"),
        name="password_reset_confirm",
    ),
    path(
        "reset/done/",
        auth_views.PasswordResetCompleteView.as_view(template_name="registration/password_reset_complete.html"),
        name="password_reset_complete",
    ),

    # Admin Control Center
    path("dashboard/admin/", views.admin_dashboard, name="admin_dashboard"),
    path("dashboard/admin/users/import/", views.admin_users_import, name="admin_users_import"),
    path("dashboard/admin/users/<int:user_id>/edit/", views.admin_user_edit, name="admin_user_edit"),
    path("dashboard/admin/users/<int:user_id>/toggle/", views.admin_user_toggle, name="admin_user_toggle"),
    path("dashboard/admin/users/<int:user_id>/delete/", views.admin_user_delete, name="admin_user_delete"),
    path("dashboard/admin/courses/", views.admin_courses, name="admin_courses"),
    path("dashboard/admin/courses/<int:course_id>/", views.admin_course_detail, name="admin_course_detail"),
    path("dashboard/admin/courses/<int:course_id>/delete/", views.admin_course_delete, name="admin_course_delete"),
    path("dashboard/admin/sessions/", views.admin_sessions, name="admin_sessions"),
    path("dashboard/admin/sessions/<int:session_id>/delete/", views.admin_session_delete, name="admin_session_delete"),
    path("dashboard/admin/leaves/", views.admin_leaves, name="admin_leaves"),
    path("dashboard/admin/settings/", views.admin_settings_audit, name="admin_settings_audit"),

    # Teacher Portal
    path("dashboard/teacher/", views.teacher_dashboard, name="teacher_dashboard"),
    path("dashboard/teacher/history/", views.teacher_history, name="teacher_history"),
    path("dashboard/teacher/leaves/", views.teacher_leaves, name="teacher_leaves"),
    path("dashboard/teacher/audit/", views.teacher_audit, name="teacher_audit"),

    # Shared Session / Leave Actions
    path("sessions/<int:session_id>/", views.session_detail, name="session_detail"),
    path("sessions/<int:session_id>/end/", views.session_end, name="session_end"),
    path("sessions/<int:session_id>/export/", views.session_export, name="session_export"),
    path("leaves/<int:leave_id>/decide/", views.leave_decide, name="leave_decide"),

    # Student Portal
    path("dashboard/student/", views.student_dashboard, name="student_dashboard"),
    path("dashboard/student/attendance/", views.student_attendance, name="student_attendance"),
    path("dashboard/student/leave/", views.student_leave, name="student_leave"),

    # Live AJAX endpoints (QR refresh, live attendance poll, GPS check-in)
    path("api/session/<int:session_id>/refresh/", views.api_session_refresh, name="api_session_refresh"),
    path("api/session/<int:session_id>/attendance/", views.api_session_attendance, name="api_session_attendance"),
    path("api/attendance/mark/", views.api_attendance_mark, name="api_attendance_mark"),

    # PWA offline fallback page
    path("offline/", views.offline_view, name="offline"),
]

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import Attendance, AuditLog, ClassSession, LeaveRequest, SystemSetting, User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    ordering = ["id"]
    list_display = ["email", "full_name", "role", "identifier", "department", "is_active"]
    list_filter = ["role", "is_active", "department"]
    search_fields = ["email", "full_name", "identifier", "department"]

    fieldsets = (
        (None, {"fields": ("email", "password")}),
        ("Profile", {"fields": ("full_name", "role", "identifier", "department")}),
        ("Permissions", {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")}),
        ("Dates", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": ("email", "full_name", "role", "identifier", "department", "password1", "password2"),
            },
        ),
    )


@admin.register(ClassSession)
class ClassSessionAdmin(admin.ModelAdmin):
    list_display = ["id", "subject", "teacher", "is_active", "created_at", "ended_at"]
    list_filter = ["is_active", "subject"]
    search_fields = ["subject", "teacher__full_name", "teacher__email"]


@admin.register(Attendance)
class AttendanceAdmin(admin.ModelAdmin):
    list_display = ["session", "student", "distance_m", "marked_at"]
    list_filter = ["session__subject"]
    search_fields = ["student__full_name", "student__email", "session__subject"]


@admin.register(LeaveRequest)
class LeaveRequestAdmin(admin.ModelAdmin):
    list_display = ["student", "subject", "from_date", "to_date", "status", "decided_by"]
    list_filter = ["status", "subject"]
    search_fields = ["student__full_name", "subject", "reason"]


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ["student_name", "subject", "success", "reason", "distance_m", "created_at"]
    list_filter = ["success", "reason"]
    search_fields = ["student_name", "student_email", "subject"]


@admin.register(SystemSetting)
class SystemSettingAdmin(admin.ModelAdmin):
    list_display = ["max_distance_m", "qr_ttl_seconds"]

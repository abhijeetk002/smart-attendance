import csv
import hashlib
import io
import json
import math
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.http import Http404, HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .decorators import role_required
from .forms import (
    AdminUserCreateForm,
    AdminUserEditForm,
    BulkUserImportForm,
    CourseForm,
    LeaveApplyForm,
    LoginForm,
    SessionStartForm,
    SystemSettingForm,
)
from .models import Attendance, AuditLog, ClassSession, Course, LeaveRequest, SystemSetting, User
from .security import (
    get_client_ip,
    is_rate_limited,
    record_failed_attempt,
    record_security_audit,
    reset_rate_limit,
)
from .sheets import (
    build_session_sheet_data,
    build_sheet_filename,
    render_csv_bytes,
    render_xlsx_bytes,
)
from .utils import QR_GRACE_SECONDS, haversine_m, new_qr_token, seed_demo_data


def _redirect_by_role(user: User):
    if user.role == User.ROLE_ADMIN:
        return redirect("admin_dashboard")
    if user.role == User.ROLE_TEACHER:
        return redirect("teacher_dashboard")
    return redirect("student_dashboard")


def home(request):
    if not request.user.is_authenticated:
        return redirect("login")
    return _redirect_by_role(request.user)


# =====================================================================
#  AUTH VIEWS
# =====================================================================
def login_view(request):
    if request.user.is_authenticated:
        return _redirect_by_role(request.user)

    ip = get_client_ip(request)
    form = LoginForm(request.POST or None)

    if request.method == "POST" and form.is_valid():
        email = form.cleaned_data["email"].strip().lower()
        password = form.cleaned_data["password"]

        # 1. Check brute force rate limits without locking out shared campus Wi-Fi IPs:
        #    5 attempts / 5 min per account or (IP + account), 100 / 5 min per IP.
        ip_blocked, ip_wait = is_rate_limited(f"login_fail_ip:{ip}", limit=100, window_seconds=300)
        pair_blocked, pair_wait = is_rate_limited(f"login_fail_ip_email:{ip}:{email}", limit=5, window_seconds=300)
        email_blocked, email_wait = is_rate_limited(f"login_fail_email:{email}", limit=5, window_seconds=300)

        if ip_blocked or pair_blocked or email_blocked:
            wait_sec = max(ip_wait, pair_wait, email_wait)
            record_security_audit(
                request,
                reason="login_rate_limited",
                subject=f"Rate-limit blocked for {email}",
                success=False,
            )
            messages.error(request, f"Too many failed login attempts. Please wait {wait_sec} seconds before trying again.")
            return render(request, "core/login.html", {"form": form})

        existing = User.objects.filter(email=email).first()
        if existing and not existing.is_active:
            record_security_audit(
                request,
                reason="login_suspended_account",
                student=existing,
                success=False,
            )
            messages.error(request, "Your account is suspended. Contact the administrator.")
        else:
            user = authenticate(request, username=email, password=password)
            if user is not None:
                # Reset per-email rate limits upon valid credentials
                reset_rate_limit(f"login_fail_ip_email:{ip}:{email}")
                reset_rate_limit(f"login_fail_email:{email}")
                login(request, user)
                return _redirect_by_role(user)

            # Record failed login attempt
            record_failed_attempt(f"login_fail_ip:{ip}", window_seconds=300)
            record_failed_attempt(f"login_fail_ip_email:{ip}:{email}", window_seconds=300)
            record_failed_attempt(f"login_fail_email:{email}", window_seconds=300)
            record_security_audit(
                request,
                reason="login_invalid_credentials",
                student=existing,
                subject=f"Failed login for {email}",
                success=False,
            )
            messages.error(request, "Invalid email or password.")

    return render(request, "core/login.html", {"form": form})


@require_POST
def logout_view(request):
    logout(request)
    messages.info(request, "You have been logged out.")
    return redirect("login")


@require_POST
def seed_demo_view(request):
    # Security: Disable unauthorized demo seeding in production
    if not settings.DEBUG and not (request.user.is_authenticated and request.user.role == User.ROLE_ADMIN):
        return JsonResponse({"detail": "Demo seeding is disabled in production environments."}, status=403)
    created = seed_demo_data()
    if created:
        messages.success(request, f"Created demo accounts: {', '.join(created)}")
    else:
        messages.info(request, "All demo accounts are already ready.")
    return redirect("login")


# =====================================================================
#  ADMIN CONTROL CENTER (Create & Handle Students & Teachers First)
# =====================================================================
def _admin_stats_context():
    return {
        "stat_students": User.objects.filter(role=User.ROLE_STUDENT).count(),
        "stat_teachers": User.objects.filter(role=User.ROLE_TEACHER).count(),
        "stat_admins": User.objects.filter(role=User.ROLE_ADMIN).count(),
        "stat_courses": Course.objects.filter(is_active=True).count(),
        "stat_live_sessions": ClassSession.objects.filter(is_active=True).count(),
        "stat_attendance": Attendance.objects.count(),
        "stat_pending_leaves": LeaveRequest.objects.filter(status=LeaveRequest.STATUS_PENDING).count(),
        "stat_failed_logs": AuditLog.objects.filter(success=False).count(),
    }


@role_required(User.ROLE_ADMIN)
def admin_dashboard(request):
    create_form = AdminUserCreateForm(request.POST or None)
    if request.method == "POST" and create_form.is_valid():
        new_user = create_form.save(commit=False)
        new_user.email = create_form.cleaned_data["email"]
        new_user.set_password(create_form.cleaned_data["password"])
        if new_user.role == User.ROLE_ADMIN:
            new_user.is_staff = True
            new_user.is_superuser = True
        new_user.save()
        messages.success(request, f"Created {new_user.get_role_display()} account for {new_user.full_name}.")
        return redirect("admin_dashboard")

    role_filter = request.GET.get("role", "")
    search_q = request.GET.get("q", "").strip()

    users_qs = User.objects.annotate(
        sessions_count=Count("sessions", distinct=True),
        attendance_count=Count("attendances", distinct=True),
    ).order_by("-id")

    if role_filter in {User.ROLE_STUDENT, User.ROLE_TEACHER, User.ROLE_ADMIN}:
        users_qs = users_qs.filter(role=role_filter)
    if search_q:
        users_qs = users_qs.filter(
            Q(full_name__icontains=search_q)
            | Q(email__icontains=search_q)
            | Q(identifier__icontains=search_q)
            | Q(department__icontains=search_q)
        )

    context = {
        **_admin_stats_context(),
        "create_form": create_form,
        "import_form": BulkUserImportForm(),
        "users": users_qs,
        "role_filter": role_filter,
        "search_q": search_q,
    }
    return render(request, "core/admin_dashboard.html", context)


@role_required(User.ROLE_ADMIN)
@require_POST
def admin_users_import(request):
    form = BulkUserImportForm(request.POST, request.FILES)
    if not form.is_valid():
        messages.error(request, "Please upload a valid CSV file.")
        return redirect("admin_dashboard")

    uploaded = form.cleaned_data["csv_file"]
    default_pw = (form.cleaned_data.get("default_password") or "Campus@123").strip()
    if len(default_pw) < 6:
        default_pw = "Campus@123"

    try:
        raw_text = uploaded.read().decode("utf-8-sig")
    except UnicodeDecodeError:
        messages.error(request, "CSV file must be UTF-8 encoded.")
        return redirect("admin_dashboard")

    reader = csv.DictReader(io.StringIO(raw_text))
    if not reader.fieldnames:
        messages.error(request, "CSV file is empty or missing headers.")
        return redirect("admin_dashboard")

    normalized_headers = {h.strip().lower() for h in reader.fieldnames if h}
    if not {"full_name", "email"}.issubset(normalized_headers):
        messages.error(request, "CSV must contain at least 'full_name' and 'email' columns.")
        return redirect("admin_dashboard")

    created_count = 0
    skipped_count = 0
    existing_emails = set(User.objects.values_list("email", flat=True))

    with transaction.atomic():
        for raw_row in reader:
            row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw_row.items()}
            email = row.get("email", "").lower()
            full_name = row.get("full_name", "")
            if not email or "@" not in email or not full_name:
                skipped_count += 1
                continue
            if email in existing_emails:
                skipped_count += 1
                continue

            role_val = row.get("role", User.ROLE_STUDENT).lower()
            if role_val not in {User.ROLE_STUDENT, User.ROLE_TEACHER}:
                role_val = User.ROLE_STUDENT

            pw = row.get("password", "")
            if len(pw) < 6:
                pw = default_pw

            User.objects.create_user(
                email=email,
                password=pw,
                full_name=full_name[:100],
                role=role_val,
                identifier=row.get("identifier", "")[:50],
                department=row.get("department", "")[:100],
            )
            existing_emails.add(email)
            created_count += 1

    messages.success(request, f"Bulk import complete: {created_count} users created, {skipped_count} skipped.")
    return redirect("admin_dashboard")


@role_required(User.ROLE_ADMIN)
def admin_user_edit(request, user_id):
    target = get_object_or_404(User, pk=user_id)
    form = AdminUserEditForm(request.POST or None, instance=target)
    if request.method == "POST" and form.is_valid():
        edited = form.save(commit=False)
        if target.pk == request.user.pk:
            if not edited.is_active:
                messages.error(request, "You cannot suspend your own admin account.")
                return redirect("admin_user_edit", user_id=target.pk)
            if edited.role != User.ROLE_ADMIN:
                messages.error(request, "You cannot remove your own admin role.")
                return redirect("admin_user_edit", user_id=target.pk)

        edited.email = form.cleaned_data["email"]
        is_adm = edited.role == User.ROLE_ADMIN
        edited.is_staff = is_adm
        edited.is_superuser = is_adm
        new_pw = form.cleaned_data.get("new_password")
        if new_pw:
            edited.set_password(new_pw)
        edited.save()
        messages.success(request, f"Updated {edited.full_name}.")
        return redirect("admin_dashboard")

    return render(request, "core/admin_user_edit.html", {"form": form, "target": target})


@role_required(User.ROLE_ADMIN)
@require_POST
def admin_user_toggle(request, user_id):
    target = get_object_or_404(User, pk=user_id)
    if target.pk == request.user.pk:
        messages.error(request, "You cannot suspend your own account.")
    else:
        target.is_active = not target.is_active
        target.save(update_fields=["is_active"])
        state = "activated" if target.is_active else "suspended"
        messages.success(request, f"{target.full_name} has been {state}.")
    return redirect("admin_dashboard")


@role_required(User.ROLE_ADMIN)
@require_POST
def admin_user_delete(request, user_id):
    target = get_object_or_404(User, pk=user_id)
    if target.pk == request.user.pk:
        messages.error(request, "You cannot delete your own account.")
    else:
        name = target.full_name
        target.delete()
        messages.success(request, f"Deleted user {name}.")
    return redirect("admin_dashboard")


@role_required(User.ROLE_ADMIN)
def admin_courses(request):
    form = CourseForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        course = form.save()
        messages.success(request, f"Created course {course.code} - {course.name}.")
        return redirect("admin_course_detail", course_id=course.id)

    courses = Course.objects.annotate(
        teachers_count=Count("teachers", distinct=True),
        students_count=Count("students", distinct=True),
        sessions_count=Count("sessions", distinct=True),
    )
    return render(
        request,
        "core/admin_courses.html",
        {**_admin_stats_context(), "form": form, "courses": courses},
    )


@role_required(User.ROLE_ADMIN)
def admin_course_detail(request, course_id):
    course = get_object_or_404(Course, pk=course_id)
    form = CourseForm(request.POST if request.POST.get("action") == "update_course" else None, instance=course)

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "update_course" and form.is_valid():
            form.save()
            messages.success(request, f"Updated course {course.code}.")
            return redirect("admin_course_detail", course_id=course.id)
        if action == "update_roster":
            teacher_ids = request.POST.getlist("teachers")
            student_ids = request.POST.getlist("students")
            course.teachers.set(User.objects.filter(role__in=[User.ROLE_TEACHER, User.ROLE_ADMIN], pk__in=teacher_ids))
            course.students.set(User.objects.filter(role=User.ROLE_STUDENT, pk__in=student_ids))
            messages.success(request, f"Updated faculty and student roster for {course.code}.")
            return redirect("admin_course_detail", course_id=course.id)
        if action == "enroll_department":
            dept = request.POST.get("department", "").strip()
            qs = User.objects.filter(role=User.ROLE_STUDENT, is_active=True)
            if dept:
                qs = qs.filter(department__iexact=dept)
            count = qs.count()
            course.students.add(*qs)
            messages.success(request, f"Enrolled {count} active students into {course.code}.")
            return redirect("admin_course_detail", course_id=course.id)

    all_teachers = User.objects.filter(role__in=[User.ROLE_TEACHER, User.ROLE_ADMIN], is_active=True).order_by(
        "full_name"
    )
    all_students = User.objects.filter(role=User.ROLE_STUDENT, is_active=True).order_by("department", "identifier", "full_name")
    departments = sorted({s.department.strip() for s in all_students if s.department.strip()})

    return render(
        request,
        "core/admin_course_detail.html",
        {
            **_admin_stats_context(),
            "course": course,
            "form": form,
            "all_teachers": all_teachers,
            "all_students": all_students,
            "enrolled_teacher_ids": set(course.teachers.values_list("id", flat=True)),
            "enrolled_student_ids": set(course.students.values_list("id", flat=True)),
            "departments": departments,
        },
    )


@role_required(User.ROLE_ADMIN)
@require_POST
def admin_course_delete(request, course_id):
    course = get_object_or_404(Course, pk=course_id)
    label = str(course)
    course.delete()
    messages.success(request, f"Deleted course '{label}'.")
    return redirect("admin_courses")


@role_required(User.ROLE_ADMIN)
def admin_sessions(request):
    sessions = (
        ClassSession.objects.select_related("teacher")
        .annotate(attendance_count=Count("attendances"))
        .order_by("-created_at")[:100]
    )
    return render(
        request,
        "core/admin_sessions.html",
        {**_admin_stats_context(), "sessions": sessions, "just_ended": _pop_just_ended_session(request)},
    )


@role_required(User.ROLE_ADMIN)
@require_POST
def admin_session_delete(request, session_id):
    sess = get_object_or_404(ClassSession, pk=session_id)
    subj = sess.subject
    sess.delete()
    messages.success(request, f"Deleted session '{subj}'.")
    return redirect("admin_sessions")


@role_required(User.ROLE_ADMIN)
def admin_leaves(request):
    status_filter = request.GET.get("status", "")
    qs = LeaveRequest.objects.select_related("student", "decided_by")
    if status_filter in {LeaveRequest.STATUS_PENDING, LeaveRequest.STATUS_APPROVED, LeaveRequest.STATUS_REJECTED}:
        qs = qs.filter(status=status_filter)
    return render(
        request,
        "core/admin_leaves.html",
        {**_admin_stats_context(), "leaves": qs[:150], "status_filter": status_filter},
    )


@role_required(User.ROLE_ADMIN)
def admin_settings_audit(request):
    settings_obj = SystemSetting.get_solo()
    form = SystemSettingForm(request.POST or None, instance=settings_obj)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Geofence & QR settings updated.")
        return redirect("admin_settings_audit")

    failed_only = request.GET.get("failed") == "1"
    logs_qs = AuditLog.objects.all()
    if failed_only:
        logs_qs = logs_qs.filter(success=False)

    return render(
        request,
        "core/admin_settings_audit.html",
        {**_admin_stats_context(), "form": form, "logs": logs_qs[:100], "failed_only": failed_only},
    )


# =====================================================================
#  TEACHER PORTAL
# =====================================================================
def _pop_just_ended_session(request):
    """Consume once-only post-end export metadata from the user's session."""
    payload = request.session.pop("just_ended_session", None)
    if not isinstance(payload, dict) or not payload.get("id"):
        return None
    sess = ClassSession.objects.select_related("teacher").filter(pk=payload["id"]).first()
    if not sess:
        return None
    if request.user.role != User.ROLE_ADMIN and sess.teacher_id != request.user.id:
        return None
    fmt = payload.get("format", "xlsx")
    if fmt not in {"xlsx", "csv"}:
        fmt = "xlsx"
    return {
        "session": sess,
        "sheet_data": build_session_sheet_data(sess),
        "auto_download": bool(payload.get("auto_download", True)),
        "format": fmt,
    }


@role_required(User.ROLE_TEACHER, User.ROLE_ADMIN)
def teacher_dashboard(request):
    cfg = SystemSetting.get_solo()
    form = SessionStartForm(request.POST or None, user=request.user)

    if request.method == "POST" and form.is_valid():
        ClassSession.objects.filter(teacher=request.user, is_active=True).update(
            is_active=False, ended_at=timezone.now()
        )
        ClassSession.objects.create(
            course=form.cleaned_data.get("course"),
            subject=form.cleaned_data["subject"].strip(),
            teacher=request.user,
            lat=form.cleaned_data["lat"],
            lon=form.cleaned_data["lon"],
            qr_token=new_qr_token(),
            qr_expires_at=timezone.now() + timedelta(seconds=cfg.qr_ttl_seconds),
            is_active=True,
        )
        messages.success(request, "Live attendance session started.")
        return redirect("teacher_dashboard")

    active_session = ClassSession.objects.filter(teacher=request.user, is_active=True).select_related("course").first()
    expires_in = 0
    if active_session:
        if timezone.now() >= active_session.qr_expires_at:
            active_session.rotate_qr(new_qr_token(), cfg.qr_ttl_seconds)
        expires_in = max(0, int((active_session.qr_expires_at - timezone.now()).total_seconds()))

    return render(
        request,
        "core/teacher_dashboard.html",
        {
            "form": form,
            "active_session": active_session,
            "expires_in": expires_in,
            "ttl_seconds": cfg.qr_ttl_seconds,
            "max_distance_m": cfg.max_distance_m,
            "just_ended": _pop_just_ended_session(request),
        },
    )


@role_required(User.ROLE_TEACHER, User.ROLE_ADMIN)
def teacher_history(request):
    sessions = (
        ClassSession.objects.filter(teacher=request.user)
        .annotate(attendance_count=Count("attendances"))
        .order_by("-created_at")[:50]
    )
    return render(
        request,
        "core/teacher_history.html",
        {"sessions": sessions, "just_ended": _pop_just_ended_session(request)},
    )


@role_required(User.ROLE_TEACHER, User.ROLE_ADMIN)
def teacher_leaves(request):
    status_filter = request.GET.get("status", "")
    qs = LeaveRequest.objects.select_related("student", "decided_by")
    if status_filter in {LeaveRequest.STATUS_PENDING, LeaveRequest.STATUS_APPROVED, LeaveRequest.STATUS_REJECTED}:
        qs = qs.filter(status=status_filter)
    return render(request, "core/teacher_leaves.html", {"leaves": qs[:150], "status_filter": status_filter})


@role_required(User.ROLE_TEACHER, User.ROLE_ADMIN)
def teacher_audit(request):
    failed_only = request.GET.get("failed") == "1"
    if request.user.role == User.ROLE_ADMIN:
        qs = AuditLog.objects.all()
    else:
        qs = AuditLog.objects.filter(session__teacher=request.user)
    if failed_only:
        qs = qs.filter(success=False)
    return render(request, "core/teacher_audit.html", {"logs": qs[:100], "failed_only": failed_only})


@role_required(User.ROLE_TEACHER, User.ROLE_ADMIN)
def session_detail(request, session_id):
    sess = get_object_or_404(ClassSession.objects.select_related("teacher"), pk=session_id)
    if request.user.role != User.ROLE_ADMIN and sess.teacher_id != request.user.id:
        messages.error(request, "Session not found.")
        return redirect("teacher_history")
    attendees = sess.attendances.select_related("student").order_by("-marked_at")
    sheet_data = build_session_sheet_data(sess)
    return render(
        request,
        "core/session_detail.html",
        {
            "sess": sess,
            "attendees": attendees,
            "sheet_data": sheet_data,
            "just_ended": _pop_just_ended_session(request),
        },
    )


@role_required(User.ROLE_TEACHER, User.ROLE_ADMIN)
@require_POST
def session_end(request, session_id):
    sess = get_object_or_404(ClassSession, pk=session_id)
    if request.user.role != User.ROLE_ADMIN and sess.teacher_id != request.user.id:
        messages.error(request, "Session not found.")
        return redirect("home")
    sess.is_active = False
    if not sess.ended_at:
        sess.ended_at = timezone.now()
    sess.save(update_fields=["is_active", "ended_at"])

    export_format = request.POST.get("export_format", "xlsx").lower()
    if export_format not in {"xlsx", "csv"}:
        export_format = "xlsx"
    auto_save = request.POST.get("auto_save", "1") != "0"

    request.session["just_ended_session"] = {
        "id": sess.id,
        "auto_download": auto_save,
        "format": export_format,
    }
    messages.success(request, f"Session '{sess.subject}' ended. Attendance sheet is ready to save.")
    next_url = request.POST.get("next")
    if next_url == "admin_sessions":
        return redirect("admin_sessions")
    if next_url == "teacher_history":
        return redirect("teacher_history")
    if next_url == "session_detail":
        return redirect("session_detail", session_id=sess.id)
    return redirect("teacher_dashboard")


@role_required(User.ROLE_TEACHER, User.ROLE_ADMIN)
def session_export(request, session_id):
    sess = get_object_or_404(ClassSession.objects.select_related("teacher"), pk=session_id)
    if request.user.role != User.ROLE_ADMIN and sess.teacher_id != request.user.id:
        raise Http404("Session not found.")

    fmt = request.GET.get("format", "xlsx").lower()
    if fmt not in {"xlsx", "csv"}:
        return HttpResponseBadRequest("Unsupported sheet format. Use 'xlsx' or 'csv'.")

    data = build_session_sheet_data(sess)
    if fmt == "csv":
        content = render_csv_bytes(data)
        content_type = "text/csv; charset=utf-8"
        filename = build_sheet_filename(sess, "csv")
    else:
        content = render_xlsx_bytes(data)
        content_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        filename = build_sheet_filename(sess, "xlsx")

    response = HttpResponse(content, content_type=content_type)
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["X-Content-Type-Options"] = "nosniff"
    return response


def _teacher_authorized_subjects(user: User) -> set[str]:
    session_subjects = {
        s.strip().lower() for s in ClassSession.objects.filter(teacher=user).values_list("subject", flat=True)
    }
    course_subjects = set()
    for code, name in user.courses_teaching.values_list("code", "name"):
        if code:
            course_subjects.add(code.strip().lower())
        if name:
            course_subjects.add(name.strip().lower())
    return session_subjects | course_subjects


@role_required(User.ROLE_TEACHER, User.ROLE_ADMIN)
@require_POST
def leave_decide(request, leave_id):
    leave = get_object_or_404(LeaveRequest, pk=leave_id)

    # Authorization verification: Teachers may only approve leaves for their own subjects/courses (or 'All')
    if request.user.role == User.ROLE_TEACHER:
        teacher_subjects = _teacher_authorized_subjects(request.user)
        if leave.subject.strip().lower() != "all" and leave.subject.strip().lower() not in teacher_subjects:
            messages.error(request, "You are only authorized to decide leaves for subjects you teach.")
            return redirect("teacher_leaves")

    decision = request.POST.get("status")
    if decision in {LeaveRequest.STATUS_APPROVED, LeaveRequest.STATUS_REJECTED}:
        leave.status = decision
        leave.decided_by = request.user
        leave.decided_at = timezone.now()
        leave.save(update_fields=["status", "decided_by", "decided_at"])
        messages.success(request, f"Leave request {decision}.")
    return redirect("admin_leaves" if request.user.role == User.ROLE_ADMIN else "teacher_leaves")


# =====================================================================
#  STUDENT PORTAL
# =====================================================================
_DEVICE_COOKIE_NAME = "att_device"
_DEVICE_COOKIE_SALT = "att-device-v1"


def _set_device_cookie(response, token: str):
    response.set_signed_cookie(
        _DEVICE_COOKIE_NAME,
        token,
        salt=_DEVICE_COOKIE_SALT,
        max_age=365 * 86400,
        httponly=True,
        samesite="Lax",
        secure=not settings.DEBUG,
    )


@role_required(User.ROLE_STUDENT)
def student_dashboard(request):
    cfg = SystemSetting.get_solo()
    resp = render(request, "core/student_dashboard.html", {"max_distance_m": cfg.max_distance_m})
    if not request.get_signed_cookie(_DEVICE_COOKIE_NAME, default=None, salt=_DEVICE_COOKIE_SALT):
        _set_device_cookie(resp, secrets.token_urlsafe(16))
    return resp


@role_required(User.ROLE_STUDENT)
def student_attendance(request):
    enrolled_courses = list(request.user.courses_enrolled.filter(is_active=True).order_by("code", "name"))
    subjects = []

    if enrolled_courses:
        course_ids = [c.id for c in enrolled_courses]
        totals_by_course = dict(
            ClassSession.objects.filter(course_id__in=course_ids).values_list("course_id").annotate(cnt=Count("id"))
        )
        attended_by_course = dict(
            Attendance.objects.filter(student=request.user, session__course_id__in=course_ids)
            .values_list("session__course_id")
            .annotate(cnt=Count("id"))
        )
        all_total = 0
        all_got = 0
        for c in enrolled_courses:
            total = totals_by_course.get(c.id, 0)
            got = attended_by_course.get(c.id, 0)
            pct = round(got * 100 / total, 1) if total else 0
            subjects.append(
                {
                    "subject": f"{c.code} - {c.name}",
                    "total": total,
                    "attended": got,
                    "percentage": pct,
                    "low": total > 0 and pct < 75,
                }
            )
            all_total += total
            all_got += got
    else:
        totals = dict(ClassSession.objects.values_list("subject").annotate(cnt=Count("id")))
        attended = dict(
            Attendance.objects.filter(student=request.user)
            .values_list("session__subject")
            .annotate(cnt=Count("id"))
        )
        for subject, total in sorted(totals.items()):
            got = attended.get(subject, 0)
            pct = round(got * 100 / total, 1) if total else 0
            subjects.append({"subject": subject, "total": total, "attended": got, "percentage": pct, "low": pct < 75})
        all_total = sum(totals.values())
        all_got = sum(attended.values())

    overall = round(all_got * 100 / all_total, 1) if all_total else 0
    recent = Attendance.objects.filter(student=request.user).select_related("session", "session__teacher", "session__course")[:20]

    return render(
        request,
        "core/student_attendance.html",
        {
            "subjects": subjects,
            "overall": overall,
            "all_total": all_total,
            "all_got": all_got,
            "recent": recent,
        },
    )


@role_required(User.ROLE_STUDENT)
def student_leave(request):
    form = LeaveApplyForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        leave = form.save(commit=False)
        leave.student = request.user
        leave.save()
        messages.success(request, "Leave request submitted.")
        return redirect("student_leave")

    my_leaves = LeaveRequest.objects.filter(student=request.user).select_related("decided_by")
    return render(request, "core/student_leave.html", {"form": form, "my_leaves": my_leaves})


# =====================================================================
#  LIVE JSON ENDPOINTS (QR ROTATION, POLLING, GPS MARKING)
# =====================================================================
@role_required(User.ROLE_TEACHER, User.ROLE_ADMIN)
@require_POST
def api_session_refresh(request, session_id):
    sess = get_object_or_404(ClassSession, pk=session_id)
    if request.user.role != User.ROLE_ADMIN and sess.teacher_id != request.user.id:
        return JsonResponse({"detail": "Session not found"}, status=404)
    if not sess.is_active:
        return JsonResponse({"detail": "Session already ended"}, status=400)

    cfg = SystemSetting.get_solo()
    sess.rotate_qr(new_qr_token(), cfg.qr_ttl_seconds)
    return JsonResponse({"qr_token": sess.qr_token, "expires_in": cfg.qr_ttl_seconds, "ttl": cfg.qr_ttl_seconds})


@role_required(User.ROLE_TEACHER, User.ROLE_ADMIN)
def api_session_attendance(request, session_id):
    sess = get_object_or_404(ClassSession, pk=session_id)
    if request.user.role != User.ROLE_ADMIN and sess.teacher_id != request.user.id:
        return JsonResponse({"detail": "Session not found"}, status=404)
    rows = sess.attendances.select_related("student").order_by("-marked_at")
    return JsonResponse(
        {
            "count": rows.count(),
            "students": [
                {
                    "name": a.student.full_name,
                    "email": a.student.email,
                    "identifier": a.student.identifier,
                    "marked_at": a.marked_at.isoformat(),
                    "distance_m": round(a.distance_m, 1),
                }
                for a in rows
            ],
        }
    )


@role_required(User.ROLE_STUDENT)
@require_POST
def api_attendance_mark(request):
    if not request.user.is_active:
        return JsonResponse({"detail": "Account is suspended."}, status=403)

    # Scan rate limiting: prevent automated scripts from brute-forcing tokens (10 scans / min)
    is_blocked, wait_sec = is_rate_limited(f"att_scan:{request.user.id}", limit=10, window_seconds=60)
    if is_blocked:
        return JsonResponse(
            {"detail": f"Scan rate limit exceeded. Please wait {wait_sec} seconds before trying again."},
            status=429,
        )
    record_failed_attempt(f"att_scan:{request.user.id}", window_seconds=60)

    try:
        payload = json.loads(request.body.decode("utf-8"))
        token = str(payload.get("qr_token", "")).strip()
        lat = float(payload["lat"])
        lon = float(payload["lon"])
        if math.isnan(lat) or math.isnan(lon) or math.isinf(lat) or math.isinf(lon):
            raise ValueError("Coordinates are not valid numbers")
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        return JsonResponse({"detail": "Invalid QR token or GPS coordinates."}, status=400)

    if not token or len(token) > 64 or not (-90.0 <= lat <= 90.0) or not (-180.0 <= lon <= 180.0):
        return JsonResponse({"detail": "Invalid QR token or GPS range."}, status=400)

    cfg = SystemSetting.get_solo()
    now = timezone.now()
    used_prev = False
    sess = ClassSession.objects.select_related("course").filter(qr_token=token).first()
    if not sess:
        sess = ClassSession.objects.select_related("course").filter(prev_qr_token=token).first()
        used_prev = sess is not None

    def reject(code: str, msg: str, session_obj=None, dist=None):
        AuditLog.objects.create(
            student=request.user,
            student_name=request.user.full_name,
            student_email=request.user.email,
            session=session_obj,
            subject=session_obj.subject if session_obj else "",
            success=False,
            reason=code,
            distance_m=round(dist, 1) if dist is not None else None,
            student_lat=lat,
            student_lon=lon,
        )
        return JsonResponse({"detail": msg}, status=400)

    if not sess:
        return reject("invalid_token", "Invalid QR code or token.")
    if not sess.is_active:
        return reject("session_closed", "This session has ended.", sess)
    if used_prev:
        if not sess.prev_qr_expires_at or now > sess.prev_qr_expires_at + timedelta(seconds=QR_GRACE_SECONDS):
            return reject("expired_token", "QR expired. Scan the latest code on the screen.", sess)
    elif now > sess.qr_expires_at + timedelta(seconds=QR_GRACE_SECONDS):
        return reject("expired_token", "QR expired. Scan the latest code on the screen.", sess)

    if sess.course_id and sess.course.students.exists():
        if not sess.course.students.filter(pk=request.user.pk).exists():
            return reject("not_enrolled", f"You are not enrolled in {sess.course.code} ({sess.course.name}).", sess)

    if Attendance.objects.filter(session=sess, student=request.user).exists():
        return reject("already_marked", "You already marked attendance for this session.", sess)

    dev_cookie = request.get_signed_cookie(_DEVICE_COOKIE_NAME, default=None, salt=_DEVICE_COOKIE_SALT)
    issue_cookie = None
    if not dev_cookie:
        dev_cookie = secrets.token_urlsafe(16)
        issue_cookie = dev_cookie
    device_hash = hashlib.sha256(dev_cookie.encode("utf-8")).hexdigest()

    if cfg.enforce_device_lock and not issue_cookie:
        if Attendance.objects.filter(session=sess, device_hash=device_hash).exclude(student=request.user).exists():
            return reject(
                "device_duplicate",
                "This browser/device already marked attendance for another student in this session.",
                sess,
            )

    dist = haversine_m(sess.lat, sess.lon, lat, lon)
    if dist > cfg.max_distance_m:
        return reject(
            "out_of_range",
            f"You are {round(dist)} m from class (limit {cfg.max_distance_m} m). Proxy attempt logged.",
            sess,
            dist,
        )

    try:
        Attendance.objects.create(session=sess, student=request.user, distance_m=dist, device_hash=device_hash)
    except IntegrityError:
        return reject("already_marked", "You already marked attendance for this session.", sess)

    AuditLog.objects.create(
        student=request.user,
        student_name=request.user.full_name,
        student_email=request.user.email,
        session=sess,
        subject=sess.subject,
        success=True,
        reason="ok",
        distance_m=round(dist, 1),
        student_lat=lat,
        student_lon=lon,
    )
    resp = JsonResponse({"message": f"Attendance marked for {sess.subject}", "distance_m": round(dist, 1)})
    if issue_cookie:
        _set_device_cookie(resp, issue_cookie)
    return resp


# ── PWA offline fallback view ─────────────────────────────────────────────────
def offline_view(request):
    return render(request, "offline.html")

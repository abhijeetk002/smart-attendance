import io
import json
import xml.etree.ElementTree as ET
import zipfile

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Attendance, AuditLog, ClassSession, LeaveRequest, SystemSetting, User
from .utils import seed_demo_data


class SmartAttendanceDjangoTests(TestCase):
    def setUp(self):
        cache.clear()
        seed_demo_data()
        self.admin_user = User.objects.create_superuser(
            email="testadmin@secure.com",
            password="adminpassword123",
            full_name="Admin Secure",
            role=User.ROLE_ADMIN,
        )

    def test_demo_accounts_and_admin_panel(self):
        # Login as Admin
        resp = self.client.post(reverse("login"), {"email": "testadmin@secure.com", "password": "adminpassword123"})
        self.assertRedirects(resp, reverse("admin_dashboard"))

        # Admin creates a Teacher and a Student
        resp = self.client.post(
            reverse("admin_dashboard"),
            {
                "role": "teacher",
                "full_name": "Dr. Kavita",
                "email": "kavita@college.edu",
                "password": "password123",
                "identifier": "TCH-202",
                "department": "AI",
            },
        )
        self.assertRedirects(resp, reverse("admin_dashboard"))
        teacher = User.objects.get(email="kavita@college.edu")
        self.assertEqual(teacher.role, User.ROLE_TEACHER)

        resp = self.client.post(
            reverse("admin_dashboard"),
            {
                "role": "student",
                "full_name": "Vikram Student",
                "email": "vikram@college.edu",
                "password": "password123",
                "identifier": "STU-505",
                "department": "AI",
            },
        )
        self.assertRedirects(resp, reverse("admin_dashboard"))
        student = User.objects.get(email="vikram@college.edu")

        # Admin suspends student -> login fails
        self.client.post(reverse("admin_user_toggle", args=[student.id]))
        student.refresh_from_db()
        self.assertFalse(student.is_active)

        self.client.post(reverse("logout"))
        resp = self.client.post(reverse("login"), {"email": "vikram@college.edu", "password": "password123"})
        self.assertEqual(resp.status_code, 200)

        # Admin reactivates student and updates settings
        self.client.post(reverse("login"), {"email": "testadmin@secure.com", "password": "adminpassword123"})
        self.client.post(reverse("admin_user_toggle", args=[student.id]))
        self.client.post(reverse("admin_settings_audit"), {"max_distance_m": 60, "qr_ttl_seconds": 45})
        cfg = SystemSetting.get_solo()
        self.assertEqual(cfg.max_distance_m, 60)
        self.assertEqual(cfg.qr_ttl_seconds, 45)

    def test_teacher_session_student_attendance_and_leave_flow(self):
        # Teacher starts live session
        self.client.post(reverse("login"), {"email": "teacher@demo.com", "password": "teacher123"})
        resp = self.client.post(
            reverse("teacher_dashboard"),
            {"subject": "Machine Learning", "lat": 28.6139, "lon": 77.2090},
        )
        self.assertRedirects(resp, reverse("teacher_dashboard"))
        sess = ClassSession.objects.get(subject="Machine Learning")
        self.assertTrue(sess.is_active)

        # Refresh QR endpoint works
        r_ref = self.client.post(reverse("api_session_refresh", args=[sess.id]))
        self.assertEqual(r_ref.status_code, 200)
        new_token = r_ref.json()["qr_token"]

        # Student logs in and tries out-of-range attendance -> rejected & audited
        self.client.post(reverse("logout"))
        self.client.post(reverse("login"), {"email": "student1@demo.com", "password": "student123"})
        bad = self.client.post(
            reverse("api_attendance_mark"),
            data=json.dumps({"qr_token": new_token, "lat": 28.6200, "lon": 77.2090}),
            content_type="application/json",
        )
        self.assertEqual(bad.status_code, 400)
        self.assertTrue(AuditLog.objects.filter(success=False, reason="out_of_range").exists())

        # Student marks attendance within geofence -> succeeds
        ok = self.client.post(
            reverse("api_attendance_mark"),
            data=json.dumps({"qr_token": new_token, "lat": 28.61395, "lon": 77.20905}),
            content_type="application/json",
        )
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(Attendance.objects.filter(session=sess).count(), 1)

        # Student summary & leave apply
        self.assertEqual(self.client.get(reverse("student_attendance")).status_code, 200)
        self.client.post(
            reverse("student_leave"),
            {
                "subject": "Machine Learning",
                "from_date": "2026-11-27",
                "to_date": "2026-11-28",
                "reason": "Medical appointment",
            },
        )
        leave = LeaveRequest.objects.get(subject="Machine Learning")

        # Teacher approves leave
        self.client.post(reverse("logout"))
        self.client.post(reverse("login"), {"email": "teacher@demo.com", "password": "teacher123"})
        self.client.post(reverse("leave_decide", args=[leave.id]), {"status": "approved"})
        leave.refresh_from_db()
        self.assertEqual(leave.status, LeaveRequest.STATUS_APPROVED)

    def test_public_register_blocks_admin(self):
        resp = self.client.post(
            reverse("register"),
            {
                "full_name": "Evil User",
                "email": "evil@demo.com",
                "password": "password123",
                "role": "admin",
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(User.objects.filter(email="evil@demo.com").exists())

        # Also verify attempting to self-register as Teacher is rejected
        resp_teacher = self.client.post(
            reverse("register"),
            {
                "full_name": "Fake Teacher",
                "email": "fake.teacher@demo.com",
                "password": "password123",
                "role": "teacher",
            },
        )
        self.assertEqual(resp_teacher.status_code, 200)
        self.assertFalse(User.objects.filter(email="fake.teacher@demo.com").exists())

    def test_login_brute_force_rate_limiting(self):
        # 5 consecutive failed logins should be allowed to fail normally
        for _ in range(5):
            r = self.client.post(reverse("login"), {"email": "target@example.com", "password": "wrongpassword"})
            self.assertEqual(r.status_code, 200)

        # 6th attempt should be blocked by the rate limiter
        r_blocked = self.client.post(reverse("login"), {"email": "target@example.com", "password": "wrongpassword"})
        self.assertEqual(r_blocked.status_code, 200)
        messages_list = list(r_blocked.context["messages"])
        self.assertTrue(any("Too many failed login attempts" in str(m) for m in messages_list))

    def test_attendance_mark_security_checks(self):
        # 1. Suspended account rejection
        student = User.objects.get(email="student1@demo.com")
        student.is_active = False
        student.save()

        self.client.post(reverse("login"), {"email": "teacher@demo.com", "password": "teacher123"})
        self.client.post(
            reverse("teacher_dashboard"),
            {"subject": "Cyber Security", "lat": 19.0760, "lon": 72.8777},
        )
        sess = ClassSession.objects.get(subject="Cyber Security")

        self.client.post(reverse("logout"))
        # Inactive student cannot even login
        r_login = self.client.post(reverse("login"), {"email": "student1@demo.com", "password": "student123"})
        self.assertEqual(r_login.status_code, 200)
        self.assertFalse(r_login.wsgi_request.user.is_authenticated)

        # Reactivate student
        student.is_active = True
        student.save()
        self.client.post(reverse("login"), {"email": "student1@demo.com", "password": "student123"})

        # 2. Reject out-of-range coordinates (e.g. lat > 90)
        r_bad_coords = self.client.post(
            reverse("api_attendance_mark"),
            data=json.dumps({"qr_token": sess.qr_token, "lat": 999.0, "lon": 72.8777}),
            content_type="application/json",
        )
        self.assertEqual(r_bad_coords.status_code, 400)
        self.assertIn("Invalid QR token or GPS range", r_bad_coords.json()["detail"])

        # 3. Reject invalid non-numeric coordinates (e.g. NaN)
        r_nan = self.client.post(
            reverse("api_attendance_mark"),
            data='{"qr_token": "token123", "lat": "NaN", "lon": 72.0}',
            content_type="application/json",
        )
        self.assertEqual(r_nan.status_code, 400)

    def test_end_session_and_save_attendance_sheet_xlsx_and_csv(self):
        # Create an approved leave for student@demo.com and a formula-injection test student
        student_leave_user = User.objects.get(email="student@demo.com")
        today = timezone.localdate()
        LeaveRequest.objects.create(
            student=student_leave_user,
            subject="Operating Systems",
            from_date=today,
            to_date=today,
            reason="Conference",
            status=LeaveRequest.STATUS_APPROVED,
        )
        User.objects.create_user(
            email="absent@demo.com",
            password="password123",
            full_name="=SUM(A1:A2)",
            role=User.ROLE_STUDENT,
            identifier="STU-999",
            department="CSE",
        )

        # Teacher starts a session
        self.client.post(reverse("login"), {"email": "teacher@demo.com", "password": "teacher123"})
        self.client.post(
            reverse("teacher_dashboard"),
            {"subject": "Operating Systems", "lat": 28.6139, "lon": 77.2090},
        )
        sess = ClassSession.objects.get(subject="Operating Systems")

        # Student1 marks attendance
        self.client.post(reverse("logout"))
        self.client.post(reverse("login"), {"email": "student1@demo.com", "password": "student123"})
        r_mark = self.client.post(
            reverse("api_attendance_mark"),
            data=json.dumps({"qr_token": sess.qr_token, "lat": 28.6139, "lon": 77.2090}),
            content_type="application/json",
        )
        self.assertEqual(r_mark.status_code, 200)

        # Student cannot export attendance sheet
        r_student_export = self.client.get(reverse("session_export", args=[sess.id]))
        self.assertNotEqual(r_student_export.status_code, 200)

        # Teacher ends the session
        self.client.post(reverse("logout"))
        self.client.post(reverse("login"), {"email": "teacher@demo.com", "password": "teacher123"})
        r_end = self.client.post(
            reverse("session_end", args=[sess.id]),
            {"export_format": "xlsx", "auto_save": "1"},
            follow=True,
        )
        self.assertEqual(r_end.status_code, 200)
        sess.refresh_from_db()
        self.assertFalse(sess.is_active)
        self.assertIsNotNone(sess.ended_at)

        # Post-end banner and auto-download link appear once on redirect
        self.assertContains(r_end, "SESSION ENDED")
        self.assertContains(r_end, f"/sessions/{sess.id}/export/?format=xlsx")

        # Subsequent load does not re-trigger auto-download banner
        r_reload = self.client.get(reverse("teacher_dashboard"))
        self.assertNotContains(r_reload, "ended-sheet-banner")

        # Export XLSX and verify ZIP + XML structure and statuses
        r_xlsx = self.client.get(reverse("session_export", args=[sess.id]) + "?format=xlsx")
        self.assertEqual(r_xlsx.status_code, 200)
        self.assertEqual(
            r_xlsx["Content-Type"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        self.assertIn(".xlsx", r_xlsx["Content-Disposition"])

        with zipfile.ZipFile(io.BytesIO(r_xlsx.content), "r") as zf:
            self.assertIsNone(zf.testzip())
            sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
            ET.fromstring(sheet_xml)
            self.assertIn("Operating Systems", sheet_xml)
            self.assertIn("Aarav Student", sheet_xml)
            self.assertIn("Present", sheet_xml)
            self.assertIn("On Leave", sheet_xml)
            self.assertIn("Absent", sheet_xml)

        # Export CSV and verify UTF-8 BOM, statuses, and CSV formula-injection neutralization
        r_csv = self.client.get(reverse("session_export", args=[sess.id]) + "?format=csv")
        self.assertEqual(r_csv.status_code, 200)
        self.assertTrue(r_csv["Content-Type"].startswith("text/csv"))
        self.assertIn(".csv", r_csv["Content-Disposition"])
        csv_text = r_csv.content.decode("utf-8-sig")
        self.assertIn("Operating Systems", csv_text)
        self.assertIn("Aarav Student", csv_text)
        self.assertIn("On Leave", csv_text)
        self.assertIn("Absent", csv_text)
        self.assertIn("'=SUM(A1:A2)", csv_text)

        # Unsupported format returns 400
        r_bad_fmt = self.client.get(reverse("session_export", args=[sess.id]) + "?format=pdf")
        self.assertEqual(r_bad_fmt.status_code, 400)

        # Another teacher cannot export this session (IDOR protection)
        other_teacher = User.objects.create_user(
            email="otherteacher@demo.com",
            password="password123",
            full_name="Other Teacher",
            role=User.ROLE_TEACHER,
        )
        self.client.post(reverse("logout"))
        self.client.post(reverse("login"), {"email": other_teacher.email, "password": "password123"})
        r_idor = self.client.get(reverse("session_export", args=[sess.id]))
        self.assertEqual(r_idor.status_code, 404)

        # Admin can export any session
        self.client.post(reverse("logout"))
        self.client.post(reverse("login"), {"email": "testadmin@secure.com", "password": "adminpassword123"})
        r_admin = self.client.get(reverse("session_export", args=[sess.id]) + "?format=xlsx")
        self.assertEqual(r_admin.status_code, 200)

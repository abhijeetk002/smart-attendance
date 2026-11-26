import json

from django.test import TestCase
from django.urls import reverse

from .models import Attendance, AuditLog, ClassSession, LeaveRequest, SystemSetting, User
from .utils import seed_demo_data


class SmartAttendanceDjangoTests(TestCase):
    def setUp(self):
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

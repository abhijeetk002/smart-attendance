import io
import json
import xml.etree.ElementTree as ET
import zipfile

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Attendance, AuditLog, ClassSession, Course, LeaveRequest, SystemSetting, User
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

    def test_public_register_removed(self):
        self.assertEqual(self.client.get("/register/").status_code, 404)
        resp = self.client.post(
            "/register/",
            {
                "full_name": "Evil User",
                "email": "evil@demo.com",
                "password": "password123",
                "role": "student",
            },
        )
        self.assertEqual(resp.status_code, 404)
        self.assertFalse(User.objects.filter(email="evil@demo.com").exists())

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

    def test_campus_courses_enrollment_scoping_and_sheet_isolation(self):
        teacher = User.objects.get(email="teacher@demo.com")
        enrolled_student = User.objects.get(email="student1@demo.com")
        unenrolled_student = User.objects.get(email="student@demo.com")

        # Admin creates a course and assigns teacher + 1 enrolled student
        self.client.post(reverse("login"), {"email": "testadmin@secure.com", "password": "adminpassword123"})
        r_create = self.client.post(
            reverse("admin_courses"),
            {
                "code": "cs-401",
                "name": "Distributed Systems",
                "department": "Computer Science",
                "semester": "Sem 7",
                "is_active": True,
            },
        )
        course = Course.objects.get(code="CS-401")
        self.assertRedirects(r_create, reverse("admin_course_detail", args=[course.id]))

        self.client.post(
            reverse("admin_course_detail", args=[course.id]),
            {
                "action": "update_roster",
                "teachers": [teacher.id],
                "students": [enrolled_student.id],
            },
        )
        self.assertIn(enrolled_student, course.students.all())
        self.assertNotIn(unenrolled_student, course.students.all())

        # Teacher starts session linked to CS-401
        self.client.post(reverse("logout"))
        self.client.post(reverse("login"), {"email": "teacher@demo.com", "password": "teacher123"})
        r_start = self.client.post(
            reverse("teacher_dashboard"),
            {"course": course.id, "subject": "", "lat": 28.6139, "lon": 77.2090},
        )
        self.assertRedirects(r_start, reverse("teacher_dashboard"))
        sess = ClassSession.objects.get(course=course)
        self.assertEqual(sess.subject, "Distributed Systems")

        # Unenrolled student is blocked from marking attendance
        c_other = Client()
        c_other.post(reverse("login"), {"email": unenrolled_student.email, "password": "student123"})
        r_not_enrolled = c_other.post(
            reverse("api_attendance_mark"),
            data=json.dumps({"qr_token": sess.qr_token, "lat": 28.6139, "lon": 77.2090}),
            content_type="application/json",
        )
        self.assertEqual(r_not_enrolled.status_code, 400)
        self.assertIn("not enrolled", r_not_enrolled.json()["detail"].lower())

        # Enrolled student marks attendance successfully
        c_enrolled = Client()
        c_enrolled.post(reverse("login"), {"email": enrolled_student.email, "password": "student123"})
        r_ok = c_enrolled.post(
            reverse("api_attendance_mark"),
            data=json.dumps({"qr_token": sess.qr_token, "lat": 28.6139, "lon": 77.2090}),
            content_type="application/json",
        )
        self.assertEqual(r_ok.status_code, 200)

        # Enrolled student's attendance page shows course-scoped stats
        r_att = c_enrolled.get(reverse("student_attendance"))
        self.assertContains(r_att, "CS-401 - Distributed Systems")

        # Exported CSV only includes enrolled students (not unenrolled student@demo.com)
        r_csv = self.client.get(reverse("session_export", args=[sess.id]) + "?format=csv")
        csv_text = r_csv.content.decode("utf-8-sig")
        self.assertIn("Aarav Student", csv_text)
        self.assertNotIn("Demo Student", csv_text)

    def test_overlapping_qr_token_and_device_lock(self):
        # Teacher starts session & rotates QR token
        self.client.post(reverse("login"), {"email": "teacher@demo.com", "password": "teacher123"})
        self.client.post(
            reverse("teacher_dashboard"),
            {"subject": "Networks", "lat": 28.6139, "lon": 77.2090},
        )
        sess = ClassSession.objects.get(subject="Networks")
        first_token = sess.qr_token

        r_ref = self.client.post(reverse("api_session_refresh", args=[sess.id]))
        self.assertEqual(r_ref.status_code, 200)
        sess.refresh_from_db()
        self.assertNotEqual(sess.qr_token, first_token)
        self.assertEqual(sess.prev_qr_token, first_token)

        # Student1 submits first_token during the 15s overlap window (simulating slow GPS fix)
        c_phone = Client()
        c_phone.post(reverse("login"), {"email": "student1@demo.com", "password": "student123"})
        c_phone.get(reverse("student_dashboard"))  # acquires signed att_device cookie
        r_mark1 = c_phone.post(
            reverse("api_attendance_mark"),
            data=json.dumps({"qr_token": first_token, "lat": 28.6139, "lon": 77.2090}),
            content_type="application/json",
        )
        self.assertEqual(r_mark1.status_code, 200)

        # Switching to friend's account on the SAME browser/device is blocked by device lock
        c_phone.post(reverse("logout"))
        c_phone.post(reverse("login"), {"email": "student@demo.com", "password": "student123"})
        r_proxy = c_phone.post(
            reverse("api_attendance_mark"),
            data=json.dumps({"qr_token": sess.qr_token, "lat": 28.6139, "lon": 77.2090}),
            content_type="application/json",
        )
        self.assertEqual(r_proxy.status_code, 400)
        self.assertTrue(AuditLog.objects.filter(session=sess, reason="device_duplicate").exists())

        # Friend using their OWN device/client succeeds
        c_friend_phone = Client()
        c_friend_phone.post(reverse("login"), {"email": "student@demo.com", "password": "student123"})
        r_mark2 = c_friend_phone.post(
            reverse("api_attendance_mark"),
            data=json.dumps({"qr_token": sess.qr_token, "lat": 28.6139, "lon": 77.2090}),
            content_type="application/json",
        )
        self.assertEqual(r_mark2.status_code, 200)

    def test_shared_campus_wifi_login_and_scoped_teacher_audit(self):
        # 5 wrong passwords for userA@demo.com from shared campus IP should NOT lock out student1@demo.com
        for _ in range(5):
            self.client.post(
                reverse("login"),
                {"email": "usera@demo.com", "password": "wrong"},
                REMOTE_ADDR="203.0.113.50",
            )
        r_other_student = self.client.post(
            reverse("login"),
            {"email": "student1@demo.com", "password": "student123"},
            REMOTE_ADDR="203.0.113.50",
        )
        self.assertRedirects(r_other_student, reverse("student_dashboard"))

        # Scoped teacher_audit: Teacher B should not see Teacher A's session audit logs
        teacher_b = User.objects.create_user(
            email="teacherb@demo.com",
            password="password123",
            full_name="Teacher B",
            role=User.ROLE_TEACHER,
        )
        teacher_a = User.objects.get(email="teacher@demo.com")
        sess_a = ClassSession.objects.create(
            subject="Private Algo",
            teacher=teacher_a,
            lat=28.61,
            lon=77.20,
            qr_token="tok-a",
            qr_expires_at=timezone.now(),
        )
        AuditLog.objects.create(
            student_name="Aarav Student",
            session=sess_a,
            subject="Private Algo",
            success=True,
            reason="ok",
            student_lat=28.61,
            student_lon=77.20,
        )
        c_tb = Client()
        c_tb.post(reverse("login"), {"email": teacher_b.email, "password": "password123"})
        r_audit = c_tb.get(reverse("teacher_audit"))
        self.assertNotContains(r_audit, "Private Algo")

    def test_bulk_csv_import_and_password_reset_views(self):
        self.client.post(reverse("login"), {"email": "testadmin@secure.com", "password": "adminpassword123"})
        csv_bytes = (
            "full_name,email,role,identifier,department,password\n"
            "Neha Patel,neha@college.edu,student,CS-101,CSE,Pass1234!\n"
            "Dr. Rao,rao@college.edu,teacher,TCH-90,ECE,\n"
            "Duplicate Student,student1@demo.com,student,DUP,CSE,\n"
        ).encode("utf-8")
        upload = SimpleUploadedFile("users.csv", csv_bytes, content_type="text/csv")
        r_imp = self.client.post(
            reverse("admin_users_import"),
            {"csv_file": upload, "default_password": "DefaultPass99"},
            follow=True,
        )
        self.assertEqual(r_imp.status_code, 200)
        self.assertTrue(User.objects.filter(email="neha@college.edu", role=User.ROLE_STUDENT).exists())
        self.assertTrue(User.objects.filter(email="rao@college.edu", role=User.ROLE_TEACHER).exists())
        self.assertContains(r_imp, "2 users created, 1 skipped")

        # Password reset page renders and accepts POST
        self.client.post(reverse("logout"))
        self.assertEqual(self.client.get(reverse("password_reset")).status_code, 200)
        r_reset = self.client.post(reverse("password_reset"), {"email": "neha@college.edu"})
        self.assertRedirects(r_reset, reverse("password_reset_done"))

    def test_create_admin_does_not_overwrite_renamed_users(self):
        # Create primary admin and rename it + rename demo student + create second admin
        call_command("create_admin")
        primary = User.objects.get(email="abhijeet95799@gmail.com")
        primary.full_name = "Principal Abhijeet"
        primary.save()

        demo_st = User.objects.get(email="student@demo.com")
        demo_st.full_name = "Abhijeet Khandave"
        demo_st.save()

        second_admin = User.objects.create_superuser(
            email="co.admin@college.edu",
            password="AdminPass123!",
            full_name="Co Admin",
            role=User.ROLE_ADMIN,
        )

        # Running create_admin again (e.g., on redeploy) must preserve all edits and roles
        call_command("create_admin")
        primary.refresh_from_db()
        demo_st.refresh_from_db()
        second_admin.refresh_from_db()
        self.assertEqual(primary.full_name, "Principal Abhijeet")
        self.assertEqual(demo_st.full_name, "Abhijeet Khandave")
        self.assertEqual(second_admin.role, User.ROLE_ADMIN)

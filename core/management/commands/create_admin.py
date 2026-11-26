"""Management command: create a real admin, purge demo admin, and ensure 1 demo teacher + 1 demo student.

Set these on Render dashboard → Environment:
    ADMIN_EMAIL     your real email (e.g., abhijeet95799@gmail.com)
    ADMIN_PASSWORD  your secret password (e.g., abhijeet1912)
    ADMIN_NAME      your name (e.g., Abhijeet)
"""
import os
from django.core.management.base import BaseCommand
from core.models import User, SystemSetting


class Command(BaseCommand):
    help = "Create production admin, remove demo admin, and ensure active demo teacher and student accounts"

    def handle(self, *args, **kwargs):
        # 1. Purge any insecure demo admin accounts completely
        deleted_count, _ = User.objects.filter(email__iexact="admin@demo.com").delete()
        if deleted_count:
            self.stdout.write(self.style.WARNING(f"Deleted {deleted_count} insecure demo admin account(s)."))

        # 2. Get real admin credentials from environment or defaults
        email = os.environ.get("ADMIN_EMAIL", "abhijeet95799@gmail.com").strip().lower()
        password = os.environ.get("ADMIN_PASSWORD", "abhijeet1912")
        name = os.environ.get("ADMIN_NAME", "Abhijeet")

        # 3. Create or update the real admin
        if User.objects.filter(email=email).exists():
            user = User.objects.get(email=email)
            user.set_password(password)
            user.role = User.ROLE_ADMIN
            user.is_staff = True
            user.is_superuser = True
            user.full_name = name
            user.is_active = True
            user.save()
            self.stdout.write(self.style.SUCCESS(f"Real admin password/role updated for: {email}"))
        else:
            User.objects.create_superuser(
                email=email,
                password=password,
                full_name=name,
                role=User.ROLE_ADMIN,
            )
            self.stdout.write(self.style.SUCCESS(f"Real admin account created: {email}"))

        # 4. Remove superuser / admin role from any other accounts
        unauthorized_admins = User.objects.filter(role=User.ROLE_ADMIN).exclude(email=email)
        for u in unauthorized_admins:
            u.role = User.ROLE_STUDENT
            u.is_staff = False
            u.is_superuser = False
            u.save()
            self.stdout.write(self.style.WARNING(f"Demoted unauthorized admin: {u.email}"))

        # 5. Ensure exactly 1 active Demo Teacher and 1 active Demo Student
        demo_users = [
            ("teacher@demo.com", "teacher123", "Prof. Sharma", User.ROLE_TEACHER, "Computer Science", "TCH-101"),
            ("student@demo.com", "student123", "Demo Student", User.ROLE_STUDENT, "Computer Science", "STU-101"),
            ("student1@demo.com", "student123", "Aarav Student", User.ROLE_STUDENT, "Computer Science", "STU-201"),
        ]

        for demo_email, demo_pw, demo_name, demo_role, demo_dept, demo_ident in demo_users:
            if User.objects.filter(email=demo_email).exists():
                u = User.objects.get(email=demo_email)
                u.set_password(demo_pw)
                u.role = demo_role
                u.full_name = demo_name
                u.department = demo_dept
                u.identifier = demo_ident
                u.is_active = True
                u.is_staff = False
                u.is_superuser = False
                u.save()
            else:
                User.objects.create_user(
                    email=demo_email,
                    password=demo_pw,
                    full_name=demo_name,
                    role=demo_role,
                    department=demo_dept,
                    identifier=demo_ident,
                    is_active=True,
                )
            self.stdout.write(self.style.SUCCESS(f"Demo account ready: {demo_email}"))

        SystemSetting.get_solo()

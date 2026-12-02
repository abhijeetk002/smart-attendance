"""Management command: ensure a real admin exists without overwriting existing user edits.

Set these on Render dashboard → Environment:
    ADMIN_EMAIL     your real email (e.g., abhijeet95799@gmail.com)
    ADMIN_PASSWORD  your secret password
    ADMIN_NAME      your name (e.g., Abhijeet)
"""
import os

from django.core.management.base import BaseCommand

from core.models import SystemSetting, User
from core.utils import seed_demo_data


class Command(BaseCommand):
    help = "Ensure primary admin and demo accounts exist without overwriting existing edits"

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Force reset the primary admin password/name and demo accounts.",
        )

    def handle(self, *args, **options):
        force_reset = options["reset"]

        # 1. Purge legacy insecure demo admin if still present
        deleted_count, _ = User.objects.filter(email__iexact="admin@demo.com").delete()
        if deleted_count:
            self.stdout.write(self.style.WARNING(f"Deleted {deleted_count} insecure demo admin account(s)."))

        # 2. Create primary admin only if missing (or --reset explicitly requested)
        email = os.environ.get("ADMIN_EMAIL", "abhijeet95799@gmail.com").strip().lower()
        password = os.environ.get("ADMIN_PASSWORD", "abhijeet1912")
        name = os.environ.get("ADMIN_NAME", "Abhijeet")

        existing_admin = User.objects.filter(email=email).first()
        if existing_admin is None:
            User.objects.create_superuser(
                email=email,
                password=password,
                full_name=name,
                role=User.ROLE_ADMIN,
            )
            self.stdout.write(self.style.SUCCESS(f"Created primary admin account: {email}"))
        elif force_reset:
            existing_admin.set_password(password)
            existing_admin.role = User.ROLE_ADMIN
            existing_admin.is_staff = True
            existing_admin.is_superuser = True
            existing_admin.full_name = name
            existing_admin.is_active = True
            existing_admin.save()
            self.stdout.write(self.style.SUCCESS(f"Reset primary admin account: {email}"))
        else:
            self.stdout.write(f"Primary admin already exists (kept existing name/settings): {email}")

        # 3. Seed demo teacher/students only if missing (never overwrite renamed profiles)
        if force_reset:
            demo_users = [
                ("teacher@demo.com", "teacher123", "Prof. Sharma", User.ROLE_TEACHER, "Computer Science", "TCH-101"),
                ("student@demo.com", "student123", "Demo Student", User.ROLE_STUDENT, "Computer Science", "STU-101"),
                ("student1@demo.com", "student123", "Aarav Student", User.ROLE_STUDENT, "Computer Science", "STU-201"),
            ]
            for demo_email, demo_pw, demo_name, demo_role, demo_dept, demo_ident in demo_users:
                u, _ = User.objects.get_or_create(email=demo_email)
                u.set_password(demo_pw)
                u.role = demo_role
                u.full_name = demo_name
                u.department = demo_dept
                u.identifier = demo_ident
                u.is_active = True
                u.is_staff = False
                u.is_superuser = False
                u.save()
            self.stdout.write(self.style.SUCCESS("Reset demo teacher/student accounts."))
        else:
            created = seed_demo_data()
            if created:
                self.stdout.write(self.style.SUCCESS(f"Created missing demo accounts: {', '.join(created)}"))

        SystemSetting.get_solo()

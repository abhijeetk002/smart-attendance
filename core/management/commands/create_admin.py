"""Management command: create a real admin from environment variables and purge demo admin.

Set these on Render dashboard → Environment:
    ADMIN_EMAIL     your real email (e.g., abhijeet95799@gmail.com)
    ADMIN_PASSWORD  your secret password (e.g., abhijeet1912)
    ADMIN_NAME      your name (e.g., Abhijeet)
"""
import os
from django.core.management.base import BaseCommand
from core.models import User


class Command(BaseCommand):
    help = "Create the production admin account and delete any insecure demo admin accounts"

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

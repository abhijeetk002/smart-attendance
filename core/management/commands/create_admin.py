"""Management command: create a real admin from environment variables.

Usage on Render shell / locally:
    python manage.py create_admin

Reads these environment variables:
    ADMIN_EMAIL     (default: admin@attendance.com)
    ADMIN_PASSWORD  (default: ChangeMe@2024)
    ADMIN_NAME      (default: Admin)
"""
import os
from django.core.management.base import BaseCommand
from core.models import User


class Command(BaseCommand):
    help = "Create the production admin account from environment variables"

    def handle(self, *args, **kwargs):
        email    = os.environ.get("ADMIN_EMAIL",    "admin@attendance.com")
        password = os.environ.get("ADMIN_PASSWORD", "ChangeMe@2024")
        name     = os.environ.get("ADMIN_NAME",     "Admin")

        if User.objects.filter(email=email).exists():
            self.stdout.write(self.style.WARNING(f"Admin already exists: {email}"))
            return

        User.objects.create_superuser(
            email=email,
            password=password,
            full_name=name,
            role=User.ROLE_ADMIN,
        )
        self.stdout.write(self.style.SUCCESS(f"Admin created: {email}"))

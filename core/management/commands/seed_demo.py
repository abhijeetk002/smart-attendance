from django.core.management.base import BaseCommand

from core.utils import seed_demo_data


class Command(BaseCommand):
    help = "Seed demo admin, teacher, and student accounts plus default settings."

    def handle(self, *args, **options):
        created = seed_demo_data()
        if created:
            self.stdout.write(self.style.SUCCESS(f"Created demo users: {', '.join(created)}"))
        else:
            self.stdout.write("Demo users already exist.")

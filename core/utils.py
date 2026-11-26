import math
import secrets

QR_GRACE_SECONDS = 3


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two GPS coordinates in metres."""
    r = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def new_qr_token() -> str:
    return secrets.token_urlsafe(16)


def seed_demo_data() -> list[str]:
    from .models import SystemSetting, User

    demo_accounts = [
        ("System Admin", "admin@demo.com", "admin123", User.ROLE_ADMIN, "Administration", "ADM-001", True),
        ("Prof. Sharma", "teacher@demo.com", "teacher123", User.ROLE_TEACHER, "Computer Science", "TCH-101", False),
        ("Aarav Student", "student1@demo.com", "student123", User.ROLE_STUDENT, "Computer Science", "STU-201", False),
        ("Diya Student", "student2@demo.com", "student123", User.ROLE_STUDENT, "Computer Science", "STU-202", False),
    ]
    created = []
    for full_name, email, pw, role, dept, ident, is_staff in demo_accounts:
        if not User.objects.filter(email=email).exists():
            User.objects.create_user(
                email=email,
                password=pw,
                full_name=full_name,
                role=role,
                department=dept,
                identifier=ident,
                is_staff=is_staff,
                is_superuser=is_staff,
            )
            created.append(email)
    SystemSetting.get_solo()
    return created

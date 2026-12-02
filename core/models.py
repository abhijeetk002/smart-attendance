from datetime import timedelta

from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.core.cache import cache
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone


class UserManager(BaseUserManager):
    """Custom manager using email as the unique login identifier."""

    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError("Email address is required")
        email = self.normalize_email(email).lower()
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("role", User.ROLE_ADMIN)
        extra_fields.setdefault("full_name", "System Admin")
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        return self._create_user(email, password, **extra_fields)


class User(AbstractUser):
    ROLE_STUDENT = "student"
    ROLE_TEACHER = "teacher"
    ROLE_ADMIN = "admin"
    ROLE_CHOICES = [
        (ROLE_STUDENT, "Student"),
        (ROLE_TEACHER, "Teacher"),
        (ROLE_ADMIN, "Admin"),
    ]

    username = None
    email = models.EmailField(unique=True)
    full_name = models.CharField(max_length=100)
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default=ROLE_STUDENT)
    department = models.CharField(max_length=100, blank=True, default="")
    identifier = models.CharField(max_length=50, blank=True, default="", help_text="Roll No / Employee ID")

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["full_name"]

    objects = UserManager()

    def __str__(self):
        return f"{self.full_name} ({self.role})"


class Course(models.Model):
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=120)
    department = models.CharField(max_length=100, blank=True, default="")
    semester = models.CharField(max_length=50, blank=True, default="")
    teachers = models.ManyToManyField(User, blank=True, related_name="courses_teaching")
    students = models.ManyToManyField(User, blank=True, related_name="courses_enrolled")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["code", "name"]

    def __str__(self):
        return f"{self.code} - {self.name}"


class ClassSession(models.Model):
    course = models.ForeignKey(
        Course, null=True, blank=True, on_delete=models.SET_NULL, related_name="sessions"
    )
    subject = models.CharField(max_length=100)
    teacher = models.ForeignKey(User, on_delete=models.CASCADE, related_name="sessions")
    lat = models.FloatField()
    lon = models.FloatField()
    qr_token = models.CharField(max_length=64, db_index=True)
    qr_expires_at = models.DateTimeField()
    prev_qr_token = models.CharField(max_length=64, blank=True, default="", db_index=True)
    prev_qr_expires_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def rotate_qr(self, new_token: str, ttl_seconds: int, overlap_seconds: int = 15):
        """Rotate QR token while keeping the previous token valid briefly for in-flight GPS scans."""
        now = timezone.now()
        self.prev_qr_token = self.qr_token
        self.prev_qr_expires_at = now + timedelta(seconds=overlap_seconds)
        self.qr_token = new_token
        self.qr_expires_at = now + timedelta(seconds=ttl_seconds)
        self.save(update_fields=["prev_qr_token", "prev_qr_expires_at", "qr_token", "qr_expires_at"])

    def __str__(self):
        return f"{self.subject} - {self.teacher.full_name}"


class Attendance(models.Model):
    session = models.ForeignKey(ClassSession, on_delete=models.CASCADE, related_name="attendances")
    student = models.ForeignKey(User, on_delete=models.CASCADE, related_name="attendances")
    marked_at = models.DateTimeField(auto_now_add=True)
    distance_m = models.FloatField(default=0)
    device_hash = models.CharField(max_length=64, blank=True, default="", db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["session", "student"], name="uq_session_student"),
        ]
        ordering = ["-marked_at"]

    def __str__(self):
        return f"{self.student.full_name} @ {self.session.subject}"


class LeaveRequest(models.Model):
    STATUS_PENDING = "pending"
    STATUS_APPROVED = "approved"
    STATUS_REJECTED = "rejected"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_APPROVED, "Approved"),
        (STATUS_REJECTED, "Rejected"),
    ]

    student = models.ForeignKey(User, on_delete=models.CASCADE, related_name="leave_requests")
    subject = models.CharField(max_length=100)
    from_date = models.DateField()
    to_date = models.DateField()
    reason = models.TextField(max_length=500)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING)
    decided_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name="decided_leaves"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.student.full_name} - {self.subject} ({self.status})"


class AuditLog(models.Model):
    student = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    student_name = models.CharField(max_length=100)
    student_email = models.CharField(max_length=120, blank=True, default="")
    session = models.ForeignKey(ClassSession, null=True, blank=True, on_delete=models.SET_NULL)
    subject = models.CharField(max_length=100, blank=True, default="")
    success = models.BooleanField(default=False)
    reason = models.CharField(max_length=50)
    distance_m = models.FloatField(null=True, blank=True)
    student_lat = models.FloatField()
    student_lon = models.FloatField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.student_name} - {self.reason}"


class SystemSetting(models.Model):
    CACHE_KEY = "system_setting_solo"

    max_distance_m = models.PositiveIntegerField(
        default=50, validators=[MinValueValidator(10), MaxValueValidator(5000)]
    )
    qr_ttl_seconds = models.PositiveIntegerField(
        default=30, validators=[MinValueValidator(10), MaxValueValidator(300)]
    )
    enforce_device_lock = models.BooleanField(
        default=True,
        help_text="Prevent multiple students from marking attendance on the same browser/device in one session.",
    )

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        cache.set(self.CACHE_KEY, self, timeout=60)

    @classmethod
    def get_solo(cls):
        cached = cache.get(cls.CACHE_KEY)
        if cached is not None:
            return cached
        obj, _ = cls.objects.get_or_create(
            pk=1, defaults={"max_distance_m": 50, "qr_ttl_seconds": 30, "enforce_device_lock": True}
        )
        cache.set(cls.CACHE_KEY, obj, timeout=60)
        return obj

    def __str__(self):
        return f"Radius: {self.max_distance_m}m, QR TTL: {self.qr_ttl_seconds}s"

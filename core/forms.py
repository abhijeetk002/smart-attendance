from django import forms

from .models import Course, LeaveRequest, SystemSetting, User


class BootstrapMixin:
    def _apply_bootstrap(self):
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, forms.CheckboxInput):
                widget.attrs.setdefault("class", "form-check-input")
            elif isinstance(widget, forms.Select):
                widget.attrs.setdefault("class", "form-select")
            elif not isinstance(widget, forms.HiddenInput):
                widget.attrs.setdefault("class", "form-control")


class LoginForm(BootstrapMixin, forms.Form):
    email = forms.EmailField(widget=forms.EmailInput(attrs={"placeholder": "name@example.com", "autocomplete": "username"}))
    password = forms.CharField(widget=forms.PasswordInput(attrs={"placeholder": "Password", "autocomplete": "current-password"}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap()


class AdminUserCreateForm(BootstrapMixin, forms.ModelForm):
    password = forms.CharField(min_length=6, widget=forms.PasswordInput(attrs={"placeholder": "Min 6 characters"}))

    class Meta:
        model = User
        fields = ["role", "full_name", "email", "password", "identifier", "department"]
        widgets = {
            "full_name": forms.TextInput(attrs={"placeholder": "e.g. Rohan Mehta"}),
            "email": forms.EmailInput(attrs={"placeholder": "rohan@college.edu"}),
            "identifier": forms.TextInput(attrs={"placeholder": "STU-301 / TCH-102"}),
            "department": forms.TextInput(attrs={"placeholder": "CSE"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap()

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email=email).exists():
            raise forms.ValidationError("A user with this email already exists.")
        return email


class AdminUserEditForm(BootstrapMixin, forms.ModelForm):
    new_password = forms.CharField(
        required=False,
        min_length=6,
        widget=forms.PasswordInput(attrs={"placeholder": "Leave blank to keep existing password"}),
    )

    class Meta:
        model = User
        fields = ["full_name", "email", "role", "is_active", "identifier", "department"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap()

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Another user already uses this email.")
        return email


class SessionStartForm(BootstrapMixin, forms.Form):
    course = forms.ModelChoiceField(
        queryset=Course.objects.none(),
        required=False,
        empty_label="-- Custom Subject (No Course) --",
    )
    subject = forms.CharField(
        required=False,
        max_length=100,
        widget=forms.TextInput(attrs={"placeholder": "Subject name (auto-filled if course selected)"}),
    )
    lat = forms.FloatField(widget=forms.HiddenInput())
    lon = forms.FloatField(widget=forms.HiddenInput())

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is not None:
            if user.role == User.ROLE_ADMIN:
                self.fields["course"].queryset = Course.objects.filter(is_active=True)
            else:
                self.fields["course"].queryset = user.courses_teaching.filter(is_active=True)
        self._apply_bootstrap()

    def clean(self):
        cleaned = super().clean()
        course = cleaned.get("course")
        subject = (cleaned.get("subject") or "").strip()
        if course and not subject:
            subject = course.name
        if len(subject) < 2:
            raise forms.ValidationError("Select a course or enter a subject name (at least 2 characters).")
        cleaned["subject"] = subject
        return cleaned

    def clean_lat(self):
        lat = self.cleaned_data["lat"]
        if not (-90.0 <= lat <= 90.0):
            raise forms.ValidationError("Invalid latitude coordinate range (-90 to 90).")
        return lat

    def clean_lon(self):
        lon = self.cleaned_data["lon"]
        if not (-180.0 <= lon <= 180.0):
            raise forms.ValidationError("Invalid longitude coordinate range (-180 to 180).")
        return lon


class CourseForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Course
        fields = ["code", "name", "department", "semester", "is_active"]
        widgets = {
            "code": forms.TextInput(attrs={"placeholder": "e.g. CS-301"}),
            "name": forms.TextInput(attrs={"placeholder": "e.g. Machine Learning"}),
            "department": forms.TextInput(attrs={"placeholder": "e.g. Computer Science"}),
            "semester": forms.TextInput(attrs={"placeholder": "e.g. Sem 5"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap()

    def clean_code(self):
        return self.cleaned_data["code"].strip().upper()


class BulkUserImportForm(BootstrapMixin, forms.Form):
    csv_file = forms.FileField(
        help_text="CSV columns: full_name, email, role (student/teacher), identifier, department, password (optional)"
    )
    default_password = forms.CharField(
        min_length=6,
        initial="Campus@123",
        required=False,
        help_text="Used for rows that leave password blank.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap()


class LeaveApplyForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = LeaveRequest
        fields = ["subject", "from_date", "to_date", "reason"]
        widgets = {
            "subject": forms.TextInput(attrs={"placeholder": "Subject (or 'All')"}),
            "from_date": forms.DateInput(attrs={"type": "date"}),
            "to_date": forms.DateInput(attrs={"type": "date"}),
            "reason": forms.Textarea(attrs={"rows": 3, "placeholder": "Reason for leave"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap()

    def clean(self):
        cleaned = super().clean()
        start = cleaned.get("from_date")
        end = cleaned.get("to_date")
        if start and end:
            if end < start:
                raise forms.ValidationError("'To' date cannot be earlier than 'From' date.")
            if (end - start).days > 90:
                raise forms.ValidationError("Leave request duration cannot exceed 90 days.")
        return cleaned


class SystemSettingForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = SystemSetting
        fields = ["max_distance_m", "qr_ttl_seconds", "enforce_device_lock"]
        labels = {
            "max_distance_m": "Max Classroom Distance (metres)",
            "qr_ttl_seconds": "QR Token Expiry (seconds)",
            "enforce_device_lock": "Lock Device Per Session (Anti-Proxy)",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap()

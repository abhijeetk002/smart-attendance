from django import forms

from .models import LeaveRequest, SystemSetting, User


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


class RegisterForm(BootstrapMixin, forms.ModelForm):
    password = forms.CharField(min_length=8, widget=forms.PasswordInput(attrs={"placeholder": "Min 8 characters"}))
    role = forms.ChoiceField(
        choices=[(User.ROLE_STUDENT, "Student")],
        help_text="Public registration is strictly for students. Faculty must be created by an administrator."
    )

    class Meta:
        model = User
        fields = ["full_name", "email", "password", "role", "identifier", "department"]
        widgets = {
            "full_name": forms.TextInput(attrs={"placeholder": "e.g. Riya Verma"}),
            "email": forms.EmailInput(attrs={"placeholder": "riya@college.edu"}),
            "identifier": forms.TextInput(attrs={"placeholder": "Roll / Student ID (optional)"}),
            "department": forms.TextInput(attrs={"placeholder": "e.g. Computer Science"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap()

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email=email).exists():
            raise forms.ValidationError("This email is already registered.")
        return email

    def clean_role(self):
        role = self.cleaned_data.get("role")
        if role != User.ROLE_STUDENT:
            raise forms.ValidationError("Unauthorized role selection. Only Student accounts can be registered publicly.")
        return User.ROLE_STUDENT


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
    subject = forms.CharField(
        min_length=2,
        max_length=100,
        widget=forms.TextInput(attrs={"placeholder": "Subject name (e.g. Data Structures)"}),
    )
    lat = forms.FloatField(widget=forms.HiddenInput())
    lon = forms.FloatField(widget=forms.HiddenInput())

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap()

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
        fields = ["max_distance_m", "qr_ttl_seconds"]
        labels = {
            "max_distance_m": "Max Classroom Distance (metres)",
            "qr_ttl_seconds": "QR Token Expiry (seconds)",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap()

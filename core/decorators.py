from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import redirect


def role_required(*roles):
    """Restrict a view to users whose role is in `roles`."""

    def decorator(view_func):
        @login_required
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_active:
                if request.path.startswith("/api/"):
                    return JsonResponse({"detail": "Account is suspended."}, status=403)
                messages.error(request, "Your account is suspended. Contact an administrator.")
                return redirect("login")
            if request.user.role not in roles:
                if request.path.startswith("/api/"):
                    return JsonResponse({"detail": "Access denied for your role."}, status=403)
                messages.error(request, "You do not have permission to view that page.")
                return redirect("home")
            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator

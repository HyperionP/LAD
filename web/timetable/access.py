"""Who may do what. Every view states its rule with one of these decorators."""

from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied


def _requires(attribute):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(request, *args, **kwargs):
            if not getattr(request.user, attribute):
                raise PermissionDenied
            return view(request, *args, **kwargs)
        return wrapped
    return decorator


scheduler_only = _requires("can_schedule")
admin_only = _requires("can_administer")


def navigation(request):
    from .models import SchoolSettings

    return {"school_name": SchoolSettings.get().name}

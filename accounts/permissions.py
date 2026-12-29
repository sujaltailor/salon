from functools import wraps

from django.http import JsonResponse


def has_role(user, *roles):
    return (
        user.is_authenticated
        and user.is_active
        and user.is_email_verified
        and user.role in roles
    )


def role_required(*roles):
    def decorator(view_func):
        @wraps(view_func)
        def wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return JsonResponse({"error": "Authentication required."}, status=401)
            if not has_role(request.user, *roles):
                return JsonResponse({"error": "Permission denied."}, status=403)
            return view_func(request, *args, **kwargs)

        return wrapped

    return decorator


def is_owner(user):
    return has_role(user, "OWNER")


def is_staff_member(user):
    return has_role(user, "STAFF")


def is_customer(user):
    return has_role(user, "CUSTOMER")

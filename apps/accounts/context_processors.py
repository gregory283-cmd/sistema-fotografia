from .auth import has_admin_access


def admin_access(request):
    return {"has_admin_access": has_admin_access(request.user)}
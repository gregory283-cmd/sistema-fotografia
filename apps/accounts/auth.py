from functools import wraps

from apps.core.http import api_error

from .models import Client, StaffAccount


def staff_role(user):
    if user.is_superuser:
        return StaffAccount.Role.ADMIN
    return StaffAccount.objects.filter(user=user).values_list("role", flat=True).first()


def has_admin_access(user):
    return bool(
        user.is_authenticated
        and user.is_active
        and user.is_staff
        and staff_role(user) == StaffAccount.Role.ADMIN
    )


def admin_required(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        user = request.user
        if not user.is_authenticated or not user.is_active:
            return api_error("Autenticación administrativa requerida.", 401)
        if not user.is_staff or staff_role(user) != StaffAccount.Role.ADMIN:
            return api_error("No tienes permisos para esta operación.", 403)
        return view(request, *args, **kwargs)
    return wrapped


def client_required(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        user = request.user
        if not user.is_authenticated or not user.is_active:
            return api_error("Inicia sesión para continuar.", 401)
        client = Client.objects.filter(user=user, role=Client.Role.CLIENT).first()
        if not client:
            return api_error("La cuenta no tiene acceso de cliente.", 403)
        request.client_account = client
        return view(request, *args, **kwargs)
    return wrapped
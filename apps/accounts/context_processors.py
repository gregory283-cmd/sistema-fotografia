from .auth import has_admin_access


def admin_access(request):
    allowed = has_admin_access(request.user)
    context = {"has_admin_access": allowed}
    if allowed:
        from apps.bookings.models import BCVExchangeRate, Payment
        from apps.catalog.models import BCVRate

        context["admin_bcv_rate"] = BCVRate.objects.first() or BCVExchangeRate.objects.first()
        context["admin_pending_payments"] = Payment.objects.filter(status=Payment.Status.REVIEW, appointment__is_demo=False).count()
    return context
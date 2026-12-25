from .auth import has_admin_access


def admin_access(request):
    allowed = has_admin_access(request.user)
    context = {"has_admin_access": allowed}
    if allowed:
        from apps.bookings.models import BCVExchangeRate, Payment
        from apps.catalog.models import BCVRate

        from apps.catalog.services import fetch_bcv_rate

        rate_record = BCVRate.objects.first()
        legacy_record = BCVExchangeRate.objects.first()
        if not rate_record and legacy_record:
            rate_record = BCVRate.objects.create(
                rate=legacy_record.rate,
                value_date=legacy_record.value_date,
                source=legacy_record.source,
            )
        elif not rate_record and not legacy_record:
            try:
                fetch_bcv_rate()
                rate_record = BCVRate.objects.first()
                legacy_record = BCVExchangeRate.objects.first()
            except Exception:
                rate_record = None
        context["admin_bcv_rate"] = rate_record or legacy_record
        context["admin_pending_payments"] = Payment.objects.filter(status=Payment.Status.REVIEW, appointment__is_demo=False).count()
    return context
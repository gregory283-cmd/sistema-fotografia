from django.db import migrations


def create_pending_cash_payments(apps, schema_editor):
    Appointment = apps.get_model("bookings", "Appointment")
    Payment = apps.get_model("bookings", "Payment")
    database = schema_editor.connection.alias
    appointments = Appointment.objects.using(database).filter(
        cash_due_at_session=True,
        is_demo=False,
        status__in=["CONFIRMADO", "CONFIRMADA", "EN_SESION", "EN_EDICION", "ENTREGADO"],
    ).iterator(chunk_size=500)
    for appointment in appointments:
        already_paid = Payment.objects.using(database).filter(
            appointment_id=appointment.pk,
            status__in=["PAGADO_EFECTIVO", "succeeded"],
        ).exists()
        has_pending_cash = Payment.objects.using(database).filter(
            appointment_id=appointment.pk,
            status="PENDIENTE_EFECTIVO",
        ).exists()
        if not already_paid and not has_pending_cash:
            Payment.objects.using(database).create(
                appointment_id=appointment.pk,
                amount=appointment.total_amount,
                payment_method="cash",
                currency="USD",
                status="PENDIENTE_EFECTIVO",
            )


class Migration(migrations.Migration):
    dependencies = [
        ("bookings", "0012_alter_payment_currency"),
    ]

    operations = [
        migrations.RunPython(create_pending_cash_payments, migrations.RunPython.noop),
    ]

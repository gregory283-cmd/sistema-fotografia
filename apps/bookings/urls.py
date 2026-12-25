from django.urls import path

from . import views

urlpatterns = [
    path("bookings/hold", views.hold_booking_slot, name="hold-booking-slot"),
    path("admin/bookings/<uuid:appointment_id>/balance", views.register_balance_payment, name="register-balance-payment"),
    path("bookings/summary", views.get_booking_summary_json, name="booking-summary"),
    path("payments/deposit", views.submit_deposit_payment, name="submit-deposit-payment"),
    path("slots", views.slots, name="slots"),
    path("calendar", views.calendar, name="calendar"),
    path("bookings/cash", views.submit_cash_booking, name="submit-cash-booking"),
    path("payment-instructions", views.payment_instructions, name="payment-instructions"),
    path("payments/submit", views.submit_payment, name="submit-payment"),
    path("admin/payments/<uuid:payment_id>/review", views.review_payment_submission, name="review-payment"),
    path("admin/payments/<uuid:payment_id>/cash-received", views.receive_cash_payment, name="receive-cash-payment"),
    path("admin/payments/<uuid:payment_id>/evidence", views.payment_evidence, name="payment-evidence"),
]
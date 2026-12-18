from django.urls import path

from . import views

urlpatterns = [
    path("slots", views.slots, name="slots"),
    path("calendar", views.calendar, name="calendar"),
    path("bookings/cash", views.submit_cash_booking, name="submit-cash-booking"),
    path("payment-instructions", views.payment_instructions, name="payment-instructions"),
    path("payments/submit", views.submit_payment, name="submit-payment"),
    path("admin/payments/<uuid:payment_id>/review", views.review_payment_submission, name="review-payment"),
    path("admin/payments/<uuid:payment_id>/cash-received", views.receive_cash_payment, name="receive-cash-payment"),
    path("admin/payments/<uuid:payment_id>/evidence", views.payment_evidence, name="payment-evidence"),
]
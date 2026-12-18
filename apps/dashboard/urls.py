from django.urls import path

from . import views

urlpatterns = [
    path("client/dashboard", views.client_dashboard, name="client-dashboard"),
    path("client/demo-data", views.client_demo_data_delete, name="client-demo-data-delete"),
    path("admin/availability-blocks", views.availability_blocks, name="admin-availability-blocks"),
    path("admin/availability-blocks/create", views.availability_block_create, name="admin-availability-block-create"),
    path("admin/availability-blocks/<uuid:block_id>", views.availability_block_delete, name="admin-availability-block-delete"),
    path("admin/kpis", views.kpis, name="admin-kpis"),
    path("admin/appointments", views.appointments, name="admin-appointments"),
    path("admin/appointments/create", views.assisted_appointment_create, name="admin-appointment-create"),
    path("admin/appointments/<uuid:appointment_id>/status", views.appointment_status, name="appointment-status"),
    path("admin/appointments/<uuid:appointment_id>/assign", views.appointment_assign, name="appointment-assign"),
    path("admin/appointments/<uuid:appointment_id>/notes", views.appointment_notes, name="appointment-notes"),
]
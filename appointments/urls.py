from django.urls import path

from . import views


urlpatterns = [
    path("scheduling-options/", views.scheduling_options, name="appointment-scheduling-options"),
    path("", views.create_appointment, name="appointment-create"),
    path("mine/", views.my_appointments, name="appointment-list-own"),
    path("<int:appointment_id>/status/", views.appointment_status, name="appointment-status"),
    path("<int:appointment_id>/cancel/", views.appointment_cancel, name="appointment-cancel"),
    path("<int:appointment_id>/payments/", views.payment_submit, name="appointment-payment-submit"),
    path("payments/<int:payment_id>/verify/", views.payment_verify, name="payment-verify"),
]
